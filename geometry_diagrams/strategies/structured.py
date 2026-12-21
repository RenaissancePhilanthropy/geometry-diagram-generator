from __future__ import annotations

import json
import logging
from typing import Any, Optional, TypedDict

import pydantic
from langchain_core.runnables import RunnableConfig  # runtime: LangGraph resolves node annotations
from langchain_core.tools import tool
from langgraph.graph import StateGraph, START, END
from langchain.agents import create_agent

from .base import DEFAULT_AGENT_MODEL, SubstanceStrategy, append_extra_instructions
from .llm import (
    get_chat_model, bind_structured_output_for_model, config_kwargs, extract_cost, extract_usage,
    make_system_message,
)
from .instructions import build_structured_instructions
from .ir_pipeline import (
    StructuredRunResult,
    format_warnings_for_retry,
    run_ir_pipeline as _run_ir_pipeline,
    warnings_from_error,
)
from ..ir.ir import DiagramIR, LabelSegment
from ..ir.renderer import Renderer, TikZRenderer
from ..ir.errors import IRCompileError
from ..config import validate_max_attempts
from ..ir.angle_audit import AnglePolicy
from ..errors import GenerationFailedError
from ..features import require_features, tagged_insertions
from ..ir.queries import (
    query_coordinate, query_distance, query_angle,
    query_length, query_radius, query_area, query_perimeter, query_registered, list_objects,
)
from ..ir.derived import REGISTRY as DERIVED_REGISTRY

logger = logging.getLogger(__name__)

MAX_RETRIES = 3

_BUILD_AGENT_INSTRUCTIONS = """\
You are a geometry diagram assistant. When the user asks you to draw a diagram, \
call the render_diagram tool with their request, then briefly explain what was drawn.

When modifying a previously rendered diagram, pass a complete, self-contained description \
of the desired diagram to render_diagram — not just the change. The system has the \
previous diagram's specification available, but your request should describe the full \
intended result (e.g. "right triangle with legs 3 and 4, now with the hypotenuse labeled" \
rather than just "label the hypotenuse").

After a diagram is rendered, you can answer questions about its geometric properties \
(coordinates, distances, angles, lengths, areas, etc.) by calling query_diagram with \
the appropriate query_type and params. To see available object IDs, call query_diagram \
with query_type="list_objects" and params={}.
"""


# ── query dispatch ────────────────────────────────────────────────────────────

# Lines the agent query tools (this strategy's and the recipe strategy's,
# which share the docstring layout) add to their description only when the
# ``solids`` feature group is enabled (features.tagged_insertions); with it
# off the description is unchanged. The queries themselves answer either way.
QUERY_TOOL_SOLIDS_INSERTIONS: tuple[tuple[str, str], ...] = (
    (
        '- "length": segment length',
        '                      For a segment joining two corners of a prism (an edge, a face\n'
        '                      diagonal or the space diagonal) it also returns "true_length",\n'
        '                      the true 3D length; "length" is the drawn (2D) length.',
    ),
    (
        '- "perimeter": polygon perimeter',
        '                    - "prism": rectangular prism dimensions (length, width, height),\n'
        '                      volume, base area, surface area and corner ids. params={"prism": "P"}\n'
        '                    - "stack": block stack cube_count, volume, length, width,\n'
        '                      height and is_height_map. params={"stack": "S"}',
    ),
)


def dispatch_query(
    sym: dict, query_type: str, args: dict, variable_ids: "dict[str, str] | None" = None,
) -> str:
    """Dispatch a query about the compiled geometry.

    `variable_ids` (script variable name -> object id, `DiagramResult.variable_ids`) lets a
    python_full figure, whose ids are opaque `__pydsl_*`, be queried by its script names:
    `list_objects` then lists those names, and a string argument that is not an object id
    but is a variable name is replaced by the id it holds.
    """
    if variable_ids:
        args = {
            k: variable_ids[v] if isinstance(v, str) and v not in sym and variable_ids.get(v) in sym else v
            for k, v in args.items()
        }
    def _get(args: dict, *keys: str) -> str:
        for k in keys:
            if k in args:
                return args[k]
        raise KeyError(f"Expected one of {keys}, got {list(args)}")

    try:
        if query_type == "list_objects":
            listed = list_objects(sym)
            for name, obj_id in (variable_ids or {}).items():
                if obj_id in sym and name not in listed:
                    listed[name] = type(sym[obj_id]).__name__.removesuffix("2D")
            return json.dumps(listed)
        elif query_type == "coordinate":
            return json.dumps(query_coordinate(sym, _get(args, "point", "id")))
        elif query_type == "distance":
            a = _get(args, "a", "id1", "point1")
            b = _get(args, "b", "id2", "point2")
            return json.dumps(query_distance(sym, a, b))
        elif query_type == "angle":
            vertex = _get(args, "vertex", "v", "at")
            a = _get(args, "a", "ray1", "point1")
            b = _get(args, "b", "ray2", "point2")
            return json.dumps(query_angle(sym, a, vertex, b))
        elif query_type == "length":
            return json.dumps(query_length(sym, _get(args, "segment", "id", "object")))
        elif query_type == "radius":
            return json.dumps(query_radius(sym, _get(args, "circle", "id", "object")))
        elif query_type == "area":
            return json.dumps(query_area(sym, _get(args, "object", "id")))
        elif query_type == "perimeter":
            return json.dumps(query_perimeter(sym, _get(args, "object", "id")))
        elif DERIVED_REGISTRY.query_entry(query_type) is not None:
            # A query a registered kind answers ("prism", "stack"): the id is
            # params[query_type], "id" or "object".
            obj_id = _get(args, query_type, "id", "object")
            return json.dumps(query_registered(sym, query_type, obj_id))
        else:
            return json.dumps({"error": f"Unknown query_type: {query_type}"})
    except Exception as e:
        return json.dumps({"error": str(e)})


