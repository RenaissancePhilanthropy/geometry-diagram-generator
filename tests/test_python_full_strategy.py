"""Tests for PythonFullStrategy and its LangGraph pipeline.

Only the LLM call is mocked — the real pydsl sandbox and the real
compile/check/render pipeline run for real (SVGRenderer, no Docker needed).
"""
from __future__ import annotations

import copy
import json

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from geometry_diagrams.strategies.python_full import (
    PythonFullStrategy, PydslScriptOutput, MAX_RETRIES, _run_script_node,
    _extract_script_from_raw_text, _unescape_literal_newlines,
    _unwrap_json_script_envelope, _clean_script, _fix_trailing_stray_indentation,
    _strip_whole_script_triple_quote_wrapper, _strip_leading_junk_line,
    _strip_trailing_envelope_residue,
)
from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
from geometry_diagrams.ir.renderer import SVGRenderer
from geometry_diagrams.pydsl.sandbox import ScriptResult


VALID_SCRIPT = """
a = point(0, 0)
b = point(4, 0)
c = point(0, 3)
t = triangle(a, b, c)
draw(t)
"""

TYPO_SCRIPT = """
a = point(0, 0)
b = point(4, 0)
c = point(0, 3)
t = triangel(a, b, c)
draw(t)
"""

NO_DRAW_SCRIPT = """
a = point(0, 0)
b = point(4, 0)
c = point(0, 3)
t = triangle(a, b, c)
"""


# Each real sandbox start costs ~0.6 s (the child imports sympy/numpy/matplotlib),
# and this file reruns a handful of scripts many times (retries, metadata, edits).
# Run each distinct (script, settings) once per module and hand every later call a
# deep copy; the child, the did-you-mean text and the manifest all stay real.
# Sandbox-infrastructure failures are never cached, so a loaded machine cannot turn
# one flaky start into a failure for every later test that runs the same script.
_SCRIPT_RESULTS: dict = {}
_UNCACHEABLE_ERROR_TYPES = {"timeout", "sandbox_setup_error", "memory_limit", "syntax_or_timeout"}


@pytest.fixture(autouse=True)
def _reuse_sandbox_results(monkeypatch):
    from geometry_diagrams.strategies import python_full

    real_run_script = python_full.run_script

    def cached_run_script(script, timeout_seconds=5.0, _child_argv=None, enable_cookbook=False,
                          features=frozenset()):
        key = (script, timeout_seconds, tuple(_child_argv or ()), enable_cookbook, frozenset(features))
        if key not in _SCRIPT_RESULTS:
            result = real_run_script(
                script, timeout_seconds=timeout_seconds, _child_argv=_child_argv,
                enable_cookbook=enable_cookbook, features=features,
            )
            if result.error_type in _UNCACHEABLE_ERROR_TYPES:
                return result
            _SCRIPT_RESULTS[key] = result
        return copy.deepcopy(_SCRIPT_RESULTS[key])

    monkeypatch.setattr(python_full, "run_script", cached_run_script)


def _make_script_response(script: str) -> dict:
    raw = MagicMock()
    raw.response_metadata = {"usage": {"input_tokens": 10, "output_tokens": 20}}
    raw.usage_metadata = {"input_tokens": 10, "output_tokens": 20}
    return {"raw": raw, "parsed": PydslScriptOutput(script=script), "parsing_error": None}


def _make_script_fail_response() -> dict:
    raw = MagicMock()
    raw.response_metadata = {"usage": {"input_tokens": 5, "output_tokens": 2}}
    raw.usage_metadata = {"input_tokens": 5, "output_tokens": 2}
    return {"raw": raw, "parsed": None, "parsing_error": "bad JSON from LLM"}


def _make_mock_llm(side_effects: list):
    """Return a mock LLM where with_structured_output().ainvoke() uses side_effects."""
    structured_mock = MagicMock()
    structured_mock.ainvoke = AsyncMock(side_effect=side_effects)
    mock_llm = MagicMock()
    mock_llm.with_structured_output = MagicMock(return_value=structured_mock)
    return mock_llm


@pytest.mark.asyncio
async def test_reserved_tangent_name_repaired_in_one_attempt_and_editable():
    from geometry_diagrams.facade import query_geometry_diagram

    # A saved Luna tangent-to-circle failure. tan is an executor math tool.
    script = """canvas(x_range=(-3, 5), y_range=(-3, 4), aspect=1)
O = point(0, 0)
P = point(4, 0)
T = point(1, math.sqrt(3))
circ = circle(O, 2)
tan = line_through(P, T)
assert_tangent(tan, circ)
O.label("O", pos="below left")
P.label("P", pos="right")
T.label("T", pos="above")
draw(circ)
draw(tan)
draw_points(O, P, T)
"""
    mock_llm = _make_mock_llm([_make_script_response(script)])
    strategy = PythonFullStrategy()
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        result = await strategy.run("draw a tangent", renderer=SVGRenderer(), max_attempts=1)
    assert result.retries == 0
    assert "tan_obj = line_through(P, T)" in result.script
    assert "assert_tangent(tan_obj, circ)" in result.script
    assert "tan_obj" in result.variable_ids and "tan" not in result.variable_ids
    assert result.python_full_metadata.attempt_traces[0].script == result.script
    assert "tan_obj" in {item["name"] for item in result.entity_manifest["named"]}
    objects = json.loads(query_geometry_diagram(
        None, "list_objects", diagram_ir=result.diagram_ir.model_dump(), variable_ids=result.variable_ids,
    ))
    assert objects["tan_obj"] == "Line"

    async def edit(prompt, model, **kwargs):
        assert "draw(tan_obj)" in prompt
        return [{"old_string": "draw(tan_obj)", "new_string": "draw(tan_obj, thick=True)"}], 0, 0, None

    with patch("geometry_diagrams.strategies.python_full.generate_search_replace", new=edit):
        edited = await strategy.edit("thicken the tangent", result.script, renderer=SVGRenderer())
    assert "draw(tan_obj, thick=True)" in edited.script
    assert edited.variable_ids["tan_obj"] == result.variable_ids["tan_obj"]


