from __future__ import annotations

import logging
import math
import re
from typing import Any

import sympy as sp
import sympy.geometry as spg

from . import ir
from .derived import REGISTRY as DERIVED_REGISTRY, effective_diagram, lower_render
from .to_sympy import Arc, EllipticalArc, EllipticalSector, RotatedEllipse, Sector, SymTable
from .render_util import (
    COLOR_STYLE_KEYS,
    away_normal,
    bare_color_key,
    default_point_label,
    ordered_polygon_paints,
    parallel_chevron_flips,
    tikz_color,
    translate_style_colors,
    unused_style_warnings,
    TIKZ_STYLE_KEYS,
    TIKZ_KEY_NOTE,
    BOUNDS_PADDING,
    ARC_STMT_TYPES,
    arc_params,
    arc_text_glyph_layout,
    arc_text_glyphs,
    arc_text_is_layoutable,
    brace_quadratic_points,
    centroid_of_obj,
    circle_center_through,
    compute_bounds,
    drawn_object_ids,
    helpers_for_bounds,
    effective_canvas_bounds,
    elliptical_arc_params,
    elliptical_arc_text_glyph_layout,
    expand_bounds_for_geometry,
    ellipse_params,
    extract_coords,
    fmt_label_num,
    fmt_num,
    grid_span,
    label_segment_arc_anchor,
    segment_label_position,
    line_endpoints,
    line_label_endpoints,
    orient_angle,
    poly_verts,
    second_line_point,
    seg_endpoints,
    synthesize_helpers,
    sympy_to_float,
    tick_mark_arcs,
    tick_mark_elliptical_arcs,
    chevron_mark_strokes,
    tick_mark_segments,
    tick_values,
    resolve_mark_group_indices,
    SEG_CHEVRON_BACK,
    SEG_CHEVRON_SPACING,
    SEG_CHEVRON_TIP,
    SEG_CHEVRON_WING,
    SEG_TICK_HALF_LENGTH,
    SEG_TICK_SPACING,
    TIKZ_TEXT_EM,
    _TICK_COUNT_RE,
    _PARALLEL_COUNT_RE,
)

logger = logging.getLogger(__name__)

# Private aliases so internal callers keep working unchanged
_f = sympy_to_float
_fmt_num = fmt_num
_fmt_label_num = fmt_label_num
_compute_bounds = compute_bounds
_effective_canvas_bounds = effective_canvas_bounds
_expand_bounds_for_geometry = expand_bounds_for_geometry
_orient_angle = orient_angle
_second_line_point = second_line_point
_poly_verts = poly_verts
_seg_pts = seg_endpoints
_line_pts = line_endpoints
_circle_pts = circle_center_through
_tick_values = tick_values

_BOUNDS_PADDING = BOUNDS_PADDING
_TICK_HALF_LENGTH = 0.05