# ── prompt helpers ───────────────────────────────────────────────────────────

def _prepare_modification_prompt(request: str, previous_ir: Optional[DiagramIR]) -> str:
    """Append the previous DiagramIR to *request* when one is available.

    Used by build_agent's render_diagram tool so modification requests carry
    the full context of the prior construction rather than generating from scratch.
    """
    if previous_ir is None:
        return request
    return (
        f"{request}\n\n"
        "---\n"
        "The user previously had this diagram rendered successfully. Use it as the "
        "starting point and apply the requested modifications. Preserve all properties "
        "(angles, lengths, positions, labels, etc.) that the user did not ask to change.\n\n"
        f"Previous DiagramIR:\n{previous_ir.model_dump_json(indent=2)}\n"
        "---"
    )


# ── inner pipeline graph ──────────────────────────────────────────────────────

class StructuredPipelineState(TypedDict):
    prompt: str
    model_id: str
    enable_cache: bool
    attempt: int
    last_error: str
    warnings: list[str]  # from the last failed pipeline attempt
    diagram_ir: Optional[DiagramIR]
    result: Optional[StructuredRunResult]
    input_tokens: int
    output_tokens: int
    cost_usd: float  # provider-reported cost summed over attempts; 0.0 = none reported
    renderer: Optional[Any]
    features: frozenset  # enabled feature groups; absent/empty = none enabled
    extra_instructions: Optional[str]  # appended to the system prompt; absent/empty = none
    max_attempts: Optional[int]  # generation attempts; absent/None = MAX_RETRIES
    angle_policy: Optional[AnglePolicy]  # what to do with angle-audit findings; absent/None = warn at 1 degree
    answer_check: str  # off | warn | retry for labels showing a number the request does not state; absent = warn


async def _generate_ir_node(
    state: StructuredPipelineState, config: Optional[RunnableConfig] = None,
) -> dict:
    """Call LLM to generate a DiagramIR from the prompt."""
    model_id = state["model_id"]
    enable_cache = state.get("enable_cache", False)
    attempt = state["attempt"]
    last_error = state.get("last_error", "")

    prompt = state["prompt"]
    if attempt > 0 and last_error:
        prompt = f"{prompt}\n\nPrevious attempt failed: {last_error}\nPlease produce a corrected DiagramIR."
        warn_text = format_warnings_for_retry(state.get("warnings") or [])
        if warn_text:
            prompt = f"{prompt}\n\n{warn_text}"

    from langchain_core.messages import HumanMessage
    messages = [
        make_system_message(
            append_extra_instructions(
                build_structured_instructions(state.get("features") or frozenset()),
                state.get("extra_instructions"),
            ),
            enable_cache=enable_cache, model_id=model_id,
        ),
        HumanMessage(content=prompt),
    ]

    # Built outside the try: a configuration error (e.g. a missing API key) is not
    # a transient generation failure and must not be retried.
    llm = get_chat_model(model_id, enable_cache=enable_cache)
    try:
        # force_function_calling_for_openai=True: DiagramIR's schema has a `oneOf`
        # (under `pick`) that OpenAI's strict json_schema mode rejects with a 400.
        structured = bind_structured_output_for_model(
            llm, DiagramIR, model_id, include_raw=True, force_function_calling_for_openai=True,
        )

        response = await structured.ainvoke(messages, **config_kwargs(config))
        # include_raw=True returns {"raw": AIMessage, "parsed": DiagramIR|None, "parsing_error": ...}
        raw_msg = response.get("raw")
        diagram_ir = response.get("parsed")
        in_tok, out_tok = extract_usage(raw_msg) if raw_msg else (0, 0)
        cost_usd = state.get("cost_usd", 0.0) + ((extract_cost(raw_msg) if raw_msg else None) or 0.0)

        if diagram_ir is None:
            parsing_error = response.get("parsing_error") or "Failed to parse DiagramIR"
            return {
                "diagram_ir": None,
                "last_error": str(parsing_error),
                "warnings": [],  # stale warnings belong to the previous pipeline error
                "attempt": attempt + 1,
                "input_tokens": state["input_tokens"] + in_tok,
                "output_tokens": state["output_tokens"] + out_tok,
                "cost_usd": cost_usd,
            }

        return {
            "diagram_ir": diagram_ir,
            "last_error": "",
            "input_tokens": state["input_tokens"] + in_tok,
            "output_tokens": state["output_tokens"] + out_tok,
            "cost_usd": cost_usd,
        }
    except Exception as exc:
        logger.warning(f"_generate_ir_node attempt {attempt} failed: {exc}")
        return {
            "diagram_ir": None,
            "last_error": str(exc),
            "warnings": [],  # stale warnings belong to the previous pipeline error
            "attempt": attempt + 1,
        }


