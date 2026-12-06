"""
Eval Viewer — standalone server for browsing and re-rendering eval results.

Runs on port 8002. Serves:
  GET  /api/runs                           — list all eval runs
  GET  /api/runs/{run_id}                  — all records for a run (metadata)
  GET  /api/runs/{run_id}/records/{index}  — full record detail
  GET  /api/runs/{run_id}/svg/{index}      — serve the saved SVG file
  GET  /api/renderer-status               — check which renderers are available
  POST /api/compile-ir                     — compile IR → SVG (renderer: "svg" or "tikz")
  POST /api/compile-recipe                 — compile RecipeDSL → IR → SVG
  POST /api/render-tikz                    — render TikZ → SVG (requires Docker)

The SVG renderer works without Docker. The TikZ renderer requires the container
at localhost:8001.
"""

import os
import sys
from pathlib import Path

# Ensure project root is on sys.path when run as `python evals/eval_viewer.py`
_root = str(Path(__file__).resolve().parent.parent)
if _root not in sys.path:
    sys.path.insert(0, _root)

import json

import uvicorn
from dotenv import load_dotenv
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from geometry_diagrams.ir.errors import IRCompileError
from geometry_diagrams.ir.ir import DiagramIR
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.ir.checks import run_checks
from geometry_diagrams.ir.renderer import Renderer, SVGRenderer, TikZRenderer
from geometry_diagrams.recipe.dsl import RecipeDSL
from geometry_diagrams.recipe.lower import LoweringError, lower_to_ir
from geometry_diagrams.util.tikz_renderer import render_tikz

load_dotenv()

RESULTS_DIR = Path(__file__).resolve().parent / "results"


# ---------------------------------------------------------------------------
# JSONL loading — lazy, cached in memory
# ---------------------------------------------------------------------------

# run_id -> ((mtime_ns, size), records); a still-growing JSONL is re-read.
_run_cache: dict[str, tuple[tuple[int, int], list[dict]]] = {}


def _load_run(run_id: str) -> list[dict] | None:
    path = RESULTS_DIR / f"{run_id}.jsonl"
    try:
        st = path.stat()
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    cached = _run_cache.get(run_id)
    if cached is not None and cached[0] == key:
        return cached[1]
    records = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                # A partially written (truncated) line; skip it.
                continue
            if isinstance(rec, dict):
                records.append(rec)
    _run_cache[run_id] = (key, records)
    return records


def _run_summary(run_id: str, records: list[dict]) -> dict:
    strategies = sorted({r.get("strategy", "") for r in records})
    gate_counts: dict[str, int] = {}
    for r in records:
        g = r.get("gate_status", "fail")
        gate_counts[g] = gate_counts.get(g, 0) + 1
    return {
        "run_id": run_id,
        "record_count": len(records),
        "strategies": strategies,
        "gate_counts": gate_counts,
    }


def _record_metadata(record: dict) -> dict:
    """Strip large fields for list views."""
    return {
        k: v for k, v in record.items()
        if k not in ("tikz_code", "diagram_ir", "recipe_dsl", "recipe_metadata", "python_full_metadata")
    }


def _get_renderer(name: str) -> Renderer:
    if name == "tikz":
        return TikZRenderer()
    return SVGRenderer()


# ---------------------------------------------------------------------------
# Route handlers
# ---------------------------------------------------------------------------


async def list_runs(request: Request) -> JSONResponse:
    if not RESULTS_DIR.exists():
        return JSONResponse([])
    runs = []
    for path in sorted(RESULTS_DIR.glob("*.jsonl"), reverse=True):
        run_id = path.stem
        try:
            records = _load_run(run_id) or []
            runs.append(_run_summary(run_id, records))
        except Exception:
            continue
    return JSONResponse(runs)


async def get_run(request: Request) -> JSONResponse:
    run_id = request.path_params["run_id"]
    records = _load_run(run_id)
    if records is None:
        return JSONResponse({"error": "Run not found"}, status_code=404)
    return JSONResponse([_record_metadata(r) for r in records])


async def get_record(request: Request) -> JSONResponse:
    run_id = request.path_params["run_id"]
    index = int(request.path_params["index"])
    records = _load_run(run_id)
    if records is None:
        return JSONResponse({"error": "Run not found"}, status_code=404)
    if index < 0 or index >= len(records):
        return JSONResponse({"error": "Record index out of range"}, status_code=404)
    return JSONResponse(records[index])


def _resolve_svg_path(svg_path: str) -> Path | None:
    """Resolve a record's svg_path; only an existing file under RESULTS_DIR qualifies."""
    results_root = RESULTS_DIR.resolve()
    raw = Path(svg_path)
    candidates = (
        [raw]
        if raw.is_absolute()
        else [Path.cwd() / raw, results_root.parent.parent / raw]
    )
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(results_root)
        except (OSError, ValueError):
            continue
        if resolved.is_file():
            return resolved
    return None


