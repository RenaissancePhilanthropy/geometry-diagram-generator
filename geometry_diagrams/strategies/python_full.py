from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
from dataclasses import dataclass, field, replace as dataclasses_replace
from typing import Any, Optional, TypedDict

from pydantic import BaseModel, Field, ValidationError
from langgraph.graph import StateGraph, START, END
from langchain.agents import create_agent
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.runnables import RunnableConfig  # runtime: LangGraph resolves node annotations
from langchain_core.tools import tool
from langchain_core.messages import HumanMessage

from .base import DEFAULT_AGENT_MODEL, SubstanceStrategy, append_extra_instructions
from .llm import (
    get_chat_model, requires_raw_text_generation, bind_structured_output_for_model,
    extract_usage, extract_cost, extract_text, make_system_message,
    config_kwargs as _config_kwargs,
)
from .instructions_python_full import build_python_full_instructions
from .ir_pipeline import (
    StructuredRunResult,
    format_warnings_for_retry,
    run_ir_pipeline,
    warnings_from_error,
)
from .pre_assert_step import FilteredCheck, assemble_advisory_text, propose_and_filter_checks
from .structured import dispatch_query
from ..config import validate_max_attempts
from ..ir.angle_audit import AnglePolicy
from ..ir.answer_audit import label_texts
from ..errors import GenerationFailedError
from ..config import validate_edit_generation_mode, validate_sandbox_timeout
from ..features import require_features, tagged_insertions
from ..ir.edit_diagnostics import check_edit_locality
from ..ir.errors import IRCompileError
from ..ir.label_bounds import find_out_of_bounds_labels
from ..ir.render_util import build_entity_manifest
from ..ir.renderer import Renderer, SVGRenderer, TikZRenderer
from ..pydsl.patch import apply_script_patch
from ..pydsl.search_replace import apply_search_replace
from ..pydsl.hashline import apply_hashline_ops, render_hashline_view
from ..pydsl.line_number import apply_line_number_ops, render_line_number_view
from ..pydsl.sandbox import run_script

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
# build_agent keeps this many prior turns (frames holding full results) in its closure.
_MAX_STACK_DEPTH = 8
SANDBOX_TIMEOUT_SECONDS = 2.5  # There's no I/O in the sandbox (no imports, no network) — the
                                # only real cost is SymPy's symbolic solving. Timed a range of
                                # advanced constructions (tangent lines, incircle+circumcircle,
                                # chained Euler-line intersections) directly against run_script():
                                # all land at 0.7-1.0s, indistinguishable from a trivial
                                # one-point script's process-spawn overhead. 2.5s leaves ~1.5s of
                                # margin over the heaviest real construction found while bounding
                                # the CPU cost of an adversarial script (e.g. a literal
                                # `while True: pass`) to a fraction of the previous 10s.

_BUILD_AGENT_INSTRUCTIONS = """\
You are a geometry diagram assistant. Call render_diagram with a natural \
language description to create or edit a diagram — on the first call it \
creates a new diagram; on later calls it edits whatever was last \
rendered, using the previous script as context. Call query_diagram for \
read-only geometric facts (coordinates, distances, angles, lengths, \
areas, perimeters) about the most recently rendered diagram. Briefly \
explain what you did after each render_diagram call."""


class _EditGenerationError(ValueError):
    """An edit's generation step failed (unparseable or invalid model output),
    as opposed to the apply step rejecting well-formed output. Still a
    ValueError for callers; retry_on_apply_failure ignores it."""


async def _generation_step(awaitable):
    """Await an edit-generation call, re-raising its ValueErrors (parse and
    validation failures) as _EditGenerationError."""
    try:
        return await awaitable
    except ValueError as exc:
        raise _EditGenerationError(str(exc)) from exc


def _with_callback(config: "dict | None", handler: Any) -> dict:
    """`config` with `handler` added to its callbacks (a list or a callback manager)."""
    merged = dict(config or {})
    existing = merged.get("callbacks")
    if existing is None:
        merged["callbacks"] = [handler]
    elif isinstance(existing, list):
        merged["callbacks"] = [*existing, handler]
    else:
        manager = existing.copy()
        manager.add_handler(handler, inherit=True)
        merged["callbacks"] = manager
    return merged


def _recorded_tokens(handler: UsageMetadataCallbackHandler) -> "tuple[int, int]":
    """(input, output) tokens of every model call the handler saw end."""
    usages = list(handler.usage_metadata.values())
    return (
        sum(u.get("input_tokens", 0) for u in usages),
        sum(u.get("output_tokens", 0) for u in usages),
    )


def _text_or_none(content: Any) -> "str | None":
    """Text of a message's .content when it is a string or a list of content
    blocks (thinking + text, ...); None for anything else."""
    if isinstance(content, (str, list)):
        return extract_text(content)
    return None


class PydslScriptPatchOutput(BaseModel):
    patch: str = Field(description="A unified diff patch to apply to the previous script.")


async def _generate_patch(
    prompt: str, model: str, enable_cache: bool = False, config: "dict | None" = None,
    extra_instructions: "str | None" = None,
    features: "frozenset[str] | set[str]" = frozenset(),
) -> "tuple[str, int, int, float | None]":
    """Single direct LLM call requesting a unified-diff patch (patch mode's
    generation step) — deliberately NOT the multi-attempt generate_script
    retry loop full_rewrite mode uses; a patch that doesn't apply is
    reported as a failed edit turn rather than retried with a fresh model
    call, per the design doc's caution around patch-mode robustness.

    Includes the same pydsl API reference (build_python_full_instructions)
    that full-script generation gets as a system message — without it, the
    model has no information about the actual API surface and hallucinates
    plausible-but-nonexistent calls (confirmed via live testing: draw()
    called with a fill_color/fill_opacity kwarg that doesn't exist — the
    real API is a separate fill(obj, color=...) call — and an AngleRef
    treated as having a .mark_right_angle() method, when the real API is
    the standalone mark_right_angle(ref) function).

    Returns (patch, input_tokens, output_tokens, cost_usd) — the usage/cost
    of this generation call, so edit turns using patch mode don't silently
    report zero cost for the LLM call that actually produced the edit."""
    llm = get_chat_model(model, enable_cache=enable_cache)
    structured = bind_structured_output_for_model(llm, PydslScriptPatchOutput, model, include_raw=True)
    messages = [
        make_system_message(
            append_extra_instructions(build_python_full_instructions(features=features), extra_instructions),
            enable_cache=enable_cache, model_id=model,
        ),
        HumanMessage(content=prompt),
    ]
    response = await structured.ainvoke(messages, **_config_kwargs(config))
    raw_msg = response.get("raw")
    in_tok, out_tok = extract_usage(raw_msg) if raw_msg else (0, 0)
    cost = extract_cost(raw_msg) if raw_msg else None
    parsed = response.get("parsed")
    if parsed is None:
        raise ValueError(f"Failed to parse patch output: {response.get('parsing_error')}")
    return parsed.patch, in_tok, out_tok, cost


def build_patch_request_prompt(request: str, previous_script: str, manifest: dict) -> str:
    """Prompt for patch mode's single LLM call: same context as
    build_edit_prompt, but asking for a unified diff instead of a full
    script."""
    manifest_json = json.dumps(manifest, indent=2)
    return (
        f"{request}\n\n---\nPrevious script:\n```python\n{previous_script}\n```\n\n"
        f"Entity manifest:\n{manifest_json}\n---\n"
        "Respond with ONLY a unified diff patch (@@ hunk headers, then "
        "' '/'-'/'+' lines) to apply to the previous script — not a full "
        "script. Keep the exact same variable name for anything you are "
        "not intentionally changing."
    )


_SEARCH_MARKER = "<<<<<<< SEARCH"
_DIVIDER_MARKER = "======="
_REPLACE_MARKER = ">>>>>>> REPLACE"


def _parse_search_replace_blocks(text: str) -> list[dict]:
    """Parse Aider-style SEARCH/REPLACE marker blocks from raw model text
    into [{"old_string": ..., "new_string": ...}, ...].

    This plain-text, marker-delimited format replaced an earlier
    structured-output (Pydantic list-of-objects) design after direct
    reproduction confirmed Claude's native tool-calling sometimes
    hand-serializes that array as malformed text instead of a valid
    nested JSON array — both with raw embedded newlines AND unescaped
    inner quotes (e.g. `D.label("D")`'s quotes left unescaped), the
    second of which no JSON parser can safely recover (an unescaped `"`
    is genuinely ambiguous with the string's real closing quote). A
    marker-delimited format has no JSON escaping to get wrong at all:
    old/new content is copied verbatim between markers, newlines and
    quotes included, with no encoding step in between.
    """
    lines = text.splitlines()
    blocks: list[dict] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() != _SEARCH_MARKER:
            i += 1
            continue
        i += 1
        old_lines: list[str] = []
        while i < len(lines) and lines[i].strip() != _DIVIDER_MARKER:
            old_lines.append(lines[i])
            i += 1
        if i >= len(lines):
            raise ValueError("search_replace block missing '=======' divider")
        i += 1  # skip divider
        new_lines: list[str] = []
        while i < len(lines) and lines[i].strip() != _REPLACE_MARKER:
            new_lines.append(lines[i])
            i += 1
        if i >= len(lines):
            raise ValueError("search_replace block missing '>>>>>>> REPLACE' marker")
        i += 1  # skip replace marker
        blocks.append({"old_string": "\n".join(old_lines), "new_string": "\n".join(new_lines)})
    if not blocks:
        raise ValueError("no search/replace blocks found in response")
    return blocks


async def generate_search_replace(
    prompt: str, model: str, enable_cache: bool = False, config: "dict | None" = None,
    extra_instructions: "str | None" = None,
    features: "frozenset[str] | set[str]" = frozenset(),
) -> "tuple[list[dict], int, int, float | None]":
    """Single direct LLM call requesting SEARCH/REPLACE marker blocks as
    plain text (search_replace mode's generation step) — no structured
    output for this call; see _parse_search_replace_blocks's docstring
    for why. Still includes the pydsl API reference as a system message
    (omitting it is a confirmed way to get hallucinated API calls).

    Public: this is the one piece of a search_replace edit turn that
    isn't otherwise reconstructable from build_search_replace_request_prompt
    + apply_search_replace + run_script/run_ir_pipeline alone — a consumer
    building its own conversational agent around a search_replace tool
    (rather than PythonFullStrategy.build_agent()'s own ReAct agent) needs
    this exported to avoid depending on a private function.

    Returns (blocks, input_tokens, output_tokens, cost_usd) — a consumer
    tracking spend needs this call's usage, since it's otherwise the one
    LLM call in a search_replace edit turn with no other way to observe it."""
    llm = get_chat_model(model, enable_cache=enable_cache)
    messages = [
        make_system_message(
            append_extra_instructions(build_python_full_instructions(features=features), extra_instructions),
            enable_cache=enable_cache, model_id=model,
        ),
        HumanMessage(content=prompt),
    ]
    response = await llm.ainvoke(messages, **_config_kwargs(config))
    text = extract_text(response.content)
    in_tok, out_tok = extract_usage(response)
    cost = extract_cost(response)
    return _parse_search_replace_blocks(text), in_tok, out_tok, cost