@pytest.mark.asyncio
async def test_retry_includes_only_latest_failed_script():
    llm = _make_mock_llm([_make_script_response(s) for s in (TYPO_SCRIPT, NO_DRAW_SCRIPT, VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=llm):
        await PythonFullStrategy().run("a triangle", renderer=SVGRenderer())
    calls = llm.with_structured_output.return_value.ainvoke.call_args_list
    first, second, third = [call.args[0][-1].content for call in calls]
    assert "Previous failed script" not in first
    assert TYPO_SCRIPT.strip() in second
    assert TYPO_SCRIPT.strip() not in third
    assert NO_DRAW_SCRIPT.strip() in third
    assert "nothing was drawn" in third


@pytest.mark.asyncio
async def test_retry_omits_oversize_script_instead_of_sending_a_fragment():
    script = "# long_reference" + "x" * 8192 + NO_DRAW_SCRIPT
    llm = _make_mock_llm([_make_script_response(script), _make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=llm):
        await PythonFullStrategy().run("a triangle", renderer=SVGRenderer())
    retry = llm.with_structured_output.return_value.ainvoke.call_args_list[-1].args[0][-1].content
    assert "nothing was drawn" in retry
    assert "long_reference" not in retry and "Previous failed script" not in retry


@pytest.mark.asyncio
async def test_generate_script_node_forces_function_calling_for_qwen37flash_only():
    """Regression test for openrouter:qwen/qwen3.7-flash: letting
    with_structured_output guess its method silently picked json_mode for a
    model LangChain didn't recognize as tool-calling-capable, and the
    provider rejected every single attempt outright. method="function_calling"
    must be passed explicitly for this specific model (see llm.py's
    _FORCED_FUNCTION_CALLING_MODELS) — NOT for every model (see the sibling
    test below)."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        await strategy.run(
            "a right triangle", model="openrouter:qwen/qwen3.7-flash", renderer=SVGRenderer()
        )
    _, kwargs = mock_llm.with_structured_output.call_args
    assert kwargs["method"] == "function_calling"


@pytest.mark.asyncio
async def test_generate_script_node_forces_function_calling_for_vercel_gpt_oss_120b():
    """Regression test for vercel:openai/gpt-oss-120b: unforced (default
    "json_schema", OpenAI's strict Structured Outputs API), the model's
    tool-call args failed pydantic validation on ~50% of real calls via
    Vercel's gateway (wrong field name, a list instead of a string, or an
    empty schema-echo) — confirmed the identical model/schema/prompt via
    openrouter:openai/gpt-oss-120b came back clean on the same default
    method, so this is specific to Vercel's serving route, not the model.
    method="function_calling" must be forced for this specific model id
    (see llm.py's _FORCED_FUNCTION_CALLING_MODELS)."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        await strategy.run(
            "a right triangle", model="vercel:openai/gpt-oss-120b", renderer=SVGRenderer()
        )
    _, kwargs = mock_llm.with_structured_output.call_args
    assert kwargs["method"] == "function_calling"


async def test_generate_script_node_does_not_force_method_for_other_models():
    """Regression test for mantle-oa:google.gemma-4-31b: forcing
    method="function_calling" universally (the original, too-broad fix for
    qwen3.7-flash above) destabilized gemma-4-31b's tool-calling, regressing
    its pass rate from 84% to 57% (2026-08-07) — 10 real trials showed
    unforced auto-detection was reliable (9/10 clean) while forcing produced
    a degenerate output 4/10 times. Any model other than the confirmed
    qwen3.7-flash exception must get an unforced with_structured_output call
    (no "method" kwarg at all), matching pre-regression behavior."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        await strategy.run(
            "a right triangle", model="mantle-oa:google.gemma-4-31b", renderer=SVGRenderer()
        )
    _, kwargs = mock_llm.with_structured_output.call_args
    assert "method" not in kwargs


@pytest.mark.asyncio
async def test_first_attempt_success():
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0
    assert len(result.diagram_ir.define) > 0
    assert len(result.diagram_ir.render) > 0


@pytest.mark.asyncio
async def test_script_gen_failure_costs_one_attempt():
    """Mirrors test_structured_strategy.py's test_ir_gen_failure_costs_one_attempt:
    after script generation fails once, the sandbox must still run on the next
    attempt — _run_script_node must not double-count a generation failure."""
    mock_llm = _make_mock_llm([
        _make_script_fail_response(),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 1


@pytest.mark.asyncio
async def test_sandbox_failure_retries_with_did_you_mean_and_succeeds():
    mock_llm = _make_mock_llm([
        _make_script_response(TYPO_SCRIPT),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 1


@pytest.mark.asyncio
async def test_nothing_drawn_guard_retries_and_succeeds():
    mock_llm = _make_mock_llm([
        _make_script_response(NO_DRAW_SCRIPT),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 1


@pytest.mark.asyncio
async def test_exhausts_retries_and_raises():
    mock_llm = _make_mock_llm([_make_script_response(TYPO_SCRIPT)] * MAX_RETRIES)
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        with pytest.raises(RuntimeError, match="PythonFullStrategy failed"):
            await strategy.run(
                "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
            )


@pytest.mark.asyncio
async def test_run_script_node_falls_back_to_error_when_retry_message_is_none():
    """sandbox.py's ExecutionTimeoutError branch always sets retry_message=None —
    _run_script_node must fall back to result.error so last_error is never empty.
    Tested directly against a canned ScriptResult (not a real timing-dependent
    sandbox race) since this is a deterministic fallback-logic check, not an
    integration behavior."""
    fake_result = ScriptResult(
        diagram_ir=None, error="boom, timed out", error_type="timeout", retry_message=None,
    )
    with patch("geometry_diagrams.strategies.python_full.run_script", return_value=fake_result):
        state = {"script": "point(0, 0)", "attempt": 0, "renderer": SVGRenderer()}
        update = await _run_script_node(state)
    assert update["last_error"] == "boom, timed out"
    assert update["attempt"] == 1


@pytest.mark.asyncio
async def test_run_script_node_uses_default_timeout_when_state_omits_it():
    """State dicts built before sandbox_timeout_seconds existed (or any caller
    that just doesn't care) must still get the module-level SANDBOX_TIMEOUT_SECONDS,
    not a crash or a None timeout."""
    from geometry_diagrams.strategies.python_full import SANDBOX_TIMEOUT_SECONDS

    fake_result = ScriptResult(diagram_ir=None, error="boom", error_type="timeout", retry_message="boom")
    with patch(
        "geometry_diagrams.strategies.python_full.run_script", return_value=fake_result
    ) as mock_run_script:
        state = {"script": "point(0, 0)", "attempt": 0, "renderer": SVGRenderer()}
        await _run_script_node(state)
    assert mock_run_script.call_args.kwargs["timeout_seconds"] == SANDBOX_TIMEOUT_SECONDS


@pytest.mark.asyncio
async def test_run_script_node_honors_custom_sandbox_timeout_seconds():
    """An explicit sandbox_timeout_seconds in state must reach run_script's
    timeout_seconds kwarg unchanged — the configurable-timeout path."""
    fake_result = ScriptResult(diagram_ir=None, error="boom", error_type="timeout", retry_message="boom")
    with patch(
        "geometry_diagrams.strategies.python_full.run_script", return_value=fake_result
    ) as mock_run_script:
        state = {
            "script": "point(0, 0)", "attempt": 0, "renderer": SVGRenderer(),
            "sandbox_timeout_seconds": 12.0,
        }
        await _run_script_node(state)
    assert mock_run_script.call_args.kwargs["timeout_seconds"] == 12.0


@pytest.mark.asyncio
async def test_run_threads_sandbox_timeout_seconds_into_run_script():
    """PythonFullStrategy.run()'s sandbox_timeout_seconds kwarg must reach
    run_script end-to-end through the LangGraph pipeline state."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    fake_result = ScriptResult(
        diagram_ir=None, error="boom", error_type="timeout", retry_message="boom",
    )
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm), \
         patch("geometry_diagrams.strategies.python_full.run_script", return_value=fake_result) as mock_run_script:
        strategy = PythonFullStrategy()
        with pytest.raises(RuntimeError):
            await strategy.run(
                "a right triangle", model="anthropic:claude-sonnet-4-6",
                renderer=SVGRenderer(), sandbox_timeout_seconds=9.5,
            )
    assert mock_run_script.call_args.kwargs["timeout_seconds"] == 9.5


@pytest.mark.asyncio
async def test_run_defaults_experimental_diagram_cookbook_to_false_in_run_script():
    """Regression (ticket 08): with experimental_diagram_cookbook left at
    its default, run_script's enable_cookbook kwarg must be False —
    byte-identical to before this ticket."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm), \
         patch(
             "geometry_diagrams.strategies.python_full.run_script",
             return_value=ScriptResult(
                 diagram_ir=None, error="boom", error_type="timeout", retry_message="boom",
             ),
         ) as mock_run_script:
        strategy = PythonFullStrategy()
        with pytest.raises(RuntimeError):
            await strategy.run(
                "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
            )
    assert mock_run_script.call_args.kwargs["enable_cookbook"] is False


@pytest.mark.asyncio
async def test_run_threads_experimental_diagram_cookbook_into_run_script():
    """PythonFullStrategy.run()'s experimental_diagram_cookbook kwarg must
    reach run_script's enable_cookbook end-to-end through the LangGraph
    pipeline state — mirrors sandbox_timeout_seconds' own threading test."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    fake_result = ScriptResult(
        diagram_ir=None, error="boom", error_type="timeout", retry_message="boom",
    )
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm), \
         patch("geometry_diagrams.strategies.python_full.run_script", return_value=fake_result) as mock_run_script:
        strategy = PythonFullStrategy()
        with pytest.raises(RuntimeError):
            await strategy.run(
                "a right triangle", model="anthropic:claude-sonnet-4-6",
                renderer=SVGRenderer(), experimental_diagram_cookbook=True,
            )
    assert mock_run_script.call_args.kwargs["enable_cookbook"] is True


@pytest.mark.asyncio
async def test_run_default_prompt_omits_cookbook_section():
    """Regression (ticket 08's most important acceptance criterion): with
    experimental_diagram_cookbook left at its default, the system prompt
    sent to the script-writer must not contain the cookbook section at all."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
        )
    structured_mock = mock_llm.with_structured_output.return_value
    sent_system_prompt = structured_mock.ainvoke.call_args.args[0][0].content
    assert "## Cookbook (experimental)" not in sent_system_prompt


@pytest.mark.asyncio
async def test_run_experimental_diagram_cookbook_true_adds_cookbook_section_to_prompt():
    """Proves the wiring works end-to-end (ticket 08): with the flag True,
    the system prompt sent to the script-writer gains the (empty) cookbook
    section."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
            experimental_diagram_cookbook=True,
        )
    structured_mock = mock_llm.with_structured_output.return_value
    sent_system_prompt = structured_mock.ainvoke.call_args.args[0][0].content
    assert "## Cookbook (experimental)" in sent_system_prompt


from geometry_diagrams.strategies.python_full import PythonFullMetadata