def ir_to_tikz(diagram: ir.DiagramIR, sym: SymTable, warnings: list[str] | None = None) -> str:
    """
    Compile a DiagramIR + resolved SymTable to a tkz-euclide TikZ body string.
    The returned string is intended to be placed inside a tikzpicture environment
    (the renderer wraps it automatically).
    """
    if diagram.canvas is not None and diagram.canvas.aspect is not None:
        raise ValueError(
            "canvas aspect is only supported by the SVG renderer; the TikZ renderer draws equal "
            "units on both axes -- use renderer='svg' or leave canvas.aspect unset"
        )
    # Everything below reads the effective view (authored + synthesized
    # definitions) with draws of lowering kinds (e.g. a prism) replaced by
    # ordinary operations; the caller's authored IR is left as it was.
    diagram = lower_render(effective_diagram(diagram), sym, warnings)

    # --- Phase 1: extract float coordinates for every Point in the symbol table ---
    coords = extract_coords(sym)

    # --- Phase 2: index DefStmts by id ---
    stmt_by_id: dict[str, Any] = {stmt.id: stmt for stmt in diagram.define}

    # --- Phase 3: synthesize helper points ---
    helpers = synthesize_helpers(diagram, sym, coords)

    # --- Phase 4: canvas / init ---
    lines: list[str] = []
    canvas = diagram.canvas  # may be None
    if canvas is not None:
        xmin, xmax, ymin, ymax = _effective_canvas_bounds(canvas)
        # Expand only when computed points fall outside the LLM's canvas bounds,
        # so derived geometry (e.g. polygon_exterior vertices) isn't clipped.
        for px, py in list(coords.values()) + list(
            helpers_for_bounds(helpers, drawn_object_ids(diagram)).values()
        ):
            if px < xmin:
                xmin = px - _BOUNDS_PADDING
            if px > xmax:
                xmax = px + _BOUNDS_PADDING
            if py < ymin:
                ymin = py - _BOUNDS_PADDING
            if py > ymax:
                ymax = py + _BOUNDS_PADDING
        xmin, xmax, ymin, ymax = _expand_bounds_for_geometry(
            xmin, xmax, ymin, ymax, sym, drawn_object_ids(diagram)
        )
    else:
        xmin, xmax, ymin, ymax = _compute_bounds(
            coords, helpers, sym, drawn_object_ids(diagram)
        )
    lines.append(
        f"\\tkzInit[xmin={_fmt_num(xmin)},xmax={_fmt_num(xmax)},"
        f"ymin={_fmt_num(ymin)},ymax={_fmt_num(ymax)}]"
    )
    if canvas is None or canvas.clip:
        lines.append("\\tkzClip")
    if canvas is not None and canvas.grid:
        lines.extend(_emit_grid(canvas, xmin, xmax, ymin, ymax))
    if canvas is not None and canvas.axes:
        lines.extend(_emit_axes(canvas, xmin, xmax, ymin, ymax))
    lines.append("")

    # --- Phase 5: emit \tkzDefPoint for all named points and helpers ---
    for pid, (x, y) in coords.items():
        lines.append(f"\\tkzDefPoint({x:.6g},{y:.6g}){{{pid}}}")
    for hid, (x, y) in helpers.items():
        lines.append(f"\\tkzDefPoint({x:.6g},{y:.6g}){{{hid}}}")
    lines.append("")

    # --- Phase 6: emit render ops ---
    # Sort by z-layer so fills are always behind outlines/marks, and labels always on top.
    _Z_ORDER = {
        "fill": 0,
        # ordered_polygon shares the draw layer so a stable sort keeps it at its
        # list position among draws/marks (strict painter order); it carries its
        # own fill, so it is never hoisted into the fill layer.
        "ordered_polygon": 1,
        "draw": 1, "mark_angles": 1, "mark_right_angles": 1, "mark_segments": 1,
        # mark_arcs MUST share mark_segments' z-value: sorted_ops is a STABLE
        # sort and the group precompute below derives first-encounter order
        # from it, so any other value would bunch all arc ops before/after
        # all segment ops and silently renumber existing diagrams' groups.
        "mark_arcs": 1,
        "draw_points": 2,
        "label_point": 3, "label_angle": 3, "label_segment": 3, "label_free_text": 3,
        "label_along_arc": 3,
    }
    sorted_ops = sorted(diagram.render, key=lambda op: _Z_ORDER.get(op.kind, 1))

    # Pre-compute group -> mark symbol for MarkSegments ops that lack an explicit style,
    # and group -> raw tick count for MarkArcs. A "tickN"/"parallelN" group name resolves
    # to N directly (matching to_svg.py); any other name falls back to first-encounter
    # order. MarkArcs shares MarkSegments' `group` namespace but reads the raw, uncapped
    # index (group_tick_counts) rather than group_marks — the 6-entry palette's slash
    # glyphs ("s", "s|", "s||") have no arc form, so an arc just draws N plain ticks.
    # MarkSegments.ticks / MarkArcs.ticks (an explicit count) bypasses this entirely —
    # resolved per-op in _emit_op.
    _MARK_SYMBOLS = ["|", "||", "|||", "s", "s|", "s||"]
    _styles = diagram.styles or {}
    # Color values are parsed once here: hex/rgb/hsv forms become names
    # \definecolor'd at the top of the body (before any use), named colors and
    # xcolor mixes pass through; unrecognized ones warn and pass through.
    tikz_styles = translate_style_colors(_styles, lambda v: tikz_color(v)[0], warnings)
    unused_style_warnings(_styles, diagram.render, warnings, TIKZ_STYLE_KEYS, TIKZ_KEY_NOTE)
    color_definitions = _tikz_color_definitions(_styles, diagram.render)
    seg_groups: list[str] = []
    for op in sorted_ops:
        if not isinstance(op, (ir.MarkSegments, ir.MarkArcs)):
            continue
        if (
            op.group and op.ticks is None
            and (op.style or op.group) not in _styles
        ):
            if op.group not in seg_groups:
                seg_groups.append(op.group)
    tick_groups = [g for g in seg_groups if not g.startswith("parallel")]
    parallel_groups = [g for g in seg_groups if g.startswith("parallel")]
    tick_group_indices = resolve_mark_group_indices(tick_groups, _TICK_COUNT_RE)
    parallel_group_indices = resolve_mark_group_indices(parallel_groups, _PARALLEL_COUNT_RE)
    group_marks: dict[str, str] = {
        g: _MARK_SYMBOLS[min(idx, len(_MARK_SYMBOLS)) - 1] for g, idx in tick_group_indices.items()
    }
    # raw, UNCAPPED index per group — what MarkArcs reads.
    group_tick_counts: dict[str, int] = {**tick_group_indices, **parallel_group_indices}

    # Parallel chevrons in one group all point the same way (see
    # parallel_chevron_flips); the flipped segment's endpoints are swapped when drawn.
    chevron_flips = parallel_chevron_flips(
        sorted_ops, stmt_by_id, lambda pid: (_f(sym[pid].x), _f(sym[pid].y))
    )

    for op in sorted_ops:
        chunk = _emit_op(
            op, sym, stmt_by_id, helpers, tikz_styles, group_marks,
            group_tick_counts=group_tick_counts, warnings=warnings,
            chevron_flips=chevron_flips,
        )
        lines.extend(chunk)

    return "\n".join(color_definitions + lines)


def _tikz_color_definitions(styles: dict, render_ops: list) -> list[str]:
    """The ``\\definecolor`` lines for every hex/rgb/hsv color the picture
    uses -- in a style's color keys or as a render op's bare style -- each
    once, in first-appearance order. Names derive from the RGB value, so two
    spellings of one color share one definition."""
    specs: list[str] = [
        v for style in styles.values() for k in COLOR_STYLE_KEYS
        if isinstance(v := style.get(k), str)
    ]
    for op in render_ops:
        if isinstance(op, ir.OrderedPolygon):
            specs.extend([op.fill, op.stroke])
            continue
        for key in (getattr(op, "style", None), getattr(op, "group", None)):
            if isinstance(key, str) and key not in styles and bare_color_key(key):
                specs.append(key)
    out: list[str] = []
    for spec in specs:
        definition = tikz_color(spec)[1]
        if definition is not None and definition not in out:
            out.append(definition)
    return out


# ---------------------------------------------------------------------------
# Render op emitters
# ---------------------------------------------------------------------------

def _obj_to_tikz_path(
    obj_id: str,
    sym: SymTable,
    stmt_by_id: dict,
    helpers: dict,
) -> str | None:
    """Return a TikZ path fragment for a shape, for use in even-odd compound fills.

    Returns None for unsupported shape types (e.g. lines).
    """
    sym_obj = sym.get(obj_id)
    if sym_obj is None:
        return None
    if isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
        verts = _poly_verts(obj_id, stmt_by_id)
        pts = " -- ".join(
            f"({fmt_num(_f(sym[v].x))},{fmt_num(_f(sym[v].y))})" for v in verts
        )
        return f"{pts} -- cycle"
    if isinstance(sym_obj, spg.Circle):
        cx = fmt_num(_f(sym_obj.center.x))
        cy = fmt_num(_f(sym_obj.center.y))
        r = fmt_num(_f(sym_obj.radius))
        return f"({cx},{cy}) circle[radius={r}]"
    if isinstance(sym_obj, spg.Ellipse):
        cx, cy, a, b = ellipse_params(obj_id, sym)
        return (
            f"({fmt_num(cx)},{fmt_num(cy)}) "
            f"ellipse[x radius={fmt_num(a)},y radius={fmt_num(b)}]"
        )
    if isinstance(sym_obj, RotatedEllipse):
        # The inline rotate option turns the ellipse about its own center.
        cx, cy, a, b = ellipse_params(obj_id, sym)
        return (
            f"({fmt_num(cx)},{fmt_num(cy)}) "
            f"ellipse[x radius={fmt_num(a)},y radius={fmt_num(b)},rotate={fmt_num(sym_obj.rotation_deg)}]"
        )
    if isinstance(sym_obj, Sector):
        cx, cy, r, start_deg, end_deg, sx, sy = arc_params(obj_id, sym)
        return (
            f"({fmt_num(cx)},{fmt_num(cy)}) -- "
            f"({fmt_num(sx)},{fmt_num(sy)}) "
            f"arc[start angle={fmt_num(start_deg)},"
            f"end angle={fmt_num(end_deg)},radius={fmt_num(r)}] -- cycle"
        )
    if isinstance(sym_obj, EllipticalSector):
        cx, cy, hr, vr, start_deg, end_deg, sx, sy = elliptical_arc_params(obj_id, sym)
        return (
            f"({fmt_num(cx)},{fmt_num(cy)}) -- "
            f"({fmt_num(sx)},{fmt_num(sy)}) "
            f"arc[start angle={fmt_num(start_deg)},"
            f"end angle={fmt_num(end_deg)},x radius={fmt_num(hr)},y radius={fmt_num(vr)}] -- cycle"
        )
    return None