def build_search_replace_request_prompt(request: str, previous_script: str, manifest: dict) -> str:
    """Prompt for search_replace mode's single LLM call: same context as
    build_edit_prompt/build_patch_request_prompt, but asking for
    SEARCH/REPLACE marker blocks (plain text, not JSON) instead of a full
    script or a diff."""
    manifest_json = json.dumps(manifest, indent=2)
    return (
        f"{request}\n\n---\nPrevious script:\n```python\n{previous_script}\n```\n\n"
        f"Entity manifest:\n{manifest_json}\n---\n"
        "Respond with one or more SEARCH/REPLACE blocks, in exactly this "
        "format and nothing else (no prose, no code fences around the "
        "blocks themselves):\n"
        f"{_SEARCH_MARKER}\n"
        "<exact text to find>\n"
        f"{_DIVIDER_MARKER}\n"
        "<replacement text>\n"
        f"{_REPLACE_MARKER}\n\n"
        "The search text of each block must be copied EXACTLY (verbatim, "
        "including whitespace) from the previous script above, and must "
        "be unique in it — if the exact text you want to change appears "
        "more than once, include enough surrounding context to make it "
        "unique. Blocks apply in order; an earlier block's replacement "
        "text can affect what a later block's search text matches "
        "against. Keep the exact same variable name for anything you are "
        "not intentionally changing."
    )


class HashlineOp(BaseModel):
    kind: str = Field(description='One of "insert", "delete", "replace", "block_replace".')
    tag: Optional[str] = Field(default=None, description="Line tag, for delete/replace ops.")
    after: Optional[str] = Field(default=None, description='Tag to insert after, or "start", for insert ops.')
    start_tag: Optional[str] = Field(default=None, description="First tag of the range, for block_replace.")
    end_tag: Optional[str] = Field(default=None, description="Last tag of the range, for block_replace.")
    content: Optional[str] = Field(default=None, description="New content, for insert/replace/block_replace.")


class PydslHashlineOutput(BaseModel):
    ops: list[HashlineOp] = Field(description="Hashline operations to apply in order.")


async def _generate_hashline_ops(
    prompt: str, model: str, enable_cache: bool = False, config: "dict | None" = None,
    extra_instructions: "str | None" = None,
    features: "frozenset[str] | set[str]" = frozenset(),
) -> "tuple[list[dict], int, int, float | None]":
    """Single direct LLM call requesting hashline ops (hashline mode's
    generation step) — mirrors _generate_patch/generate_search_replace's
    shape, including the pydsl API reference as a system message.

    Returns (ops, input_tokens, output_tokens, cost_usd), mirroring
    _generate_patch/generate_search_replace's usage-tracking shape."""
    llm = get_chat_model(model, enable_cache=enable_cache)
    structured = bind_structured_output_for_model(llm, PydslHashlineOutput, model, include_raw=True)
    messages = [
        make_system_message(
            append_extra_instructions(build_python_full_instructions(features=features), extra_instructions),
            enable_cache=enable_cache, model_id=model,
        ),
        HumanMessage(content=prompt),
    ]
    response = await structured.ainvoke(messages, **_config_kwargs(config))
    raw_msg = response.get("raw")
    in_tok, out_tok = extract_usage(raw_msg) if raw_msg else (0, 0)
    cost = extract_cost(raw_msg) if raw_msg else None
    parsed = response.get("parsed")
    if parsed is None:
        raise ValueError(f"Failed to parse hashline ops output: {response.get('parsing_error')}")
    ops = [op.model_dump() for op in parsed.ops]
    return ops, in_tok, out_tok, cost


def build_hashline_request_prompt(request: str, hashline_view: str, manifest: dict) -> str:
    """Prompt for hashline mode's single LLM call: shows the tagged
    (annotated) script view instead of the plain script, and asks for
    structured line-anchored operations instead of a diff or search/replace
    blocks."""
    manifest_json = json.dumps(manifest, indent=2)
    return (
        f"{request}\n\n---\nPrevious script (each line tagged "
        f"line_number:hash):\n```\n{hashline_view}\n```\n\n"
        f"Entity manifest:\n{manifest_json}\n---\n"
        "Respond with a list of operations, each one of:\n"
        '- {"kind": "insert", "after": "<tag or \'start\'>", "content": "<new line>"}\n'
        '- {"kind": "delete", "tag": "<tag>"}\n'
        '- {"kind": "replace", "tag": "<tag>", "content": "<new line>"}\n'
        '- {"kind": "block_replace", "start_tag": "<tag>", "end_tag": "<tag>", "content": "<new lines>"}\n'
        "Reference lines ONLY by their exact tag as shown above — never by "
        "line number alone. If a line you need to reference isn't tagged "
        "exactly as shown, your operation will be rejected. Keep the exact "
        "same variable name for anything you are not intentionally "
        "changing."
    )


class LineNumberOp(BaseModel):
    kind: str = Field(description='One of "insert", "delete", "replace", "block_replace".')
    line: Optional[str] = Field(default=None, description="Line number (as shown in the numbered view), for delete/replace ops.")
    after: Optional[str] = Field(default=None, description='Line number to insert after, or "start", for insert ops.')
    start_line: Optional[str] = Field(default=None, description="First line number of the range, for block_replace.")
    end_line: Optional[str] = Field(default=None, description="Last line number of the range, for block_replace.")
    content: Optional[str] = Field(default=None, description="New content, for insert/replace/block_replace.")
    expected_content: Optional[str] = Field(
        default=None,
        description=(
            "Optional, for delete/replace ops only: the exact current text of "
            "the referenced line. If given and it doesn't match, the edit is "
            "rejected instead of silently editing the wrong line."
        ),
    )


class PydslLineNumberOutput(BaseModel):
    ops: list[LineNumberOp] = Field(description="Line-number operations to apply in order.")


async def _generate_line_number_ops(
    prompt: str, model: str, enable_cache: bool = False, config: "dict | None" = None,
    extra_instructions: "str | None" = None,
    features: "frozenset[str] | set[str]" = frozenset(),
) -> "tuple[list[dict], int, int, float | None]":
    """Single direct LLM call requesting line_number ops (line_number
    mode's generation step) — mirrors _generate_hashline_ops's shape,
    including the pydsl API reference as a system message.

    Returns (ops, input_tokens, output_tokens, cost_usd), mirroring
    _generate_hashline_ops's usage-tracking shape."""
    llm = get_chat_model(model, enable_cache=enable_cache)
    structured = bind_structured_output_for_model(llm, PydslLineNumberOutput, model, include_raw=True)
    messages = [
        make_system_message(
            append_extra_instructions(build_python_full_instructions(features=features), extra_instructions),
            enable_cache=enable_cache, model_id=model,
        ),
        HumanMessage(content=prompt),
    ]
    response = await structured.ainvoke(messages, **_config_kwargs(config))
    raw_msg = response.get("raw")
    in_tok, out_tok = extract_usage(raw_msg) if raw_msg else (0, 0)
    cost = extract_cost(raw_msg) if raw_msg else None
    parsed = response.get("parsed")
    if parsed is None:
        raise ValueError(f"Failed to parse line_number ops output: {response.get('parsing_error')}")
    ops = [op.model_dump() for op in parsed.ops]
    return ops, in_tok, out_tok, cost


def build_line_number_request_prompt(request: str, line_number_view: str, manifest: dict) -> str:
    """Prompt for line_number mode's single LLM call: shows the numbered
    (annotated) script view instead of the plain script, and asks for
    structured line-anchored operations instead of a diff, search/replace
    blocks, or hash-tagged operations."""
    manifest_json = json.dumps(manifest, indent=2)
    return (
        f"{request}\n\n---\nPrevious script (each line numbered):\n"
        f"```\n{line_number_view}\n```\n\n"
        f"Entity manifest:\n{manifest_json}\n---\n"
        "Respond with a list of operations, each one of:\n"
        '- {"kind": "insert", "after": "<line number or \'start\'>", "content": "<new line>"}\n'
        '- {"kind": "delete", "line": "<line number>", "expected_content": "<optional: exact current text of that line>"}\n'
        '- {"kind": "replace", "line": "<line number>", "content": "<new line>", "expected_content": "<optional: exact current text of that line>"}\n'
        '- {"kind": "block_replace", "start_line": "<line number>", "end_line": "<line number>", "content": "<new lines>"}\n'
        "Reference lines ONLY by the exact number shown in the numbered "
        "view above — never guess or recount. Including expected_content "
        "on delete/replace ops is optional but recommended: if it doesn't "
        "match the line's real current text, your operation will be "
        "rejected instead of silently editing the wrong line. Keep the "
        "exact same variable name for anything you are not intentionally "
        "changing."
    )


class PydslScriptOutput(BaseModel):
    script: str = Field(description="A Python script using only the provided pydsl API.")


_CODE_FENCE_RE = re.compile(r"```(?:python)?\s*\n(.*?)```", re.DOTALL)


def _extract_script_from_raw_text(text: "str | None") -> "str | None":
    """Salvage a usable script from a model's raw message text when
    with_structured_output failed to parse it as JSON — some models don't
    honor the structured-output/tool-calling contract and just write plain or
    markdown-fenced code instead. Prefers the contents of a ```python fenced
    block if present (stripping any surrounding prose); otherwise falls back
    to the raw text itself. Returns None if there's nothing usable at all."""
    if not text or not text.strip():
        return None
    match = _CODE_FENCE_RE.search(text)
    if match:
        fenced = match.group(1).strip()
        return fenced or None
    return text.strip()


def _unescape_literal_newlines(script: "str | None") -> "str | None":
    """Some models (observed: nvidia.nemotron-super-3-120b via Bedrock Mantle)
    intermittently emit every line break in their script field as a literal
    two-character "\\n" sequence instead of an actual newline, collapsing the
    whole script onto one line that fails to parse with "unexpected character
    after line continuation character". Verified against a corpus of 485 such
    failures from a 2026-08-06 curriculum run: 434/485 (89.5%) become valid,
    compilable Python after this exact substitution; the rest were separately
    truncated outputs (cut off mid-statement) that this doesn't and shouldn't
    touch. Gated on "zero real newlines AND at least one literal \\n" so this
    is a no-op on any already-well-formed script."""
    if script is None:
        return None
    if "\n" not in script and "\\n" in script:
        return script.replace("\\n", "\n")
    return script


_JSON_SCRIPT_ENVELOPE_RE = re.compile(r'\{\s*"script"\s*:\s*"')


_JSON_ESCAPE_MAP = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/"}