async def get_svg(request: Request) -> Response:
    run_id = request.path_params["run_id"]
    index = int(request.path_params["index"])
    records = _load_run(run_id)
    if records is None:
        return JSONResponse({"error": "Run not found"}, status_code=404)
    if index < 0 or index >= len(records):
        return JSONResponse({"error": "Record index out of range"}, status_code=404)
    svg_path = records[index].get("svg_path")
    if not svg_path:
        return JSONResponse({"error": "No SVG for this record"}, status_code=404)
    full_path = _resolve_svg_path(str(svg_path))
    if full_path is None:
        return JSONResponse({"error": "SVG file not found on disk"}, status_code=404)
    svg_content = full_path.read_text()
    return Response(svg_content, media_type="image/svg+xml")


async def compile_ir(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    ir_data = body.get("diagram_ir")
    if ir_data is None:
        return JSONResponse({"error": "Missing diagram_ir field"}, status_code=400)

    # Validate IR
    try:
        from evals.stored_ir import load_stored_diagram
        diagram = load_stored_diagram(ir_data)   # a figure stored before the arm points were kept is repaired in memory
    except ValidationError as e:
        return JSONResponse(
            {"error": str(e), "stage": "validate"},
            status_code=422,
        )

    # Compile to SymPy
    try:
        sym = compile_defs(diagram)
    except IRCompileError as e:
        return JSONResponse(
            {"error": str(e), "stage": "compile", "def_id": e.def_id},
            status_code=400,
        )

    # Run checks
    try:
        check_results = run_checks(diagram.checks, sym)
    except Exception as e:
        return JSONResponse(
            {"error": f"{type(e).__name__}: {e}", "stage": "checks"},
            status_code=400,
        )

    # Render to SVG
    renderer_name = body.get("renderer", "svg")
    try:
        render_result = _get_renderer(renderer_name).render(diagram, sym)
    except Exception as e:
        return JSONResponse(
            {"error": str(e), "stage": "render"},
            status_code=400,
        )

    return JSONResponse({
        "tikz_code": render_result.intermediate,
        "svg": render_result.output,
        "checks": [r.model_dump(mode="json") for r in check_results],
        "renderer": renderer_name,
    })


async def compile_recipe(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    recipe_data = body.get("recipe_dsl")
    if recipe_data is None:
        return JSONResponse({"error": "Missing recipe_dsl field"}, status_code=400)

    # Validate RecipeDSL
    try:
        dsl = RecipeDSL.model_validate(recipe_data)
    except ValidationError as e:
        return JSONResponse(
            {"error": str(e), "stage": "validate"},
            status_code=422,
        )

    # Lower to IR
    try:
        diagram = lower_to_ir(dsl)
    except LoweringError as e:
        return JSONResponse(
            {"error": str(e), "stage": "lower"},
            status_code=400,
        )

    # Compile to SymPy
    try:
        sym = compile_defs(diagram)
    except IRCompileError as e:
        return JSONResponse(
            {"error": str(e), "stage": "compile", "def_id": e.def_id},
            status_code=400,
        )

    # Run checks
    try:
        check_results = run_checks(diagram.checks, sym)
    except Exception as e:
        return JSONResponse(
            {"error": f"{type(e).__name__}: {e}", "stage": "checks"},
            status_code=400,
        )

    # Render to SVG
    renderer_name = body.get("renderer", "svg")
    try:
        render_result = _get_renderer(renderer_name).render(diagram, sym)
    except Exception as e:
        return JSONResponse(
            {"error": str(e), "stage": "render"},
            status_code=400,
        )

    return JSONResponse({
        "diagram_ir": diagram.model_dump(mode="json"),
        "tikz_code": render_result.intermediate,
        "svg": render_result.output,
        "checks": [r.model_dump(mode="json") for r in check_results],
        "renderer": renderer_name,
    })


async def renderer_status(request: Request) -> JSONResponse:
    tikz_ok = TikZRenderer().check_health()
    return JSONResponse({"svg": True, "tikz": tikz_ok})


async def render_tikz_endpoint(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    tikz_code = body.get("tikz_code")
    if not tikz_code:
        return JSONResponse({"error": "Missing tikz_code field"}, status_code=400)

    try:
        svg = render_tikz(tikz_code)
    except RuntimeError as e:
        return JSONResponse(
            {"error": str(e), "stage": "render"},
            status_code=400,
        )

    return JSONResponse({"svg": svg})


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

routes = [
    Route("/api/runs", list_runs),
    Route("/api/runs/{run_id}", get_run),
    Route("/api/runs/{run_id}/records/{index:int}", get_record),
    Route("/api/runs/{run_id}/svg/{index:int}", get_svg),
    Route("/api/renderer-status", renderer_status),
    Route("/api/compile-ir", compile_ir, methods=["POST"]),
    Route("/api/compile-recipe", compile_recipe, methods=["POST"]),
    Route("/api/render-tikz", render_tikz_endpoint, methods=["POST"]),
]

if os.path.isdir("eval-viewer-ui/dist"):
    routes.append(Mount("/", app=StaticFiles(directory="eval-viewer-ui/dist", html=True)))

app = Starlette(routes=routes)


if __name__ == "__main__":
    uvicorn.run("evals.eval_viewer:app", host="127.0.0.1", port=8002, reload=True)