def _rotate_around(ell: RotatedEllipse, cx: float, cy: float) -> str:
    """The TikZ option turning a tilted ellipse about its center (TikZ draws
    equal units only, so a plain rotation is exact)."""
    return f"rotate around={{{fmt_num(ell.rotation_deg)}:({fmt_num(cx)},{fmt_num(cy)})}}"


# Characters the renderer's fonts do not have: the bundled text font lacks lowercase Greek, the arrows,
# the angle sign and the congruence sign, and Computer Modern math (cmmi) lacks every Greek letter as a
# literal Unicode character, so each of them needs its LaTeX command (the SVG renderer reads them directly).
_GREEK_LOWER = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ζ": "zeta", "η": "eta",
    "θ": "theta", "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi",
    "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau", "υ": "upsilon", "φ": "phi", "χ": "chi",
    "ψ": "psi", "ω": "omega", "ϑ": "vartheta", "ϕ": "varphi", "ϵ": "varepsilon",
}
_GREEK_UPPER = {
    "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi", "Π": "Pi", "Σ": "Sigma",
    "Φ": "Phi", "Ψ": "Psi", "Ω": "Omega",
}
_MATH_SYMBOLS = {
    "∠": "angle", "→": "rightarrow", "←": "leftarrow", "↔": "leftrightarrow", "⇒": "Rightarrow",
    "≅": "cong", "∼": "sim", "∝": "propto", "∈": "in", "∉": "notin", "∪": "cup", "∩": "cap",
    "⊂": "subset", "⊆": "subseteq", "∅": "emptyset", "∴": "therefore", "∵": "because",
}


def _command_map(*tables: dict) -> dict[str, str]:
    return {ch: name for table in tables for ch, name in table.items()}


def _to_latex(text: str) -> str:
    """Convert Unicode math symbols to LaTeX equivalents for use inside $...$."""
    text = re.sub(r'√([^√\s]*)', lambda m: f'\\sqrt{{{m.group(1)}}}' if m.group(1) else '\\sqrt{}', text)
    text = text.replace('°', r'^\circ')
    for ch, name in _command_map(_GREEK_LOWER, _GREEK_UPPER, _MATH_SYMBOLS).items():
        text = text.replace(ch, f"\\{name}{{}}")
    return text


def _text_mode_symbols(text: str) -> str:
    """Plain-text label: the characters the text font lacks become inline math (``θ`` is ``$\\theta$``);
    uppercase Greek stays as typed, the font has it."""
    for ch, name in _command_map(_GREEK_LOWER, _MATH_SYMBOLS).items():
        text = text.replace(ch, f"${{\\{name}}}$")
    return text


_TEX_SPECIALS = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_",
    "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
}


def _escape_text_label(text: str) -> str:
    """Escape TeX special characters in a plain-text node label. Text holding
    ``$`` or a backslash is already LaTeX and is returned unchanged."""
    if "$" in text or "\\" in text:
        return text
    return _text_mode_symbols("".join(_TEX_SPECIALS.get(ch, ch) for ch in text))