def _manually_unescape_json_string_body(body: str) -> str:
    """Undo JSON string escapes (\\n, \\", \\uXXXX, ...) by hand, without
    requiring the surrounding text to be valid JSON — used when a mangled
    envelope's json.loads has already failed (see
    _manually_extract_json_script_value below). A codecs "unicode_escape"
    round-trip would also mangle any real non-ASCII byte in the text (e.g.
    the em-dashes/smart quotes these models routinely emit), so this walks
    the string and only recognizes actual two-character JSON escapes."""
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        c = body[i]
        if c == "\\" and i + 1 < n:
            nxt = body[i + 1]
            if nxt in _JSON_ESCAPE_MAP:
                out.append(_JSON_ESCAPE_MAP[nxt])
                i += 2
                continue
            if nxt == "u" and i + 6 <= n:
                try:
                    out.append(chr(int(body[i + 2 : i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
        out.append(c)
        i += 1
    return "".join(out)


def _manually_extract_json_script_value(text: str, match: "re.Match") -> "str | None":
    """Fallback for a JSON tool-envelope whose json.loads fails — observed
    (2026-08-09, gpt-oss-20b curriculum-eval failures) when generation
    stops mid-envelope (the "script" string's closing quote/brace never
    arrives) or trailing junk survives after it. The string VALUE itself is
    routinely still complete, well-escaped JSON-string content even though
    the wrapper around it is broken. Manually unescapes everything from
    right after the "script": " marker to the last quote/brace/comma/
    whitespace residue at the end of the text — never used unless the
    caller has already confirmed the result parses as Python."""
    body = text[match.end() :]
    body = re.sub(r'[\s"\'}\],]*$', "", body)
    unescaped = _manually_unescape_json_string_body(body)
    return unescaped if unescaped.strip() else None


def _unwrap_json_script_envelope(text: "str | None") -> "str | None":
    """Some models (observed: mantle:openai.gpt-oss-20b, ~80% of its curriculum-
    eval failures) emit their tool-call argument as a literal {"script": "..."}
    JSON envelope — often prefixed with junk like "# Set{" and/or wrapped in a
    ```python fence — instead of raw Python. Verified against a corpus of such
    failures (2026-08-07): the extracted "script" is a complete, runnable
    script once unwrapped. Finds the {"script": "..." pattern anywhere in the
    text, parses from there to the last '}' as JSON, and returns the inner
    script string. Returns the input unchanged if no such envelope is found or
    it doesn't parse as valid JSON — this must never make a good script worse."""
    if text is None:
        return None
    match = _JSON_SCRIPT_ENVELOPE_RE.search(text)
    if not match:
        return text
    candidate = text[match.start():]
    end = candidate.rfind("}")
    if end != -1:
        try:
            obj = json.loads(candidate[: end + 1])
        except json.JSONDecodeError:
            obj = None
        if obj is not None:
            script = obj.get("script")
            if isinstance(script, str) and script.strip():
                return script
    manual = _manually_extract_json_script_value(text, match)
    return manual if manual is not None else text


def _strip_whole_script_triple_quote_wrapper(script: "str | None") -> "str | None":
    """Some models (observed: gpt-oss-20b) wrap their entire script in a
    triple-quoted string, as if it were a module docstring rather than
    executable code — the sandbox then just evaluates one big string
    literal (a no-op — "Diagram has 0 definitions") instead of running any
    real statement, sometimes with leftover junk (a stray '}') after the
    closing quotes. If the script starts with a triple quote and the SAME
    triple-quote token reappears later, unwrap to whatever is between the
    first occurrence and the LAST (dropping any trailing residue after
    it) — but only if that inner body itself parses as Python."""
    if script is None:
        return None
    try:
        ast.parse(script)
        return script
    except SyntaxError:
        pass
    stripped = script.lstrip()
    for q in ('"""', "'''"):
        if not stripped.startswith(q):
            continue
        rest = stripped[len(q):]
        end = rest.rfind(q)
        if end == -1:
            continue
        body = rest[:end]
        try:
            ast.parse(body)
        except SyntaxError:
            continue
        return body
    return script


_BARE_FENCE_LANGUAGE_TAG_RE = re.compile(r"^(python|py)$", re.IGNORECASE)


def _strip_leading_junk_line(script: "str | None") -> "str | None":
    """Some models (observed: gpt-oss-20b) prefix their script with a single
    junk line before the real code starts — a bare markdown-fence language
    tag with no backticks ("python"), a filename, or a stray title line
    ("Full Geometry Script", "*** Begin Script ***"). Confirmed via real
    eval failures: removing exactly that one line recovers a script that
    otherwise parses cleanly. Keeps the fix only if it makes the WHOLE
    script parse; a genuine syntax error deeper in real code is untouched,
    and a script that's ALREADY just one broken line (nothing to recover)
    is left alone rather than reduced to an empty string.

    A bare "python"/"py" first line is stripped unconditionally (not gated
    on a SyntaxError): it parses as a harmless expression-statement
    (a name reference), so the general syntax-error-gated path below never
    even sees it as broken — the sandbox instead fails at runtime with
    "the variable `python` is not defined" (confirmed via real eval
    failures). It's never legitimate pydsl code either way, so dropping it
    is always safe."""
    if script is None:
        return None
    lines = script.splitlines(keepends=True)
    if lines and _BARE_FENCE_LANGUAGE_TAG_RE.match(lines[0].strip()):
        candidate = "".join(lines[1:])
        if candidate.strip():
            script = candidate
            lines = script.splitlines(keepends=True)
    try:
        ast.parse(script)
        return script
    except SyntaxError:
        pass
    if len(lines) < 2:
        return script
    candidate = "".join(lines[1:])
    try:
        ast.parse(candidate)
    except SyntaxError:
        return script
    return candidate


_TRAILING_JUNK_LINE_RE = re.compile(r'^([\s"\'}\],]+|```\w*)$')
_MAX_TRAILING_RESIDUE_LINES = 3


def _strip_trailing_envelope_residue(script: "str | None") -> "str | None":
    """Some models (observed: gpt-oss-20b) leave a stray junk-only line at
    the very end of an otherwise-complete, correct script: either a lone
    '}', '"', or '"}' left over from a JSON tool-envelope that survived
    every earlier unwrap attempt (e.g. because the envelope's OWN closing
    brace was duplicated inside the script's real content, so
    _unwrap_json_script_envelope's rfind('}') picked the wrong one and
    left one behind), or a bare closing ``` markdown fence with no matching
    opening fence left in the script (the opening fence line having
    already been stripped by an earlier fixup, or never having survived
    generation at all). Tries stripping up to a few trailing lines that
    match one of those two shapes, keeping the result only the moment the
    WHOLE script parses — real code never ends in a line built entirely
    from quote/brace/comma/whitespace characters (or a bare code-fence
    marker) with nothing else, so this can't mistake a genuine multi-line
    statement's closing line for residue and truncate real logic."""
    if script is None:
        return None
    try:
        ast.parse(script)
        return script
    except SyntaxError:
        pass
    lines = script.splitlines()
    for _ in range(_MAX_TRAILING_RESIDUE_LINES):
        if not lines or not _TRAILING_JUNK_LINE_RE.match(lines[-1]):
            break
        lines.pop()
        candidate = "\n".join(lines)
        try:
            ast.parse(candidate)
        except SyntaxError:
            continue
        return candidate
    return script


def _fix_trailing_stray_indentation(script: "str | None") -> "str | None":
    """Some models (observed: openai:gpt-5.6-luna, openrouter:kwaipilot/
    kat-coder-air-v2.5 — the identical signature in two unrelated models,
    pointing at a shared upstream formatting quirk rather than two
    independent mistakes) emit an otherwise-correct script where every line
    from some point onward — always observed as exactly the trailing
    draw()/draw_points() block — carries one stray leading space, while
    everything before it sits at column 0. A blanket textwrap.dedent() does
    nothing here (there's no common indent across the WHOLE script), and
    unconditionally stripping all leading whitespace would corrupt any
    script with a real indented block (e.g. inside a for loop).

    Instead: parse once; if that raises IndentationError, use its own
    reported line number to find exactly where the stray block starts,
    confirm every remaining line from there to EOF shares one uniform
    non-empty leading-whitespace prefix, strip only that exact prefix from
    only those lines, and re-parse. Keep the fix only if it makes the WHOLE
    script parse; otherwise return the script unchanged and let the real
    error surface normally."""
    if script is None:
        return None
    try:
        ast.parse(script)
        return script
    except IndentationError as exc:
        lineno = exc.lineno
    except SyntaxError:
        return script
    if lineno is None:
        return script

    lines = script.splitlines(keepends=True)
    start = lineno - 1
    if not (0 <= start < len(lines)):
        return script

    def _leading_ws(line: str) -> "str | None":
        stripped = line.lstrip(" ")
        content = stripped.strip()
        if not content or content.startswith("#"):
            # Blank or comment-only lines: Python's parser doesn't care about
            # their indentation at all, so they must not count as breaking
            # the uniform-prefix match — a model can (and does) leave
            # comments at column 0 while its real statements carry the
            # stray indent.
            return None
        return line[: len(line) - len(stripped)]

    prefix = _leading_ws(lines[start])
    if not prefix:
        return script
    for line in lines[start:]:
        ws = _leading_ws(line)
        if ws is not None and ws != prefix:
            return script

    fixed_lines = [
        line[len(prefix):] if (i >= start and _leading_ws(line) == prefix) else line
        for i, line in enumerate(lines)
    ]
    fixed_script = "".join(fixed_lines)
    try:
        ast.parse(fixed_script)
    except SyntaxError:
        return script
    return fixed_script


def _clean_script(script: "str | None") -> "str | None":
    """Apply all known script-salvage fixups, in order: unwrap a JSON
    envelope first (its own JSON string-escaping already normalizes any
    embedded \\n sequences), then catch any literal \\n that survives, then
    unwrap a whole-script triple-quote wrapper, strip a single leading junk
    line, fix a trailing stray-indentation block, then strip any trailing
    envelope-residue line. Each step is a no-op unless its own specific
    failure signature is present, so a script broken by only one of these
    is unaffected by the others; a script broken by more than one is fixed
    left-to-right without needing every fixup to independently rediscover
    the whole script from scratch."""
    script = _unwrap_json_script_envelope(script)
    script = _unescape_literal_newlines(script)
    script = _strip_whole_script_triple_quote_wrapper(script)
    script = _strip_leading_junk_line(script)
    script = _fix_trailing_stray_indentation(script)
    script = _strip_trailing_envelope_residue(script)
    return script


# Per-model allowlist for the pre-assert pipeline's "extra" category (ticket 04,
# spec.md's "Per-model allowlist" Implementation Decision). A check that passes
# stages 1-3 but fails stage 4 (request-relevance) is only ever handed to a
# script-writer model on this list, as advisory context -- every other model gets
# only the "entailed" category. Seeded, per the spec, from the prototype's own
# tested-advisory-safe models (Claude Sonnet, GPT-5.6-luna, GPT-OSS-20b); models
# not yet tested for advisory-safety default to excluded, not included. This is
# deliberately plain, easily-extended data -- NOT inferred from general model
# reputation/benchmarks/size (explicitly out of scope per spec.md) -- extending
# it to a new model means testing that model the same way (the steering
# experiment in .scratch/pre-assert-proposal/issues/06-cross-model-generalization.md
# and 07-emphatic-advisory.md), then adding its id here.
EXTRA_CATEGORY_ALLOWLIST: frozenset[str] = frozenset({
    "anthropic:claude-sonnet-4-6",
    "openai:gpt-5.6-luna",
    "vercel:openai/gpt-oss-20b",
})


def _advisory_text_for_model(filtered_checks: "list[FilteredCheck]", model_id: str) -> str:
    """The advisory text handed to `model_id`'s script-writer call: always the
    "entailed" category (checks that passed every pre-filter stage -- meaning
    they passed the current mechanical coverage check, NOT a guarantee of full
    safety; see pre_assert_step.py/pre_assert_filter.py's own docstrings for the
    known, accepted gap where a check can impose a new constraint on
    already-covered points with no new point involved and still read as
    "entailed"), plus the rarer "extra" category ONLY when `model_id` is on
    EXTRA_CATEGORY_ALLOWLIST.

    `pre_assert_step.assemble_advisory_text` deliberately makes no per-model
    decision itself (see its own docstring) -- this function is where that
    decision actually happens, per spec.md's "Consumption is advisory-only"
    and "Per-model allowlist" Implementation Decisions. It reuses
    `assemble_advisory_text`'s bullet-formatting by recasting an
    allowlist-cleared "extra" check's outcome to "entailed" in a copy (never
    mutating the original `FilteredCheck`, which callers still need its real
    outcome/stage/message on, e.g. for attempt-trace logging)."""
    if model_id in EXTRA_CATEGORY_ALLOWLIST:
        included = [
            dataclasses_replace(fc, outcome="entailed") if fc.outcome == "extra" else fc
            for fc in filtered_checks
        ]
    else:
        included = filtered_checks  # assemble_advisory_text already keeps "entailed" only
    return assemble_advisory_text(included)


@dataclass
class PreAssertStepTrace:
    """The pre-assert pre-step's own attempt trace (ticket 04, user story 7),
    mirroring `PythonFullMetadata.attempt_traces`'s existing shape but for the
    one pre-step call that runs once per `run()`, before the script-generation
    retry loop begins (not once per generation attempt).

    `filtered_checks` keeps every check's real "entailed"/"extra"/"rejected"
    outcome as `pre_assert_step.filter_parsed_check` produced it -- "entailed"
    describes "passed the current mechanical coverage check", not "provably
    safe for any model" (see ticket 02's known gap); `advisory_text` is what
    was actually appended to the prompt, already filtered by
    EXTRA_CATEGORY_ALLOWLIST for the model that ran this attempt."""

    raw_response: str
    retried: bool
    filtered_checks: "list[FilteredCheck]"
    advisory_text: str


@dataclass
class PythonFullAttemptTrace:
    attempt: int
    script: "str | None"
    error: "str | None"
    stage: str  # "generation" | "sandbox" | "nothing_drawn" | "ir_pipeline" | "success"


@dataclass
class PythonFullMetadata:
    attempt_traces: list[PythonFullAttemptTrace] = field(default_factory=list)
    # Present when use_pre_assert_step=True (ticket 04) -- a real pre-step
    # call/filter ran, with raw_response/filtered_checks populated. Also
    # present (with raw_response="", retried=False, filtered_checks=[]) when
    # precomputed_advisory_context is used -- that path skips the pre-step
    # call/filter entirely, but the advisory_text actually sent to the
    # script-writer is still worth recording for diagnosability; only when
    # neither is used does this stay None.
    pre_assert_trace: "PreAssertStepTrace | None" = None


class PythonFullPipelineState(TypedDict):
    prompt: str
    model_id: str
    enable_cache: bool
    attempt: int
    last_error: str
    warnings: list[str]  # from the last failed pipeline attempt
    script: Optional[str]
    result: Optional[StructuredRunResult]
    input_tokens: int
    output_tokens: int
    cost_usd: float
    renderer: Optional[Any]
    metadata: PythonFullMetadata
    sandbox_timeout_seconds: float
    # Ticket 08 (diagram-kinds-poc's experimental gating infrastructure):
    # False by default everywhere this state dict is built, so the pipeline
    # is byte-identical to before this field existed unless a caller
    # explicitly opts in via PythonFullStrategy.run()'s own
    # experimental_diagram_cookbook parameter. Read by
    # _generate_script_node (prompt) and _run_script_node (sandbox gate).
    experimental_diagram_cookbook: bool
    # Ticket 02 (pydsl-authoring-quality): False by default everywhere this
    # state dict is built (including _run_from_script's edit-mode state
    # dict, which never sets this key at all -- state.get() below then
    # falls back to False), so the pipeline is byte-identical to before
    # this field existed unless a caller explicitly opts in via
    # PythonFullStrategy.run()'s own verify_labels_in_canvas parameter.
    # Read by _run_script_node only, right after run_ir_pipeline() returns.
    verify_labels_in_canvas: bool
    # Enabled feature groups (geometry_diagrams/features.py). Absent/empty
    # means none enabled. Read by _generate_script_node (tagged prompt
    # fragments), _run_script_node (sandbox request + require_features gate).
    features: frozenset
    # Application text appended to the generation system prompt; absent/empty = none.
    extra_instructions: Optional[str]
    max_attempts: Optional[int]  # generation attempts; absent/None = MAX_RETRIES
    angle_policy: Optional[AnglePolicy]  # what to do with angle-audit findings; absent/None = warn at 1 degree
    answer_check: str  # off | warn | retry for labels showing a number the request does not state; absent = warn
    request_text: Optional[str]  # the request itself (not the advisory-extended prompt), for the answer audit


async def _pre_assert_step_node(
    state: PythonFullPipelineState, config: Optional[RunnableConfig] = None,
) -> dict:
    """Ticket 04's new node, present in the graph only when
    `use_pre_assert_step=True` (see `_build_python_full_graph`). Runs the
    pre-assert pre-step call and 4-stage pre-filter
    (`pre_assert_step.propose_and_filter_checks`) against `state["prompt"]`
    (the construction request, still unaugmented at this point in the graph --
    this node runs before anything else touches "prompt"), applies the
    per-model allowlist to the resulting "extra" category
    (`_advisory_text_for_model`), and returns an updated "prompt" with the
    advisory text appended so `_generate_script_node` -- which reads only
    `state["prompt"]` -- picks it up unchanged on every generation attempt
    that follows, including retries.

    Runs exactly once per `run()`, not once per generation attempt -- logged
    onto `state["metadata"].pre_assert_trace` (mutated in place, mirroring how
    `_generate_script_node`/`_run_script_node` already mutate
    `metadata.attempt_traces` rather than returning it as a state update)."""
    request = state["prompt"]
    model_id = state["model_id"]
    result = await propose_and_filter_checks(
        request, model_id, features=state.get("features") or frozenset(), config=config,
    )
    advisory_text = _advisory_text_for_model(result.filtered_checks, model_id)

    metadata = state["metadata"]
    metadata.pre_assert_trace = PreAssertStepTrace(
        raw_response=result.raw_response,
        retried=result.retried,
        filtered_checks=result.filtered_checks,
        advisory_text=advisory_text,
    )

    new_prompt = f"{request}\n\n{advisory_text}" if advisory_text else request
    # The pre-step's own model call(s) are billed work: fold them into the run's usage.
    return {
        "prompt": new_prompt,
        "input_tokens": state.get("input_tokens", 0) + result.input_tokens,
        "output_tokens": state.get("output_tokens", 0) + result.output_tokens,
        "cost_usd": state.get("cost_usd", 0.0) + (result.cost_usd or 0.0),
    }


async def _generate_script_node(
    state: PythonFullPipelineState, config: Optional[RunnableConfig] = None,
) -> dict:
    """Call the LLM to generate a pydsl script from the prompt."""
    model_id = state["model_id"]
    enable_cache = state.get("enable_cache", False)
    attempt = state["attempt"]
    last_error = state.get("last_error", "")
    metadata = state["metadata"]
    experimental_diagram_cookbook = state.get("experimental_diagram_cookbook", False)

    prompt = state["prompt"]
    if attempt > 0 and last_error:
        # A diagnostic often refers to a variable, label or construction from
        # the previous script. Include just that attempt, never a partial script.
        previous = metadata.attempt_traces[-1].script if metadata.attempt_traces else None
        if previous and len(previous) <= 8192:
            prompt += f"\n\nPrevious failed script (reference only):\n```python\n{previous}\n```"
        prompt += (
            f"\n\nPrevious attempt failed: {last_error}\n"
            "Please produce a corrected script. Preserve working geometry where possible. "
            "Fix the construction or incorrect assumption behind a failed assertion."
        )
        warn_text = format_warnings_for_retry(state.get("warnings") or [])
        if warn_text:
            prompt = f"{prompt}\n\n{warn_text}"

    from langchain_core.messages import HumanMessage
    instructions = build_python_full_instructions(
        include_cookbook=experimental_diagram_cookbook,
        features=state.get("features") or frozenset(),
    )
    instructions = append_extra_instructions(instructions, state.get("extra_instructions"))
    messages = [
        make_system_message(instructions, enable_cache=enable_cache, model_id=model_id),
        HumanMessage(content=prompt),
    ]

    # Built outside the try: a configuration error (e.g. a missing API key) is not
    # a transient generation failure and must not be retried.
    llm = get_chat_model(model_id, enable_cache=enable_cache)

    # A call that raises after the provider answered (a parse error on the reply)
    # returns no message to read usage from; this handler still saw it end.
    usage_recorder = UsageMetadataCallbackHandler()
    call_config = _with_callback(config, usage_recorder)

    try:
        if requires_raw_text_generation(model_id):
            # This provider rejects both with_structured_output methods this
            # pipeline supports (see llm.py's _RAW_TEXT_ONLY_MODELS) — skip
            # structured output entirely and salvage from plain text, the
            # ONLY viable path here, not a fallback used only on parse failure.
            raw_msg = await llm.ainvoke(messages, **_config_kwargs(call_config))
            in_tok, out_tok = extract_usage(raw_msg)
            cost = extract_cost(raw_msg)
            cost_usd = state["cost_usd"] + (cost or 0.0)
            raw_content = _text_or_none(raw_msg.content)
            salvaged = _clean_script(_extract_script_from_raw_text(raw_content))
            if salvaged is not None:
                metadata.attempt_traces.append(PythonFullAttemptTrace(
                    attempt=attempt + 1, script=salvaged, error=None, stage="generation",
                ))
                return {
                    "script": salvaged,
                    "last_error": "",
                    "input_tokens": state["input_tokens"] + in_tok,
                    "output_tokens": state["output_tokens"] + out_tok,
                    "cost_usd": cost_usd,
                }
            error_text = "No usable script in raw-text response"
            metadata.attempt_traces.append(PythonFullAttemptTrace(
                attempt=attempt + 1, script=None, error=error_text, stage="generation",
            ))
            return {
                "script": None,
                "last_error": error_text,
                "warnings": [],  # stale warnings belong to the previous pipeline error
                "attempt": attempt + 1,
                "input_tokens": state["input_tokens"] + in_tok,
                "output_tokens": state["output_tokens"] + out_tok,
                "cost_usd": cost_usd,
            }

        structured = bind_structured_output_for_model(llm, PydslScriptOutput, model_id, include_raw=True)

        response = await structured.ainvoke(messages, **_config_kwargs(call_config))
        raw_msg = response.get("raw")
        parsed = response.get("parsed")
        in_tok, out_tok = extract_usage(raw_msg) if raw_msg else (0, 0)
        cost = extract_cost(raw_msg) if raw_msg else None
        cost_usd = state["cost_usd"] + (cost or 0.0)

        if parsed is None:
            # Some models don't honor the structured-output/tool-calling contract and
            # just write plain or markdown-fenced code instead of JSON — salvage that
            # rather than treating it as an unrecoverable parse failure.
            raw_content = _text_or_none(getattr(raw_msg, "content", None) if raw_msg else None)
            salvaged = _clean_script(_extract_script_from_raw_text(raw_content))
            if salvaged is not None:
                metadata.attempt_traces.append(PythonFullAttemptTrace(
                    attempt=attempt + 1, script=salvaged, error=None, stage="generation",
                ))
                return {
                    "script": salvaged,
                    "last_error": "",
                    "input_tokens": state["input_tokens"] + in_tok,
                    "output_tokens": state["output_tokens"] + out_tok,
                    "cost_usd": cost_usd,
                }

            parsing_error = response.get("parsing_error") or "Failed to parse script output"
            metadata.attempt_traces.append(PythonFullAttemptTrace(
                attempt=attempt + 1, script=None, error=str(parsing_error), stage="generation",
            ))
            return {
                "script": None,
                "last_error": str(parsing_error),
                "warnings": [],  # stale warnings belong to the previous pipeline error
                "attempt": attempt + 1,
                "input_tokens": state["input_tokens"] + in_tok,
                "output_tokens": state["output_tokens"] + out_tok,
                "cost_usd": cost_usd,
            }

        fixed_script = _clean_script(parsed.script)
        metadata.attempt_traces.append(PythonFullAttemptTrace(
            attempt=attempt + 1, script=fixed_script, error=None, stage="generation",
        ))
        return {
            "script": fixed_script,
            "last_error": "",
            "input_tokens": state["input_tokens"] + in_tok,
            "output_tokens": state["output_tokens"] + out_tok,
            "cost_usd": cost_usd,
        }
    except Exception as exc:
        # For some models, with_structured_output doesn't gracefully return
        # parsed=None on a JSON-parse failure (the `if parsed is None` branch
        # above) — it raises a pydantic ValidationError directly instead. That
        # error's errors()[0]["input"] carries the full, untruncated raw text
        # that failed to parse as JSON (unlike str(exc), which pydantic
        # truncates for display) — salvage from it the same way.
        failed_in_tok, failed_out_tok = _recorded_tokens(usage_recorder)
        salvaged = None
        if isinstance(exc, ValidationError):
            for err in exc.errors():
                candidate = err.get("input")
                if isinstance(candidate, str):
                    salvaged = _clean_script(_extract_script_from_raw_text(candidate))
                    if salvaged is not None:
                        break
        if salvaged is not None:
            metadata.attempt_traces.append(PythonFullAttemptTrace(
                attempt=attempt + 1, script=salvaged, error=None, stage="generation",
            ))
            return {
                "script": salvaged,
                "last_error": "",
                "input_tokens": state["input_tokens"] + failed_in_tok,
                "output_tokens": state["output_tokens"] + failed_out_tok,
            }

        logger.warning(f"_generate_script_node attempt {attempt} failed: {exc}")
        metadata.attempt_traces.append(PythonFullAttemptTrace(
            attempt=attempt + 1, script=None, error=str(exc), stage="generation",
        ))
        return {
            "script": None,
            "last_error": str(exc),
            "warnings": [],  # stale warnings belong to the previous pipeline error
            "attempt": attempt + 1,
            "input_tokens": state["input_tokens"] + failed_in_tok,
            "output_tokens": state["output_tokens"] + failed_out_tok,
        }


async def _run_script_node(state: PythonFullPipelineState) -> dict:
    """Run the sandboxed script, then the deterministic compile/check/render pipeline."""
    script = state["script"]
    renderer = state.get("renderer")
    metadata = state.get("metadata")

    if script is None:
        # _generate_script_node already incremented attempt on failure — don't double-count,
        # and don't touch the trace it already appended for this attempt.
        return {"last_error": "No script available to run"}

    timeout_seconds = state.get("sandbox_timeout_seconds")
    timeout_seconds = SANDBOX_TIMEOUT_SECONDS if timeout_seconds is None else validate_sandbox_timeout(timeout_seconds)
    enable_cookbook = state.get("experimental_diagram_cookbook", False)
    features = state.get("features") or frozenset()
    result = await asyncio.to_thread(
        run_script, script, timeout_seconds=timeout_seconds, enable_cookbook=enable_cookbook,
        features=features,
    )
    if result.repaired_script is not None:
        script = result.repaired_script
        if metadata is not None:
            metadata.attempt_traces[-1].script = script

    if result.error is not None:
        # retry_message is None for ExecutionTimeoutError (sandbox.py's timeout branch never
        # sets it) — fall back to result.error so last_error is never empty on that path.
        error_text = result.retry_message or result.error
        if metadata is not None:
            metadata.attempt_traces[-1].stage = "sandbox"
            metadata.attempt_traces[-1].error = error_text
        return {
            "last_error": error_text,
            "warnings": [],
            "attempt": state["attempt"] + 1,
            "result": None,
        }

    diagram_ir = result.diagram_ir
    if not diagram_ir.render:
        error_text = (
            f"Diagram has {len(diagram_ir.define)} definitions but nothing was "
            "drawn — call draw()/draw_points() on what should be visible before finishing."
        )
        if metadata is not None:
            metadata.attempt_traces[-1].stage = "nothing_drawn"
            metadata.attempt_traces[-1].error = error_text
        return {
            "last_error": error_text,
            "warnings": [],  # stale warnings belong to the previous pipeline error
            "attempt": state["attempt"] + 1,
            "result": None,
        }

    try:
        # Generation-surface gate (defense in depth: the sandbox namespace
        # already withholds a disabled group's names from the script).
        require_features(diagram_ir, features)
        # Passed on only when set, so the call shape is unchanged without it.

        angle_kwargs = {"angle_policy": state["angle_policy"]} if state.get("angle_policy") else {}
        answer_kwargs = {"answer_check": state.get("answer_check", "warn"), "request_text": state.get("request_text")}

        pipeline_result = await run_ir_pipeline(diagram_ir, renderer, **angle_kwargs, **answer_kwargs)

        # Ticket 02 (pydsl-authoring-quality): verify_labels_in_canvas gate.
        # The checker parses SVG stamped by to_svg.py's own label-emission
        # code (data-bbox attributes) -- that stamping only happens on the
        # in-process SVGRenderer path, never on TikZRenderer's dvisvgm
        # output. So this only means something under an SVGRenderer;
        # anything else (TikZRenderer, or renderer=None which defaults to
        # TikZRenderer inside run_ir_pipeline) is a documented no-op here,
        # not a crash and not a false pass from misparsing TikZ's own SVG
        # conventions.
        if state.get("verify_labels_in_canvas", False) and isinstance(renderer, SVGRenderer):
            violations = find_out_of_bounds_labels(pipeline_result.svg)
            if violations:
                v = violations[0]
                more = (
                    f" ({len(violations) - 1} more label(s) also out of bounds)"
                    if len(violations) > 1 else ""
                )
                error_text = (
                    f"Label {v.text!r} extends outside the canvas by {v.overflow:.2f}px"
                    f"{more}. Move the label (or widen canvas()) so every label "
                    "renders fully within the canvas bounds."
                )
                if metadata is not None:
                    metadata.attempt_traces[-1].stage = "label_bounds"
                    metadata.attempt_traces[-1].error = error_text
                return {
                    "last_error": error_text,
                    "warnings": list(pipeline_result.warnings),
                    "attempt": state["attempt"] + 1,
                    "result": None,
                }

        pipeline_result.retries = state["attempt"]
        # Strip leading/trailing blank lines from the STORED script (not the
        # executed one — a leading blank line is harmless to run). Left in,
        # a leading blank line is ambiguous once embedded in a later edit
        # prompt's markdown fence: it visually blends into the fence's own
        # line break, and the model consistently loses count of "line 1"
        # being blank — confirmed via live testing, where every single
        # patch-mode attempt against such a script failed identically at
        # line 1. Normalizing here gives every future prompt/patch an
        # unambiguous line 1.
        pipeline_result.script = script.strip("\n") + "\n"
        pipeline_result.variable_ids = result.variable_ids
        pipeline_result.entity_manifest = await asyncio.to_thread(
            build_entity_manifest, diagram_ir, pipeline_result.sym_full, result.variable_ids,
        )
        if metadata is not None:
            metadata.attempt_traces[-1].stage = "success"
        return {"result": pipeline_result}
    except Exception as e:
        # Any non-cancellation failure becomes a retry; CancelledError (a
        # BaseException) still propagates.
        if metadata is not None:
            metadata.attempt_traces[-1].stage = "ir_pipeline"
            metadata.attempt_traces[-1].error = str(e)
        return {
            "last_error": str(e),
            "warnings": warnings_from_error(e),
            "attempt": state["attempt"] + 1,
            "result": None,
        }


async def _run_from_script(
    script: str,
    renderer: "Renderer | None",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: "float | None" = None,
    sandbox_timeout_seconds: float = SANDBOX_TIMEOUT_SECONDS,
    features: "frozenset[str]" = frozenset(),
    angle_policy: "AnglePolicy | None" = None,
    answer_check: str = "warn",
    request_text: "str | None" = None,
) -> StructuredRunResult:
    """Run the sandbox/compile/check/render pipeline directly on an
    already-final script (patch mode's output after apply_script_patch),
    skipping generate_script entirely. A failure here is NOT retried with
    a fresh LLM call, unlike full_rewrite mode — the caller sees the
    error and the state stack is left untouched (Global Constraints).

    input_tokens/output_tokens/cost_usd seed the pipeline state with the
    edit-generation LLM call's own usage (e.g. from generate_search_replace)
    so it isn't dropped just because it happened before this script-only
    pipeline run rather than inside it.

    verify_labels_in_canvas (ticket 02) is deliberately out of scope here,
    same precedent as experimental_diagram_cookbook/use_pre_assert_step:
    the state dict below never sets that key, so _run_script_node's
    state.get("verify_labels_in_canvas", False) falls back to False for
    every edit-mode rerun.

    angle_policy is the exception: with mode "retry", an angle mark or label that
    contradicts the drawn angle by more than the policy's fail threshold fails the edit
    (the caller sees the error, as for any failure here). Callers pass it for the edited
    script only, never for the baseline rerun of a stored script."""
    state: PythonFullPipelineState = {
        "prompt": "", "model_id": "", "enable_cache": False,
        "attempt": 0, "last_error": "", "script": script, "result": None,
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "cost_usd": cost_usd or 0.0,
        "renderer": renderer,
        "metadata": PythonFullMetadata(attempt_traces=[
            PythonFullAttemptTrace(attempt=0, script=script, error=None, stage="generation"),
        ]),
        "sandbox_timeout_seconds": sandbox_timeout_seconds,
        "features": frozenset(features),
        "angle_policy": angle_policy,
        "answer_check": answer_check,
        "request_text": request_text,
    }
    update = await _run_script_node(state)
    result = update.get("result")
    if result is None:
        raise RuntimeError(f"patch-mode script failed: {update.get('last_error', 'unknown error')}")
    # run_ir_pipeline builds `result` fresh with input_tokens/output_tokens/cost_usd
    # at their dataclass defaults (0/0/None) — it has no visibility into the
    # edit-generation call that happened before this script-only pipeline run,
    # so that usage has to be stamped on here instead of via the state dict.
    result.input_tokens = input_tokens
    result.output_tokens = output_tokens
    result.cost_usd = cost_usd
    return result


def _pipeline_router(state: PythonFullPipelineState) -> str:
    if state.get("result") is not None:
        return END
    if state["attempt"] < (state.get("max_attempts") or MAX_RETRIES):
        return "generate_script"
    return END


def _build_python_full_graph(use_pre_assert_step: bool = False) -> StateGraph:
    """Build the initial-generation graph. `use_pre_assert_step=False` (the
    default) builds EXACTLY today's shipped graph -- same nodes, same edges --
    additive only when True, per spec.md's Graph integration decision:
    `pre_assert_step` is inserted before `generate_script` and nothing else
    about the existing generate_script/run_script/router wiring changes."""
    builder = StateGraph(PythonFullPipelineState)
    builder.add_node("generate_script", _generate_script_node)
    builder.add_node("run_script", _run_script_node)
    if use_pre_assert_step:
        builder.add_node("pre_assert_step", _pre_assert_step_node)
        builder.add_edge(START, "pre_assert_step")
        builder.add_edge("pre_assert_step", "generate_script")
    else:
        builder.add_edge(START, "generate_script")
    builder.add_edge("generate_script", "run_script")
    builder.add_conditional_edges("run_script", _pipeline_router)
    return builder.compile()


def build_edit_prompt(request: str, previous_script: str, manifest: dict) -> str:
    """Compose an edit-turn prompt: the user's request, the previous
    script verbatim, and its entity manifest, plus the naming contract
    that makes the locality diagnostic (edit_diagnostics.py) meaningful.
    Mirrors structured.py's _prepare_modification_prompt, adapted for a
    pydsl script rather than a raw DiagramIR."""
    manifest_json = json.dumps(manifest, indent=2)
    return (
        f"{request}\n\n"
        "---\n"
        "The user previously had this pydsl script rendered successfully. "
        "Treat it as the starting point and apply only the requested "
        "changes. For any variable you are NOT intentionally changing, "
        "keep the exact same variable name it already has — this is how "
        "we tell which entities you meant to touch.\n\n"
        f"Previous script:\n```python\n{previous_script}\n```\n\n"
        "Entity manifest (script variable -> type and approximate canvas "
        "position, plus unnamed labels/marks/fills by type/position/text):\n"
        f"{manifest_json}\n"
        "---"
    )


def _add_usage(first: StructuredRunResult, second: StructuredRunResult) -> StructuredRunResult:
    """`second` with `first`'s token usage and cost added: a retried edit
    turn bills both generation calls. Cost stays None only when neither
    call reported one (unknown, not free)."""
    second.input_tokens += first.input_tokens
    second.output_tokens += first.output_tokens
    if first.cost_usd is not None or second.cost_usd is not None:
        second.cost_usd = (first.cost_usd or 0.0) + (second.cost_usd or 0.0)
    return second


def _disabled_feature_hint(script: str, enabled: "frozenset[str]", reason: str) -> str:
    """Suffix for a baseline failure: names the disabled feature groups whose
    gated API names the script mentions AND the failure text names (the
    sandbox reports them as "'prism' is not among the explicitly allowed
    tools"), so a stray word like "stack" in a comment on an unrelated
    failure gets no hint."""
    from ..pydsl import GROUPED_NAMES

    parts = []
    for group, names in GROUPED_NAMES.items():
        if group in enabled:
            continue
        used = [
            n for n in names
            if re.search(rf"\b{re.escape(n)}\b", script) and f"'{n}'" in reason
        ]
        if used:
            parts.append(f"{', '.join(used)} (feature group {group!r})")
    if not parts:
        return ""
    return (
        f". The script uses {'; '.join(parts)}, which is not enabled: "
        "set GeometryConfig.features / GEOMETRY_FEATURES to include it to edit this script"
    )


class PythonFullStrategy(SubstanceStrategy):
    """pydsl-based strategy: LLM writes a sandboxed Python script, compiled + rendered deterministically."""

    _partial_python_full_metadata: "PythonFullMetadata | None" = None
    _partial_input_tokens: int = 0
    _partial_output_tokens: int = 0
    _partial_cost_usd: "float | None" = None

    async def run(
        self,
        prompt: str,
        model: str = DEFAULT_AGENT_MODEL,
        renderer: Renderer | None = None,
        sandbox_timeout_seconds: float = SANDBOX_TIMEOUT_SECONDS,
        use_pre_assert_step: bool = False,
        precomputed_advisory_context: "str | None" = None,
        experimental_diagram_cookbook: bool = False,
        verify_labels_in_canvas: bool = False,
        features: "frozenset[str] | None" = None,
        config: "dict | None" = None,
        callbacks: "list | None" = None,
        extra_instructions: "str | None" = None,
        max_attempts: "int | None" = None,
        angle_policy: "AnglePolicy | None" = None,
        answer_check: str = "warn",
        request_text: "str | None" = None,
    ) -> StructuredRunResult:
        """extra_instructions: application text appended to the generation
        system prompt (never to the user's request); None/empty leaves the
        prompt unchanged.

        config / callbacks: a LangChain RunnableConfig and extra callback
        handlers for the generation graph's LLM calls, merged with the
        package's env-driven tracing handler (same contract as
        RecipeStrategy.run).

        verify_labels_in_canvas (ticket 02, pydsl-authoring-quality):
        False by default -- leaving it unset reproduces today's shipped
        pipeline exactly. When True, right after the IR pipeline renders
        each attempt, `_run_script_node` runs
        `geometry_diagrams.ir.label_bounds.find_out_of_bounds_labels`
        against the rendered SVG; any label extending past the canvas's
        viewBox triggers the same retry shape as the "nothing was drawn"
        guard (bumps `attempt`, sets `last_error`, bounded by the same
        MAX_RETRIES loop as every other retry path here).

        Renderer scope, documented no-op: the checker only understands SVG
        stamped with `to_svg.py`'s own `data-bbox` label attributes, which
        only the in-process `SVGRenderer` path produces. Under a
        `TikZRenderer` (dvisvgm-rendered SVG, no such attributes) or the
        default `renderer=None` (which `run_ir_pipeline` resolves to
        `TikZRenderer`), `verify_labels_in_canvas=True` is a no-op: the
        checker finds no `data-bbox` attributes to inspect and never
        triggers a retry. Not a crash, and not a silent false pass from
        misparsing TikZ's own SVG conventions.

        Real-world cost, measured (not theoretical): a live 8-kind,
        16-generation comparison (`.scratch/pydsl-authoring-quality/reports/
        02-verify-labels-strategy-flag-report.md`) found that turning this
        flag on changed the outcome for 3 of 8 kinds versus leaving it off --
        1 kind hit a real overflow and recovered after one retry, but 2 kinds
        hit a *persistent* label-overflow the model failed to fix across all
        `MAX_RETRIES` attempts, so generation failed outright where it had
        succeeded with the flag off. This is a real trade: reliability (no
        more silently-clipped/overflowing labels) against generation cost,
        including a non-trivial chance of outright failure on kinds with
        persistent label-placement issues -- not just an occasional extra
        retry.

        Not available on the edit-mode paths (`_run_from_script`/
        `build_agent`'s patch/search_replace/hashline/line_number/
        `_edit_full_rewrite`) -- same precedent as
        `experimental_diagram_cookbook` above: edit-mode reruns build their
        own state dict independently and never set this key, so
        `_run_script_node`'s `state.get("verify_labels_in_canvas", False)`
        falls back to False there.

        experimental_diagram_cookbook (ticket 08, diagram-kinds-poc's
        experimental gating infrastructure): False by default, so leaving it
        unset reproduces today's shipped prompt and sandbox tool namespace
        exactly. When True, the script-generation prompt gains a
        '## Cookbook (experimental)' section (build_python_full_instructions's
        include_cookbook) and the sandboxed script's tool namespace gains
        geometry_diagrams.pydsl.COOKBOOK_NAMES on top of the stable API
        (sandbox.run_script's enable_cookbook) -- COOKBOOK_NAMES now lists
        cookbook.py's 8 real helper functions (unit_grid, array_of,
        tick_marks, bar, bars, table_grid, oblique_point, chart_axes).
        Deliberately NOT threaded through GeometryConfig/RecipeStrategy/facade.py
        -- those paths never run pydsl scripts and must remain physically
        unable to enable this.
        Not available on the edit-mode paths (_run_from_script/build_agent's
        patch/search_replace/hashline/line_number/_edit_full_rewrite), same
        as use_pre_assert_step/precomputed_advisory_context above.

        use_pre_assert_step and precomputed_advisory_context are the
        pre-assert pipeline's two ways in (ticket 04, spec.md's Graph
        integration / Item-generation's actual need decisions), mutually
        exclusive:

        - use_pre_assert_step=True inserts a new graph node
          (_pre_assert_step_node) before script generation that calls the
          pre-step LLM + 4-stage pre-filter itself and augments the prompt
          with the survivors' advisory text (gated by EXTRA_CATEGORY_ALLOWLIST
          for the rarer "extra" category).
        - precomputed_advisory_context skips that call/filter entirely --
          intended for a caller (e.g. the item-generation project) that
          computed this text once and wants to reuse it across
          regenerations without re-running the pre-step every time -- and is
          appended to the prompt directly, before the graph even starts, so
          the graph itself is exactly today's shipped shape either way.

        Neither parameter is available on the edit-mode paths
        (_run_from_script/build_agent's patch/search_replace/hashline/
        line_number/_edit_full_rewrite) -- out of scope for this ticket per
        spec.md's Out of Scope section.
        """
        validate_sandbox_timeout(sandbox_timeout_seconds)
        if use_pre_assert_step and precomputed_advisory_context is not None:
            raise ValueError(
                "use_pre_assert_step and precomputed_advisory_context are mutually "
                "exclusive -- pass at most one."
            )

        effective_prompt = prompt
        metadata = PythonFullMetadata()
        if precomputed_advisory_context:
            effective_prompt = f"{prompt}\n\n{precomputed_advisory_context}"
            # No real pre-step call/filter ran on this path -- record only
            # what's true (the advisory text actually used), not fabricated
            # raw_response/filtered_checks data for a call that never happened.
            metadata.pre_assert_trace = PreAssertStepTrace(
                raw_response="",
                retried=False,
                filtered_checks=[],
                advisory_text=precomputed_advisory_context,
            )

        graph = _build_python_full_graph(use_pre_assert_step=use_pre_assert_step)
        initial_state: PythonFullPipelineState = {
            "prompt": effective_prompt,
            "model_id": model,
            "enable_cache": self.enable_cache,
            "attempt": 0,
            "last_error": "",
            "warnings": [],
            "script": None,
            "result": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "renderer": renderer,
            "metadata": metadata,
            "sandbox_timeout_seconds": sandbox_timeout_seconds,
            "experimental_diagram_cookbook": experimental_diagram_cookbook,
            "verify_labels_in_canvas": verify_labels_in_canvas,
            "features": self.features if features is None else frozenset(features),
            "extra_instructions": extra_instructions,
            "max_attempts": validate_max_attempts(max_attempts),
            "angle_policy": angle_policy,
            "answer_check": answer_check,
            "request_text": request_text if request_text is not None else prompt,
        }
        final_state = await graph.ainvoke(
            initial_state, config=self._build_run_config(config, callbacks),
        )

        # Expose partial metadata for the eval harness, before the possible raise below.
        self._partial_python_full_metadata = final_state.get("metadata")
        self._partial_input_tokens = final_state.get("input_tokens", 0)
        self._partial_output_tokens = final_state.get("output_tokens", 0)
        # cost_usd stays None (not 0.0) when the provider never reported cost
        # (e.g. Bedrock) — 0.0 accumulated tokens-side would misleadingly read
        # as "confirmed free" rather than "unknown."
        self._partial_cost_usd = final_state.get("cost_usd") or None

        if final_state.get("result") is None:
            raise GenerationFailedError(
                "PythonFullStrategy", max_attempts or MAX_RETRIES, final_state.get("last_error", "unknown"),
                input_tokens=self._partial_input_tokens, output_tokens=self._partial_output_tokens,
                cost_usd=self._partial_cost_usd,
            )
        result = final_state["result"]
        result.python_full_metadata = final_state.get("metadata")
        result.input_tokens = final_state.get("input_tokens", 0)
        result.output_tokens = final_state.get("output_tokens", 0)
        result.cost_usd = self._partial_cost_usd
        return result

    async def _apply_edit(
        self,
        request: str,
        top: dict,
        *,
        model: str,
        renderer,
        edit_generation_mode: str,
        hash_algorithm: str,
        retry_on_apply_failure: bool,
        retry_on_locality_violation: bool,
        sandbox_timeout_seconds: float,
        ops_meta: "dict | None" = None,
        retry_fired: "dict | None" = None,
        config: "dict | None" = None,
        extra_instructions: "str | None" = None,
        max_attempts: "int | None" = None,
        angle_policy: "AnglePolicy | None" = None,
        answer_check: str = "warn",
    ) -> "tuple[StructuredRunResult, Any]":
        """One edit turn against `top` (a dict with the previous turn's
        "script", "manifest" and "result"): generate the edit in
        `edit_generation_mode`, rerun it, and compute the locality
        diagnostic. Returns (result, locality_diagnostic); the diagnostic
        is None if the check itself crashed.

        Shared by build_agent's render_diagram tool and the stateless
        `edit`. ops_meta / retry_fired are optional mutable boxes the caller
        can read afterwards, even when this raises (build_agent exposes them
        through its closure for evals/run_edit_chains.py)."""
        ops_meta = ops_meta if ops_meta is not None else {"value": None}
        retry_fired = retry_fired if retry_fired is not None else {"value": False}
        # Passed on only when set, so the call shape is unchanged without it.
        extra_kwargs = {"extra_instructions": extra_instructions} if extra_instructions else {}
        # Likewise the enabled feature groups, so the edit prompt documents their API.
        if self.features:
            extra_kwargs["features"] = self.features
        # Likewise the angle-audit failure flag, for the edited script's own pipeline run.
        audit_kwargs = {"angle_policy": angle_policy} if angle_policy else {}
        # The answer audit reads numbers the request states; on an edit that is the edit request
        # plus the labels the stored figure already shows (not its coordinates, which hold
        # plenty of numbers that are not on the figure).
        stored = getattr(top.get("result"), "diagram_ir", None)
        edit_request_text = "\n".join([request, *(label_texts(stored) if hasattr(stored, "render") else [])])
        audit_kwargs["answer_check"] = answer_check
        audit_kwargs["request_text"] = edit_request_text

        async def _edit_full_rewrite(req: str) -> StructuredRunResult:
            full_request = build_edit_prompt(req, top["script"], top["manifest"])
            # Only a full rewrite loops; the other modes are one generation call each.
            attempts = {"max_attempts": max_attempts} if max_attempts else {}
            if angle_policy:
                attempts["angle_policy"] = angle_policy
            attempts["request_text"] = edit_request_text
            if answer_check != "warn":
                attempts["answer_check"] = answer_check
            return await self.run(
                full_request, model=model, renderer=renderer,
                sandbox_timeout_seconds=sandbox_timeout_seconds,
                **_config_kwargs(config), **extra_kwargs, **attempts,
            )

        async def _edit_patch(req: str) -> StructuredRunResult:
            patch_prompt = build_patch_request_prompt(req, top["script"], top["manifest"])
            patch_text, in_tok, out_tok, cost = await _generation_step(_generate_patch(
                patch_prompt, model, enable_cache=self.enable_cache, **_config_kwargs(config), **extra_kwargs,
            ))
            patched_script = apply_script_patch(top["script"], patch_text)
            return await _run_from_script(
                patched_script, renderer, in_tok, out_tok, cost, sandbox_timeout_seconds,
                features=self.features, **audit_kwargs,
            )

        async def _edit_search_replace(req: str) -> StructuredRunResult:
            prompt = build_search_replace_request_prompt(req, top["script"], top["manifest"])
            blocks, in_tok, out_tok, cost = await _generation_step(generate_search_replace(
                prompt, model, enable_cache=self.enable_cache, **_config_kwargs(config), **extra_kwargs,
            ))
            new_script = apply_search_replace(top["script"], blocks)
            return await _run_from_script(
                new_script, renderer, in_tok, out_tok, cost, sandbox_timeout_seconds,
                features=self.features, **audit_kwargs,
            )

        async def _edit_hashline(req: str) -> StructuredRunResult:
            hashline_view = render_hashline_view(top["script"], hash_algorithm)
            prompt = build_hashline_request_prompt(req, hashline_view, top["manifest"])
            ops, in_tok, out_tok, cost = await _generation_step(_generate_hashline_ops(
                prompt, model, enable_cache=self.enable_cache, **_config_kwargs(config), **extra_kwargs,
            ))
            new_script = apply_hashline_ops(top["script"], ops, hash_algorithm)
            return await _run_from_script(
                new_script, renderer, in_tok, out_tok, cost, sandbox_timeout_seconds,
                features=self.features, **audit_kwargs,
            )

        async def _edit_line_number(req: str) -> StructuredRunResult:
            view = render_line_number_view(top["script"])
            prompt = build_line_number_request_prompt(req, view, top["manifest"])
            ops, in_tok, out_tok, cost = await _generation_step(_generate_line_number_ops(
                prompt, model, enable_cache=self.enable_cache, **_config_kwargs(config), **extra_kwargs,
            ))
            delete_replace_ops = [op for op in ops if op.get("kind") in ("delete", "replace")]
            # Written before apply_line_number_ops runs, so a
            # failed apply still leaves this readable (see
            # _last_edit_ops_meta's declaration above).
            ops_meta["value"] = {
                "delete_replace_ops": len(delete_replace_ops),
                "with_expected_content": sum(
                    1 for op in delete_replace_ops if op.get("expected_content")
                ),
            }
            new_script = apply_line_number_ops(top["script"], ops)
            return await _run_from_script(
                new_script, renderer, in_tok, out_tok, cost, sandbox_timeout_seconds,
                features=self.features, **audit_kwargs,
            )

        _edit_handlers = {
            "full_rewrite": _edit_full_rewrite,
            "patch": _edit_patch,
            "search_replace": _edit_search_replace,
            "hashline": _edit_hashline,
            "line_number": _edit_line_number,
        }
        validate_edit_generation_mode(edit_generation_mode)
        handler = _edit_handlers[edit_generation_mode]
        try:
            result = await handler(request)
        except ValueError as e:
            # Opt-in, off by default (Global Constraints) — only
            # fires on the apply step's own error (a stale tag,
            # a not-found/ambiguous search_replace block, or
            # apply_script_patch's context mismatch), never a
            # generation/API/sandbox error, and only once.
            if (
                not retry_on_apply_failure
                or edit_generation_mode == "full_rewrite"
                or isinstance(e, _EditGenerationError)
            ):
                raise
            retry_request = (
                f"{request}\n\n---\nYour previous attempt at this edit "
                f"failed: {e}\nPlease produce a corrected edit that fixes "
                "exactly this problem.\n---"
            )
            result = await handler(retry_request)

        try:
            locality_diagnostic = await asyncio.to_thread(
                check_edit_locality,
                top["manifest"], top["result"].diagram_ir, top["result"].sym_full,
                result.entity_manifest, result.diagram_ir, result.sym_full,
            )  # diagnostic only, per Global Constraints — never gates the turn
        except Exception:
            locality_diagnostic = None

        if (
            retry_on_locality_violation
            and edit_generation_mode != "full_rewrite"
            and locality_diagnostic is not None
            and (locality_diagnostic.unmatched_old_names or locality_diagnostic.violations)
        ):
            concerns = []
            if locality_diagnostic.unmatched_old_names:
                concerns.append(
                    "these entities disappeared: "
                    f"{sorted(locality_diagnostic.unmatched_old_names)}"
                )
            if locality_diagnostic.violations:
                moved = [v["name"] for v in locality_diagnostic.violations]
                concerns.append(f"these entities moved unexpectedly: {moved}")
            retry_request = (
                f"{request}\n\n---\nYour previous edit also changed things this "
                f"request never mentioned — {'; '.join(concerns)}. If that was "
                "intentional, resubmit the exact same result; otherwise redo the "
                "edit so it preserves everything except what was actually asked "
                "for.\n---"
            )
            retry_fired["value"] = True
            try:
                retried_result = await handler(retry_request)
                retried_diagnostic = await asyncio.to_thread(
                    check_edit_locality,
                    top["manifest"], top["result"].diagram_ir, top["result"].sym_full,
                    retried_result.entity_manifest, retried_result.diagram_ir,
                    retried_result.sym_full,
                )
                result, locality_diagnostic = _add_usage(result, retried_result), retried_diagnostic
            except Exception:
                pass  # keep the original result — a retry that itself fails
                      # shouldn't turn a silent-corruption success into a loud one
        return result, locality_diagnostic

    async def edit(
        self,
        request: str,
        previous_script: str,
        model: str = DEFAULT_AGENT_MODEL,
        renderer: Renderer | None = None,
        edit_generation_mode: str = "search_replace",
        hash_algorithm: str = "blake2s",
        retry_on_apply_failure: bool = False,
        retry_on_locality_violation: bool = False,
        sandbox_timeout_seconds: float = SANDBOX_TIMEOUT_SECONDS,
        config: "dict | None" = None,
        callbacks: "list | None" = None,
        extra_instructions: "str | None" = None,
        max_attempts: "int | None" = None,
        angle_policy: "AnglePolicy | None" = None,
        answer_check: str = "warn",
    ) -> StructuredRunResult:
        """Stateless edit of a previously generated pydsl script.

        The caller supplies only `previous_script` (e.g. DiagramResult.script
        persisted from an earlier turn). It is rerun through the sandbox
        pipeline first (no LLM call, deterministic) to rebuild the entity
        manifest and compiled geometry the edit prompts and the locality
        diagnostic need, then the edit is generated and applied exactly as
        build_agent's render_diagram does for a later turn, in
        `edit_generation_mode`. Raises ValueError if previous_script is blank
        or does not run, and propagates apply/generation/sandbox errors of
        the edit itself (no state exists to roll back).

        The baseline rerun always uses the in-process SVGRenderer, whatever
        `renderer` is: only its manifest and compiled geometry are consumed,
        so a TikZ round trip (or a renderer outage) would be wasted or
        misreported as a bad script. Scripts that call cookbook helpers
        cannot be edited here: like the other edit-mode reruns, this path
        never enables the experimental cookbook, so such a script fails the
        baseline.

        The enabled feature groups (self.features) must include every group
        the script uses: the sandbox namespace is gated, so a script calling
        prism()/stack() cannot be edited with `solids` off. That fails the
        baseline with a ValueError naming the group.

        Cost: the baseline rerun makes no LLM call; it is one sandbox
        process start plus an in-process render on top of the edit itself.
        The result's tokens/cost cover the edit-generation call, summed with
        the retry's when retry_on_locality_violation re-generates; a failed
        first attempt that retry_on_apply_failure then redoes is not counted
        (its usage dies with the exception).

        Error types: bad input (blank or non-running previous_script) is a
        ValueError; a generated edit that fails to apply or whose script
        fails to run propagates as the underlying error (ValueError from the
        apply step, RuntimeError "patch-mode script failed: ..." from the run).

        config / callbacks: a LangChain RunnableConfig and extra callback
        handlers, merged with the env tracing handler and applied to the
        edit-generation LLM call(s).

        extra_instructions: application text appended to the edit-generation
        system prompt (never to the request); None/empty leaves it unchanged."""
        if not previous_script or not previous_script.strip():
            raise ValueError("previous_script must be a non-empty pydsl script")
        validate_edit_generation_mode(edit_generation_mode)
        validate_sandbox_timeout(sandbox_timeout_seconds)
        _renderer = renderer if renderer is not None else SVGRenderer()
        try:
            baseline = await _run_from_script(
                previous_script, SVGRenderer(), sandbox_timeout_seconds=sandbox_timeout_seconds,
                features=self.features,
            )
        except RuntimeError as exc:
            reason = str(exc).removeprefix("patch-mode script failed: ")
            raise ValueError(
                f"previous_script did not run: {reason}{_disabled_feature_hint(previous_script, self.features, reason)}"
            ) from exc
        run_config = self._build_run_config(config, callbacks) or None
        # Use the manifest's repaired names, but preserve the caller's exact
        # line numbering when the only difference is stored-script normalization.
        if baseline.script.strip("\n") != previous_script.strip("\n"):
            previous_script = baseline.script
        top = {"script": previous_script, "manifest": baseline.entity_manifest, "result": baseline}
        result, _ = await self._apply_edit(
            request, top,
            model=model, renderer=_renderer,
            edit_generation_mode=edit_generation_mode,
            hash_algorithm=hash_algorithm,
            retry_on_apply_failure=retry_on_apply_failure,
            retry_on_locality_violation=retry_on_locality_violation,
            sandbox_timeout_seconds=sandbox_timeout_seconds,
            config=run_config,
            extra_instructions=extra_instructions,
            max_attempts=max_attempts,
            angle_policy=angle_policy,
            answer_check=answer_check,
        )
        return result

    def build_agent(
        self,
        model: str = DEFAULT_AGENT_MODEL,
        renderer=None,
        edit_generation_mode: str = "search_replace",
        hash_algorithm: str = "blake2s",
        retry_on_apply_failure: bool = False,
        retry_on_locality_violation: bool = False,
        sandbox_timeout_seconds: float = SANDBOX_TIMEOUT_SECONDS,
    ):
        """Conversational ReAct agent with render_diagram + query_diagram
        tools. State is a small stack of prior turns (not a single slot,
        and not per-conversation — see design doc, Component 5, and this
        plan's Global Constraints) kept in this closure.

        edit_generation_mode defaults to "search_replace" — per a
        cross-model eval comparison (2026-08-12) it won or tied for best
        on every model tested. "patch"/"hashline"/"line_number" remain
        fully functional for comparison but are no longer recommended for
        new usage; "full_rewrite" is a separate, always-works baseline.

        retry_on_locality_violation: opt-in, off by default, EXPERIMENTAL —
        pending eval validation before it's ever turned on by default (see
        docs/superpowers/specs/2026-08-13-locality-violation-retry-design.md
        if present). check_edit_locality's diagnostic was originally
        "never gates the turn" (see the comment where it's computed below)
        because nobody had evidence it was accurate enough to act on. A
        retroactive audit of 3,448 archived eval turns plus a live re-run
        found real cases of it catching genuine silent corruption (a whole
        entity disappearing, or moving, on a request that never asked for
        that) with zero false positives found by hand — but zero false
        positives in a small manual sample is not the same as validated
        across the full eval matrix, hence gated behind this flag rather
        than defaulted on. When enabled, a violation triggers exactly one
        retry (same "only fires once" contract as retry_on_apply_failure),
        phrased as a confirmation rather than an assumption of error —
        legitimate deletions/moves exist, and the retry lets the model
        judge intent rather than blindly reverting. Never applies to
        full_rewrite (locality is only a soft, trend-level signal there
        per edit_diagnostics.py's own docstring, not a per-turn one)."""
        validate_edit_generation_mode(edit_generation_mode)
        validate_sandbox_timeout(sandbox_timeout_seconds)
        _renderer = renderer if renderer is not None else SVGRenderer()
        _stack: list[dict] = []
        # Mutable box (not a plain variable) so it survives an apply-step
        # exception without needing `nonlocal` rebinding at the point of
        # failure: _edit_line_number writes into it before calling
        # apply_line_number_ops, so a failed apply still leaves the
        # attempted ops' metadata readable via closure introspection (see
        # evals/run_edit_chains.py's _closure_last_edit_ops_meta) — unlike
        # _stack, which a failed turn never appends to at all.
        _last_edit_ops_meta: dict = {"value": None}
        # Same mutable-box pattern, for a narrower reason: whether a
        # locality violation triggered a retry_on_locality_violation retry
        # is otherwise invisible even in the successful case — the caller
        # only ever sees the final result, not whether it took one attempt
        # or two. Unlike _last_edit_ops_meta this is only ever read via
        # _stack (retry_on_locality_violation's own retry never turns a
        # success into a failure — see where it's set below — so there's
        # no failed-turn case that needs closure introspection instead).
        _last_locality_retry_fired: dict = {"value": False}

        @tool
        async def render_diagram(request: str) -> str:
            """Create or edit the geometry diagram from a natural language
            description. The first call creates a new diagram; later calls
            edit the most recently rendered one.

            Args:
                request: Full description of the diagram or the requested edit.
            Returns:
                JSON with svg field on success, or error field on failure.
            """
            try:
                _last_edit_ops_meta["value"] = None
                _last_locality_retry_fired["value"] = False
                if _stack:
                    top = _stack[-1]

                    result, locality_diagnostic = await self._apply_edit(
                        request, top,
                        model=model, renderer=_renderer,
                        edit_generation_mode=edit_generation_mode,
                        hash_algorithm=hash_algorithm,
                        retry_on_apply_failure=retry_on_apply_failure,
                        retry_on_locality_violation=retry_on_locality_violation,
                        sandbox_timeout_seconds=sandbox_timeout_seconds,
                        ops_meta=_last_edit_ops_meta,
                        retry_fired=_last_locality_retry_fired,
                    )
                else:
                    result = await self.run(
                        request, model=model, renderer=_renderer,
                        sandbox_timeout_seconds=sandbox_timeout_seconds,
                    )
                    locality_diagnostic = None

                _stack.append({
                    "script": result.script,
                    "manifest": result.entity_manifest,
                    "result": result,
                    "locality_diagnostic": locality_diagnostic,
                    "edit_ops_meta": _last_edit_ops_meta["value"],
                    "locality_retry_fired": _last_locality_retry_fired["value"],
                })
                # Only the top frame is ever read; bound the history so a
                # long-lived agent does not retain every turn's full result.
                del _stack[:-_MAX_STACK_DEPTH]
                return json.dumps({"svg": result.svg})
            except Exception as e:
                return json.dumps({"error": str(e)})

        def query_diagram(query_type: str, params: "dict[str, Any] | None" = None) -> str:
            """Query geometric properties of the most recently rendered diagram.

            Args:
                query_type: One of "list_objects", "coordinate", "distance",
                    "angle", "length", "radius", "area", "perimeter".
                params: Query arguments — call list_objects first to see valid IDs.
                    "length" takes a segment or an arc/sector (its curved edge);
                    "radius" a circle, arc or sector (an ellipse or elliptical
                    arc/sector returns hradius and vradius); "area" a polygon,
                    circle, ellipse or sector (an open arc has none); "perimeter"
                    a polygon, circle, ellipse or sector (two radii plus the arc).
            Returns:
                JSON with query result or error.
            """
            if not _stack:
                return json.dumps({"error": "No diagram rendered yet"})
            last = _stack[-1]["result"]
            return dispatch_query(
                last.sym_full, query_type, params or {},
                variable_ids=getattr(last, "variable_ids", None),
            )

        # The prism lines are advertised only with the solids group enabled
        # (the description is unchanged otherwise); queries answer either way.
        query_diagram.__doc__ = tagged_insertions("solids", query_diagram.__doc__, (
            (
                '"angle", "length", "radius", "area", "perimeter".',
                '                    "prism" ({"prism": id}) returns the dimensions\n'
                '                    (length, width, height), volume, base area, surface area and\n'
                '                    corner ids; "length" ({"segment": id}) on a segment joining two\n'
                '                    corners of a prism (an edge, a face diagonal or the space\n'
                '                    diagonal) also returns "true_length", the true 3D length\n'
                '                    ("length" is the drawn 2D length). "stack" ({"stack": id})\n'
                '                    returns a block stack\'s cube_count, volume, length, width,\n'
                '                    height and is_height_map.',
            ),
        ), self.features)
        query_diagram = tool(query_diagram)

        llm = get_chat_model(model)
        return create_agent(llm, tools=[render_diagram, query_diagram], system_prompt=_BUILD_AGENT_INSTRUCTIONS)