async def _run_pipeline_node(state: StructuredPipelineState) -> dict:
    """Run the deterministic IR pipeline (compile -> check -> render)."""
    diagram_ir = state["diagram_ir"]
    renderer = state.get("renderer")

    if diagram_ir is None:
        # _generate_ir_node already incremented attempt on failure — don't double-count.
        return {
            "last_error": "No DiagramIR available to run pipeline",
        }

    try:
        # Generation-surface gate: DiagramIR's static schema cannot hide a
        # kind from the model, so this rejection is the gate for disabled groups.
        require_features(diagram_ir, state.get("features") or frozenset())
        for op in diagram_ir.render:
            if isinstance(op, LabelSegment):
                op.validate_position()
        # Passed on only when set, so the call shape is unchanged without it.

        angle_kwargs = {"angle_policy": state["angle_policy"]} if state.get("angle_policy") else {}
        answer_kwargs = {"answer_check": state.get("answer_check", "warn"), "request_text": state.get("prompt")}

        result = await _run_ir_pipeline(diagram_ir, renderer, **angle_kwargs, **answer_kwargs)
        result.retries = state["attempt"]
        return {"result": result}
    except Exception as e:
        # Any non-cancellation failure becomes a retry; CancelledError (a
        # BaseException) still propagates.
        return {
            "last_error": str(e),
            "warnings": warnings_from_error(e),
            "attempt": state["attempt"] + 1,
            "result": None,
        }


def _pipeline_router(state: StructuredPipelineState) -> str:
    if state.get("result") is not None:
        return END
    if state["attempt"] < (state.get("max_attempts") or MAX_RETRIES):
        return "generate_ir"
    return END


def _build_structured_graph() -> StateGraph:
    builder = StateGraph(StructuredPipelineState)
    builder.add_node("generate_ir", _generate_ir_node)
    builder.add_node("run_pipeline", _run_pipeline_node)
    builder.add_edge(START, "generate_ir")
    builder.add_edge("generate_ir", "run_pipeline")
    builder.add_conditional_edges("run_pipeline", _pipeline_router)
    return builder.compile()


# ── strategy class ────────────────────────────────────────────────────────────