def _emit_op(
    op: Any,
    sym: SymTable,
    stmt_by_id: dict[str, Any],
    helpers: dict[str, tuple[float, float]],
    styles: dict[str, dict],
    group_marks: dict[str, str] | None = None,
    group_tick_counts: dict[str, int] | None = None,
    warnings: list[str] | None = None,
    chevron_flips: set[tuple[str, str]] | None = None,
) -> list[str]:
    out: list[str] = []
    match op:
        case ir.Draw(obj=obj_id, add=add, style=style):
            if obj_id not in sym:
                msg = f"Skipping render op Draw for undefined object '{obj_id}'"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            sym_obj = sym[obj_id]
            sopts = _style_str(style, styles)
            if isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
                verts = _poly_verts(obj_id, stmt_by_id)
                out.append(f"\\tkzDrawPolygon{sopts}({','.join(verts)})")
            elif isinstance(sym_obj, list):
                verts = _poly_verts(obj_id, stmt_by_id)
                style_inner = sopts[1:-1] if sopts else ""  # strip surrounding []
                style_str = f"[{style_inner}]" if style_inner else ""
                path = " -- ".join(f"({v})" for v in verts)  # tkz-euclide resolves point names directly
                out.append(f"\\draw{style_str} {path};")
            elif isinstance(sym_obj, spg.Segment):
                a, b = _seg_pts(obj_id, stmt_by_id)
                out.append(f"\\tkzDrawSegment{sopts}({a},{b})")
            elif isinstance(sym_obj, spg.Line):
                p1, p2 = _line_pts(obj_id, stmt_by_id, helpers)
                if add:
                    add_opt = f"add={add[0]} and {add[1]}"
                elif _clips_to_own_extent(style, styles):
                    add_opt = "add=0 and 0"
                else:
                    add_opt = "add=20 and 20"
                opts = _merge_opts(add_opt, sopts)
                out.append(f"\\tkzDrawLine[{opts}]({p1},{p2})")
            elif isinstance(sym_obj, spg.Ray):
                stmt = stmt_by_id[obj_id]
                add_opt = "add=0 and 0" if _clips_to_own_extent(style, styles) else "add=0 and 1"
                out.append(f"\\tkzDrawLine[{add_opt}{sopts}]({stmt.a},{stmt.b})")
            elif isinstance(sym_obj, spg.Circle):
                center, through = _circle_pts(obj_id, stmt_by_id, helpers)
                out.append(f"\\tkzDrawCircle{sopts}({center},{through})")
            elif isinstance(sym_obj, RotatedEllipse):
                cx, cy, a, b = ellipse_params(obj_id, sym)
                style_inner = sopts[1:-1] if sopts else ""  # strip surrounding []
                opts = ",".join(o for o in (style_inner, _rotate_around(sym_obj, cx, cy)) if o)
                out.append(
                    f"\\draw[{opts}] ({fmt_num(cx)},{fmt_num(cy)}) ellipse "
                    f"({fmt_num(a)} and {fmt_num(b)});"
                )
            elif isinstance(sym_obj, spg.Ellipse):
                cx, cy, a, b = ellipse_params(obj_id, sym)
                style_inner = sopts[1:-1] if sopts else ""  # strip surrounding []
                style_str = f"[{style_inner}]" if style_inner else ""
                out.append(
                    f"\\draw{style_str} ({fmt_num(cx)},{fmt_num(cy)}) ellipse "
                    f"({fmt_num(a)} and {fmt_num(b)});"
                )
            elif isinstance(sym_obj, Arc):
                cx, cy, r, start_deg, end_deg, sx, sy = arc_params(obj_id, sym)
                style_inner = sopts[1:-1] if sopts else ""  # strip surrounding []
                style_str = f"[{style_inner}]" if style_inner else ""
                out.append(
                    f"\\draw{style_str} ({fmt_num(sx)},{fmt_num(sy)}) "
                    f"arc[start angle={fmt_num(start_deg)},"
                    f"end angle={fmt_num(end_deg)},radius={fmt_num(r)}];"
                )
            elif isinstance(sym_obj, Sector):
                cx, cy, r, start_deg, end_deg, sx, sy = arc_params(obj_id, sym)
                style_inner = sopts[1:-1] if sopts else ""  # strip surrounding []
                style_str = f"[{style_inner}]" if style_inner else ""
                out.append(
                    f"\\draw{style_str} "
                    f"({fmt_num(cx)},{fmt_num(cy)}) -- "
                    f"({fmt_num(sx)},{fmt_num(sy)}) "
                    f"arc[start angle={fmt_num(start_deg)},"
                    f"end angle={fmt_num(end_deg)},radius={fmt_num(r)}] -- cycle;"
                )
            elif isinstance(sym_obj, EllipticalArc):
                cx, cy, hr, vr, start_deg, end_deg, sx, sy = elliptical_arc_params(obj_id, sym)
                style_inner = sopts[1:-1] if sopts else ""  # strip surrounding []
                style_str = f"[{style_inner}]" if style_inner else ""
                out.append(
                    f"\\draw{style_str} ({fmt_num(sx)},{fmt_num(sy)}) "
                    f"arc[start angle={fmt_num(start_deg)},"
                    f"end angle={fmt_num(end_deg)},x radius={fmt_num(hr)},y radius={fmt_num(vr)}];"
                )
            elif isinstance(sym_obj, EllipticalSector):
                cx, cy, hr, vr, start_deg, end_deg, sx, sy = elliptical_arc_params(obj_id, sym)
                style_inner = sopts[1:-1] if sopts else ""  # strip surrounding []
                style_str = f"[{style_inner}]" if style_inner else ""
                out.append(
                    f"\\draw{style_str} "
                    f"({fmt_num(cx)},{fmt_num(cy)}) -- "
                    f"({fmt_num(sx)},{fmt_num(sy)}) "
                    f"arc[start angle={fmt_num(start_deg)},"
                    f"end angle={fmt_num(end_deg)},x radius={fmt_num(hr)},y radius={fmt_num(vr)}] -- cycle;"
                )
            else:
                out.append(f"% Draw: unhandled type {type(sym_obj).__name__} for {obj_id!r}")

        case ir.DrawPoints(points=points, style=style):
            sopts = _style_str(style, styles)
            out.append(f"\\tkzDrawPoints{sopts}({','.join(points)})")

        case ir.OrderedPolygon(points=point_ids, stroke_width=stroke_width):
            missing = [v for v in point_ids if v not in sym and v not in helpers]
            if missing:
                msg = f"Skipping OrderedPolygon: undefined point '{missing[0]}'"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            fill_paint, stroke_paint = ordered_polygon_paints(op, lambda v: tikz_color(v)[0], warnings)
            coords = " -- ".join(
                f"({fmt_num(_f(sym[v].x))},{fmt_num(_f(sym[v].y))})" if v in sym
                else f"({fmt_num(helpers[v][0])},{fmt_num(helpers[v][1])})"
                for v in point_ids
            )
            out.append(f"\\filldraw[{_ordered_polygon_options(fill_paint, stroke_paint, stroke_width)}] {coords} -- cycle;")

        case ir.Fill(obj=obj_id, holes=holes, opacity=opacity, style=style):
            if obj_id not in sym:
                msg = f"Skipping render op Fill for undefined object '{obj_id}'"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            sym_obj = sym[obj_id]
            if style and style in styles:
                fill_opts = _style_str(style, styles)
                style_inner = fill_opts[1:-1] if fill_opts else f"fill=blue!20,opacity={opacity}"
            elif bare_color_key(style):
                # A bare color as the fill's style, honored as SVG honors it.
                style_inner = f"fill={tikz_color(style)[0]},opacity={opacity}"  # type: ignore[arg-type]
                fill_opts = f"[{style_inner}]"
            else:
                style_inner = f"fill=blue!20,opacity={opacity}"
                fill_opts = f"[{style_inner}]"

            if holes:
                # Even-odd compound fill using raw \fill[even odd rule].
                outer_path = _obj_to_tikz_path(obj_id, sym, stmt_by_id, helpers)
                if outer_path is None:
                    msg = f"Fill with holes: unsupported outer shape type for '{obj_id}'"
                    logger.warning(msg)
                    if warnings is not None:
                        warnings.append(msg)
                    return out
                path_parts = [outer_path]
                for hole_id in holes:
                    if hole_id not in sym:
                        msg = f"Fill hole '{hole_id}' is undefined; skipping hole"
                        logger.warning(msg)
                        if warnings is not None:
                            warnings.append(msg)
                        continue
                    hole_path = _obj_to_tikz_path(hole_id, sym, stmt_by_id, helpers)
                    if hole_path is None:
                        msg = f"Fill hole '{hole_id}' has unsupported shape type; skipping"
                        logger.warning(msg)
                        if warnings is not None:
                            warnings.append(msg)
                        continue
                    path_parts.append(hole_path)
                out.append(f"\\fill[{style_inner},even odd rule] {' '.join(path_parts)};")
            elif isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
                verts = _poly_verts(obj_id, stmt_by_id)
                out.append(f"\\tkzFillPolygon{fill_opts}({','.join(verts)})")
            elif isinstance(sym_obj, list):
                msg = f"Skipping Fill for '{obj_id}': an open polyline has no interior to fill"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
            elif isinstance(sym_obj, spg.Circle):
                center, through = _circle_pts(obj_id, stmt_by_id, helpers)
                out.append(f"\\tkzFillCircle{fill_opts}({center},{through})")
            elif isinstance(sym_obj, RotatedEllipse):
                cx, cy, a, b = ellipse_params(obj_id, sym)
                opts = ",".join(o for o in (style_inner, _rotate_around(sym_obj, cx, cy)) if o)
                out.append(
                    f"\\fill[{opts}] ({fmt_num(cx)},{fmt_num(cy)}) ellipse "
                    f"({fmt_num(a)} and {fmt_num(b)});"
                )
            elif isinstance(sym_obj, spg.Ellipse):
                cx, cy, a, b = ellipse_params(obj_id, sym)
                out.append(
                    f"\\fill[{style_inner}] ({fmt_num(cx)},{fmt_num(cy)}) ellipse "
                    f"({fmt_num(a)} and {fmt_num(b)});"
                )
            elif isinstance(sym_obj, Sector):
                cx, cy, r, start_deg, end_deg, sx, sy = arc_params(obj_id, sym)
                out.append(
                    f"\\fill[{style_inner}] "
                    f"({fmt_num(cx)},{fmt_num(cy)}) -- "
                    f"({fmt_num(sx)},{fmt_num(sy)}) "
                    f"arc[start angle={fmt_num(start_deg)},"
                    f"end angle={fmt_num(end_deg)},radius={fmt_num(r)}] -- cycle;"
                )
            elif isinstance(sym_obj, EllipticalSector):
                cx, cy, hr, vr, start_deg, end_deg, sx, sy = elliptical_arc_params(obj_id, sym)
                out.append(
                    f"\\fill[{style_inner}] "
                    f"({fmt_num(cx)},{fmt_num(cy)}) -- "
                    f"({fmt_num(sx)},{fmt_num(sy)}) "
                    f"arc[start angle={fmt_num(start_deg)},"
                    f"end angle={fmt_num(end_deg)},x radius={fmt_num(hr)},y radius={fmt_num(vr)}] -- cycle;"
                )

        case ir.MarkRightAngles(angles=angles, style=style):
            sopts = _style_str(style, styles)
            for angle in angles:
                if any(pid not in sym for pid in (angle.a, angle.o, angle.b)):
                    missing = [pid for pid in (angle.a, angle.o, angle.b) if pid not in sym]
                    msg = f"Skipping render op MarkRightAngles for undefined object(s) {missing!r}"
                    logger.warning(msg)
                    if warnings is not None:
                        warnings.append(msg)
                    continue
                out.append(f"\\tkzMarkRightAngle{sopts}({angle.a},{angle.o},{angle.b})")

        case ir.MarkAngles(angles=angles, group=group, which=which, style=style):
            sopts = _style_str(style or group, styles)
            # Map numeric groups to tkz-euclide arc options for visual differentiation.
            # group "1" → 1 arc (default), "2" → arc=ll, "3" → arc=lll
            # group "4"+ → color cycle for further differentiation
            _ARC_OPTS = {"2": "arc=ll", "3": "arc=lll"}
            _COLOR_CYCLE = ["blue", "red", "teal", "purple", "orange"]
            if not sopts and group:
                g = str(group)
                if g in _ARC_OPTS:
                    sopts = f"[{_ARC_OPTS[g]}]"
                else:
                    try:
                        idx = (int(g) - 4) % len(_COLOR_CYCLE)
                        sopts = f"[color={_COLOR_CYCLE[idx]}]"
                    except (ValueError, TypeError):
                        pass
            for angle in angles:
                if any(pid not in sym for pid in (angle.a, angle.o, angle.b)):
                    missing = [pid for pid in (angle.a, angle.o, angle.b) if pid not in sym]
                    msg = f"Skipping render op MarkAngles for undefined object(s) {missing!r}"
                    logger.warning(msg)
                    if warnings is not None:
                        warnings.append(msg)
                    continue
                a, o, b = _orient_angle(angle.a, angle.o, angle.b, sym, which)
                merged = _merge_opts("size=0.5", sopts)
                out.append(f"\\tkzMarkAngle[{merged}]({a},{o},{b})")

        case ir.MarkSegments(segs=segs, group=group, style=style, ticks=ticks):
            mark_key = style or group
            if ticks is not None:
                # Explicit count: draw raw perpendicular strokes directly —
                # tkz-euclide's `\tkzMarkSegment` mark= option only has fixed
                # entries up to 3 ticks, so it can't express an arbitrary count.
                draw_opts = _style_str(mark_key, styles)
            elif group and group.startswith("parallel"):
                # tkz-euclide has no chevron mark (`>` silently draws nothing),
                # so chevrons are raw strokes like the explicit-ticks path.
                draw_opts = _style_str(mark_key, styles)
            elif mark_key and mark_key in styles:
                sopts = _style_str(mark_key, styles)
            elif group and group_marks and group in group_marks:
                sopts = f"[mark={group_marks[group]}]"
            else:
                sopts = "[mark=|]"
            for seg_id in segs:
                if seg_id not in stmt_by_id:
                    msg = f"Skipping render op MarkSegments for undefined object '{seg_id}'"
                    logger.warning(msg)
                    if warnings is not None:
                        warnings.append(msg)
                    continue
                a, b = _seg_pts(seg_id, stmt_by_id)
                if ticks is not None:
                    a_xy = (_f(sym[a].x), _f(sym[a].y))
                    b_xy = (_f(sym[b].x), _f(sym[b].y))
                    for (x1, y1), (x2, y2) in tick_mark_segments(
                        a_xy, b_xy, ticks, SEG_TICK_HALF_LENGTH, SEG_TICK_SPACING
                    ):
                        out.append(
                            f"\\draw{draw_opts} ({_fmt_num(x1)},{_fmt_num(y1)}) -- "
                            f"({_fmt_num(x2)},{_fmt_num(y2)});"
                        )
                elif group and group.startswith("parallel"):
                    if chevron_flips and (group, seg_id) in chevron_flips:
                        a, b = b, a
                    a_xy = (_f(sym[a].x), _f(sym[a].y))
                    b_xy = (_f(sym[b].x), _f(sym[b].y))
                    # Raw strokes, so any count (no cap), as in the SVG renderer.
                    n = (group_tick_counts or {}).get(group, 1)
                    for (x1, y1), (x2, y2) in chevron_mark_strokes(
                        a_xy, b_xy, n, SEG_CHEVRON_TIP, SEG_CHEVRON_BACK,
                        SEG_CHEVRON_WING, SEG_CHEVRON_SPACING,
                    ):
                        out.append(
                            f"\\draw{draw_opts} ({_fmt_num(x1)},{_fmt_num(y1)}) -- "
                            f"({_fmt_num(x2)},{_fmt_num(y2)});"
                        )
                else:
                    out.append(f"\\tkzMarkSegment{sopts}({a},{b})")

        case ir.MarkArcs(arcs=arcs, group=group, style=style, ticks=ticks):
            # Always raw \draw strokes, regardless of where the count came
            # from: \tkzMarkSegment needs two NAMED tkz points, and arcs are
            # emitted as raw `\draw ... arc[...]` with no \tkzDefPoint behind
            # them. There is no group-vs-explicit split here, unlike
            # MarkSegments.
            draw_opts = _style_str(style or group, styles)
            for arc_id in arcs:
                if arc_id not in stmt_by_id:
                    msg = f"Skipping render op MarkArcs for undefined object '{arc_id}'"
                    logger.warning(msg)
                    if warnings is not None:
                        warnings.append(msg)
                    continue
                if not isinstance(stmt_by_id[arc_id], ARC_STMT_TYPES):
                    msg = f"Skipping render op MarkArcs: '{arc_id}' is not an arc/sector"
                    logger.warning(msg)
                    if warnings is not None:
                        warnings.append(msg)
                    continue
                n = ticks if ticks is not None else (group_tick_counts or {}).get(group, 1)
                if isinstance(sym[arc_id], (EllipticalArc, EllipticalSector)):
                    ecx, ecy, hr, vr, s_deg, e_deg, _sx, _sy = elliptical_arc_params(arc_id, sym)
                    strokes = tick_mark_elliptical_arcs(
                        ecx, ecy, hr, vr, s_deg, e_deg, n, SEG_TICK_HALF_LENGTH, SEG_TICK_SPACING
                    )
                else:
                    cx, cy, r, s_deg, e_deg, _sx, _sy = arc_params(arc_id, sym)
                    strokes = tick_mark_arcs(
                        cx, cy, r, s_deg, e_deg, n, SEG_TICK_HALF_LENGTH, SEG_TICK_SPACING
                    )
                for (x1, y1), (x2, y2) in strokes:
                    out.append(
                        f"\\draw{draw_opts} ({_fmt_num(x1)},{_fmt_num(y1)}) -- "
                        f"({_fmt_num(x2)},{_fmt_num(y2)});"
                    )

        case ir.LabelPoint(p=p, text=text, pos=pos, style=style, show_coords=show_coords):
            if p not in sym:
                msg = f"Skipping render op LabelPoint for undefined object '{p}'"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            label = text if text is not None else default_point_label(p, prime="'", double_prime="''")
            if show_coords and isinstance(sym.get(p), spg.Point):
                pt_obj = sym[p]
                _cx: Any = pt_obj.x
                _cy: Any = pt_obj.y
                label = label + _tikz_fmt_coord_pair(float(_cx.evalf()), float(_cy.evalf()))
            pos_str = f"[{pos}]" if pos and pos != "auto" else ""
            out.append(f"\\tkzLabelPoint{pos_str}({p}){{${_to_latex(label)}$}}")

        case ir.LabelAngle(angle=angle, text=text, pos=pos, style=style, which=label_which):
            if any(pid not in sym for pid in (angle.a, angle.o, angle.b)):
                missing = [pid for pid in (angle.a, angle.o, angle.b) if pid not in sym]
                msg = f"Skipping render op LabelAngle for undefined object(s) {missing!r}"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            opts_parts = []
            if pos is not None:
                opts_parts.append(f"pos={pos}")
            color_opts = _style_str(style, styles)
            if color_opts:
                opts_parts.append(color_opts.strip("[]"))
            sopts = f"[{','.join(opts_parts)}]" if opts_parts else ""
            a, o, b = _orient_angle(angle.a, angle.o, angle.b, sym, label_which)
            out.append(f"\\tkzLabelAngle{sopts}({a},{o},{b}){{${_to_latex(text)}$}}")

        case ir.LabelSegment(seg=seg_id, text=text, pos=pos, direction=direction, style=style):
            if seg_id not in stmt_by_id:
                msg = f"Skipping render op LabelSegment for undefined object '{seg_id}'"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            pos = segment_label_position(seg_id, pos, warnings)
            arc_anchor = label_segment_arc_anchor(seg_id, stmt_by_id, sym, pos)
            if arc_anchor is not None:
                # Arcs/sectors (circular or elliptical) are drawn as plain
                # \draw ... arc[...] (raw coordinates), not tkz-euclide named
                # points, so \tkzLabelSegment doesn't apply — place a \node
                # directly, offset radially outward from the curve's own
                # anchor point at `pos`. The offset scales with the curve's
                # local size since raw TikZ coordinates are in the diagram's
                # own geometry units, which vary in scale across diagrams
                # (unlike the SVG backend's fixed pixel canvas).
                cx, cy, px, py, r = arc_anchor
                dx, dy = px - cx, py - cy
                mag = math.hypot(dx, dy) or 1
                offset = max(0.3, r * 0.15)
                lx = px + (dx / mag) * offset
                ly = py + (dy / mag) * offset
                out.append(f"\\node at ({fmt_num(lx)},{fmt_num(ly)}) {{${_to_latex(text)}$}};")
                return out
            endpoints = line_label_endpoints(seg_id, stmt_by_id, {})
            if endpoints is None:
                msg = f"Skipping render op LabelSegment: '{seg_id}' is not a labelable segment/ray/line/arc/sector"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            a, b = endpoints
            opts = [f"pos={pos}"] if pos is not None else []
            anchor = _away_label_anchor(seg_id, a, b, sym)
            if anchor is not None:
                opts.append(anchor)
            elif direction != "auto":
                opts.append(direction)
            sopts = f"[{','.join(opts)}]" if opts else ""
            out.append(f"\\tkzLabelSegment{sopts}({a},{b}){{${_to_latex(text)}$}}")

        case ir.LabelFreeText(text=text, at=at, centroid_of=cof):
            if at is not None:
                x, y = float(at[0]), float(at[1])
            else:
                obj = sym.get(cof)
                if obj is None:
                    msg = f"Skipping LabelFreeText: centroid_of '{cof}' not in sym"
                    logger.warning(msg)
                    if warnings is not None:
                        warnings.append(msg)
                    return out
                x, y = centroid_of_obj(obj)
            out.append(f"\\node at ({fmt_num(x)},{fmt_num(y)}) {{{_escape_text_label(text)}}};")

        case ir.LabelAlongArc(arc=arc_id, text=text, side=side, pos=pos, flip=flip, style=style):
            if arc_id not in stmt_by_id:
                msg = f"Skipping render op LabelAlongArc for undefined object '{arc_id}'"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            if not isinstance(stmt_by_id[arc_id], ARC_STMT_TYPES):
                msg = f"Skipping render op LabelAlongArc: '{arc_id}' is not an arc/sector"
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                return out
            color_opt = _style_str(style, styles).strip("[]")
            if not arc_text_is_layoutable(text):
                # Same gate as to_svg.py, so the two backends curve exactly
                # the same set of strings. Falls back to LabelSegment's arc-
                # branch placement: a single \node, offset radially, scaled
                # by r since raw TikZ coordinates are in the diagram's own
                # geometry units.
                msg = (
                    f"LabelAlongArc: {text!r} cannot be laid out per glyph; "
                    "placing a single node at the arc anchor"
                )
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                acx, acy, apx, apy, ar = label_segment_arc_anchor(arc_id, stmt_by_id, sym, pos)
                dx, dy = apx - acx, apy - acy
                mag = math.hypot(dx, dy) or 1
                sgn = 1.0 if side == "outside" else -1.0
                off = max(0.3, ar * 0.15) * sgn
                lx = apx + (dx / mag) * off
                ly = apy + (dy / mag) * off
                out.append(f"\\node at ({fmt_num(lx)},{fmt_num(ly)}) {{${_to_latex(text)}$}};")
                return out
            glyphs = arc_text_glyphs(text, TIKZ_TEXT_EM)
            advances = [adv for _, adv in glyphs]
            if isinstance(sym[arc_id], (EllipticalArc, EllipticalSector)):
                ecx, ecy, hr, vr, s_deg, e_deg, _sx, _sy = elliptical_arc_params(arc_id, sym)
                layout = elliptical_arc_text_glyph_layout(
                    ecx, ecy, hr, vr, s_deg, e_deg, advances,
                    pos=pos, offset=max(0.18, min(hr, vr) * 0.09), side=side, flip=flip,
                )
            else:
                cx, cy, r, s_deg, e_deg, _sx, _sy = arc_params(arc_id, sym)
                layout = arc_text_glyph_layout(
                    cx, cy, r, s_deg, e_deg, advances,
                    pos=pos, offset=max(0.18, r * 0.09), side=side, flip=flip,
                )
            for (ch, _adv), (x, y, rot) in zip(glyphs, layout):
                if not ch.strip():
                    continue
                # rot is a math-CCW geometry angle and TikZ's y is NOT
                # flipped, so it is used as-is — the opposite of to_svg.py,
                # which must negate it. `rotate=` is core PGF: no
                # \usetikzlibrary, no decorations.text, no preamble change.
                opts = f"rotate={fmt_num(rot)}" + (f",{color_opt}" if color_opt else "")
                out.append(
                    f"\\node[{opts}] at ({fmt_num(x)},{fmt_num(y)}) "
                    f"{{${_to_latex(ch)}$}};"
                )

        case ir.DrawBrace(p1=p1, p2=p2, direction=direction, label=label, style=style, width=width):
            pts = brace_quadratic_points(
                (float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1])), direction,
                width=width,
            )
            coords = " ".join(
                f"({fmt_num(x)},{fmt_num(y)})"
                for x, y in (pts["start"], pts["near1"], pts["tip"], pts["near2"], pts["end"])
            )
            sopts = _style_str(style, styles)
            out.append(f"\\draw{sopts} plot[smooth, tension=0.7] coordinates {{{coords}}};")
            if label:
                tx, ty = pts["tip"]
                out.append(f"\\node at ({fmt_num(tx)},{fmt_num(ty)}) {{{_escape_text_label(label)}}};")

    return out


