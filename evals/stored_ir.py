"""Load a record's stored ``diagram_ir`` for re-reading (regrade, structural checks, re-render).

Runs before ``resolve_angle_pairs`` kept its synthesized arm points stored a ``mark_angle_pair`` figure
whose marks point at ids no definition owns: a recompile dropped the marks, and the render pipeline
refused the figure outright. ``geometry_diagrams.ir.angle_pairs.restore_pair_points`` rebuilds those
points in memory (nothing on disk changes); a figure that is complete passes through untouched.
"""
from __future__ import annotations

from geometry_diagrams.ir.angle_pairs import restore_pair_points
from geometry_diagrams.ir.ir import DiagramIR


def load_stored_diagram(diagram_ir: dict | DiagramIR) -> DiagramIR:
    diagram = diagram_ir if isinstance(diagram_ir, DiagramIR) else DiagramIR.model_validate(diagram_ir)
    return restore_pair_points(diagram)