@pytest.mark.asyncio
async def test_metadata_records_one_trace_per_attempt_and_final_stage_success():
    """Retry-then-succeed: python_full_metadata (the dedicated field, never
    recipe_metadata) must have one trace per attempt, with the sandbox
    failure's message on the first and stage='success' on the second."""
    mock_llm = _make_mock_llm([
        _make_script_response(TYPO_SCRIPT),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert result.recipe_metadata is None  # never touched
    meta = result.python_full_metadata
    assert isinstance(meta, PythonFullMetadata)
    assert len(meta.attempt_traces) == 2
    assert meta.attempt_traces[0].script == TYPO_SCRIPT
    assert meta.attempt_traces[0].stage == "sandbox"
    assert meta.attempt_traces[0].error is not None
    assert meta.attempt_traces[1].script == VALID_SCRIPT
    assert meta.attempt_traces[1].stage == "success"
    assert meta.attempt_traces[1].error is None


@pytest.mark.asyncio
async def test_metadata_records_nothing_drawn_stage():
    mock_llm = _make_mock_llm([
        _make_script_response(NO_DRAW_SCRIPT),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert result.python_full_metadata.attempt_traces[0].stage == "nothing_drawn"


@pytest.mark.asyncio
async def test_metadata_records_generation_failure_stage_without_double_counting():
    """Covers the script-is-None early-return path: _run_script_node must NOT
    touch the trace _generate_script_node already recorded for this attempt."""
    mock_llm = _make_mock_llm([
        _make_script_fail_response(),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    meta = result.python_full_metadata
    assert len(meta.attempt_traces) == 2
    assert meta.attempt_traces[0].stage == "generation"
    assert meta.attempt_traces[0].script is None
    assert meta.attempt_traces[0].error == "bad JSON from LLM"


@pytest.mark.asyncio
async def test_run_reports_total_tokens_across_all_attempts():
    """Pre-existing bug caught while wiring metadata through run(): the current
    PythonFullStrategy.run() returns final_state["result"] directly without ever
    copying final_state's accumulated input_tokens/output_tokens onto it — so
    result.input_tokens/output_tokens are always 0 regardless of actual LLM
    usage (nothing previously asserted on these fields, so it went uncaught).
    A 2-attempt run must report tokens summed across BOTH generation calls."""
    mock_llm = _make_mock_llm([
        _make_script_fail_response(),  # 5 in / 2 out
        _make_script_response(VALID_SCRIPT),  # 10 in / 20 out
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert result.input_tokens == 15
    assert result.output_tokens == 22


@pytest.mark.asyncio
async def test_partial_metadata_captured_on_total_failure():
    """The exhausts-all-retries case — the single most important scenario for
    diagnostics, and the one the original design draft missed entirely."""
    mock_llm = _make_mock_llm([_make_script_response(TYPO_SCRIPT)] * MAX_RETRIES)
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        with pytest.raises(RuntimeError, match="PythonFullStrategy failed"):
            await strategy.run(
                "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
            )
    assert isinstance(strategy._partial_python_full_metadata, PythonFullMetadata)
    assert len(strategy._partial_python_full_metadata.attempt_traces) == MAX_RETRIES
    assert all(t.stage == "sandbox" for t in strategy._partial_python_full_metadata.attempt_traces)
    assert strategy._partial_input_tokens > 0
    assert strategy._partial_output_tokens > 0


# ---------------------------------------------------------------------------
# Fallback: some models don't honor the structured-output contract and just
# write plain/fenced code instead of JSON. _extract_script_from_raw_text lets
# _generate_script_node salvage a usable script from that raw text rather than
# treating it as an unrecoverable parse failure.
# ---------------------------------------------------------------------------

def test_extract_script_from_python_fenced_code_block():
    text = "Here's the script:\n```python\na = point(0, 0)\ndraw(a)\n```"
    assert _extract_script_from_raw_text(text) == "a = point(0, 0)\ndraw(a)"


def test_extract_script_from_bare_fenced_code_block():
    text = "```\na = point(0, 0)\ndraw(a)\n```"
    assert _extract_script_from_raw_text(text) == "a = point(0, 0)\ndraw(a)"


def test_extract_script_falls_back_to_raw_text_when_no_fence_present():
    text = "a = point(0, 0)\ndraw(a)"
    assert _extract_script_from_raw_text(text) == "a = point(0, 0)\ndraw(a)"


def test_extract_script_returns_none_for_empty_text():
    assert _extract_script_from_raw_text("") is None
    assert _extract_script_from_raw_text("   \n  ") is None


# ---------------------------------------------------------------------------
# Some models (observed: nvidia.nemotron-super-3-120b via Bedrock Mantle)
# intermittently emit every line break in the script field as a literal
# two-character "\n" sequence instead of an actual newline, collapsing the
# whole script onto one unparseable line. _unescape_literal_newlines recovers
# from this without touching any already-well-formed script.
# ---------------------------------------------------------------------------

def test_unescape_literal_newlines_fixes_a_fully_double_escaped_script():
    corrupted = "a = point(0, 0)\\nb = point(4, 0)\\ndraw(a)"
    assert _unescape_literal_newlines(corrupted) == "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"


def test_unescape_literal_newlines_is_a_noop_for_a_well_formed_script():
    fine = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"
    assert _unescape_literal_newlines(fine) == fine


def test_unescape_literal_newlines_is_a_noop_when_there_is_no_literal_backslash_n():
    fine = "a = point(0, 0)"
    assert _unescape_literal_newlines(fine) == fine


def test_unescape_literal_newlines_passes_through_none():
    assert _unescape_literal_newlines(None) is None


# ---------------------------------------------------------------------------
# Some models (observed: mantle:openai.gpt-oss-20b, ~80% of its curriculum-
# eval failures) emit their tool-call argument as a literal {"script": "..."}
# JSON envelope instead of raw Python, sometimes prefixed with junk text
# and/or wrapped in a ```python fence. _unwrap_json_script_envelope recovers
# the inner script; _clean_script chains it with _unescape_literal_newlines.
# ---------------------------------------------------------------------------

def test_unwrap_json_script_envelope_extracts_inner_script():
    text = '{"script": "a = point(0, 0)\\ndraw(a)"}'
    assert _unwrap_json_script_envelope(text) == "a = point(0, 0)\ndraw(a)"


def test_unwrap_json_script_envelope_handles_fence_and_junk_prefix():
    """Real example from a curriculum-eval failure corpus (2026-08-07)."""
    text = '```python\n#{ "script": "canvas(x_range=(-1,6))\\nA = point(0,0)\\ndraw(A)"}\n```'
    assert _unwrap_json_script_envelope(text) == "canvas(x_range=(-1,6))\nA = point(0,0)\ndraw(A)"


def test_unwrap_json_script_envelope_is_a_noop_for_a_well_formed_script():
    fine = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"
    assert _unwrap_json_script_envelope(fine) == fine


def test_unwrap_json_script_envelope_falls_back_to_manual_unescape_for_malformed_json():
    """Strict json.loads bails on this (the string never closes), but the
    manual-unescape fallback still recovers whatever's after the marker —
    this is no longer a pure no-op now that fallback exists (see
    test_unwrap_json_script_envelope_manually_recovers_an_unterminated_wrapper
    for the realistic multi-line version of this case)."""
    text = '{"script": "unterminated'
    assert _unwrap_json_script_envelope(text) == "unterminated"


def test_unwrap_json_script_envelope_passes_through_none():
    assert _unwrap_json_script_envelope(None) is None


def test_unwrap_json_script_envelope_manually_recovers_an_unterminated_wrapper():
    """Real example from a curriculum-eval failure corpus (2026-08-09,
    gpt-oss-20b): generation stopped mid-envelope, so the wrapper's own
    closing quote/brace never arrives and json.loads can't parse it — but
    the "script" value itself is complete, well-escaped JSON-string
    content. The manual-unescape fallback recovers it without requiring
    the wrapper to be valid JSON."""
    text = '#{ \n    "script": "a = point(0, 0)\\ndraw(a)\\n'
    assert _unwrap_json_script_envelope(text) == "a = point(0, 0)\ndraw(a)\n"


def test_unwrap_json_script_envelope_manual_fallback_strips_trailing_residue():
    """Same shape, but with trailing junk (a stray '}') left after the
    unterminated string — the manual fallback trims it rather than folding
    it into the recovered script."""
    text = 'import{"script":"a = point(0, 0)\\ndraw(a)"}'
    assert _unwrap_json_script_envelope(text) == "a = point(0, 0)\ndraw(a)"


# ---------------------------------------------------------------------------
# Whole-script triple-quote wrapper (observed: gpt-oss-20b) — the model
# wraps its entire script in a docstring-style triple-quoted string instead
# of emitting executable statements.
# ---------------------------------------------------------------------------

def test_strip_whole_script_triple_quote_wrapper_recovers_a_real_example():
    """Real example from a curriculum-eval failure corpus (2026-08-09):
    the whole script is wrapped in \"\"\"...\"\"\" with a stray trailing '}'
    left after the closing quotes."""
    script = '"""\na = point(0, 0)\nb = point(4, 0)\ndraw(a)\n"""\n}'
    assert _strip_whole_script_triple_quote_wrapper(script) == (
        "\na = point(0, 0)\nb = point(4, 0)\ndraw(a)\n"
    )


def test_strip_whole_script_triple_quote_wrapper_is_a_noop_for_a_well_formed_script():
    fine = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"
    assert _strip_whole_script_triple_quote_wrapper(fine) == fine


def test_strip_whole_script_triple_quote_wrapper_passes_through_none():
    assert _strip_whole_script_triple_quote_wrapper(None) is None


# ---------------------------------------------------------------------------
# A single junk line before the real script starts (observed: gpt-oss-20b) —
# a bare fence-language tag with no backticks, a filename, or a stray title.
# ---------------------------------------------------------------------------

def test_strip_leading_junk_line_recovers_a_bare_fence_tag():
    script = 'python\na = point(0, 0)\nb = point(4, 0)\ndraw(a)'
    assert _strip_leading_junk_line(script) == "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"


def test_strip_leading_junk_line_recovers_a_stray_title_line():
    script = '*** Begin Script ***\na = point(0, 0)\ndraw(a)'
    assert _strip_leading_junk_line(script) == "a = point(0, 0)\ndraw(a)"


def test_strip_leading_junk_line_is_a_noop_for_a_well_formed_script():
    fine = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"
    assert _strip_leading_junk_line(fine) == fine


def test_strip_leading_junk_line_leaves_a_single_broken_line_alone():
    """Nothing to recover if the whole script is just one broken line —
    stripping it would silently reduce the script to empty."""
    script = "python"
    assert _strip_leading_junk_line(script) == script


def test_strip_leading_junk_line_passes_through_none():
    assert _strip_leading_junk_line(None) is None


# ---------------------------------------------------------------------------
# A stray junk-only line left at the very end of an otherwise-correct script
# (observed: gpt-oss-20b) — either JSON-envelope residue or a bare closing
# markdown fence with no opening fence left in the script.
# ---------------------------------------------------------------------------

def test_strip_trailing_envelope_residue_recovers_a_stray_closing_brace():
    """Real example from a curriculum-eval failure corpus (2026-08-09)."""
    script = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)\n}"
    assert _strip_trailing_envelope_residue(script) == "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"


def test_strip_trailing_envelope_residue_recovers_a_bare_closing_fence():
    """Real example from a curriculum-eval failure corpus (2026-08-09): the
    opening ```python fence was already stripped elsewhere, leaving a bare
    closing ``` with no matching open."""
    script = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)\n```"
    assert _strip_trailing_envelope_residue(script) == "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"


def test_strip_trailing_envelope_residue_is_a_noop_for_a_well_formed_script():
    fine = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"
    assert _strip_trailing_envelope_residue(fine) == fine


def test_strip_trailing_envelope_residue_leaves_a_genuine_multiline_call_alone():
    """A trailing line that's syntactically pure closing-bracket punctuation
    from a REAL multi-line call must not be mistaken for envelope residue —
    stripping it would break, not fix, a script that was already correct."""
    script = "draw_points(\n    a, b\n)"
    assert _strip_trailing_envelope_residue(script) == script


def test_strip_trailing_envelope_residue_gives_up_when_stripping_cant_fix_it():
    """A script broken for an unrelated reason, whose last line happens to
    look like junk-only residue: stripping it doesn't fix the real error,
    so the function must give up and return the input unchanged rather
    than silently truncating real (if broken) code."""
    script = "a = point(0, 0\nb = point(4, 0)\ndraw(a)\n}"
    assert _strip_trailing_envelope_residue(script) == script


def test_strip_trailing_envelope_residue_passes_through_none():
    assert _strip_trailing_envelope_residue(None) is None


# ---------------------------------------------------------------------------
# The identical bug in two unrelated models (observed: openai:gpt-5.6-luna,
# openrouter:kwaipilot/kat-coder-air-v2.5) — every line from some point
# onward, always the trailing draw()/draw_points() block, carries one stray
# leading space, with everything before it at column 0.
# _fix_trailing_stray_indentation targets exactly this shape.
# ---------------------------------------------------------------------------

def test_fix_trailing_stray_indentation_recovers_a_real_example():
    """Real example from a curriculum-eval failure corpus (2026-08-08),
    trimmed to the essential shape: comment lines interspersed in the
    stray-indented block stay at column 0 while the real statements don't —
    the fix must not treat that as non-uniform."""
    script = (
        'a = point(0, 0)\n'
        'b = point(4, 0)\n'
        's = segment(a, b)\n'
        '\n'
        '# Draw everything\n'
        ' draw(s, color="blue")\n'
        '\n'
        '# Mark points\n'
        ' draw_points(a, b)'
    )
    fixed = _fix_trailing_stray_indentation(script)
    assert fixed == (
        'a = point(0, 0)\n'
        'b = point(4, 0)\n'
        's = segment(a, b)\n'
        '\n'
        '# Draw everything\n'
        'draw(s, color="blue")\n'
        '\n'
        '# Mark points\n'
        'draw_points(a, b)'
    )
    import ast
    ast.parse(fixed)  # must actually parse now


def test_fix_trailing_stray_indentation_is_a_noop_for_a_well_formed_script():
    fine = "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"
    assert _fix_trailing_stray_indentation(fine) == fine


def test_fix_trailing_stray_indentation_leaves_a_real_indented_block_alone():
    """A genuine for-loop's indentation must never be touched."""
    script = (
        "pts = []\n"
        "for i in range(3):\n"
        "    pts.append(point(i, i))\n"
        "draw_points(*pts)"
    )
    assert _fix_trailing_stray_indentation(script) == script


def test_fix_trailing_stray_indentation_bails_out_when_indent_is_not_uniform_to_eof():
    """Real example: indentation starts, stops, and resumes — not a single
    uniform trailing block. Must not guess; returns the input unchanged."""
    script = (
        "a = point(0, 0)\n"
        " draw(a)\n"
        "draw_points(a)"
    )
    assert _fix_trailing_stray_indentation(script) == script


def test_fix_trailing_stray_indentation_passes_through_none():
    assert _fix_trailing_stray_indentation(None) is None


def test_clean_script_unwraps_envelope_then_unescapes_newlines():
    """The envelope's own JSON decoding already turns \\n into real newlines,
    but _clean_script must still handle the case where a script that was
    NOT enveloped separately needs the literal-newline fix."""
    enveloped = '{"script": "a = point(0, 0)\\ndraw(a)"}'
    assert _clean_script(enveloped) == "a = point(0, 0)\ndraw(a)"

    double_escaped = "a = point(0, 0)\\nb = point(4, 0)\\ndraw(a)"
    assert _clean_script(double_escaped) == "a = point(0, 0)\nb = point(4, 0)\ndraw(a)"


def _make_unparsed_response(raw_content: str) -> dict:
    """A with_structured_output(include_raw=True) response where JSON parsing
    failed but the underlying model message still carries usable text."""
    raw = MagicMock()
    raw.response_metadata = {"usage": {"input_tokens": 8, "output_tokens": 12}}
    raw.usage_metadata = {"input_tokens": 8, "output_tokens": 12}
    raw.content = raw_content
    return {"raw": raw, "parsed": None, "parsing_error": "Invalid JSON: expected value at line 1 column 1"}


@pytest.mark.asyncio
async def test_generate_script_node_salvages_a_script_from_fenced_raw_text_on_parse_failure():
    """The exact failure mode seen from a real weaker model: with_structured_output
    can't parse the model's markdown-fenced code as JSON, but the code itself is
    fine — this must succeed via the fallback, not be treated as a bare failure."""
    mock_llm = _make_mock_llm([
        _make_unparsed_response(f"```python\n{VALID_SCRIPT.strip()}\n```"),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0
    assert result.python_full_metadata.attempt_traces[0].stage == "success"


@pytest.mark.asyncio
async def test_generate_script_node_recovers_a_double_escaped_script_via_structured_output():
    """The nvidia.nemotron-super-3-120b failure mode: with_structured_output
    parses cleanly (parsed is not None, unlike the fenced-text fallback above),
    but the script field itself has every line break as a literal "\n" instead
    of a real newline. This must succeed via _unescape_literal_newlines rather
    than fail in the sandbox with a syntax error."""
    double_escaped = VALID_SCRIPT.strip().replace("\n", "\\n")
    mock_llm = _make_mock_llm([_make_script_response(double_escaped)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0
    assert result.python_full_metadata.attempt_traces[0].stage == "success"
    assert "\\n" not in result.python_full_metadata.attempt_traces[0].script


# ---------------------------------------------------------------------------
# vercel:meta/muse-spark-1.2-contributor rejects BOTH with_structured_output
# methods this pipeline supports (forced tool_choice AND json_mode) with a
# deterministic API-level error — requires_raw_text_generation() routes these
# models around with_structured_output entirely, calling llm.ainvoke()
# directly and salvaging from plain content as the ONLY generation path.
# ---------------------------------------------------------------------------

def _make_raw_ainvoke_mock_llm(content: "str | None") -> MagicMock:
    raw = MagicMock()
    raw.response_metadata = {"usage": {"input_tokens": 10, "output_tokens": 20}}
    raw.usage_metadata = {"input_tokens": 10, "output_tokens": 20}
    raw.content = content
    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(return_value=raw)
    return mock_llm


@pytest.mark.asyncio
async def test_generate_script_node_uses_raw_text_path_for_models_requiring_it():
    """Must call llm.ainvoke() directly and never with_structured_output for
    a model in llm.py's _RAW_TEXT_ONLY_MODELS."""
    mock_llm = _make_raw_ainvoke_mock_llm(f"```python\n{VALID_SCRIPT.strip()}\n```")
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="vercel:meta/muse-spark-1.2-contributor", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0
    assert result.python_full_metadata.attempt_traces[0].stage == "success"
    mock_llm.with_structured_output.assert_not_called()


@pytest.mark.asyncio
async def test_generate_script_node_raw_text_path_fails_cleanly_on_empty_content():
    """No usable text at all must be a real generation failure, not a silent
    success with an empty/None script."""
    mock_llm = _make_raw_ainvoke_mock_llm(None)
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        with pytest.raises(RuntimeError, match="failed after"):
            await strategy.run(
                "a right triangle", model="vercel:meta/muse-spark-1.2-contributor", renderer=SVGRenderer()
            )
    assert mock_llm.ainvoke.call_count == MAX_RETRIES


@pytest.mark.asyncio
async def test_generate_script_node_still_fails_when_raw_text_is_empty():
    """If there's truly nothing to salvage (empty raw content), this must still
    be a real generation failure, not silently succeed with an empty script."""
    mock_llm = _make_mock_llm([
        _make_unparsed_response(""),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 1
    assert result.python_full_metadata.attempt_traces[0].stage == "generation"
    assert result.python_full_metadata.attempt_traces[0].script is None


def _make_real_validation_error(raw_text: str):
    """A genuine pydantic ValidationError, triggered the same way
    with_structured_output's internals trigger it — not a hand-constructed
    stand-in — so the test exercises the actual .errors()[0]['input'] shape."""
    from pydantic import ValidationError
    try:
        PydslScriptOutput.model_validate_json(raw_text)
    except ValidationError as e:
        return e
    raise AssertionError(f"expected {raw_text!r} to fail JSON validation")


@pytest.mark.asyncio
async def test_generate_script_node_salvages_a_script_when_with_structured_output_raises():
    """The exact failure mode seen from poolside/laguna-s-2.1 via openrouter:
    with_structured_output doesn't gracefully return parsed=None — it raises a
    ValidationError directly out of structured.ainvoke(), bypassing the
    parsed-is-None branch entirely. The full raw text must still be salvageable
    from the exception itself (str(exc) truncates it; .errors()[0]['input'] does not)."""
    raw_text = f"Here's the script:\n```python\n{VALID_SCRIPT.strip()}\n```"
    structured_mock = MagicMock()
    structured_mock.ainvoke = AsyncMock(side_effect=[_make_real_validation_error(raw_text)])
    mock_llm = MagicMock()
    mock_llm.with_structured_output = MagicMock(return_value=structured_mock)

    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0
    assert result.python_full_metadata.attempt_traces[0].stage == "success"
    assert result.python_full_metadata.attempt_traces[0].script == VALID_SCRIPT.strip()


def test_run_script_node_attaches_variable_ids_and_entity_manifest():
    import asyncio
    from geometry_diagrams.strategies.python_full import (
        _run_script_node, PythonFullMetadata, PythonFullAttemptTrace,
    )
    from geometry_diagrams.ir.renderer import SVGRenderer

    script = """
a = point(0, 0)
b = point(3, 0)
c = point(0, 4)
t = triangle(a, b, c)
draw(t)
"""
    metadata = PythonFullMetadata(attempt_traces=[
        PythonFullAttemptTrace(attempt=0, script=script, error=None, stage="generation"),
    ])
    state = {
        "prompt": "a right triangle",
        "model_id": "test",
        "enable_cache": False,
        "attempt": 0,
        "last_error": "",
        "script": script,
        "result": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "renderer": SVGRenderer(),
        "metadata": metadata,
    }
    update = asyncio.run(_run_script_node(state))
    result = update["result"]
    assert result is not None
    assert set(result.variable_ids) == {"a", "b", "c", "t"}
    # The stored script has its leading/trailing blank lines stripped (this
    # fixture's own leading "\n" is exactly the pattern that motivated that
    # normalization) — see test_run_script_node_normalizes_leading_and_trailing_blank_lines_in_stored_script.
    assert result.script == script.strip("\n") + "\n"
    named_names = {e["name"] for e in result.entity_manifest["named"]}
    assert "t" in named_names


def test_build_edit_prompt_includes_script_manifest_and_naming_contract():
    from geometry_diagrams.strategies.python_full import build_edit_prompt

    manifest = {
        "named": [{"name": "tri", "id": "t1", "type": "triangle", "approx_position": [1.0, 2.0]}],
        "anonymous": [],
    }
    prompt = build_edit_prompt("make it bigger", "tri = triangle(a, b, c)\ndraw(tri)", manifest)

    assert "make it bigger" in prompt
    assert "tri = triangle(a, b, c)" in prompt
    assert '"name": "tri"' in prompt
    assert "same variable name" in prompt.lower()


def test_build_agent_returns_a_graph_instead_of_raising():
    from geometry_diagrams.strategies.python_full import PythonFullStrategy

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="anthropic:claude-haiku-4-5-20251001")
    assert graph is not None


@pytest.mark.asyncio
async def test_render_diagram_tool_edits_using_previous_script_context(monkeypatch):
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    prompts_seen: list[str] = []

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        prompts_seen.append(prompt)
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg=f"<svg>{len(prompts_seen)}</svg>",
            sym_table={}, sym_full={},
            script="a = point(0,0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={
                "named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}],
                "anonymous": [],
            },
        )

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="full_rewrite")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    await render_tool.ainvoke({"request": "draw a point"})
    await render_tool.ainvoke({"request": "move it up"})

    assert len(prompts_seen) == 2
    assert prompts_seen[0] == "draw a point"
    assert "a = point(0,0)" in prompts_seen[1]
    assert "same variable name" in prompts_seen[1].lower()


def _closure_stack(render_tool):
    """Pull the `_stack` list out of render_diagram's closure for assertions.
    There is no public accessor for the edit stack, so tests reach into the
    coroutine's closure cells by free-variable name."""
    fn = render_tool.coroutine
    idx = fn.__code__.co_freevars.index("_stack")
    return fn.__closure__[idx].cell_contents


@pytest.mark.asyncio
async def test_render_diagram_survives_a_locality_diagnostic_crash(monkeypatch):
    """check_edit_locality is a diagnostic only — per the Global Constraints
    it must never be able to fail an edit turn, even if it raises internally."""
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    call_count = 0

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        nonlocal call_count
        call_count += 1
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg=f"<svg>{call_count}</svg>",
            sym_table={}, sym_full={},
            script="a = point(0,0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={
                "named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}],
                "anonymous": [],
            },
        )

    def raising_check_edit_locality(*args, **kwargs):
        raise RuntimeError("boom: bug inside the diagnostic")

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full.check_edit_locality",
        raising_check_edit_locality,
    )
    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="full_rewrite")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    first = json.loads(await render_tool.ainvoke({"request": "draw a point"}))
    second = json.loads(await render_tool.ainvoke({"request": "move it up"}))

    assert "svg" in first and "error" not in first
    assert "svg" in second and "error" not in second

    stack = _closure_stack(render_tool)
    assert len(stack) == 2
    assert stack[-1]["locality_diagnostic"] is None


@pytest.mark.asyncio
async def test_render_diagram_attaches_locality_diagnostic_to_stack_frame():
    """A successful diagnostic's result must be retrievable (not thrown away)
    from the stack frame it was computed for."""
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR
    from geometry_diagrams.ir.edit_diagnostics import LocalityDiagnostic

    call_count = 0

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        nonlocal call_count
        call_count += 1
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg=f"<svg>{call_count}</svg>",
            sym_table={}, sym_full={},
            script="a = point(0,0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={
                "named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}],
                "anonymous": [],
            },
        )

    with patch.object(PythonFullStrategy, "run", fake_run):
        strategy = PythonFullStrategy()
        graph = strategy.build_agent(model="test", edit_generation_mode="full_rewrite")
        tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
        render_tool = tools_by_name["render_diagram"]

        await render_tool.ainvoke({"request": "draw a point"})
        await render_tool.ainvoke({"request": "move it up"})

    stack = _closure_stack(render_tool)
    assert len(stack) == 2
    diagnostic = stack[-1]["locality_diagnostic"]
    assert isinstance(diagnostic, LocalityDiagnostic)
    assert diagnostic.matched_names == {"a"}


@pytest.mark.asyncio
async def test_generate_patch_includes_pydsl_api_instructions_as_system_message():
    """_generate_patch must give the model the same pydsl API reference
    _generate_script_node gives full-script generation — without it, the
    model has no information about the actual API surface and hallucinates
    plausible-but-nonexistent calls (e.g. draw(fill_color=...) instead of a
    separate fill() call, or angle(...).mark_right_angle() instead of the
    standalone mark_right_angle() function) — confirmed via live testing."""
    from geometry_diagrams.strategies import python_full as pf_module
    from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions
    from langchain_core.messages import AIMessage

    captured_messages = []

    class FakeStructured:
        async def ainvoke(self, messages):
            captured_messages.extend(messages)
            return {
                "raw": AIMessage(content="", usage_metadata={"input_tokens": 5, "output_tokens": 7, "total_tokens": 12}),
                "parsed": pf_module.PydslScriptPatchOutput(patch="@@ -1,1 +1,1 @@\n-a\n+b\n"),
                "parsing_error": None,
            }

    class FakeLLM:
        def with_structured_output(self, schema, include_raw=False):
            return FakeStructured()

    with patch.object(pf_module, "get_chat_model", return_value=FakeLLM()):
        result = await pf_module._generate_patch("edit this script", model="test")

    assert result == ("@@ -1,1 +1,1 @@\n-a\n+b\n", 5, 7, None)
    assert len(captured_messages) == 2
    system_message, human_message = captured_messages
    assert system_message.content or (
        isinstance(system_message.content, list) and system_message.content
    )
    system_text = (
        system_message.content
        if isinstance(system_message.content, str)
        else system_message.content[0].get("text", "")
    )
    assert build_python_full_instructions()[:200] in system_text
    assert human_message.content == "edit this script"


def test_run_script_node_normalizes_leading_and_trailing_blank_lines_in_stored_script():
    """A script with a leading blank line (routine LLM output — confirmed via
    live testing) is ambiguous once embedded in a markdown-fenced prompt for
    a later edit turn: the model consistently loses count of "line 1" being
    blank, producing hunk headers off by one against the real script and
    failing apply_script_patch's context check on every single attempt.
    The EXECUTED script is untouched (leading blank lines are harmless to
    run) — only the STORED copy used for future prompts/patches is
    normalized, so there's exactly one unambiguous "line 1" going forward."""
    import asyncio
    from geometry_diagrams.strategies.python_full import (
        _run_script_node, PythonFullMetadata, PythonFullAttemptTrace,
    )
    from geometry_diagrams.ir.renderer import SVGRenderer

    script = "\n\ncanvas(x_range=(0, 10), y_range=(0, 10))\na = point(0, 0)\ndraw_points(a)\n\n\n"
    metadata = PythonFullMetadata(attempt_traces=[
        PythonFullAttemptTrace(attempt=0, script=script, error=None, stage="generation"),
    ])
    state = {
        "prompt": "a point", "model_id": "test", "enable_cache": False,
        "attempt": 0, "last_error": "", "script": script, "result": None,
        "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
        "renderer": SVGRenderer(), "metadata": metadata,
    }
    update = asyncio.run(_run_script_node(state))
    result = update["result"]
    assert result is not None
    assert result.script == "canvas(x_range=(0, 10), y_range=(0, 10))\na = point(0, 0)\ndraw_points(a)\n"


def test_parse_search_replace_blocks_single_block():
    from geometry_diagrams.strategies.python_full import _parse_search_replace_blocks

    text = (
        "<<<<<<< SEARCH\n"
        "a = point(0, 0)\n"
        "=======\n"
        "a = point(9, 9)\n"
        ">>>>>>> REPLACE\n"
    )
    assert _parse_search_replace_blocks(text) == [
        {"old_string": "a = point(0, 0)", "new_string": "a = point(9, 9)"}
    ]


def test_parse_search_replace_blocks_multiple_blocks():
    from geometry_diagrams.strategies.python_full import _parse_search_replace_blocks

    text = (
        "<<<<<<< SEARCH\n"
        "a = point(0, 0)\n"
        "=======\n"
        "a = point(9, 9)\n"
        ">>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\n"
        "b = point(1, 0)\n"
        "=======\n"
        "b = point(2, 0)\n"
        ">>>>>>> REPLACE\n"
    )
    assert _parse_search_replace_blocks(text) == [
        {"old_string": "a = point(0, 0)", "new_string": "a = point(9, 9)"},
        {"old_string": "b = point(1, 0)", "new_string": "b = point(2, 0)"},
    ]


def test_parse_search_replace_blocks_preserves_multiline_content_with_embedded_quotes():
    # This is exactly the shape that broke the earlier JSON-based design:
    # multi-line content containing unescaped quotes (D.label("D")). A
    # marker-delimited format has no escaping step to get wrong — the
    # content is copied verbatim between markers, quotes and newlines
    # included.
    from geometry_diagrams.strategies.python_full import _parse_search_replace_blocks

    text = (
        "<<<<<<< SEARCH\n"
        "draw_points(A, B, C)\n"
        "=======\n"
        "draw_points(A, B, C)\n"
        'D.label("D")\n'
        'E.label("E")\n'
        ">>>>>>> REPLACE\n"
    )
    assert _parse_search_replace_blocks(text) == [{
        "old_string": "draw_points(A, B, C)",
        "new_string": 'draw_points(A, B, C)\nD.label("D")\nE.label("E")',
    }]


def test_parse_search_replace_blocks_ignores_surrounding_prose():
    from geometry_diagrams.strategies.python_full import _parse_search_replace_blocks

    text = (
        "Sure, here's the edit:\n\n"
        "<<<<<<< SEARCH\n"
        "a = point(0, 0)\n"
        "=======\n"
        "a = point(9, 9)\n"
        ">>>>>>> REPLACE\n\n"
        "Let me know if you need anything else!\n"
    )
    assert _parse_search_replace_blocks(text) == [
        {"old_string": "a = point(0, 0)", "new_string": "a = point(9, 9)"}
    ]


def test_parse_search_replace_blocks_raises_on_no_blocks_found():
    from geometry_diagrams.strategies.python_full import _parse_search_replace_blocks

    with pytest.raises(ValueError, match="no search/replace blocks found"):
        _parse_search_replace_blocks("I made no changes.")


def test_parse_search_replace_blocks_raises_on_missing_divider():
    from geometry_diagrams.strategies.python_full import _parse_search_replace_blocks

    with pytest.raises(ValueError, match="missing '======='"):
        _parse_search_replace_blocks("<<<<<<< SEARCH\na = point(0, 0)\n")


def test_parse_search_replace_blocks_raises_on_missing_replace_marker():
    from geometry_diagrams.strategies.python_full import _parse_search_replace_blocks

    with pytest.raises(ValueError, match="missing '>>>>>>> REPLACE'"):
        _parse_search_replace_blocks("<<<<<<< SEARCH\na = point(0, 0)\n=======\na = point(9, 9)\n")


def test_build_search_replace_request_prompt_includes_script_manifest_and_naming_contract():
    from geometry_diagrams.strategies.python_full import build_search_replace_request_prompt

    manifest = {"named": [{"name": "tri", "id": "t1", "type": "triangle", "approx_position": [1.0, 2.0]}], "anonymous": []}
    prompt = build_search_replace_request_prompt("make it bigger", "tri = triangle(a, b, c)\ndraw(tri)", manifest)

    assert "make it bigger" in prompt
    assert "tri = triangle(a, b, c)" in prompt
    assert '"name": "tri"' in prompt
    assert "same variable name" in prompt.lower()
    assert "unique" in prompt.lower()
    assert "<<<<<<< SEARCH" in prompt
    assert ">>>>>>> REPLACE" in prompt


@pytest.mark.asyncio
async def test_generate_search_replace_includes_pydsl_api_instructions_as_system_message():
    from geometry_diagrams.strategies import python_full as pf_module
    from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions
    from langchain_core.messages import AIMessage

    captured_messages = []

    class FakeLLM:
        async def ainvoke(self, messages):
            captured_messages.extend(messages)
            return AIMessage(content=(
                "<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE\n"
            ), usage_metadata={"input_tokens": 3, "output_tokens": 4, "total_tokens": 7})

    with patch.object(pf_module, "get_chat_model", return_value=FakeLLM()):
        result = await pf_module.generate_search_replace("edit this script", model="test")

    assert result == ([{"old_string": "a", "new_string": "b"}], 3, 4, None)
    assert len(captured_messages) == 2
    system_message = captured_messages[0]
    system_text = (
        system_message.content
        if isinstance(system_message.content, str)
        else system_message.content[0].get("text", "")
    )
    assert build_python_full_instructions()[:200] in system_text


@pytest.mark.asyncio
async def test_render_diagram_edits_via_search_replace_mode(monkeypatch):
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    call_count = 0

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        nonlocal call_count
        call_count += 1
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg=f"<svg>{call_count}</svg>",
            sym_table={}, sym_full={},
            script="a = point(0, 0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={"named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}], "anonymous": []},
            retries=0,
        )

    async def fake_generate_search_replace(prompt, model, enable_cache=False):
        return [{"old_string": "a = point(0, 0)", "new_string": "a = point(9, 9)"}], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full.generate_search_replace",
        fake_generate_search_replace,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="search_replace")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    first = json.loads(await render_tool.ainvoke({"request": "draw a point"}))
    second = json.loads(await render_tool.ainvoke({"request": "move it"}))

    assert "svg" in first and "error" not in first
    assert "svg" in second and "error" not in second


def test_build_hashline_request_prompt_includes_view_manifest_and_op_formats():
    from geometry_diagrams.strategies.python_full import build_hashline_request_prompt

    manifest = {"named": [], "anonymous": []}
    prompt = build_hashline_request_prompt("make it bigger", "1:a1|a = point(0, 0)", manifest)

    assert "make it bigger" in prompt
    assert "1:a1|a = point(0, 0)" in prompt
    assert "block_replace" in prompt
    assert "same variable name" in prompt.lower()


@pytest.mark.asyncio
async def test_generate_hashline_ops_includes_pydsl_api_instructions_as_system_message():
    from geometry_diagrams.strategies import python_full as pf_module
    from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions

    from langchain_core.messages import AIMessage

    captured_messages = []

    class FakeStructured:
        async def ainvoke(self, messages):
            captured_messages.extend(messages)
            return {
                "raw": AIMessage(content="", usage_metadata={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5}),
                "parsed": pf_module.PydslHashlineOutput(
                    ops=[pf_module.HashlineOp(kind="delete", tag="1:a1")]
                ),
                "parsing_error": None,
            }

    class FakeLLM:
        def with_structured_output(self, schema, include_raw=False):
            return FakeStructured()

    with patch.object(pf_module, "get_chat_model", return_value=FakeLLM()):
        result = await pf_module._generate_hashline_ops("edit this script", model="test")

    ops, in_tok, out_tok, cost = result
    assert ops == [{"kind": "delete", "tag": "1:a1", "after": None, "start_tag": None, "end_tag": None, "content": None}]
    assert (in_tok, out_tok, cost) == (2, 3, None)
    assert len(captured_messages) == 2
    system_message = captured_messages[0]
    system_text = (
        system_message.content
        if isinstance(system_message.content, str)
        else system_message.content[0].get("text", "")
    )
    assert build_python_full_instructions()[:200] in system_text


def test_build_line_number_request_prompt_includes_view_manifest_and_op_formats():
    from geometry_diagrams.strategies.python_full import build_line_number_request_prompt

    manifest = {"named": [], "anonymous": []}
    prompt = build_line_number_request_prompt("make it bigger", "1| a = point(0, 0)", manifest)

    assert "make it bigger" in prompt
    assert "1| a = point(0, 0)" in prompt
    assert "block_replace" in prompt
    assert "expected_content" in prompt
    assert "same variable name" in prompt.lower()


@pytest.mark.asyncio
async def test_generate_line_number_ops_includes_pydsl_api_instructions_as_system_message():
    from geometry_diagrams.strategies import python_full as pf_module
    from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions
    from langchain_core.messages import AIMessage

    captured_messages = []

    class FakeStructured:
        async def ainvoke(self, messages):
            captured_messages.extend(messages)
            return {
                "raw": AIMessage(content="", usage_metadata={"input_tokens": 6, "output_tokens": 8, "total_tokens": 14}),
                "parsed": pf_module.PydslLineNumberOutput(
                    ops=[pf_module.LineNumberOp(kind="delete", line="1")]
                ),
                "parsing_error": None,
            }

    class FakeLLM:
        def with_structured_output(self, schema, include_raw=False):
            return FakeStructured()

    with patch.object(pf_module, "get_chat_model", return_value=FakeLLM()):
        result = await pf_module._generate_line_number_ops("edit this script", model="test")

    ops, in_tok, out_tok, cost = result
    assert ops == [{
        "kind": "delete", "line": "1", "after": None,
        "start_line": None, "end_line": None, "content": None, "expected_content": None,
    }]
    assert (in_tok, out_tok, cost) == (6, 8, None)
    assert len(captured_messages) == 2
    system_message = captured_messages[0]
    system_text = (
        system_message.content
        if isinstance(system_message.content, str)
        else system_message.content[0].get("text", "")
    )
    assert build_python_full_instructions()[:200] in system_text


@pytest.mark.asyncio
async def test_render_diagram_edits_via_hashline_mode(monkeypatch):
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    call_count = 0

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        nonlocal call_count
        call_count += 1
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg=f"<svg>{call_count}</svg>",
            sym_table={}, sym_full={},
            script="a = point(0, 0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={"named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}], "anonymous": []},
            retries=0,
        )

    async def fake_generate_hashline_ops(prompt, model, enable_cache=False):
        return [{"kind": "replace", "tag": "1:" + __import__("hashlib").blake2s(b"a = point(0, 0)", digest_size=1).hexdigest(), "content": "a = point(9, 9)", "after": None, "start_tag": None, "end_tag": None}], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full._generate_hashline_ops",
        fake_generate_hashline_ops,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="hashline")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    first = json.loads(await render_tool.ainvoke({"request": "draw a point"}))
    second = json.loads(await render_tool.ainvoke({"request": "move it"}))

    assert "svg" in first and "error" not in first
    assert "svg" in second and "error" not in second


@pytest.mark.asyncio
async def test_render_diagram_edits_via_line_number_mode(monkeypatch):
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    call_count = 0

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        nonlocal call_count
        call_count += 1
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg=f"<svg>{call_count}</svg>",
            sym_table={}, sym_full={},
            script="a = point(0, 0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={"named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}], "anonymous": []},
            retries=0,
        )

    async def fake_generate_line_number_ops(prompt, model, enable_cache=False):
        return [{
            "kind": "replace", "line": "1", "content": "a = point(9, 9)",
            "expected_content": "a = point(0, 0)",
            "after": None, "start_line": None, "end_line": None,
        }], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full._generate_line_number_ops",
        fake_generate_line_number_ops,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="line_number")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    first = json.loads(await render_tool.ainvoke({"request": "draw a point"}))
    second = json.loads(await render_tool.ainvoke({"request": "move it"}))

    assert "svg" in first and "error" not in first
    assert "svg" in second and "error" not in second

    fn = render_tool.coroutine
    idx = fn.__code__.co_freevars.index("_stack")
    stack = fn.__closure__[idx].cell_contents
    assert stack[-1]["edit_ops_meta"] == {"delete_replace_ops": 1, "with_expected_content": 1}
    assert stack[0]["edit_ops_meta"] is None  # first turn: no edit, no stack has been touched by any handler


@pytest.mark.asyncio
async def test_render_diagram_line_number_edit_ops_meta_counts_missing_expected_content(monkeypatch):
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg="<svg>1</svg>",
            sym_table={}, sym_full={},
            # Two lines so the delete op below (line 2, an unused extra
            # point) still leaves a script with something drawn — the
            # real sandbox/render pipeline runs for real in this test
            # (only PythonFullStrategy.run and _generate_line_number_ops
            # are mocked), so the post-edit script must stay renderable.
            script="a = point(0, 0)\ndraw_points(a)\nb = point(1, 1)\n",
            variable_ids={"a": "p1"},
            entity_manifest={"named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}], "anonymous": []},
            retries=0,
        )

    async def fake_generate_line_number_ops(prompt, model, enable_cache=False):
        return [{
            "kind": "delete", "line": "3",
            "after": None, "start_line": None, "end_line": None,
            "content": None, "expected_content": None,
        }], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full._generate_line_number_ops",
        fake_generate_line_number_ops,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="line_number")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    first = json.loads(await render_tool.ainvoke({"request": "draw a point"}))
    second = json.loads(await render_tool.ainvoke({"request": "delete it"}))
    assert "svg" in first and "error" not in first
    assert "svg" in second and "error" not in second

    fn = render_tool.coroutine
    idx = fn.__code__.co_freevars.index("_stack")
    stack = fn.__closure__[idx].cell_contents
    assert stack[-1]["edit_ops_meta"] == {"delete_replace_ops": 1, "with_expected_content": 0}


@pytest.mark.asyncio
async def test_render_diagram_line_number_edit_ops_meta_survives_apply_failure(monkeypatch):
    # Prior to this fix, edit_ops_meta was only ever readable on a
    # successful turn (a failed apply never reaches _stack.append at
    # all) — losing exactly the data needed to check whether omitting
    # expected_content correlates with more failures. It must now be
    # readable via the closure's _last_edit_ops_meta box even when the
    # turn as a whole fails.
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg="<svg>1</svg>",
            sym_table={}, sym_full={},
            script="a = point(0, 0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={"named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}], "anonymous": []},
            retries=0,
        )

    async def fake_generate_line_number_ops(prompt, model, enable_cache=False):
        # Line 99 doesn't exist — apply_line_number_ops raises before
        # applying anything, so this turn fails outright.
        return [{
            "kind": "delete", "line": "99",
            "after": None, "start_line": None, "end_line": None,
            "content": None, "expected_content": None,
        }], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full._generate_line_number_ops",
        fake_generate_line_number_ops,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="line_number")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    await render_tool.ainvoke({"request": "draw a point"})
    second = json.loads(await render_tool.ainvoke({"request": "delete a nonexistent line"}))
    assert "error" in second

    fn = render_tool.coroutine
    idx = fn.__code__.co_freevars.index("_last_edit_ops_meta")
    last_edit_ops_meta = fn.__closure__[idx].cell_contents["value"]
    assert last_edit_ops_meta == {"delete_replace_ops": 1, "with_expected_content": 0}

    # _stack itself was never appended to for the failed turn — it still
    # only has the first (successful) turn's frame.
    idx = fn.__code__.co_freevars.index("_stack")
    stack = fn.__closure__[idx].cell_contents
    assert len(stack) == 1


@pytest.mark.asyncio
async def test_render_diagram_retries_once_on_apply_failure_when_enabled(monkeypatch):
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg="<svg>1</svg>",
            sym_table={}, sym_full={},
            script="a = point(0, 0)\ndraw_points(a)\n",
            variable_ids={"a": "p1"},
            entity_manifest={"named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}], "anonymous": []},
            retries=0,
        )

    attempts = []

    async def fake_generate_search_replace(prompt, model, enable_cache=False):
        attempts.append(prompt)
        if len(attempts) == 1:
            return [{"old_string": "NOT IN SCRIPT", "new_string": "x"}], 1, 1, None
        assert "old_string not found" in prompt
        return [{"old_string": "a = point(0, 0)", "new_string": "a = point(9, 9)"}], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full.generate_search_replace",
        fake_generate_search_replace,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(
        model="test", edit_generation_mode="search_replace", retry_on_apply_failure=True,
    )
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    await render_tool.ainvoke({"request": "draw a point"})
    result = json.loads(await render_tool.ainvoke({"request": "move it"}))

    assert "svg" in result and "error" not in result
    assert len(attempts) == 2


@pytest.mark.asyncio
async def test_render_diagram_does_not_retry_when_disabled(monkeypatch):
    from geometry_diagrams.strategies.python_full import PythonFullStrategy
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        return StructuredRunResult(
            diagram_ir=DiagramIR(define=[], render=[]),
            tikz="", svg="<svg>1</svg>",
            sym_table={}, sym_full={},
            script="a = point(0, 0)\n",
            variable_ids={"a": "p1"},
            entity_manifest={"named": [{"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]}], "anonymous": []},
            retries=0,
        )

    attempts = []

    async def fake_generate_search_replace(prompt, model, enable_cache=False):
        attempts.append(prompt)
        return [{"old_string": "NOT IN SCRIPT", "new_string": "x"}], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full.generate_search_replace",
        fake_generate_search_replace,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="search_replace")  # retry_on_apply_failure defaults to False
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    await render_tool.ainvoke({"request": "draw a point"})
    result = json.loads(await render_tool.ainvoke({"request": "move it"}))

    assert "error" in result
    assert len(attempts) == 1


def _make_two_point_result(script):
    from geometry_diagrams.strategies.ir_pipeline import StructuredRunResult
    from geometry_diagrams.ir.ir import DiagramIR, PointFixed
    import sympy.geometry as spg

    return StructuredRunResult(
        diagram_ir=DiagramIR(define=[
            PointFixed(id="p1", x=0.0, y=0.0),
            PointFixed(id="p2", x=1.0, y=0.0),
        ], render=[]),
        tikz="", svg="<svg>1</svg>",
        sym_table={"p1": (0.0, 0.0), "p2": (1.0, 0.0)},
        sym_full={"p1": spg.Point(0.0, 0.0), "p2": spg.Point(1.0, 0.0)},
        script=script,
        variable_ids={"a": "p1", "b": "p2"},
        entity_manifest={
            "named": [
                {"name": "a", "id": "p1", "type": "point_fixed", "approx_position": [0.0, 0.0]},
                {"name": "b", "id": "p2", "type": "point_fixed", "approx_position": [1.0, 0.0]},
            ],
            "anonymous": [],
        },
        retries=0,
    )


@pytest.mark.asyncio
async def test_render_diagram_retries_once_on_locality_violation_when_enabled(monkeypatch):
    """A search_replace edit that silently drops an unrelated entity (the
    exact shape of the bug found live: an edit to `a` erases `b` entirely,
    with apply_search_replace reporting no error) triggers exactly one
    retry, phrased as a confirmation, when retry_on_locality_violation is
    enabled — mirroring retry_on_apply_failure's "only fires once" contract."""
    from geometry_diagrams.strategies.python_full import PythonFullStrategy

    initial_script = "a = point(0, 0)\nb = point(1, 0)\ndraw_points(a, b)\n"

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        return _make_two_point_result(initial_script)

    attempts = []

    async def fake_generate_search_replace(prompt, model, enable_cache=False):
        attempts.append(prompt)
        if len(attempts) == 1:
            # Corrupted: silently drops b, unrelated to the request.
            return [{
                "old_string": initial_script,
                "new_string": "a = point(0, 0)\ndraw_points(a)\n",
            }], 1, 1, None
        assert "disappeared" in prompt
        assert "['b']" in prompt
        # Retry: a genuine no-op, keeping both entities.
        return [{"old_string": initial_script, "new_string": initial_script}], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full.generate_search_replace",
        fake_generate_search_replace,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(
        model="test", edit_generation_mode="search_replace", retry_on_locality_violation=True,
    )
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    await render_tool.ainvoke({"request": "draw two points"})
    result = json.loads(await render_tool.ainvoke({"request": "move a"}))

    assert "svg" in result and "error" not in result
    assert len(attempts) == 2
    assert _closure_stack(render_tool)[-1]["locality_retry_fired"] is True


@pytest.mark.asyncio
async def test_render_diagram_does_not_retry_on_locality_violation_when_disabled(monkeypatch):
    """Same corruption shape as above, but retry_on_locality_violation
    defaults to False — the silent drop is recorded in the diagnostic but
    not corrected, matching this feature's opt-in-pending-validation status."""
    from geometry_diagrams.strategies.python_full import PythonFullStrategy

    initial_script = "a = point(0, 0)\nb = point(1, 0)\ndraw_points(a, b)\n"

    async def fake_run(self, prompt, model="test", renderer=None, sandbox_timeout_seconds=2.5, **kwargs):
        return _make_two_point_result(initial_script)

    attempts = []

    async def fake_generate_search_replace(prompt, model, enable_cache=False):
        attempts.append(prompt)
        return [{
            "old_string": initial_script,
            "new_string": "a = point(0, 0)\ndraw_points(a)\n",
        }], 1, 1, None

    monkeypatch.setattr(PythonFullStrategy, "run", fake_run)
    monkeypatch.setattr(
        "geometry_diagrams.strategies.python_full.generate_search_replace",
        fake_generate_search_replace,
    )

    strategy = PythonFullStrategy()
    graph = strategy.build_agent(model="test", edit_generation_mode="search_replace")
    tools_by_name = {t.name: t for t in graph.nodes["tools"].bound.tools_by_name.values()}
    render_tool = tools_by_name["render_diagram"]

    await render_tool.ainvoke({"request": "draw two points"})
    result = json.loads(await render_tool.ainvoke({"request": "move a"}))

    assert "svg" in result and "error" not in result
    assert len(attempts) == 1
    assert _closure_stack(render_tool)[-1]["locality_retry_fired"] is False


# ---------------------------------------------------------------------------
# Ticket 04: pre-assert graph integration
# (use_pre_assert_step / precomputed_advisory_context on PythonFullStrategy.run)
# ---------------------------------------------------------------------------

from geometry_diagrams.strategies.pre_assert_step import FilteredCheck, PreAssertProposalResult
from geometry_diagrams.strategies.python_full import EXTRA_CATEGORY_ALLOWLIST, _advisory_text_for_model


def _filtered_check(raw_text: str, outcome: str, comment: "str | None" = None) -> FilteredCheck:
    return FilteredCheck(
        raw_text=raw_text, comment=comment, check=None,
        outcome=outcome, stage="relevance", message=None if outcome == "entailed" else "reason",
    )


@pytest.mark.asyncio
async def test_use_pre_assert_step_and_precomputed_advisory_context_are_mutually_exclusive():
    """spec.md's Graph integration / Item-generation decisions: the two
    knobs are mutually exclusive -- passing both is a ValueError, raised
    before any LLM call (no mocks needed to prove this)."""
    strategy = PythonFullStrategy()
    with pytest.raises(ValueError):
        await strategy.run(
            "a right triangle",
            use_pre_assert_step=True,
            precomputed_advisory_context="some precomputed text",
        )


@pytest.mark.asyncio
async def test_use_pre_assert_step_false_matches_default_and_never_calls_pre_step():
    """Non-regression check (ticket 04's own required test): with
    use_pre_assert_step left at its default (False, today's shipped
    behavior) and with it passed explicitly as False, the graph must be
    identical to what shipped before this ticket -- same script, same
    attempt-trace stages, no pre_assert_trace, and propose_and_filter_checks
    never called."""
    with patch(
        "geometry_diagrams.strategies.python_full.propose_and_filter_checks",
        new=AsyncMock(side_effect=AssertionError(
            "propose_and_filter_checks must not be called when use_pre_assert_step=False"
        )),
    ):
        mock_llm_default = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
        with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm_default):
            result_default = await PythonFullStrategy().run(
                "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
            )

        mock_llm_explicit = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
        with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm_explicit):
            result_explicit = await PythonFullStrategy().run(
                "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
                use_pre_assert_step=False,
            )

    assert result_default.script == result_explicit.script == VALID_SCRIPT.strip("\n") + "\n"
    default_stages = [t.stage for t in result_default.python_full_metadata.attempt_traces]
    explicit_stages = [t.stage for t in result_explicit.python_full_metadata.attempt_traces]
    assert default_stages == explicit_stages == ["success"]
    assert result_default.python_full_metadata.pre_assert_trace is None
    assert result_explicit.python_full_metadata.pre_assert_trace is None


@pytest.mark.asyncio
async def test_use_pre_assert_step_true_augments_prompt_and_logs_trace():
    """use_pre_assert_step=True: propose_and_filter_checks is called once, its
    "entailed" survivor is turned into advisory text that actually reaches
    the script-generation prompt (proving the new node's output "visibly
    influences" the script-writer's own input, per the ticket's own
    end-to-end requirement), and the pre-step's own verdict is logged onto
    python_full_metadata.pre_assert_trace."""
    entailed = _filtered_check(
        "assert_equal_length(segment(O, A), segment(O, B))",
        outcome="entailed", comment="O is equidistant from A and B",
    )
    fake_result = PreAssertProposalResult(
        raw_response="assert_equal_length(segment(O, A), segment(O, B))\n",
        retried=False, filtered_checks=[entailed], unparsed_lines=[], advisory_text="unused",
    )

    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch(
        "geometry_diagrams.strategies.python_full.propose_and_filter_checks",
        new=AsyncMock(return_value=fake_result),
    ) as mock_pre_step, patch(
        "geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm
    ):
        result = await PythonFullStrategy().run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
            use_pre_assert_step=True,
        )

    mock_pre_step.assert_awaited_once()
    structured_mock = mock_llm.with_structured_output.return_value
    sent_prompt = structured_mock.ainvoke.call_args.args[0][-1].content
    assert "assert_equal_length(segment(O, A), segment(O, B))" in sent_prompt
    assert "O is equidistant from A and B" in sent_prompt

    trace = result.python_full_metadata.pre_assert_trace
    assert trace is not None
    assert trace.retried is False
    assert trace.filtered_checks == [entailed]
    assert "assert_equal_length" in trace.advisory_text


@pytest.mark.asyncio
async def test_use_pre_assert_step_true_excludes_extra_category_for_non_allowlisted_model():
    """The "extra" category (failed request-relevance) is only advisory
    context for a model on EXTRA_CATEGORY_ALLOWLIST -- for any other model
    it must not reach the prompt at all, even though the "entailed" one
    still does."""
    entailed = _filtered_check("assert_distinct_points(A, B)", outcome="entailed")
    extra = _filtered_check(
        "assert_equal_length(segment(A, B), segment(A, C))", outcome="extra",
    )
    fake_result = PreAssertProposalResult(
        raw_response="assert_distinct_points(A, B)\nassert_equal_length(segment(A, B), segment(A, C))\n",
        retried=False, filtered_checks=[entailed, extra], unparsed_lines=[], advisory_text="unused",
    )
    non_allowlisted_model = "openrouter:google/gemma-4-31b-it"
    assert non_allowlisted_model not in EXTRA_CATEGORY_ALLOWLIST

    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch(
        "geometry_diagrams.strategies.python_full.propose_and_filter_checks",
        new=AsyncMock(return_value=fake_result),
    ), patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        await PythonFullStrategy().run(
            "a right triangle", model=non_allowlisted_model, renderer=SVGRenderer(),
            use_pre_assert_step=True,
        )

    structured_mock = mock_llm.with_structured_output.return_value
    sent_prompt = structured_mock.ainvoke.call_args.args[0][-1].content
    assert "assert_distinct_points(A, B)" in sent_prompt
    assert "assert_equal_length(segment(A, B), segment(A, C))" not in sent_prompt


@pytest.mark.asyncio
async def test_precomputed_advisory_context_skips_pre_step_call_entirely():
    """precomputed_advisory_context is item-generation's actual use case
    (spec.md): the string is used directly as advisory context, appended
    to the prompt the same way, with NO call to propose_and_filter_checks at
    all. This path still logs a pre_assert_trace, though, so the advisory
    text actually sent to the script-writer stays recoverable from the trace
    for diagnosability (the whole point of that field on this exact path) --
    with raw_response/filtered_checks left empty/False rather than
    fabricated, since no real pre-step call happened."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch(
        "geometry_diagrams.strategies.python_full.propose_and_filter_checks",
        new=AsyncMock(side_effect=AssertionError("must not be called")),
    ) as mock_pre_step, patch(
        "geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm
    ):
        result = await PythonFullStrategy().run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
            precomputed_advisory_context="## Extra context (optional)\n\n- a precomputed hint",
        )

    mock_pre_step.assert_not_awaited()
    structured_mock = mock_llm.with_structured_output.return_value
    sent_prompt = structured_mock.ainvoke.call_args.args[0][-1].content
    assert "a precomputed hint" in sent_prompt
    trace = result.python_full_metadata.pre_assert_trace
    assert trace is not None
    assert trace.raw_response == ""
    assert trace.retried is False
    assert trace.filtered_checks == []
    assert trace.advisory_text == "## Extra context (optional)\n\n- a precomputed hint"


def test_advisory_text_for_model_gates_extra_category_by_allowlist():
    """Unit test for the actual per-model gating logic
    (_advisory_text_for_model), independent of the graph: "entailed" checks
    go to any model; "extra" checks only to a model on
    EXTRA_CATEGORY_ALLOWLIST; "rejected" checks never go to any model."""
    entailed = _filtered_check("assert_distinct_points(A, B)", outcome="entailed")
    extra = _filtered_check("assert_equal_length(segment(A,B), segment(A,C))", outcome="extra")
    rejected = _filtered_check("assert_collinear(A, A, A)", outcome="rejected")

    allowlisted_text = _advisory_text_for_model(
        [entailed, extra, rejected], "anthropic:claude-sonnet-4-6",
    )
    assert "assert_distinct_points(A, B)" in allowlisted_text
    assert "assert_equal_length(segment(A,B), segment(A,C))" in allowlisted_text
    assert "assert_collinear(A, A, A)" not in allowlisted_text

    not_allowlisted_text = _advisory_text_for_model(
        [entailed, extra, rejected], "openrouter:google/gemma-4-31b-it",
    )
    assert "assert_distinct_points(A, B)" in not_allowlisted_text
    assert "assert_equal_length(segment(A,B), segment(A,C))" not in not_allowlisted_text


# ---------------------------------------------------------------------------
# verify_labels_in_canvas (ticket 02, pydsl-authoring-quality): automatic
# strategy-level call site for label_bounds.find_out_of_bounds_labels(),
# mirroring the "nothing was drawn" retry shape in _run_script_node.
# ---------------------------------------------------------------------------

from geometry_diagrams.ir.renderer import RenderResult, TikZRenderer

OVERFLOW_SCRIPT = """
canvas(x_range=(-5, 5), y_range=(-5, 5))
point(0, 0)
label_text("way off canvas", at=(500, 0))
"""


@pytest.mark.asyncio
async def test_verify_labels_in_canvas_retries_on_out_of_bounds_label():
    """A genuine rendered violation (real SVGRenderer render, real
    find_out_of_bounds_labels parse) must trigger the existing retry loop,
    exactly like the "nothing was drawn" guard."""
    mock_llm = _make_mock_llm([
        _make_script_response(OVERFLOW_SCRIPT),
        _make_script_response(VALID_SCRIPT),
    ])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
            verify_labels_in_canvas=True,
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 1


@pytest.mark.asyncio
async def test_verify_labels_in_canvas_is_noop_when_nothing_overflows():
    """A clean render (no overflowing labels) must behave identically to
    verify_labels_in_canvas=False -- no extra retry."""
    mock_llm = _make_mock_llm([_make_script_response(VALID_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
            verify_labels_in_canvas=True,
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0


@pytest.mark.asyncio
async def test_verify_labels_in_canvas_defaults_to_false():
    """Regression: leaving verify_labels_in_canvas unset must reproduce
    today's shipped behavior exactly -- an out-of-bounds label does NOT
    trigger a retry when the flag is left at its default."""
    mock_llm = _make_mock_llm([_make_script_response(OVERFLOW_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer(),
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0


@pytest.mark.asyncio
async def test_verify_labels_in_canvas_is_noop_under_tikz_renderer():
    """The checker only understands SVG stamped with to_svg.py's data-bbox
    attributes -- under a TikZRenderer (dvisvgm output, no data-bbox
    attributes at all), verify_labels_in_canvas=True must be a documented
    no-op: no crash, no false-pass-turned-failure, identical behavior to
    the flag being off. The mocked TikZRenderer.render() output below is
    representative of real dvisvgm SVG: it has a viewBox but no data-bbox
    attributes anywhere, since to_svg.py's label-stamping code never runs
    on the TikZ path."""
    tikz_like_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<text x="10" y="10">way off canvas</text></svg>'
    )
    mock_llm = _make_mock_llm([_make_script_response(OVERFLOW_SCRIPT)])
    with patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm), \
         patch.object(
             TikZRenderer, "render",
             return_value=RenderResult(output=tikz_like_svg, format="svg", intermediate="% tikz code"),
         ):
        strategy = PythonFullStrategy()
        result = await strategy.run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=TikZRenderer(),
            verify_labels_in_canvas=True,
        )
    assert isinstance(result, StructuredRunResult)
    assert result.retries == 0


@pytest.mark.asyncio
async def test_retry_prompt_includes_warnings_and_warnings_alone_never_retry():
    from geometry_diagrams.strategies import python_full as pf
    from geometry_diagrams.strategies.ir_pipeline import PipelineError, run_ir_pipeline

    calls = {"n": 0}

    async def flaky_pipeline(diagram_ir, renderer=None, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PipelineError("Geometric checks failed: x", ["Skipping Draw for undefined object 'Q'"])
        res = await run_ir_pipeline(diagram_ir, renderer)
        res.warnings = ["still warning"]
        return res

    mock_llm = _make_mock_llm([
        _make_script_response(VALID_SCRIPT),
        _make_script_response(VALID_SCRIPT),
    ])
    with (
        patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm),
        patch.object(pf, "run_ir_pipeline", new=flaky_pipeline),
    ):
        result = await PythonFullStrategy().run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )

    structured = mock_llm.with_structured_output.return_value
    assert structured.ainvoke.call_count == 2  # the warned success did not retry again
    first = structured.ainvoke.call_args_list[0].args[0][1].content
    second = structured.ainvoke.call_args_list[1].args[0][1].content
    assert "Skipping Draw" not in first
    assert "Skipping Draw for undefined object 'Q'" in second
    assert result.warnings == ["still warning"]


@pytest.mark.asyncio
async def test_stale_warnings_not_in_prompt_after_generation_failure_python_full():
    from geometry_diagrams.strategies import python_full as pf
    from geometry_diagrams.strategies.ir_pipeline import PipelineError, run_ir_pipeline

    calls = {"n": 0}

    async def flaky_pipeline(diagram_ir, renderer=None, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PipelineError("Geometric checks failed: x", ["STALE-WARNING"])
        return await run_ir_pipeline(diagram_ir, renderer)

    mock_llm = _make_mock_llm([
        _make_script_response(VALID_SCRIPT),
        _make_script_fail_response(),
        _make_script_response(VALID_SCRIPT),
    ])
    with (
        patch("geometry_diagrams.strategies.python_full.get_chat_model", return_value=mock_llm),
        patch.object(pf, "run_ir_pipeline", new=flaky_pipeline),
    ):
        await PythonFullStrategy().run(
            "a right triangle", model="anthropic:claude-sonnet-4-6", renderer=SVGRenderer()
        )

    prompts = [c.args[0][1].content for c in mock_llm.with_structured_output.return_value.ainvoke.call_args_list]
    assert "STALE-WARNING" in prompts[1]
    assert "STALE-WARNING" not in prompts[2]