# ---------------------------------------------------------------------------
# Style helpers (TikZ-specific)
# ---------------------------------------------------------------------------

def _away_label_anchor(seg_id: str, a: str, b: str, sym: SymTable) -> str | None:
    """TikZ placement option (``left``, ``below right``, ...) for a label on a
    segment a registered kind names a point to avoid for (the registry's
    ``label_away_from`` hook; e.g. a segment joining two corners of one
    prism): the label rule of the SVG renderer (the side away from that
    point, e.g. the prism's projected center), as a node anchor. A diagonal
    option puts the whole node in the quadrant of the away normal, a straight
    one is used only for an axis-aligned normal; in both cases the node lies
    wholly on the away side of the segment's line. None for any other segment
    (unchanged output) and when the point is on the segment's line."""
    center = DERIVED_REGISTRY.label_away_from(sym, seg_id)
    if center is None:
        return None
    pa = (_f(sym[a].x), _f(sym[a].y))
    pb = (_f(sym[b].x), _f(sym[b].y))
    away = away_normal(pa, pb, center)
    if away is None:
        return None
    ux, uy = away
    eps = 1e-9
    vertical = "above" if uy > eps else "below" if uy < -eps else ""
    horizontal = "right" if ux > eps else "left" if ux < -eps else ""
    return " ".join(part for part in (vertical, horizontal) if part)