class StructureStrategy(SubstanceStrategy):
    """IR-based strategy: LLM generates DiagramIR, compiled + rendered deterministically."""

    # Usage of the last run, exposed for the eval harness even when the run
    # raises after exhausting its retries (same convention as the other strategies).
    _partial_input_tokens: int = 0
    _partial_output_tokens: int = 0
    _partial_cost_usd: "float | None" = None

    async def run(
        self,
        prompt: str,
        model: str = DEFAULT_AGENT_MODEL,
        renderer: Renderer | None = None,
        features: "frozenset[str] | None" = None,
        previous_ir: "DiagramIR | dict | None" = None,
        config: "dict | None" = None,
        callbacks: "list | None" = None,
        extra_instructions: "str | None" = None,
        max_attempts: "int | None" = None,
        angle_policy: "AnglePolicy | None" = None,
        answer_check: str = "warn",
    ) -> StructuredRunResult:
        """max_attempts: generation attempts (default MAX_RETRIES).

        extra_instructions: application text appended to the generation
        system prompt (not the user's request).

        config / callbacks: a LangChain RunnableConfig and extra callback
        handlers for the graph's LLM calls, merged with the package's
        env-driven tracing handler (same contract as RecipeStrategy.run).

        previous_ir: a prior DiagramIR (or its model_dump dict, e.g. from
        DiagramResult.diagram_ir) to edit. Stateless: it is embedded in the
        prompt, so every retry attempt also sees it. The edit is a full
        regeneration of the IR anchored on the previous one; unlike
        PythonFullStrategy.edit there is no targeted-patch mode."""
        if previous_ir is not None and not isinstance(previous_ir, DiagramIR):
            try:
                previous_ir = DiagramIR.model_validate(previous_ir)
            except pydantic.ValidationError as exc:
                raise ValueError(f"previous_ir is not a valid DiagramIR: {exc}") from exc
        graph = _build_structured_graph()
        initial_state: StructuredPipelineState = {
            "prompt": _prepare_modification_prompt(prompt, previous_ir),
            "model_id": model,
            "enable_cache": self.enable_cache,
            "attempt": 0,
            "last_error": "",
            "warnings": [],
            "diagram_ir": None,
            "result": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "renderer": renderer,
            "features": self.features if features is None else frozenset(features),
            "extra_instructions": extra_instructions,
            "max_attempts": validate_max_attempts(max_attempts),
            "angle_policy": angle_policy,
            "answer_check": answer_check,
        }
        final_state = await graph.ainvoke(
            initial_state, config=self._build_run_config(config, callbacks),
        )

        # Expose usage before the possible raise below. cost stays None (not 0.0)
        # when the provider never reported a cost: 0.0 would read as "confirmed free".
        self._partial_input_tokens = final_state.get("input_tokens", 0)
        self._partial_output_tokens = final_state.get("output_tokens", 0)
        self._partial_cost_usd = final_state.get("cost_usd") or None

        if final_state.get("result") is None:
            raise GenerationFailedError(
                "StructureStrategy", max_attempts or MAX_RETRIES, final_state.get("last_error", "unknown"),
                input_tokens=self._partial_input_tokens, output_tokens=self._partial_output_tokens,
                cost_usd=self._partial_cost_usd,
            )
        result = final_state["result"]
        result.input_tokens = self._partial_input_tokens
        result.output_tokens = self._partial_output_tokens
        result.cost_usd = self._partial_cost_usd
        return result

    def build_agent(self, model: str = DEFAULT_AGENT_MODEL, renderer=None):
        """Return a conversational ReAct agent with render_diagram + query_diagram tools."""
        _last_sym: dict | None = None
        _last_ir: DiagramIR | None = None
        _renderer = renderer if renderer is not None else TikZRenderer()

        @tool
        async def render_diagram(request: str) -> str:
            """Render a geometry diagram from a natural language description.

            Args:
                request: Full description of the diagram to render.
            Returns:
                JSON with svg field on success, or error field on failure.
            """
            nonlocal _last_sym, _last_ir
            try:
                full_request = _prepare_modification_prompt(request, _last_ir)
                result = await self.run(full_request, model=model, renderer=_renderer)
                _last_sym = result.sym_full
                _last_ir = result.diagram_ir
                return json.dumps({"svg": result.svg})
            except Exception as e:
                return json.dumps({"error": str(e)})

        def query_diagram(query_type: str, params: Optional[dict[str, Any]] = None) -> str:
            """Query geometric properties of the most recently rendered diagram.

            Args:
                query_type: Type of query. One of:
                    - "list_objects": list all IDs and types. params={}
                    - "coordinate": point coordinates. params={"point": "A"}
                    - "distance": distance between two points. params={"a": "A", "b": "B"}
                    - "angle": angle in degrees at vertex. params={"a": "A", "vertex": "B", "b": "C"}
                    - "length": segment length, or an arc/sector's curved edge (not a full circle/ellipse: use perimeter). params={"segment": "seg_AB"}
                    - "radius": circle, circular arc or sector radius; an ellipse or elliptical arc/sector returns hradius and vradius. params={"circle": "circ"}
                    - "area": polygon, circle, ellipse or sector area (an open arc has none). params={"object": "tri_ABC"}
                    - "perimeter": polygon perimeter, circle/ellipse circumference, or sector boundary (two radii plus the arc). params={"object": "tri_ABC"}
                params: Query arguments as shown above. Call list_objects first to see valid IDs.
            Returns:
                JSON with query result or error.
            """
            if _last_sym is None:
                return json.dumps({"error": "No diagram rendered yet"})
            return dispatch_query(_last_sym, query_type, params or {})

        query_diagram.__doc__ = tagged_insertions(
            "solids", query_diagram.__doc__, QUERY_TOOL_SOLIDS_INSERTIONS, self.features
        )
        query_diagram = tool(query_diagram)

        llm = get_chat_model(model)
        return create_agent(llm, tools=[render_diagram, query_diagram], system_prompt=_BUILD_AGENT_INSTRUCTIONS)
