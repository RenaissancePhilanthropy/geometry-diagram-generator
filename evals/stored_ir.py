"""Load a record's stored ``diagram_ir`` for re-reading (regrade, structural checks, re-render).

Runs before ``resolve_angle_pairs`` kept its synthesized arm points stored a ``mark_angle_pair`` figure
whose marks point at ids no definition owns: a recompile dropped the marks, and the render pipeline
refused the figure outright. ``geometry_diagrams.ir.angle_pairs.restore_pair_points`` rebuilds those
points in memory (nothing on disk changes); a figure that is complete passes through untouched.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache

from geometry_diagrams.ir.to_sympy import SymTable, compile_defs
from geometry_diagrams.ir.angle_pairs import restore_pair_points
from geometry_diagrams.ir.ir import DiagramIR


def load_stored_diagram(diagram_ir: dict | DiagramIR) -> DiagramIR:
    diagram = diagram_ir if isinstance(diagram_ir, DiagramIR) else DiagramIR.model_validate(diagram_ir)
    return restore_pair_points(diagram)


_Compiler = Callable[[str], tuple[DiagramIR, SymTable]]
_active_compiler: ContextVar[_Compiler | None] = ContextVar("stored_ir_compiler", default=None)


@contextmanager
def compilation_cache(maxsize: int = 128):
    """Share read-only geometry across regrade checks and repeats within one run.

    Nested scopes reuse the caller's cache. Scenario checks, variable names and
    verdicts are always recomputed. Never retain a caller's mutable record.
    """
    if _active_compiler.get() is not None:
        yield
        return

    @lru_cache(maxsize=maxsize)
    def cached(key: str) -> tuple[DiagramIR, SymTable]:
        diagram = load_stored_diagram(json.loads(key))
        return diagram, compile_defs(diagram)

    token = _active_compiler.set(cached)
    try:
        yield
    finally:
        _active_compiler.reset(token)
        cached.cache_clear()


def compiled_diagram(diagram_ir: dict) -> tuple[DiagramIR, SymTable]:
    """Return a read-only diagram and symbol table for stored JSON."""
    compiler = _active_compiler.get()
    if compiler is not None:
        return compiler(json.dumps(diagram_ir, sort_keys=True, separators=(",", ":")))
    diagram = load_stored_diagram(diagram_ir)
    return diagram, compile_defs(diagram)