def _tikz_fmt_coord_val(v: float) -> str:
    """Format a coordinate value: 1 decimal place when close to .0 or .5, else 2."""
    rounded1 = round(v, 1)
    if abs(v - rounded1) < 1e-9:
        return f"{rounded1:g}"
    return f"{round(v, 2):g}"


def _tikz_fmt_coord_pair(x: float, y: float) -> str:
    """Return a '(x, y)' string with appropriate precision."""
    return f"({_tikz_fmt_coord_val(x)}, {_tikz_fmt_coord_val(y)})"


def _ordered_polygon_options(fill: str, stroke: str, width: float | str | None) -> str:
    """The ``\\filldraw`` options of an ``ir.OrderedPolygon``. A width of
    ``None`` (or a ``thin`` / ``thick`` keyword) starts from tkz-euclide's own
    ``line style``, the style its draw macros use, so the outline has exactly
    an ordinary draw's width; a number is an explicit ``line width`` in pt."""
    if width is None or isinstance(width, str):
        keyword = f"{width}," if width else ""
        return f"line style,fill={fill},draw={stroke},{keyword}line join=round"
    return f"fill={fill},draw={stroke},line width={fmt_num(width)}pt,line join=round"


def _style_str(style_key: str | None, styles: dict) -> str:
    """Return a TikZ option string like '[color=red,thick]' or '' if no style.

    If style_key is found in the styles dict, format its entries as TikZ options.
    If not found but the key is a recognized TikZ color name, return '[color=<name>]'
    so that LLM-generated style values like "red" work without a populated styles dict.
    """
    if not style_key:
        return ""
    if style_key in styles:
        parts = []
        for k, v in styles[style_key].items():
            if v is False:
                continue
            if k == "clip":
                continue  # renderer-internal directive, not a TikZ option
            if k == "line_width":
                parts.append(f"line width={v}pt")
            elif v is True:
                parts.append(k)
            else:
                parts.append(f"{k}={v}")
        return f"[{','.join(parts)}]" if parts else ""
    if bare_color_key(style_key):
        return f"[color={tikz_color(style_key)[0]}]"
    return ""


def _clips_to_own_extent(style_key: str | None, styles: dict) -> bool:
    """True if this style opts a LineThrough/Ray out of its default TikZ
    extension, drawing only between its own two defining points instead.

    Mirrors ``to_svg._clips_to_own_extent`` so both renderers agree on the
    ``{"clip": "own_extent"}`` style convention.
    """
    if not style_key or style_key not in styles:
        return False
    return styles[style_key].get("clip") == "own_extent"


def _merge_opts(base: str, extra_bracket: str) -> str:
    """Merge base option string with the content of an extra [opts] bracket."""
    if not extra_bracket:
        return base
    inner = extra_bracket.strip("[]")
    return f"{base},{inner}" if inner else base


# ---------------------------------------------------------------------------
# Grid / axis emitters (TikZ-specific)
# ---------------------------------------------------------------------------

def _emit_grid(
    canvas: ir.Canvas,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
) -> list[str]:
    x_step, y_step = canvas.grid_steps()
    x_span = grid_span(xmin, xmax, x_step)
    y_span = grid_span(ymin, ymax, y_step)
    if x_span is None or y_span is None:
        return []
    grid_xmin, grid_xmax = x_span
    grid_ymin, grid_ymax = y_span
    step = _fmt_num(x_step) if x_step == y_step else f"{{({_fmt_num(x_step)},{_fmt_num(y_step)})}}"
    return [
        (
            f"\\draw[gray!35,thin,step={step}] "
            f"({_fmt_num(grid_xmin)},{_fmt_num(grid_ymin)}) grid "
            f"({_fmt_num(grid_xmax)},{_fmt_num(grid_ymax)});"
        )
    ]


def _emit_axes(
    canvas: ir.Canvas,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
) -> list[str]:
    lines: list[str] = []
    has_x_axis = ymin <= 0 <= ymax
    has_y_axis = xmin <= 0 <= xmax

    if has_x_axis:
        x_style = "<->" if xmin < 0 else "->"
        x_axis = f"\\draw[{x_style},thick] ({_fmt_num(xmin)},0) -- ({_fmt_num(xmax)},0)"
        if canvas.show_axis_labels:
            x_axis += " node[right] {$x$}"
        lines.append(x_axis + ";")

    if has_y_axis:
        y_style = "<->" if ymin < 0 else "->"
        y_axis = f"\\draw[{y_style},thick] (0,{_fmt_num(ymin)}) -- (0,{_fmt_num(ymax)})"
        if canvas.show_axis_labels:
            y_axis += " node[above] {$y$}"
        lines.append(y_axis + ";")

    if canvas.show_ticks or canvas.show_tick_labels:
        x_tick_step, y_tick_step = canvas.tick_steps()
        if has_x_axis:
            for x in _tick_values(xmin, xmax, x_tick_step):
                if canvas.show_ticks:
                    lines.append(
                        f"\\draw ({_fmt_num(x)},{_fmt_num(_TICK_HALF_LENGTH)}) -- "
                        f"({_fmt_num(x)},{_fmt_num(-_TICK_HALF_LENGTH)});"
                    )
                if canvas.show_tick_labels:
                    lines.append(
                        f"\\node[below, font=\\small] at ({_fmt_num(x)},0) "
                        f"{{{_fmt_label_num(x)}}};"
                    )
        if has_y_axis:
            for y in _tick_values(ymin, ymax, y_tick_step):
                if canvas.show_ticks:
                    lines.append(
                        f"\\draw ({_fmt_num(_TICK_HALF_LENGTH)},{_fmt_num(y)}) -- "
                        f"({_fmt_num(-_TICK_HALF_LENGTH)},{_fmt_num(y)});"
                    )
                if canvas.show_tick_labels:
                    lines.append(
                        f"\\node[left, font=\\small] at (0,{_fmt_num(y)}) "
                        f"{{{_fmt_label_num(y)}}};"
                    )

    return lines
