"""Direct SVG renderer for DiagramIR.

Converts a compiled DiagramIR + SymTable directly to an SVG string,
bypassing TikZ/LaTeX entirely.  All geometric coordinates come from the
SymPy symbol table; no Docker container is required.

Y-axis convention
-----------------
SymPy uses a math-style coordinate system (y increases upward).
SVG uses a screen coordinate system (y increases downward).
We handle this by placing all geometry inside a ``<g transform="scale(1,-1)">``
group and then placing text elements outside that group (or applying a
counter-flip transform to each text element) so labels appear upright.
"""
from __future__ import annotations

import contextvars
import functools
import itertools
import logging
import math
import re
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterator, NamedTuple

import sympy.geometry as spg

from . import ir
from .label_layout import (
    Slot, Triangle, box_hits_segment as _box_hits_segment, choose_slots, corner_slots,
    inside_outline as _inside_outline, scan_intervals as _scan_intervals, triangle_slots,
)
from .derived import REGISTRY as DERIVED_REGISTRY, effective_diagram, lower_render
from ..config import PrismBaseLabelMode, validate_display_width, validate_prism_base_label_mode
from .font import (
    DEFAULT_FONT_FAMILY, FONT_FAMILY_RE, FONT_VARIANTS, FontConfig, default_font_config,
)
from .mathtext_svg import MathGlyph, label_needs_mathtext, render_math_to_svg
from .to_sympy import Arc, EllipticalArc, EllipticalSector, RotatedEllipse, Sector, SymTable
from .render_util import (
    screen_ellipse,
    away_label_center,
    away_normal,
    bare_color_key,
    default_point_label,
    chevron_mark_strokes,
    ordered_polygon_paints,
    parallel_chevron_flips,
    svg_color,
    svg_style_color as _color_from_style,
    translate_style_colors,
    unused_style_warnings,
    SVG_STYLE_KEYS,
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
    expand_bounds_for_geometry,
    ellipse_params,
    elliptical_arc_params,
    elliptical_arc_text_glyph_layout,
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
    tick_mark_segments,
    tick_values,
    mark_group_symbols,
)

logger = logging.getLogger(__name__)

# SVG canvas dimensions in pixels (geometry is mapped into this space)
_SVG_SIZE = 500
# px margin reserved on every side when mapping geometry bounds into
# _SVG_SIZE (see ir_to_svg's scale computation below) -- hoisted to module
# level so pydsl/api.py's label_in_polygon() can reproduce the same
# geometry-unit -> px scale ir_to_svg will actually use, instead of
# guessing at a text-width budget with no knowledge of the real scale.
_CANVAS_MARGIN_PX = 20
_POINT_RADIUS = 2.5        # px — radius of drawn points
_TICK_LEN = 6              # px — half-length of segment tick marks
_CHEVRON_TIP = 5           # px — tip length of chevron marks
_CHEVRON_BACK = 6          # px — back-step distance for chevron wings
_CHEVRON_WING = 4          # px — wing half-width for chevron marks
_RA_SIZE = 8               # px — size of right-angle square leg
_ANGLE_ARC_R = 20          # px — radius of angle arc marks
_FONT_SIZE = 14            # px
_LABEL_OFFSET = 12         # px — label distance from geometry

# Version of the data-* attribute contract (docs/geometry-dsl-spec.md, "SVG data attributes"),
# stamped on the root <svg> as data-contract. Bump it when an attribute is renamed, removed or
# changes meaning; adding an attribute or role is not a bump.
SVG_DATA_CONTRACT_VERSION = 1
_ANGLE_LABEL_R = _ANGLE_ARC_R + _LABEL_OFFSET  # px — angle label beyond arc (ceiling)
_ANGLE_LABEL_R_MIN = _ANGLE_ARC_R + 4  # px — floor, just clear of the arc mark
_ANGLE_RAY_MARGIN = 2.0  # px — min gap between an angle label's box and its own bounding rays
_ANGLE_LABEL_R_CEILING = 90.0  # px — farthest a re-seated angle label may stand from its vertex
_ANGLE_LABEL_FRAC = 0.35  # fraction of the shorter ray's length the label may stand off
_RING_PIN_TOLERANCE = 1.5  # px — treat a pin_point this close to a ring as "on" it
_WEAK_RING_CLEARANCE_FACTOR = 0.4  # how much less clearance an un-drawn (arc/sector) full circle demands vs. a real drawn ring
_TICK_PX = 5               # px — tick mark half-length
_TICK_LABEL_FONT_SIZE = 11 # px — matches the font-size used for tick labels in _append_axes
_NUDGE_MARGIN = _FONT_SIZE * 0.35  # px — shared clearance margin for every obstacle-nudge pass
_OWNER_SIDE_MIN_DIST = 1.0  # px — a label's point closer than this to a line has no "side" of it
_AXIS_FLIP_MIN_POKE = 3.0  # px — how far a label must poke across an axis before it is redirected to its point's side
_NUDGE_EPS = 0.5           # px — small overshoot so a nudge's re-check passes without float jitter
# px — gap between an away-placed segment label's box (e.g. a prism dimension
# label, see the registry's label_away_from hook) and its edge: just past the
# line-nudge margin, so the obstacle passes leave the label where it is.
_AWAY_LABEL_GAP = _NUDGE_MARGIN + 2 * _NUDGE_EPS


def px_per_construction_unit(geo_w: float, geo_h: float) -> float:
    """The construction-unit -> SVG-pixel scale ir_to_svg() applies uniformly
    to both axes for a diagram whose geometry bounds span geo_w x geo_h,
    derived from the larger of the two to preserve aspect ratio. This is the
    single source of truth for that formula -- ir_to_svg() itself calls this
    rather than re-deriving it, and pydsl/api.py's _px_per_construction_unit()
    calls it too, so the two never independently drift out of sync."""
    return (_SVG_SIZE - 2 * _CANVAS_MARGIN_PX) / max(geo_w, geo_h)


class _Scale(NamedTuple):
    """Construction-unit -> SVG-pixel scale, per axis. Deliberately not a number:
    multiplying or dividing by one raises, so every use must pick sx or sy."""
    sx: float
    sy: float

    @property
    def iso(self) -> bool:
        return self.sx == self.sy


# A drawn ellipse as a label-nudging obstacle: (cx, cy, rx, ry) on the page, axis
# aligned, plus an optional fifth entry, the screen angle (radians) of the rx axis
# for a tilted one.
_DrawnEllipse = tuple[float, ...]


def _visual_angle(angle: float, scale: _Scale) -> float:
    """The direction `angle` (radians, y-up construction space) points on the page
    once x is scaled by sx and y by sy."""
    return math.atan2(scale.sy * math.sin(angle), scale.sx * math.cos(angle))


def _px_scales(geo_w: float, geo_h: float, aspect: float | None) -> _Scale:
    """Per-axis scale for a geometry box geo_w x geo_h. aspect is Canvas.aspect: the
    visual length of one y unit relative to one x unit (None draws equal units)."""
    if aspect is None:
        s = px_per_construction_unit(geo_w, geo_h)
        return _Scale(s, s)
    s = (_SVG_SIZE - 2 * _CANVAS_MARGIN_PX) / max(geo_w, geo_h * aspect)
    return _Scale(s, s * aspect)


# ---------------------------------------------------------------------------
# Deferred label placement
# ---------------------------------------------------------------------------

@dataclass
class _LabelPlacement:
    x: float
    y: float
    text: str
    color: str
    anchor: str
    attrs: dict[str, str] = field(default_factory=dict)
    width_est: float = 0.0
    height_est: float = float(_FONT_SIZE)
    # When non-None, this label should be emitted as an SVG <path> (mathtext
    # vector glyph) rather than as a <text>/<tspan> element.
    math_glyph: MathGlyph | None = None
    # When non-None, the SVG-px point this label is anchored to (e.g. an
    # angle's vertex) -- a drawn circle whose ring this point already sits on
    # is exempt from _circle_clearance's push, since the point (and thus any
    # small stand-off from it) is *supposed* to be right at that ring; see
    # _circle_clearance's docstring for why "too close to the ring" would
    # otherwise push such a label toward the circle's center instead.
    pin_point: tuple[float, float] | None = None
    # When non-None alongside pin_point, the unit direction (SVG px space) of
    # this label's "aesthetically ideal" axis from pin_point -- e.g. an
    # angle's bisector. _gravitate_to_ideal_axis uses this to pull a label
    # that obstacle-avoidance pushed off-axis back toward it, whenever doing
    # so doesn't reintroduce a violation.
    ideal_dir: tuple[float, float] | None = None
    # For a LabelAngle: the two bounding rays' unit directions (SVG px space)
    # from pin_point, and the wedge's half-sweep in radians. The label must stay
    # inside this wedge, so its own rays never push it (_segment_clearance skips
    # them) and _clamp_angle_labels_to_wedge undoes any later push across one.
    wedge_rays: tuple[tuple[float, float], tuple[float, float]] | None = None
    wedge_half: float | None = None
    # For a LabelPoint: the SVG-px position of the point it labels. Unlike
    # pin_point (which exempts rings the point sits on from circle pushes and
    # drives angle-label gravitation), this only tells _segment_clearance which
    # side of a line the label belongs on, so a label whose bbox center is a
    # hair across an axis from its point is pushed back to the point's side
    # rather than all the way across the line.
    owner_point: tuple[float, float] | None = None
    # Original screen position before any nudge, including for centroid labels.
    free_origin: tuple[float, float] | None = None
    free_outline: list[tuple[float, float, float, float]] | None = None
    free_oval: tuple[float, ...] | None = None
    prefer_corner: bool = False
    free_face: Triangle | None = None
    free_panel: list[tuple[float, float]] | None = None
    nudged_by_tick: bool = False
    leader: tuple[float, float, float, float] | None = None
    # For a straight segment's label: the SVG-px segment it labels, the unit normal it is
    # offset along and the fractions along it it may sit at (``_reattach_labels`` puts a label
    # that drifted off its segment back at one of them).
    attach_segment: tuple[float, float, float, float] | None = None
    attach_normal: tuple[float, float] | None = None
    attach_slots: tuple[float, ...] | None = None
    # For a LabelAngle: the farthest (px) from the vertex ``_reattach_labels`` may stand it off.
    angle_r_max: float | None = None
    # For a circular arc's or sector's label: (cx, cy, r, start_deg, end_deg) of the arc in SVG
    # px / geometry degrees CCW, the side it was placed on (+1 outside the arc, -1 inside) and
    # the fractions along the sweep it may sit at.
    attach_arc: tuple[float, float, float, float, float] | None = None
    attach_arc_side: float = 1.0
    attach_arc_slots: tuple[float, ...] | None = None


# ---------------------------------------------------------------------------
# Coordinate formatting helper
# ---------------------------------------------------------------------------

def _fmt_coord_val(v: float) -> str:
    """Format a coordinate value: 1 decimal place when close to .0 or .5, else 2."""
    rounded1 = round(v, 1)
    if abs(v - rounded1) < 1e-9:
        return f"{rounded1:g}"
    return f"{round(v, 2):g}"


def _fmt_coord_pair(x: float, y: float) -> str:
    """Return a '(x, y)' string with appropriate precision."""
    return f"({_fmt_coord_val(x)}, {_fmt_coord_val(y)})"


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def ir_to_svg(
    diagram: ir.DiagramIR,
    sym: SymTable,
    warnings: list[str] | None = None,
    font_config: FontConfig | None = None,
    embed_fonts: bool = False,
    debug_show_implicit: bool = False,
    prism_base_label_mode: PrismBaseLabelMode = "center",
    display_width_px: int | None = None,
) -> str:
    """Compile a DiagramIR + resolved SymTable to an SVG string (see
    ``_ir_to_svg_impl``). Label widths are measured with ``font_config``'s
    family (``default_font_config()`` when none is given)."""
    if font_config is None:
        font_config = default_font_config()
    if not FONT_FAMILY_RE.fullmatch(font_config.family):
        # The family is interpolated into the SVG <style>; a name outside the
        # renderer server's syntax could break out of it.
        message = (
            f"Invalid font family {font_config.family!r} (allowed: letters, digits, "
            f"'_' and '-'); using {DEFAULT_FONT_FAMILY}."
        )
        logger.warning(message)
        if warnings is not None:
            warnings.append(message)
        font_config = FontConfig(family=DEFAULT_FONT_FAMILY)
    token = _MEASURE_FAMILY.set(font_config.family)
    try:
        validate_display_width(display_width_px)
        mode = validate_prism_base_label_mode(prism_base_label_mode)
        # Keep the usual scale whenever possible. A narrow face sometimes
        # cannot hold the requested text at any position. Give the geometry
        # more room without shrinking the font or changing the authored IR.
        best_score = None
        trials = []
        for factor in (1.0, 1.5, 2.0, 2.5, 3.0):
            notes = [] if warnings is not None else None
            svg, score = _ir_to_svg_impl(
                diagram, sym, notes, font_config, embed_fonts, debug_show_implicit, mode, factor,
                display_width_px, try_region_guides=factor == 1.5 and display_width_px is None)
            trials.append((factor, score))
            if best_score is None or score < best_score:
                best_svg, best_score, best_notes = svg, score, notes
                best_factor = factor
            if not any(score):
                break
        # Keep clean inline text unless the display would shrink it. Try
        # callouts at the best unresolved scale, or at a more readable scale
        # when even wrapping the panels leaves the figure too wide.
        def display_scale(data):
            if display_width_px is None:
                return 1.
            w = float(ET.fromstring(data).attrib["viewBox"].split()[2])
            return min(1., display_width_px / w)

        scale = display_scale(best_svg) if len(trials) > 1 else 1.
        for trial_factor, trial_score in reversed(trials):
            if not trial_score[1]:
                continue
            if trial_factor != best_factor and (scale >= 1 or trial_factor > best_factor):
                continue
            notes = [] if warnings is not None else None
            guided, score = _ir_to_svg_impl(
                diagram, sym, notes, font_config, embed_fonts, debug_show_implicit, mode,
                trial_factor, display_width_px, allow_leaders=True)
            guided_scale = display_scale(guided)
            if score < best_score or (not any(score) and guided_scale > scale + .001):
                best_svg, best_notes, best_score, scale = guided, notes, score, guided_scale
            if not any(best_score) and scale >= 1:
                break
        if warnings is not None and best_notes:
            warnings.extend(best_notes)
        return best_svg
    finally:
        _MEASURE_FAMILY.reset(token)


def _ir_to_svg_impl(
    diagram: ir.DiagramIR,
    sym: SymTable,
    warnings: list[str] | None = None,
    font_config: FontConfig | None = None,
    embed_fonts: bool = False,
    debug_show_implicit: bool = False,
    prism_base_label_mode: PrismBaseLabelMode = "center",
    factor: float = 1.0,
    display_width_px: int | None = None,
    *, allow_leaders: bool = False, try_region_guides: bool = False,
) -> tuple[str, tuple[int, int]]:
    """Compile a DiagramIR and report remaining text collisions and displaced notes.

    debug_show_implicit: when True, also emit an SVG element for every def
    that a MarkSegments/MarkArcs op references but that never got its own
    Draw op -- e.g. a segment auto-created to anchor a tick mark on a
    triangle side that's already drawn as part of the triangle's polygon
    outline. These are tagged data-implicit="true" and hidden by default
    (opacity 0) so normal rendering is unaffected; a downstream inspector
    can select them via that attribute to give them their own hover/
    highlight styling. Off by default: it's a debugging aid, not something
    strategies/evals should depend on."""
    if font_config is None:
        font_config = default_font_config()

    # Everything below reads the effective view (authored + synthesized
    # definitions) with draws of lowering kinds (e.g. a prism) replaced by
    # ordinary operations; the caller's authored IR is left as it was.
    diagram = lower_render(effective_diagram(diagram), sym, warnings)

    # --- Extract coordinates and helper points ---
    coords = extract_coords(sym)
    stmt_by_id: dict[str, Any] = {stmt.id: stmt for stmt in diagram.define}
    helpers = synthesize_helpers(diagram, sym, coords)

    # --- Compute viewport bounds (in geometry/SymPy space) ---
    canvas = diagram.canvas
    if canvas is not None:
        xmin, xmax, ymin, ymax = effective_canvas_bounds(canvas)
        # The padding is a margin on the page: a y unit drawn `aspect` times as long
        # as an x unit needs 1/aspect times as many units to give the same pixels.
        y_pad = BOUNDS_PADDING / canvas.aspect if canvas.aspect else BOUNDS_PADDING
        for px, py in list(coords.values()) + list(
            helpers_for_bounds(helpers, drawn_object_ids(diagram)).values()
        ):
            if px < xmin:
                xmin = px - BOUNDS_PADDING
            if px > xmax:
                xmax = px + BOUNDS_PADDING
            if py < ymin:
                ymin = py - y_pad
            if py > ymax:
                ymax = py + y_pad
        xmin, xmax, ymin, ymax = expand_bounds_for_geometry(
            xmin, xmax, ymin, ymax, sym, drawn_object_ids(diagram)
        )
    else:
        xmin, xmax, ymin, ymax = compute_bounds(
            coords, helpers, sym, drawn_object_ids(diagram)
        )

    geo_w = (xmax - xmin) or 1.0
    geo_h = (ymax - ymin) or 1.0

    # Scale: map geometry units → SVG pixels
    # Keep aspect ratio; add a small pixel margin
    _MARGIN = _CANVAS_MARGIN_PX
    scale = _px_scales(geo_w, geo_h, canvas.aspect if canvas is not None else None)

    scale = _Scale(scale.sx * factor, scale.sy * factor)

    # Wide y-axis tick labels (e.g. multi-digit numbers on a large canvas) can
    # be wider than the default margin reserves, clipping off the left edge —
    # widen the left margin to fit the widest one actually being drawn,
    # rather than assuming a fixed margin covers every tick label.
    extra_left = 0.0
    if canvas is not None and canvas.axes and canvas.show_tick_labels and xmin <= 0 <= xmax:
        _, y_tick_step = canvas.tick_steps()
        widths = [
            max(len(fmt_label_num(y)), 1) * _TICK_LABEL_FONT_SIZE * 0.65
            for y in tick_values(ymin, ymax, y_tick_step)
        ]
        if widths:
            extra_left = max(widths) - _MARGIN + _TICK_PX + 3
            extra_left = max(extra_left, 0.0)

    svg_w = geo_w * scale.sx + 2 * _MARGIN + extra_left
    svg_h = geo_h * scale.sy + 2 * _MARGIN

    def gx(x: float) -> float:
        """Geometry x → SVG x."""
        return (x - xmin) * scale.sx + _MARGIN + extra_left

    def gy(y: float) -> float:
        """Geometry y → SVG y (flipped: high y = low pixel row)."""
        return svg_h - ((y - ymin) * scale.sy + _MARGIN)

    def gxy(x: float, y: float) -> tuple[float, float]:
        return gx(x), gy(y)

    def pt(pid: str) -> tuple[float, float]:
        """Look up a point by id in coords+helpers, return SVG (px, py)."""
        if pid in coords:
            return gxy(*coords[pid])
        if pid in helpers:
            return gxy(*helpers[pid])
        raise KeyError(f"Point {pid!r} not found in coords or helpers")

    # --- Build SVG root ---
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    svg = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg",
        "width": fmt_num(svg_w),
        "height": fmt_num(svg_h),
        "viewBox": f"0 0 {fmt_num(svg_w)} {fmt_num(svg_h)}",
        "data-contract": str(SVG_DATA_CONTRACT_VERSION),
    })

    # Arrow marker definitions (referenced by stroke attrs when "->" or "<->" style is used)
    defs = ET.SubElement(svg, "defs")
    marker = ET.SubElement(defs, "marker", {
        "id": "arrowhead",
        "markerWidth": "8", "markerHeight": "6",
        "refX": "8", "refY": "3",
        "orient": "auto",
    })
    ET.SubElement(marker, "path", {
        "d": "M 0 0 L 8 3 L 0 6 Z",
        "fill": "black",
    })
    marker_start = ET.SubElement(defs, "marker", {
        "id": "arrowhead-start",
        "markerWidth": "8", "markerHeight": "6",
        "refX": "0", "refY": "3",
        "orient": "auto-start-reverse",
    })
    ET.SubElement(marker_start, "path", {
        "d": "M 0 0 L 8 3 L 0 6 Z",
        "fill": "black",
    })

    # Font @font-face declarations
    _FONT_WEIGHTS = {
        "Regular":    ("normal", "normal"),
        "Bold":       ("bold",   "normal"),
        "Italic":     ("normal", "italic"),
        "BoldItalic": ("bold",   "italic"),
    }
    font_rules = []
    for variant in FONT_VARIANTS:
        weight, style = _FONT_WEIGHTS[variant]
        src = font_config.data_uri(variant) if embed_fonts else font_config.url(variant)
        font_rules.append(
            f"@font-face {{ font-family: '{font_config.family}'; "
            f"font-weight: {weight}; font-style: {style}; "
            f"src: url('{src}'); }}"
        )
    style_el = ET.SubElement(defs, "style")
    style_el.text = "\n    " + "\n    ".join(font_rules) + "\n"

    # White background
    background = ET.SubElement(svg, "rect", {
        "x": "0", "y": "0",
        "width": fmt_num(svg_w), "height": fmt_num(svg_h),
        "fill": "white",
    })

    # Collect drawn line segments (SVG pixel coords) for label-vs-geometry checks.
    # Populated by the grid/axes below (if enabled) and by geometry ops during
    # the main render loop.
    drawn_segments: list[tuple[float, float, float, float]] = []
    # The canvas axes' lines (also in drawn_segments): the only lines a point
    # label is kept on its own point's side of (see _segment_clearance).
    axis_segments: list[tuple[float, float, float, float]] = []
    # Likewise for drawn circles/arcs/sectors (SVG pixel coords: cx, cy, r,
    # full) -- an arc or sector contributes its FULL circle here, not just its
    # drawn sweep (see _nudge_labels_from_circles's own docstring for why
    # that's deliberate), flagged full=False so _circle_clearance can demand
    # less clearance from it than from an actually fully-drawn ring.
    drawn_circles: list[tuple[float, float, float, bool]] = []
    # Likewise for drawn ellipses/elliptical arcs/sectors (SVG pixel coords:
    # cx, cy, rx, ry) -- same full-shape-not-just-sweep convention as
    # drawn_circles above.
    drawn_ellipses: list[_DrawnEllipse] = []
    # Each angle mark's index in drawn_circles (its over-approximating full ring) with the chords
    # of its real arcs: the final label pass scores against the arcs, not the rings.
    drawn_angle_marks: list[tuple[int, list[tuple[float, float, float, float]]]] = []
    # Axis tick label bounding boxes — fixed obstacles other labels must avoid
    # (tick labels are drawn immediately below, not through pending_labels).
    tick_label_boxes: list[tuple[float, float, float, float]] = []

    # Tick marks are short strokes. Only the final point placement needs
    # them, so they do not affect the axis-side rule or line nudges.
    tick_strokes: list[tuple[float, float, float, float]] = []

    # Optional grid
    if canvas is not None and canvas.grid:
        _append_grid(svg, canvas, xmin, xmax, ymin, ymax, gxy)

    # Optional axes
    if canvas is not None and canvas.axes:
        _append_axes(svg, canvas, xmin, xmax, ymin, ymax, gxy, scale,
                     font_family=font_config.family,
                     drawn_segments=drawn_segments,
                     axis_segments=axis_segments,
                     tick_label_boxes=tick_label_boxes, tick_strokes=tick_strokes)

    # --- Render ops (z-sorted) ---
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

    # Color values are parsed once here and emitted as SVG paints (hex for
    # hex/rgb/hsv/xcolor-mix forms); unrecognized ones warn and pass through.
    _styles = translate_style_colors(diagram.styles or {}, svg_color, warnings)
    unused_style_warnings(diagram.styles or {}, diagram.render, warnings, SVG_STYLE_KEYS)
    group_mark_symbols, group_tick_counts = mark_group_symbols(sorted_ops, _styles)

    # Parallel chevrons in one group all point the same way (see
    # parallel_chevron_flips); the renderer swaps a flipped segment's endpoints.
    chevron_flips = parallel_chevron_flips(sorted_ops, stmt_by_id, pt)

    # Pre-compute incident angles for smart auto label placement
    incident_angles = _build_incident_angles(diagram, sym, stmt_by_id, coords, helpers)
    angle_mark_wedges = _build_angle_mark_wedges(diagram, sym, coords, helpers)
    if not scale.iso:
        # These are construction-space directions; label placement works on the page.
        incident_angles = {
            pid: [_visual_angle(a, scale) for a in angs] for pid, angs in incident_angles.items()
        }
        angle_mark_wedges = {
            pid: [
                (_visual_angle(start, scale),
                 _visual_angle(start, scale) + ((_visual_angle(end, scale) - _visual_angle(start, scale)) % (2 * math.pi)))
                for start, end in spans
            ]
            for pid, spans in angle_mark_wedges.items()
        }

    # Deduplicate angle marks globally to avoid duplicate paths
    _seen_ra_triples: set[tuple[str, str, str]] = set()
    _seen_angle_triples: set[tuple[str, str, str, str | None]] = set()

    # Deferred label list: labels are collected here, collision-resolved, then emitted
    pending_labels: list[_LabelPlacement] = []

    drawn_points: set[tuple[float, float]] = set()
    base_labels = []
    partial_ellipses = set()
    for op in sorted_ops:
        if prism_base_label_mode != "center" and isinstance(op, ir.PrismBaseLabel):
            base_labels.append(op)
            continue
        if isinstance(op, ir.Draw) and isinstance(sym.get(op.obj), (EllipticalArc, EllipticalSector)):
            partial_ellipses.add(len(drawn_ellipses))
        _emit_svg_op(
            op, svg, sym, stmt_by_id, coords, helpers, _styles,
            group_mark_symbols, pt, gxy, scale, xmin, xmax, ymin, ymax,
            group_chevron_counts=group_tick_counts,
            group_tick_counts=group_tick_counts,
            chevron_flips=chevron_flips,
            incident_angles=incident_angles,
            angle_mark_wedges=angle_mark_wedges,
            warnings=warnings,
            pending_labels=pending_labels,
            seen_ra_triples=_seen_ra_triples,
            seen_angle_triples=_seen_angle_triples,
            drawn_points=drawn_points,
            drawn_segments=drawn_segments,
            drawn_circles=drawn_circles,
            drawn_ellipses=drawn_ellipses,
            drawn_angle_marks=drawn_angle_marks,
            font_family=font_config.family,
        )

    if debug_show_implicit:
        drawn_obj_ids = {op.obj for op in diagram.render if isinstance(op, ir.Draw)}
        mark_referenced_ids: set[str] = set()
        for op in diagram.render:
            if isinstance(op, ir.MarkSegments):
                mark_referenced_ids.update(op.segs)
            elif isinstance(op, ir.MarkArcs):
                mark_referenced_ids.update(op.arcs)
        for obj_id in sorted(mark_referenced_ids - drawn_obj_ids):
            _emit_implicit_shape(obj_id, svg, sym, stmt_by_id, pt, gxy, scale, warnings=warnings)

    # Deduplicate labels only when the points themselves coincide.
    _dedup_coincident_labels(pending_labels)
    # A corner note's temporary center must not push point or line labels away.
    all_labels = pending_labels
    pending_labels = [lp for lp in all_labels if not lp.prefer_corner]

    # Nudge labels away from drawn lines/segments/circles/ellipses and fixed
    # tick-label boxes, then resolve label-label collisions, then nudge again
    # — collision resolution can push labels back into segments/circles/
    # ellipses/tick labels, so the second pass re-establishes clearance.
    _nudge_labels_from_lines(pending_labels, drawn_segments, axis_segments)
    _nudge_labels_from_circles(pending_labels, drawn_circles)
    _nudge_labels_from_ellipses(pending_labels, drawn_ellipses)
    _nudge_labels_from_fixed_boxes(pending_labels, tick_label_boxes)
    for _ in range(4):
        _resolve_label_collisions(pending_labels, svg_w, svg_h)
        _nudge_labels_from_lines(pending_labels, drawn_segments, axis_segments)
        _nudge_labels_from_circles(pending_labels, drawn_circles)
        _nudge_labels_from_ellipses(pending_labels, drawn_ellipses)
        _nudge_labels_from_fixed_boxes(pending_labels, tick_label_boxes)
        boxes = [_label_bbox(lp) for lp in pending_labels]
        if not any(_bboxes_overlap(boxes[i], boxes[j]) for i in range(len(boxes)) for j in range(i)):
            break
    # Aesthetic-only: pull labels with a known ideal axis (currently
    # LabelAngle's bisector) back toward it, never past what the obstacle
    # passes above already established as clear.
    _gravitate_to_ideal_axis(pending_labels, drawn_segments, drawn_circles, drawn_ellipses, tick_label_boxes)
    _clamp_angle_labels_to_wedge(pending_labels)
    mark_rings = {i for i, _ in drawn_angle_marks}
    obstacles = _LabelObstacles(
        drawn_segments, drawn_circles, drawn_ellipses, tick_label_boxes, pending_labels,
        frozenset(mark_rings), tuple(c for _, chords in drawn_angle_marks for c in chords),
        canvas_size=(svg_w, svg_h), tick_strokes=tuple(tick_strokes), drawn_points=tuple(sorted(drawn_points)),
    )
    _reattach_labels(pending_labels, obstacles)
    # Reserve every leader as a stroke before the next layout decision.
    # Emit them last so the first data-for match is still the label.
    for lp in pending_labels:
        if lp.wedge_half is not None:
            _guide_acute_angle(lp, obstacles)
        elif lp.attach_segment:
            _separate_parallel_dimension(lp, obstacles)
    for lp in pending_labels:
        _guide_close_point(lp, obstacles)
    if len(pending_labels) != len(all_labels):
        pending_labels = all_labels
        obstacles = replace(obstacles, labels=pending_labels)
    polygons = (
        [pt(v) for v in poly_verts(op.obj, stmt_by_id)]
        for op in sorted_ops if isinstance(op, ir.Draw) and isinstance(sym.get(op.obj), spg.Polygon)
    )
    # Arc sweeps and sector radii have their own chords. Their full
    # supporting ellipse is not a closed boundary for a free annotation.
    if partial_ellipses:
        obstacles = replace(obstacles, ellipses=[
            e for i, e in enumerate(drawn_ellipses) if i not in partial_ellipses])
    # When a region alone is too narrow, try a guide after one expansion.
    # Keep searching for inline layouts for crowded labels and triangle sets.
    region_only = try_region_guides and not any(
        _bboxes_overlap(_label_bbox(lp), _label_bbox(other))
        for lp in pending_labels if lp.free_origin for other in pending_labels if lp is not other
    )
    layout_score = _place_free_text(obstacles, polygons, retry=factor > 1)
    if layout_score[1] and (allow_leaders or (region_only and not any(lp.free_face for lp in pending_labels))):
        layout_score = _guide_free_text(obstacles)
    if base_labels:
        filled = {op.obj for op in sorted_ops if isinstance(op, ir.Fill) and op.opacity > 0}
        for base in base_labels:
            _place_prism_base_label(svg, base, pt, prism_base_label_mode, filled, obstacles, warnings)
    for lp in pending_labels:
        # Stamp the final (post-nudge, post-collision-resolution) bbox and
        # source text onto the emitted element itself, as data-* attributes.
        # This is what lets geometry_diagrams/ir/label_bounds.py check for
        # off-canvas labels as a black-box, post-render pass -- reading these
        # attributes back off the rendered SVG -- without needing to
        # re-derive positions/widths from to_svg.py's internal layout state,
        # and without missing math/LaTeX labels: this runs for both the
        # <text> path and the <g>-wrapped MathGlyph path below, since both
        # go through the same _append_label(..., extra_attrs=lp.attrs) call.
        bx0, by0, bx1, by1 = _label_bbox(lp)
        if lp.owner_point is not None and any(
            _bboxes_overlap((bx0, by0, bx1, by1), tick) for tick in tick_label_boxes
        ):
            _warn(warnings, f"Point label for '{lp.attrs['data-for']}' overlaps an axis tick label")
        lp.attrs["data-bbox"] = f"{bx0:.2f},{by0:.2f},{bx1:.2f},{by1:.2f}"
        lp.attrs["data-label-text"] = lp.text
        _append_label(
            svg, lp.x, lp.y, lp.text, lp.color,
            anchor=lp.anchor, extra_attrs=lp.attrs,
            font_family=font_config.family,
            math_glyph=lp.math_glyph,
        )

    for lp in pending_labels:
        if lp.leader:
            _draw_leader(svg, lp)

    _grow_viewbox_to_fit_labels(svg, background, svg_w, svg_h)

    if display_width_px is not None:
        from .display_layout import fit_display
        fit_display(svg, background, display_width_px)

    # --- Serialise ---
    return ET.tostring(svg, encoding="unicode", xml_declaration=False), layout_score


# Largest growth (SVG px) applied to any ONE side to fit a label. Outer-edge
# labels overflow by tens of pixels; a label more than this far off canvas is
# almost always a generation mistake, so growth stops at the cap and the
# remaining overflow is left for find_out_of_bounds_labels (python_full's
# retry) to report. Sides are capped independently: if one side hits the cap,
# the other sides still grow to fit their labels. Deliberate deviation from the
# ticket's unconditional wording; recorded in the ticket and spec.
_MAX_LABEL_GROWTH_PX = 200.0


def _grow_viewbox_to_fit_labels(
    svg: ET.Element,
    background: ET.Element,
    svg_w: float,
    svg_h: float,
) -> None:
    """Extend the viewBox/size so every label's bbox is contained.

    Scale is preserved (viewBox size == pixel size, as before) and no content
    moves in user coordinates: left/top overflow is absorbed by a negative
    viewBox origin rather than by shifting elements. A no-op (nothing about
    the SVG changes) when no label overflows, so such diagrams are
    byte-identical to before. Growth per side is capped at
    ``_MAX_LABEL_GROWTH_PX``; overflow beyond that is left for the
    label-bounds check to report."""
    # Read the stamped data-bbox of every emitted label element: this is
    # exactly what find_out_of_bounds_labels checks, and it also covers labels
    # emitted outside pending_labels (arc text's per-glyph wrapper <g>).
    boxes = []
    for el in svg.iter():
        bbox = el.get("data-bbox")
        if bbox is None:
            continue
        left, top, right, bottom = map(float, bbox.split(","))
        # Leave room for ascenders around external prism labels.
        pad = 6 if el.get("data-base-placement") else 0
        boxes.append((left - pad, top - pad, right + pad, bottom + pad))
    if not boxes:
        return
    left = max(0.0, -min(b[0] for b in boxes))
    top = max(0.0, -min(b[1] for b in boxes))
    right = max(0.0, max(b[2] for b in boxes) - svg_w)
    bottom = max(0.0, max(b[3] for b in boxes) - svg_h)
    if not (left or top or right or bottom):
        return
    # data-bbox is stamped at 2 decimals, so round up to the same grid.
    left, top, right, bottom = (
        min(math.ceil(v * 100) / 100, _MAX_LABEL_GROWTH_PX) if v else 0.0
        for v in (left, top, right, bottom)
    )
    new_w = svg_w + left + right
    new_h = svg_h + top + bottom
    svg.set("width", fmt_num(new_w))
    svg.set("height", fmt_num(new_h))
    svg.set("viewBox", f"{fmt_num(-left)} {fmt_num(-top)} {fmt_num(new_w)} {fmt_num(new_h)}")
    background.set("x", fmt_num(-left))
    background.set("y", fmt_num(-top))
    background.set("width", fmt_num(new_w))
    background.set("height", fmt_num(new_h))


# ---------------------------------------------------------------------------
# Debug-only: implicit (never-drawn) shapes referenced by tick/arc marks
# ---------------------------------------------------------------------------

def _emit_implicit_shape(
    obj_id: str,
    svg: ET.Element,
    sym: SymTable,
    stmt_by_id: dict,
    pt,
    gxy,
    scale: _Scale,
    warnings: list[str] | None = None,
) -> None:
    """Emit obj_id's geometry as a hidden, hoverable SVG element (used only
    when debug_show_implicit=True). Mirrors the relevant Draw branches in
    _emit_svg_op, but only for the shape kinds MarkSegments/MarkArcs can
    reference (Segment/Ray for segs, Arc/Sector for arcs) -- those are the
    only defs that end up in this never-drawn set."""
    if obj_id not in sym:
        return
    sym_obj = sym[obj_id]
    base_attrs = {
        "data-ir-id": obj_id,
        "data-implicit": "true",
        "stroke": "black",
        "opacity": "0",
        "pointer-events": "stroke",
    }
    if isinstance(sym_obj, (spg.Segment, spg.Ray)):
        a, b = seg_endpoints(obj_id, stmt_by_id)
        x1, y1 = pt(a)
        x2, y2 = pt(b)
        ET.SubElement(svg, "line", {
            "data-type": "segment" if isinstance(sym_obj, spg.Segment) else "ray",
            "data-endpoints": f"{a},{b}",
            "x1": f"{x1:.2f}", "y1": f"{y1:.2f}",
            "x2": f"{x2:.2f}", "y2": f"{y2:.2f}",
            **base_attrs,
        })
    elif isinstance(sym_obj, Arc):
        cx_g, cy_g, r_g, start_deg, end_deg, sx_g, sy_g = arc_params(obj_id, sym)
        rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
        end_rad = math.radians(end_deg)
        ex_g = cx_g + r_g * math.cos(end_rad)
        ey_g = cy_g + r_g * math.sin(end_rad)
        sx_s, sy_s = gxy(sx_g, sy_g)
        ex_s, ey_s = gxy(ex_g, ey_g)
        large_arc = 1 if (end_deg - start_deg) > 180.0 else 0
        d = (
            f"M {sx_s:.2f} {sy_s:.2f} "
            f"A {rx_s:.2f} {ry_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f}"
        )
        ET.SubElement(svg, "path", {
            "data-type": "arc", "d": d, "fill": "none",
            **base_attrs,
        })
    elif isinstance(sym_obj, Sector):
        cx_g, cy_g, r_g, start_deg, end_deg, sx_g, sy_g = arc_params(obj_id, sym)
        rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
        end_rad = math.radians(end_deg)
        ex_g = cx_g + r_g * math.cos(end_rad)
        ey_g = cy_g + r_g * math.sin(end_rad)
        cx_s, cy_s = gxy(cx_g, cy_g)
        sx_s, sy_s = gxy(sx_g, sy_g)
        ex_s, ey_s = gxy(ex_g, ey_g)
        large_arc = 1 if (end_deg - start_deg) > 180.0 else 0
        d = (
            f"M {cx_s:.2f} {cy_s:.2f} "
            f"L {sx_s:.2f} {sy_s:.2f} "
            f"A {rx_s:.2f} {ry_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f} "
            f"L {cx_s:.2f} {cy_s:.2f}"
        )
        ET.SubElement(svg, "path", {
            "data-type": "sector", "d": d, "fill": "none",
            **base_attrs,
        })
    else:
        _warn(warnings, f"debug_show_implicit: unsupported shape kind for '{obj_id}'")


# ---------------------------------------------------------------------------
# Per-op SVG emitters
# ---------------------------------------------------------------------------

def _sweep_chords(
    gxy: Callable[[float, float], tuple[float, float]],
    cx: float, cy: float, hr: float, vr: float,
    start_deg: float, end_deg: float,
) -> list[tuple[float, float, float, float]]:
    """Screen-space chords approximating an arc's drawn sweep (parametric
    angle, degrees CCW in geometry space; ``hr == vr`` for a circle).

    The full-circle/ellipse obstacle an arc registers is weak and exempts a
    label pinned on the ring, so a label for a point on the drawn sweep could
    land on the stroke; the sweep itself is a real stroke and is registered
    as ordinary segments."""
    sweep = end_deg - start_deg
    n = max(4, min(32, int(abs(sweep) / 10) + 1))
    pts = [
        gxy(cx + hr * math.cos(math.radians(start_deg + sweep * i / n)),
            cy + vr * math.sin(math.radians(start_deg + sweep * i / n)))
        for i in range(n + 1)
    ]
    return [(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:])]


def _emit_svg_op(
    op: Any,
    svg: ET.Element,
    sym: SymTable,
    stmt_by_id: dict,
    coords: dict,
    helpers: dict,
    styles: dict,
    group_mark_symbols: dict[str, str],
    pt,
    gxy,
    scale: _Scale,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
    group_chevron_counts: dict[str, int] = None,
    chevron_flips: set[tuple[str, str]] | None = None,
    group_tick_counts: dict[str, int] | None = None,
    incident_angles: dict[str, list[float]] | None = None,
    angle_mark_wedges: dict[str, list[tuple[float, float]]] | None = None,
    warnings: list[str] | None = None,
    pending_labels: list[_LabelPlacement] | None = None,
    seen_ra_triples: set[tuple[str, str, str]] | None = None,
    seen_angle_triples: set[tuple[str, str, str, str | None]] | None = None,
    drawn_segments: list[tuple[float, float, float, float]] | None = None,
    drawn_circles: list[tuple[float, float, float, bool]] | None = None,
    drawn_ellipses: list[_DrawnEllipse] | None = None,
    drawn_angle_marks: list[tuple[int, list[tuple[float, float, float, float]]]] | None = None,
    font_family: str = "serif",
    drawn_points: set[tuple[float, float]] | None = None,
) -> None:
    match op:
        case ir.Draw(obj=obj_id, add=add, style=style):
            if obj_id not in sym:
                _warn(warnings, f"Skipping Draw for undefined object '{obj_id}'")
                return
            sym_obj = sym[obj_id]
            attrs = _stroke_attrs(style, styles, svg)

            if isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
                verts = poly_verts(obj_id, stmt_by_id)
                pts_str = " ".join(f"{pt(v)[0]:.2f},{pt(v)[1]:.2f}" for v in verts)
                geo_type = "triangle" if len(verts) == 3 else "polygon"
                ET.SubElement(svg, "polygon", {
                    "data-ir-id": obj_id,
                    "data-type": geo_type,
                    "data-vertices": ",".join(verts),
                    "points": pts_str,
                    "fill": "none",
                    **attrs,
                })
                if drawn_segments is not None:
                    sv = [pt(v) for v in verts]
                    for i in range(len(sv)):
                        ax, ay = sv[i]
                        bx, by = sv[(i + 1) % len(sv)]
                        drawn_segments.append((ax, ay, bx, by))

            elif isinstance(sym_obj, list):
                verts = poly_verts(obj_id, stmt_by_id)
                pts_str = " ".join(f"{pt(v)[0]:.2f},{pt(v)[1]:.2f}" for v in verts)
                ET.SubElement(svg, "polyline", {
                    "data-ir-id": obj_id,
                    "data-type": "polyline",
                    "data-vertices": ",".join(verts),
                    "points": pts_str,
                    "fill": "none",
                    **attrs,
                })
                if drawn_segments is not None:
                    sv = [pt(v) for v in verts]
                    for i in range(len(sv) - 1):  # NO wraparound: open path
                        ax, ay = sv[i]
                        bx, by = sv[i + 1]
                        drawn_segments.append((ax, ay, bx, by))

            elif isinstance(sym_obj, spg.Segment):
                a, b = seg_endpoints(obj_id, stmt_by_id)
                x1, y1 = pt(a)
                x2, y2 = pt(b)
                ET.SubElement(svg, "line", {
                    "data-ir-id": obj_id,
                    "data-type": "segment",
                    "data-endpoints": f"{a},{b}",
                    "x1": f"{x1:.2f}", "y1": f"{y1:.2f}",
                    "x2": f"{x2:.2f}", "y2": f"{y2:.2f}",
                    **attrs,
                })
                if drawn_segments is not None:
                    drawn_segments.append((x1, y1, x2, y2))

            elif isinstance(sym_obj, spg.Line):
                p1_id, p2_id = line_endpoints(obj_id, stmt_by_id, helpers)
                x1, y1 = _geo_coord(p1_id, coords, helpers)
                x2, y2 = _geo_coord(p2_id, coords, helpers)
                if _clips_to_own_extent(style, styles):
                    sx1, sy1, sx2, sy2 = x1, y1, x2, y2
                else:
                    sx1, sy1, sx2, sy2 = _clip_line_to_bounds(
                        x1, y1, x2, y2, xmin, xmax, ymin, ymax
                    )
                if sx1 is not None:
                    px1, py1 = gxy(sx1, sy1)
                    px2, py2 = gxy(sx2, sy2)
                    ET.SubElement(svg, "line", {
                        "data-ir-id": obj_id,
                        "data-type": "line",
                        "data-endpoints": f"{p1_id},{p2_id}",
                        "x1": f"{px1:.2f}", "y1": f"{py1:.2f}",
                        "x2": f"{px2:.2f}", "y2": f"{py2:.2f}",
                        **attrs,
                    })
                    if drawn_segments is not None:
                        drawn_segments.append((px1, py1, px2, py2))

            elif isinstance(sym_obj, spg.Ray):
                stmt = stmt_by_id[obj_id]
                ax, ay = _geo_coord(stmt.a, coords, helpers)
                bx, by = _geo_coord(stmt.b, coords, helpers)
                if _clips_to_own_extent(style, styles):
                    sx1, sy1, sx2, sy2 = ax, ay, bx, by
                else:
                    # Extend ray to canvas edge
                    sx1, sy1, sx2, sy2 = _clip_ray_to_bounds(
                        ax, ay, bx, by, xmin, xmax, ymin, ymax
                    )
                if sx1 is not None:
                    px1, py1 = gxy(sx1, sy1)
                    px2, py2 = gxy(sx2, sy2)
                    ET.SubElement(svg, "line", {
                        "data-ir-id": obj_id,
                        "data-type": "ray",
                        "data-endpoints": f"{stmt.a},{stmt.b}",
                        "x1": f"{px1:.2f}", "y1": f"{py1:.2f}",
                        "x2": f"{px2:.2f}", "y2": f"{py2:.2f}",
                        **attrs,
                    })
                    if drawn_segments is not None:
                        drawn_segments.append((px1, py1, px2, py2))

            elif isinstance(sym_obj, spg.Circle):
                cx_g = sympy_to_float(sym_obj.center.x)
                cy_g = sympy_to_float(sym_obj.center.y)
                r_g = sympy_to_float(sym_obj.radius)
                cx_s, cy_s = gxy(cx_g, cy_g)
                rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
                # Recover center point id from the DefStmt
                center_id = _circle_center_id(obj_id, stmt_by_id)
                if scale.iso:
                    ET.SubElement(svg, "circle", {
                        "data-ir-id": obj_id,
                        "data-type": "circle",
                        **({"data-center": center_id} if center_id else {}),
                        "cx": f"{cx_s:.2f}", "cy": f"{cy_s:.2f}", "r": f"{rx_s:.2f}",
                        "fill": "none",
                        **attrs,
                    })
                    if drawn_circles is not None:
                        drawn_circles.append((cx_s, cy_s, rx_s, True))
                else:
                    # Unequal axis scales turn a circle into an axis-aligned ellipse.
                    ET.SubElement(svg, "ellipse", {
                        "data-ir-id": obj_id,
                        "data-type": "circle",
                        **({"data-center": center_id} if center_id else {}),
                        "cx": f"{cx_s:.2f}", "cy": f"{cy_s:.2f}",
                        "rx": f"{rx_s:.2f}", "ry": f"{ry_s:.2f}",
                        "fill": "none",
                        **attrs,
                    })
                    if drawn_ellipses is not None:
                        drawn_ellipses.append((cx_s, cy_s, rx_s, ry_s))

            elif isinstance(sym_obj, RotatedEllipse):
                cx_s, cy_s, rx_s, ry_s, phi_deg = _tilted_ellipse_screen(sym_obj, gxy, scale)
                ET.SubElement(svg, "ellipse", {
                    "data-ir-id": obj_id,
                    "data-type": "ellipse",
                    "cx": f"{cx_s:.3f}", "cy": f"{cy_s:.3f}",
                    "rx": f"{rx_s:.3f}", "ry": f"{ry_s:.3f}",
                    "transform": _rotate_attr(phi_deg, cx_s, cy_s),
                    "fill": "none",
                    **attrs,
                })
                if drawn_ellipses is not None:
                    drawn_ellipses.append((cx_s, cy_s, rx_s, ry_s, math.radians(phi_deg)))

            elif isinstance(sym_obj, spg.Ellipse):
                cx_g, cy_g, a_g, b_g = ellipse_params(obj_id, sym)
                cx_s, cy_s = gxy(cx_g, cy_g)
                rx_s = a_g * scale.sx
                ry_s = b_g * scale.sy
                ET.SubElement(svg, "ellipse", {
                    "data-ir-id": obj_id,
                    "data-type": "ellipse",
                    "cx": f"{cx_s:.2f}", "cy": f"{cy_s:.2f}",
                    "rx": f"{rx_s:.2f}", "ry": f"{ry_s:.2f}",
                    "fill": "none",
                    **attrs,
                })
                if drawn_ellipses is not None:
                    drawn_ellipses.append((cx_s, cy_s, rx_s, ry_s))

            elif isinstance(sym_obj, Arc):
                cx_g, cy_g, r_g, start_deg, end_deg, sx_g, sy_g = arc_params(obj_id, sym)
                rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
                # Compute arc endpoint on the circle in geometry space, then map
                # to pixel space.  The SymPy-space sweep is CCW from start_deg
                # to end_deg.
                end_rad = math.radians(end_deg)
                ex_g = cx_g + r_g * math.cos(end_rad)
                ey_g = cy_g + r_g * math.sin(end_rad)
                sx_s, sy_s = gxy(sx_g, sy_g)
                ex_s, ey_s = gxy(ex_g, ey_g)
                sweep_deg = end_deg - start_deg  # always > 0 per arc_params
                large_arc = 1 if sweep_deg > 180.0 else 0
                # math-CCW = visually-CCW in SVG = sweep_flag=0
                sweep_flag = 0
                d = (
                    f"M {sx_s:.2f} {sy_s:.2f} "
                    f"A {rx_s:.2f} {ry_s:.2f} 0 {large_arc} {sweep_flag} "
                    f"{ex_s:.2f} {ey_s:.2f}"
                )
                ET.SubElement(svg, "path", {
                    "data-ir-id": obj_id,
                    "data-type": "arc",
                    "d": d,
                    "fill": "none",
                    **attrs,
                })
                if drawn_circles is not None:
                    # The arc's FULL circle, not just its drawn sweep -- see
                    # _nudge_labels_from_circles's own docstring for why.
                    # full=False: only the sweep is actually visible, so this
                    # shouldn't demand as much clearance as a real drawn ring.
                    cx_s, cy_s = gxy(cx_g, cy_g)
                    drawn_circles.append((cx_s, cy_s, rx_s, False))
                if drawn_segments is not None:
                    drawn_segments.extend(_sweep_chords(
                        gxy, cx_g, cy_g, r_g, r_g, start_deg, end_deg))

            elif isinstance(sym_obj, Sector):
                cx_g, cy_g, r_g, start_deg, end_deg, sx_g, sy_g = arc_params(obj_id, sym)
                rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
                end_rad = math.radians(end_deg)
                ex_g = cx_g + r_g * math.cos(end_rad)
                ey_g = cy_g + r_g * math.sin(end_rad)
                cx_s, cy_s = gxy(cx_g, cy_g)
                sx_s, sy_s = gxy(sx_g, sy_g)
                ex_s, ey_s = gxy(ex_g, ey_g)
                sweep_deg = end_deg - start_deg
                large_arc = 1 if sweep_deg > 180.0 else 0
                d = (
                    f"M {cx_s:.2f} {cy_s:.2f} "
                    f"L {sx_s:.2f} {sy_s:.2f} "
                    f"A {rx_s:.2f} {ry_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f} "
                    f"L {cx_s:.2f} {cy_s:.2f}"
                )
                ET.SubElement(svg, "path", {
                    "data-ir-id": obj_id,
                    "data-type": "sector",
                    "d": d,
                    "fill": "none",
                    **attrs,
                })
                if drawn_circles is not None:
                    # The sector's FULL circle, not just its drawn sweep --
                    # see _nudge_labels_from_circles's own docstring for why.
                    # full=False: only the wedge is actually visible.
                    drawn_circles.append((cx_s, cy_s, rx_s, False))
                if drawn_segments is not None:
                    drawn_segments.extend(_sweep_chords(
                        gxy, cx_g, cy_g, r_g, r_g, start_deg, end_deg))
                    drawn_segments.append((cx_s, cy_s, sx_s, sy_s))
                    drawn_segments.append((cx_s, cy_s, ex_s, ey_s))

            elif isinstance(sym_obj, EllipticalArc):
                cx_g, cy_g, hr_g, vr_g, start_deg, end_deg, sx_g, sy_g = elliptical_arc_params(obj_id, sym)
                hr_s = hr_g * scale.sx
                vr_s = vr_g * scale.sy
                end_rad = math.radians(end_deg)
                ex_g = cx_g + hr_g * math.cos(end_rad)
                ey_g = cy_g + vr_g * math.sin(end_rad)
                sx_s, sy_s = gxy(sx_g, sy_g)
                ex_s, ey_s = gxy(ex_g, ey_g)
                sweep_deg = end_deg - start_deg
                large_arc = 1 if sweep_deg > 180.0 else 0
                sweep_flag = 0
                d = (
                    f"M {sx_s:.2f} {sy_s:.2f} "
                    f"A {hr_s:.2f} {vr_s:.2f} 0 {large_arc} {sweep_flag} "
                    f"{ex_s:.2f} {ey_s:.2f}"
                )
                ET.SubElement(svg, "path", {
                    "data-ir-id": obj_id,
                    "data-type": "arc",
                    "d": d,
                    "fill": "none",
                    **attrs,
                })
                if drawn_ellipses is not None:
                    # The arc's FULL ellipse, not just its drawn sweep --
                    # see _nudge_labels_from_circles's docstring (same
                    # over-approximation convention) for why.
                    cx_s, cy_s = gxy(cx_g, cy_g)
                    drawn_ellipses.append((cx_s, cy_s, hr_s, vr_s))
                if drawn_segments is not None:
                    drawn_segments.extend(_sweep_chords(
                        gxy, cx_g, cy_g, hr_g, vr_g, start_deg, end_deg))

            elif isinstance(sym_obj, EllipticalSector):
                cx_g, cy_g, hr_g, vr_g, start_deg, end_deg, sx_g, sy_g = elliptical_arc_params(obj_id, sym)
                hr_s = hr_g * scale.sx
                vr_s = vr_g * scale.sy
                end_rad = math.radians(end_deg)
                ex_g = cx_g + hr_g * math.cos(end_rad)
                ey_g = cy_g + vr_g * math.sin(end_rad)
                cx_s, cy_s = gxy(cx_g, cy_g)
                sx_s, sy_s = gxy(sx_g, sy_g)
                ex_s, ey_s = gxy(ex_g, ey_g)
                sweep_deg = end_deg - start_deg
                large_arc = 1 if sweep_deg > 180.0 else 0
                d = (
                    f"M {cx_s:.2f} {cy_s:.2f} "
                    f"L {sx_s:.2f} {sy_s:.2f} "
                    f"A {hr_s:.2f} {vr_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f} "
                    f"L {cx_s:.2f} {cy_s:.2f}"
                )
                ET.SubElement(svg, "path", {
                    "data-ir-id": obj_id,
                    "data-type": "sector",
                    "d": d,
                    "fill": "none",
                    **attrs,
                })
                if drawn_ellipses is not None:
                    # The sector's FULL ellipse, not just its drawn sweep.
                    drawn_ellipses.append((cx_s, cy_s, hr_s, vr_s))
                if drawn_segments is not None:
                    drawn_segments.extend(_sweep_chords(
                        gxy, cx_g, cy_g, hr_g, vr_g, start_deg, end_deg))
                    drawn_segments.append((cx_s, cy_s, sx_s, sy_s))
                    drawn_segments.append((cx_s, cy_s, ex_s, ey_s))

        case ir.DrawPoints(points=points, style=style):
            fill = _color_from_style(style, styles) or "black"
            for pid in points:
                if pid not in coords and pid not in helpers:
                    _warn(warnings, f"Skipping DrawPoints for undefined point '{pid}'")
                    continue
                px, py = pt(pid)
                if drawn_points is not None:
                    drawn_points.add((px, py))
                ET.SubElement(svg, "circle", {
                    "data-ir-id": pid,
                    "data-type": "point",
                    "cx": f"{px:.2f}", "cy": f"{py:.2f}",
                    "r": str(_POINT_RADIUS),
                    "fill": fill,
                })

        case ir.OrderedPolygon(points=point_ids, stroke_width=stroke_width):
            missing = [v for v in point_ids if v not in coords and v not in helpers]
            if missing:
                _warn(warnings, f"Skipping OrderedPolygon: undefined point '{missing[0]}'")
                return
            fill_paint, stroke_paint = ordered_polygon_paints(op, svg_color, warnings)
            ET.SubElement(svg, "polygon", {
                "data-role": "ordered-polygon",
                "points": " ".join(f"{pt(v)[0]:.2f},{pt(v)[1]:.2f}" for v in point_ids),
                "fill": fill_paint,
                "stroke": stroke_paint,
                "stroke-width": _ordered_stroke_width(stroke_width),
                "stroke-linejoin": "round",
            })
            if drawn_segments is not None:
                sv = [pt(v) for v in point_ids]
                for i in range(len(sv)):
                    ax, ay = sv[i]
                    bx, by = sv[(i + 1) % len(sv)]
                    drawn_segments.append((ax, ay, bx, by))

        case ir.Fill(obj=obj_id, holes=holes, opacity=opacity, style=style):
            if obj_id not in sym:
                _warn(warnings, f"Skipping Fill for undefined object '{obj_id}'")
                return
            sym_obj = sym[obj_id]
            fill_color, fill_opacity = _fill_attrs(style, styles, opacity)

            if holes:
                # Even-odd compound fill: outer shape minus hole shapes.
                outer_path = _obj_to_svg_subpath(
                    obj_id, sym, stmt_by_id, gxy, scale, poly_verts, ellipse_params
                )
                if outer_path is None:
                    _warn(warnings, f"Fill with holes: unsupported outer shape type for '{obj_id}'")
                    return
                subpaths = [outer_path]
                for hole_id in holes:
                    if hole_id not in sym:
                        _warn(warnings, f"Fill hole '{hole_id}' is undefined; skipping hole")
                        continue
                    hole_path = _obj_to_svg_subpath(
                        hole_id, sym, stmt_by_id, gxy, scale, poly_verts, ellipse_params
                    )
                    if hole_path is None:
                        _warn(warnings, f"Fill hole '{hole_id}' has unsupported shape type; skipping hole")
                        continue
                    subpaths.append(hole_path)
                ET.SubElement(svg, "path", {
                    "data-ir-id": obj_id,
                    "data-role": "fill",
                    "d": " ".join(subpaths),
                    "fill": fill_color,
                    "fill-opacity": str(fill_opacity),
                    "fill-rule": "evenodd",
                    "stroke": "none",
                })

            elif isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
                verts = poly_verts(obj_id, stmt_by_id)
                pts_str = " ".join(f"{pt(v)[0]:.2f},{pt(v)[1]:.2f}" for v in verts)
                ET.SubElement(svg, "polygon", {
                    "data-ir-id": obj_id,
                    "data-role": "fill",
                    "points": pts_str,
                    "fill": fill_color,
                    "fill-opacity": str(fill_opacity),
                    "stroke": "none",
                })

            elif isinstance(sym_obj, list):
                _warn(warnings, f"Skipping Fill for '{obj_id}': an open polyline has no interior to fill")

            elif isinstance(sym_obj, spg.Circle):
                cx_g = sympy_to_float(sym_obj.center.x)
                cy_g = sympy_to_float(sym_obj.center.y)
                r_g = sympy_to_float(sym_obj.radius)
                cx_s, cy_s = gxy(cx_g, cy_g)
                rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
                if scale.iso:
                    ET.SubElement(svg, "circle", {
                        "data-ir-id": obj_id,
                        "data-role": "fill",
                        "cx": f"{cx_s:.2f}", "cy": f"{cy_s:.2f}", "r": f"{rx_s:.2f}",
                        "fill": fill_color,
                        "fill-opacity": str(fill_opacity),
                        "stroke": "none",
                    })
                else:
                    ET.SubElement(svg, "ellipse", {
                        "data-ir-id": obj_id,
                        "data-role": "fill",
                        "cx": f"{cx_s:.2f}", "cy": f"{cy_s:.2f}",
                        "rx": f"{rx_s:.2f}", "ry": f"{ry_s:.2f}",
                        "fill": fill_color,
                        "fill-opacity": str(fill_opacity),
                        "stroke": "none",
                    })

            elif isinstance(sym_obj, RotatedEllipse):
                cx_s, cy_s, rx_s, ry_s, phi_deg = _tilted_ellipse_screen(sym_obj, gxy, scale)
                ET.SubElement(svg, "ellipse", {
                    "data-ir-id": obj_id,
                    "data-role": "fill",
                    "cx": f"{cx_s:.3f}", "cy": f"{cy_s:.3f}",
                    "rx": f"{rx_s:.3f}", "ry": f"{ry_s:.3f}",
                    "transform": _rotate_attr(phi_deg, cx_s, cy_s),
                    "fill": fill_color,
                    "fill-opacity": str(fill_opacity),
                    "stroke": "none",
                })

            elif isinstance(sym_obj, spg.Ellipse):
                cx_g, cy_g, a_g, b_g = ellipse_params(obj_id, sym)
                cx_s, cy_s = gxy(cx_g, cy_g)
                rx_s = a_g * scale.sx
                ry_s = b_g * scale.sy
                ET.SubElement(svg, "ellipse", {
                    "data-ir-id": obj_id,
                    "data-role": "fill",
                    "cx": f"{cx_s:.2f}", "cy": f"{cy_s:.2f}",
                    "rx": f"{rx_s:.2f}", "ry": f"{ry_s:.2f}",
                    "fill": fill_color,
                    "fill-opacity": str(fill_opacity),
                    "stroke": "none",
                })

            elif isinstance(sym_obj, Sector):
                cx_g, cy_g, r_g, start_deg, end_deg, sx_g, sy_g = arc_params(obj_id, sym)
                rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
                end_rad = math.radians(end_deg)
                ex_g = cx_g + r_g * math.cos(end_rad)
                ey_g = cy_g + r_g * math.sin(end_rad)
                cx_s, cy_s = gxy(cx_g, cy_g)
                sx_s, sy_s = gxy(sx_g, sy_g)
                ex_s, ey_s = gxy(ex_g, ey_g)
                sweep_deg = end_deg - start_deg
                large_arc = 1 if sweep_deg > 180.0 else 0
                d = (
                    f"M {cx_s:.2f} {cy_s:.2f} "
                    f"L {sx_s:.2f} {sy_s:.2f} "
                    f"A {rx_s:.2f} {ry_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f} Z"
                )
                ET.SubElement(svg, "path", {
                    "data-ir-id": obj_id,
                    "data-role": "fill",
                    "d": d,
                    "fill": fill_color,
                    "fill-opacity": str(fill_opacity),
                    "stroke": "none",
                })

            elif isinstance(sym_obj, EllipticalSector):
                cx_g, cy_g, hr_g, vr_g, start_deg, end_deg, sx_g, sy_g = elliptical_arc_params(obj_id, sym)
                hr_s = hr_g * scale.sx
                vr_s = vr_g * scale.sy
                end_rad = math.radians(end_deg)
                ex_g = cx_g + hr_g * math.cos(end_rad)
                ey_g = cy_g + vr_g * math.sin(end_rad)
                cx_s, cy_s = gxy(cx_g, cy_g)
                sx_s, sy_s = gxy(sx_g, sy_g)
                ex_s, ey_s = gxy(ex_g, ey_g)
                sweep_deg = end_deg - start_deg
                large_arc = 1 if sweep_deg > 180.0 else 0
                d = (
                    f"M {cx_s:.2f} {cy_s:.2f} "
                    f"L {sx_s:.2f} {sy_s:.2f} "
                    f"A {hr_s:.2f} {vr_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f} Z"
                )
                ET.SubElement(svg, "path", {
                    "data-ir-id": obj_id,
                    "data-role": "fill",
                    "d": d,
                    "fill": fill_color,
                    "fill-opacity": str(fill_opacity),
                    "stroke": "none",
                })

        case ir.MarkRightAngles(angles=angles, style=style):
            stroke = _color_from_style(style, styles) or "black"
            for angle in angles:
                missing = [pid for pid in (angle.a, angle.o, angle.b) if pid not in sym]
                if missing:
                    _warn(warnings, f"Skipping MarkRightAngles for undefined {missing!r}")
                    continue
                # Deduplicate: canonical key ignores a/b order
                ra_key = (min(angle.a, angle.b), angle.o, max(angle.a, angle.b))
                if seen_ra_triples is not None:
                    if ra_key in seen_ra_triples:
                        continue
                    seen_ra_triples.add(ra_key)
                _append_right_angle_mark(
                    svg, angle.a, angle.o, angle.b, pt, stroke,
                    extra_attrs={
                        "data-role": "mark-right-angle",
                        "data-angle": f"{angle.a},{angle.o},{angle.b}",
                    },
                )

        case ir.MarkAngles(angles=angles, group=group, which=which, style=style):
            stroke = _color_from_style(style or group, styles)
            if stroke is None:
                _COLOR_CYCLE = ["black", "blue", "red", "teal", "purple", "orange"]
                try:
                    idx = (int(str(group)) - 1) % len(_COLOR_CYCLE) if group else 0
                    stroke = _COLOR_CYCLE[idx]
                except (ValueError, TypeError):
                    stroke = "black"
            n_arcs = 1
            if group:
                m = re.match(r"^arc(\d+)$", str(group))
                if m:
                    n_arcs = min(int(m.group(1)), 3)
                else:
                    try:
                        n_arcs = min(int(str(group)), 3)
                    except (ValueError, TypeError):
                        pass
            for angle in angles:
                missing = [pid for pid in (angle.a, angle.o, angle.b) if pid not in sym]
                if missing:
                    _warn(warnings, f"Skipping MarkAngles for undefined {missing!r}")
                    continue
                # Deduplicate: canonical key ignores a/b order within a group
                angle_key = (min(angle.a, angle.b), angle.o, max(angle.a, angle.b), group)
                if seen_angle_triples is not None:
                    if angle_key in seen_angle_triples:
                        continue
                    seen_angle_triples.add(angle_key)
                a, o, b = orient_angle(angle.a, angle.o, angle.b, sym, which)
                arc_attrs: dict[str, str] = {
                    "data-role": "mark-angle",
                    "data-angle": f"{angle.a},{angle.o},{angle.b}",
                }
                if group:
                    arc_attrs["data-group"] = str(group)
                _append_angle_arc(svg, a, o, b, pt, stroke, n_arcs, extra_attrs=arc_attrs)
                if drawn_circles is not None:
                    # The arc mark's own extent -- not previously registered,
                    # so a LabelAngle's placement (or any other label) had
                    # nothing stopping it from landing on top of the drawn
                    # arc stroke. full=True despite this being a narrow sweep
                    # (like MarkArcs/Sector, not a full ring): unlike an
                    # incidental decorative arc elsewhere in a dense diagram,
                    # this is the one obstacle a LabelAngle is *guaranteed* to
                    # sit near -- it's the arc marking the very angle being
                    # labeled -- so it should never get the reduced-clearance
                    # discount meant for arcs a label merely happens to pass.
                    ox, oy = pt(o)
                    outer_r = _ANGLE_ARC_R + (n_arcs - 1) * 5
                    drawn_circles.append((ox, oy, outer_r, True))
                    if drawn_angle_marks is not None:
                        drawn_angle_marks.append((len(drawn_circles) - 1, _angle_mark_chords(
                            pt(a), (ox, oy), pt(b), n_arcs)))

        case ir.MarkSegments(segs=segs, group=group, style=style, ticks=ticks):
            stroke = _color_from_style(style or group, styles) or "black"
            for seg_id in segs:
                if seg_id not in stmt_by_id:
                    _warn(warnings, f"Skipping MarkSegments for undefined '{seg_id}'")
                    continue
                a, b = seg_endpoints(seg_id, stmt_by_id)
                mark_attrs: dict[str, str] = {
                    "data-role": "mark-segment",
                    "data-segment": seg_id,
                }
                if group:
                    mark_attrs["data-group"] = str(group)
                if ticks is not None:
                    # Explicit count: always plain tick marks, no palette cap.
                    mark_attrs["data-ticks"] = str(ticks)
                    _append_seg_ticks(svg, a, b, pt, stroke, ticks, extra_attrs=mark_attrs)
                elif group and group.startswith("parallel"):
                    # Parallel segments: use chevron marks (incrementing count per group)
                    n_chevrons = group_chevron_counts.get(group, 1)
                    if chevron_flips and (group, seg_id) in chevron_flips:
                        a, b = b, a
                    _append_seg_chevrons(svg, a, b, pt, stroke, n_chevrons, extra_attrs=mark_attrs)
                else:
                    # Equal-length segments: dispatch on mark symbol
                    mark_sym = group_mark_symbols.get(group, "|") if group else "|"
                    n_slashes = mark_sym.count("s")
                    n_ticks = mark_sym.count("|")
                    if n_slashes:
                        _append_seg_slash(svg, a, b, pt, stroke, extra_attrs=mark_attrs)
                    if n_ticks:
                        _append_seg_ticks(svg, a, b, pt, stroke, n_ticks, extra_attrs=mark_attrs)

        case ir.MarkArcs(arcs=arcs, group=group, style=style, ticks=ticks):
            stroke = _color_from_style(style or group, styles) or "black"
            for arc_id in arcs:
                if arc_id not in stmt_by_id:
                    _warn(warnings, f"Skipping MarkArcs for undefined '{arc_id}'")
                    continue
                if not isinstance(stmt_by_id[arc_id], ARC_STMT_TYPES):
                    _warn(warnings, f"Skipping MarkArcs: '{arc_id}' is not an arc/sector")
                    continue
                n = ticks if ticks is not None else (group_tick_counts or {}).get(group, 1)
                mark_attrs: dict[str, str] = {
                    "data-role": "mark-arc",
                    "data-arc": arc_id,
                }
                if group:
                    mark_attrs["data-group"] = str(group)
                if ticks is not None:
                    mark_attrs["data-ticks"] = str(ticks)
                if not scale.iso:
                    _warn(warnings, f"Skipping MarkArcs ticks for '{arc_id}': not yet supported with Canvas.aspect")
                    continue
                _append_arc_ticks(svg, arc_id, sym, gxy, scale, stroke, n, extra_attrs=mark_attrs)

        case ir.LabelPoint(p=p, text=text, pos=pos, style=style, show_coords=show_coords):
            if p not in sym:
                _warn(warnings, f"Skipping LabelPoint for undefined '{p}'")
                return
            label = text if text is not None else default_point_label(p)
            if show_coords and p in coords:
                gx_val, gy_val = coords[p]
                label = label + _fmt_coord_pair(gx_val, gy_val)
            px, py = pt(p)
            if not pos or pos == "auto":
                angles = (incident_angles or {}).get(p, [])
                wedges = (angle_mark_wedges or {}).get(p, [])
                direction = _auto_label_direction(angles, wedges)
                ox, oy = _angle_to_offset(direction, _LABEL_OFFSET)
                anchor = _angle_to_anchor(direction)
            else:
                ox, oy = _label_offset(pos, _LABEL_OFFSET)
                anchor = _pos_to_anchor(pos)
            color = _color_from_style(style, styles) or "black"
            lp = _make_label_placement(
                x=px + ox, y=py + oy, text=label, color=color, anchor=anchor,
                attrs={"data-role": "label-point", "data-for": p},
            )
            lp.owner_point = (px, py)
            if pending_labels is not None:
                pending_labels.append(lp)
            else:
                _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                      font_family=font_family, math_glyph=lp.math_glyph)

        case ir.LabelAngle(angle=angle, text=text, pos=pos, style=style, which=label_which):
            missing = [pid for pid in (angle.a, angle.o, angle.b) if pid not in sym]
            if missing:
                _warn(warnings, f"Skipping LabelAngle for undefined {missing!r}")
                return
            a_id, o_id, b_id = orient_angle(angle.a, angle.o, angle.b, sym, label_which)
            ox_g, oy_g = coords.get(o_id, helpers.get(o_id, (0, 0)))
            ax_g, ay_g = coords.get(a_id, helpers.get(a_id, (0, 0)))
            bx_g, by_g = coords.get(b_id, helpers.get(b_id, (0, 0)))
            # Place label along bisector direction, beyond the arc marker
            # Directions are measured as they appear on the page: with unequal
            # axis scales a construction-space angle is not the visual one.
            if scale.iso:
                vax, vay, vbx, vby, ray_unit = ax_g - ox_g, ay_g - oy_g, bx_g - ox_g, by_g - oy_g, scale.sx
            else:
                vax, vay = (ax_g - ox_g) * scale.sx, (ay_g - oy_g) * scale.sy
                vbx, vby = (bx_g - ox_g) * scale.sx, (by_g - oy_g) * scale.sy
                ray_unit = 1.0
            da = math.atan2(vay, vax)
            db = math.atan2(vby, vbx)
            bisector = _bisector_angle(da, db)
            # Scale the stand-off to the angle's own rays so a short ray (a tight
            # construction, a small polygon) can't push the label past its
            # vertex's neighborhood and into unrelated geometry -- cap it at the
            # usual fixed offset so normal-sized angles render as before.
            ray_a_px = math.hypot(vax, vay) * ray_unit
            ray_b_px = math.hypot(vbx, vby) * ray_unit
            label_r = min(_ANGLE_LABEL_R, _ANGLE_LABEL_FRAC * min(ray_a_px, ray_b_px))
            label_r = max(label_r, _ANGLE_LABEL_R_MIN)
            vertex_px = gxy(ox_g, oy_g)
            # SVG-space unit direction of the bisector -- same sign convention
            # as the lx/ly offset below (y negated for SVG's flipped axis) --
            # recorded as this label's ideal axis for _gravitate_to_ideal_axis.
            bisector_dir = (math.cos(bisector), -math.sin(bisector))
            lx, ly = vertex_px
            lx += bisector_dir[0] * label_r
            ly += bisector_dir[1] * label_r
            label_text = text or ""
            color = _color_from_style(style, styles) or "black"
            lp = _make_label_placement(
                x=lx, y=ly, text=label_text, color=color, anchor="middle",
                attrs={"data-role": "label-angle", "data-for": f"{angle.a},{angle.o},{angle.b}"},
                pin_point=vertex_px,
                ideal_dir=bisector_dir,
            )
            a_px, b_px = gxy(ax_g, ay_g), gxy(bx_g, by_g)
            len_a = math.hypot(a_px[0] - vertex_px[0], a_px[1] - vertex_px[1]) or 1.0
            len_b = math.hypot(b_px[0] - vertex_px[0], b_px[1] - vertex_px[1]) or 1.0
            lp.wedge_rays = (
                ((a_px[0] - vertex_px[0]) / len_a, (a_px[1] - vertex_px[1]) / len_a),
                ((b_px[0] - vertex_px[0]) / len_b, (b_px[1] - vertex_px[1]) / len_b),
            )
            lp.wedge_half = ((db - da) % (2 * math.pi)) / 2
            lp.angle_r_max = max(label_r, min(0.9 * min(len_a, len_b), _ANGLE_LABEL_R_CEILING))
            fit_r = _fit_angle_label_radius(lp, label_r, max(label_r, 0.9 * min(len_a, len_b)))
            lp.x, lp.y = vertex_px[0] + bisector_dir[0] * fit_r, vertex_px[1] + bisector_dir[1] * fit_r
            if pending_labels is not None:
                pending_labels.append(lp)
            else:
                _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                      font_family=font_family, math_glyph=lp.math_glyph)

        case ir.LabelSegment(seg=seg_id, text=text, pos=pos, direction=direction, style=style):
            if seg_id not in stmt_by_id:
                _warn(warnings, f"Skipping LabelSegment for undefined '{seg_id}'")
                return
            pos = segment_label_position(seg_id, pos, warnings)
            arc_anchor = label_segment_arc_anchor(seg_id, stmt_by_id, sym, pos)
            if arc_anchor is not None:
                cx_g, cy_g, px_g, py_g, _r_g = arc_anchor
                dx, dy = px_g - cx_g, py_g - cy_g
                if not scale.iso:
                    # The outward normal of the stretched circle (an ellipse) is
                    # (dx/sx, dy/sy), not the construction-space radial direction.
                    dx, dy = dx / scale.sx, dy / scale.sy
                mag = math.hypot(dx, dy) or 1
                lx, ly = gxy(px_g, py_g)
                lx += (dx / mag) * _LABEL_OFFSET
                ly -= (dy / mag) * _LABEL_OFFSET  # SVG y is flipped vs. geometry y
                label_text = text or ""
                color = _color_from_style(style, styles) or "black"
                lp = _make_label_placement(
                    x=lx, y=ly, text=label_text, color=color, anchor="middle",
                    attrs={"data-role": "label-segment", "data-for": seg_id},
                )
                _set_arc_attachment(lp, stmt_by_id[seg_id], seg_id, sym, gxy, scale, pos, 1.0)
                if pending_labels is not None:
                    pending_labels.append(lp)
                else:
                    _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                          font_family=font_family, math_glyph=lp.math_glyph)
                return
            endpoints = line_label_endpoints(seg_id, stmt_by_id, helpers)
            if endpoints is None:
                _warn(warnings, f"Skipping LabelSegment: '{seg_id}' is not a labelable segment/ray/line/arc/sector")
                return
            a, b = endpoints
            ax, ay = pt(a)
            bx, by = pt(b)
            # The label spot on the line: the midpoint, or ``pos`` of the way from the first
            # endpoint to the second (0-1, the same meaning as tkz's ``pos=``), then offset
            # perpendicular
            slot_t = 0.5 if pos is None else pos
            mx, my = ax + (bx - ax) * slot_t, ay + (by - ay) * slot_t
            away_from = DERIVED_REGISTRY.label_away_from(sym, seg_id)
            away = (
                away_normal((ax, ay), (bx, by), gxy(*away_from))
                if away_from is not None else None
            )
            if away is not None:
                # A registered kind names a point this segment's label must
                # avoid (the registry's ``label_away_from`` hook; e.g. a
                # prism dimension label avoids the prism's projected center):
                # the whole label box on the far side of the segment's line --
                # wholly outside the silhouette for a prism silhouette edge.
                # Measured on the page, so unequal axis scales are accounted for.
                ux, uy = away
                lp = _make_label_placement(
                    x=mx, y=my, text=text or "", color=_color_from_style(style, styles) or "black",
                    anchor="middle", attrs={"data-role": "label-segment", "data-for": seg_id},
                )
                lp.x, lp.y = away_label_center(
                    (ax, ay), (bx, by), (ux, uy), lp.width_est, lp.height_est, _AWAY_LABEL_GAP,
                )
                if pending_labels is not None:
                    pending_labels.append(lp)
                else:
                    _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                          font_family=font_family, math_glyph=lp.math_glyph)
                return
            dx, dy = bx - ax, by - ay
            mag = math.hypot(dx, dy) or 1
            # Perpendicular (rotated 90° CCW in screen coords)
            nx, ny = -dy / mag, dx / mag
            # Choose the side with fewer surrounding points
            other_pts = [
                pt(pid)
                for pid in list(coords.keys()) + list(helpers.keys())
                if pid not in (a, b)
            ]
            side = _segment_label_side(mx, my, nx, ny, other_pts)
            if direction != "auto":
                # Prefer the normal pointing toward the requested compass direction.
                ox, oy = _label_offset(direction, 1.0)
                projection = nx * ox + ny * oy
                if abs(projection) > 1e-9:
                    side = 1 if projection > 0 else -1
            label_text = text or ""
            lx = mx + nx * _LABEL_OFFSET * side
            ly = my + ny * _LABEL_OFFSET * side
            color = _color_from_style(style, styles) or "black"
            lp = _make_label_placement(
                x=lx, y=ly, text=label_text, color=color, anchor="middle",
                attrs={"data-role": "label-segment", "data-for": seg_id},
            )
            if pending_labels is not None:
                slots = _SEGMENT_LABEL_SLOTS if pos is None else (slot_t,)
                lp.attach_segment, lp.attach_normal, lp.attach_slots = (ax, ay, bx, by), (nx, ny), slots
                if drawn_segments is not None:
                    _pick_segment_label_slot(
                        lp, (ax, ay, bx, by), (nx, ny), side,
                        _LabelObstacles(drawn_segments, drawn_circles or [], drawn_ellipses or [], [], pending_labels),
                        slots=slots,
                    )
                pending_labels.append(lp)
            else:
                _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                      font_family=font_family, math_glyph=lp.math_glyph)

        case ir.LabelFreeText(text=text, at=at, shape_id=cof, style=style):
            if at is not None:
                lx, ly = gxy(float(at[0]), float(at[1]))
            else:
                obj = sym.get(cof)
                if obj is None:
                    _warn(warnings, f"Skipping LabelFreeText: shape '{cof}' not in sym")
                    return
                cx, cy = centroid_of_obj(obj)
                lx, ly = gxy(cx, cy)
            label_text = text or ""
            color = _color_from_style(style, styles) or "black"
            attrs = {"data-role": "label-free-text"}
            font_size = _font_size_from_style(style, styles)
            if font_size is not None:
                attrs["font-size"] = str(font_size)
            lp = _make_label_placement(
                x=lx, y=ly, text=label_text, color=color, anchor="middle",
                attrs=attrs,
            )
            if at is None:
                lp.prefer_corner = op.corner_of is not None
                _anchor_owner(lp, obj, cof, sym, gxy, scale)
            lp.free_origin = (lp.x, lp.y)
            if pending_labels is not None:
                pending_labels.append(lp)
            else:
                _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                      font_family=font_family, math_glyph=lp.math_glyph)

        case ir.LabelAlongArc(arc=arc_id, text=text, side=side, pos=pos, flip=flip, style=style):
            if arc_id not in stmt_by_id:
                _warn(warnings, f"Skipping LabelAlongArc for undefined '{arc_id}'")
                return
            if not isinstance(stmt_by_id[arc_id], ARC_STMT_TYPES):
                _warn(warnings, f"Skipping LabelAlongArc: '{arc_id}' is not an arc/sector")
                return
            color = _color_from_style(style, styles) or "black"
            if not arc_text_is_layoutable(text) or not scale.iso:
                # No per-glyph advances exist for this string (mathtext or a
                # sub/superscript) -- fall back to the same single-label
                # placement LabelSegment's arc branch uses. Unlike the
                # curved path below, this DOES go through pending_labels, so
                # it gets the usual nudge/collision pass.
                _warn(
                    warnings,
                    f"LabelAlongArc: {text!r} cannot be laid out per glyph"
                    + ("" if scale.iso else " (curved text is not yet supported with Canvas.aspect)")
                    + "; placing a single label at the arc anchor",
                )
                cx_g, cy_g, px_g, py_g, _r_g = label_segment_arc_anchor(arc_id, stmt_by_id, sym, pos)
                dx, dy = px_g - cx_g, py_g - cy_g
                if not scale.iso:
                    # The outward normal of the stretched circle (an ellipse) is
                    # (dx/sx, dy/sy), not the construction-space radial direction.
                    dx, dy = dx / scale.sx, dy / scale.sy
                mag = math.hypot(dx, dy) or 1
                sgn = 1.0 if side == "outside" else -1.0
                lx, ly = gxy(px_g, py_g)
                lx += (dx / mag) * _LABEL_OFFSET * sgn
                ly -= (dy / mag) * _LABEL_OFFSET * sgn  # SVG y is flipped vs. geometry y
                lp = _make_label_placement(
                    x=lx, y=ly, text=text, color=color, anchor="middle",
                    attrs={"data-role": "label-along-arc", "data-for": arc_id},
                )
                _set_arc_attachment(lp, stmt_by_id[arc_id], arc_id, sym, gxy, scale,
                                    None if abs(pos - 0.5) < 1e-9 else pos, sgn)
                if pending_labels is not None:
                    pending_labels.append(lp)
                else:
                    _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                          font_family=font_family, math_glyph=lp.math_glyph)
                return
            _append_arc_text(
                svg, arc_id, sym, gxy, scale, text, color,
                side=side, pos=pos, flip=flip, font_family=font_family,
            )

        case ir.DrawBrace(p1=p1, p2=p2, direction=direction, label=label, style=style, width=width):
            pts_px = {
                key: gxy(*value)
                for key, value in brace_quadratic_points(
                    (float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1])), direction,
                    width=width,
                ).items()
            }
            attrs = _stroke_attrs(style, styles)
            attrs.pop("marker-end", None)
            attrs.pop("marker-start", None)
            ET.SubElement(svg, "path", {
                "data-role": "brace",
                "d": _brace_svg_path(pts_px),
                "fill": "none",
                **attrs,
            })
            if label:
                tx, ty = pts_px["tip"]
                # Push the label further out along the same tip-vs-baseline
                # direction the brace already bulges toward, so it doesn't
                # sit centered exactly on the brace's point (was: tx, ty
                # used unmodified, label overlapping the tip) -- same
                # "offset a label away from the geometry it annotates"
                # pattern as LabelSegment above, reusing _LABEL_OFFSET.
                sx, sy = pts_px["start"]
                ex, ey = pts_px["end"]
                mx, my = (sx + ex) / 2, (sy + ey) / 2
                dx, dy = tx - mx, ty - my
                mag = math.hypot(dx, dy) or 1
                lx = tx + (dx / mag) * _LABEL_OFFSET
                ly = ty + (dy / mag) * _LABEL_OFFSET
                color = _color_from_style(style, styles) or "black"
                lp = _make_label_placement(
                    x=lx, y=ly, text=label, color=color, anchor="middle",
                    attrs={"data-role": "label-brace"},
                )
                if pending_labels is not None:
                    pending_labels.append(lp)
                else:
                    _append_label(svg, lp.x, lp.y, lp.text, lp.color, anchor=lp.anchor, extra_attrs=lp.attrs,
                          font_family=font_family, math_glyph=lp.math_glyph)


# ---------------------------------------------------------------------------
# Mark helpers
# ---------------------------------------------------------------------------

def _append_right_angle_mark(
    svg: ET.Element,
    a_id: str,
    o_id: str,
    b_id: str,
    pt,
    stroke: str,
    extra_attrs: dict[str, str] | None = None,
) -> None:
    """Draw a small square at vertex o between rays oa and ob."""
    ox, oy = pt(o_id)
    ax, ay = pt(a_id)
    bx, by = pt(b_id)

    def unit(dx: float, dy: float) -> tuple[float, float]:
        m = math.hypot(dx, dy) or 1
        return dx / m, dy / m

    ux, uy = unit(ax - ox, ay - oy)
    vx, vy = unit(bx - ox, by - oy)
    s = _RA_SIZE
    # Four corners of the square
    p1 = (ox + ux * s, oy + uy * s)
    p2 = (ox + ux * s + vx * s, oy + uy * s + vy * s)
    p3 = (ox + vx * s, oy + vy * s)
    d = (
        f"M {p1[0]:.2f} {p1[1]:.2f} "
        f"L {p2[0]:.2f} {p2[1]:.2f} "
        f"L {p3[0]:.2f} {p3[1]:.2f}"
    )
    ET.SubElement(svg, "path", {
        **(extra_attrs or {}),
        "d": d,
        "stroke": stroke,
        "stroke-width": "1.5",
        "fill": "none",
    })


def _append_angle_arc(
    svg: ET.Element,
    a_id: str,
    o_id: str,
    b_id: str,
    pt,
    stroke: str,
    n_arcs: int,
    extra_attrs: dict[str, str] | None = None,
) -> None:
    """Draw n_arcs concentric arcs at vertex o from ray oa to ray ob.

    orient_angle() has already ensured that the CCW sweep from a→b in SymPy
    (y-up) math coords traces the requested arc (interior/exterior).  In SVG
    pixel coords (y-down) that same CCW sweep becomes CW, so:
      - angles computed from pixel coords are negated relative to math angles
      - diff_svg = 2π − diff_math, flipping large/small
      - the correct draw direction is sweep=0 (CCW in SVG = CW visually = CCW in math)
      - large_arc must be flipped: 0 when diff_svg > π (i.e. the complement ≤ π)
    """
    ox, oy = pt(o_id)
    ax, ay = pt(a_id)
    bx, by = pt(b_id)

    # Angles in SVG pixel space (y-down), so negated vs. math space
    angle_a = math.atan2(ay - oy, ax - ox)
    angle_b = math.atan2(by - oy, bx - ox)

    # diff_svg = 2π − diff_math, so large when the math interior arc is small
    diff = (angle_b - angle_a) % (2 * math.pi)
    # We want large_arc=0 when the intended arc ≤ 180° (diff_svg > π → complement ≤ π)
    large_arc = 0 if diff > math.pi else 1

    for i in range(n_arcs):
        r = _ANGLE_ARC_R + i * 5
        sx = ox + r * math.cos(angle_a)
        sy = oy + r * math.sin(angle_a)
        ex = ox + r * math.cos(angle_b)
        ey = oy + r * math.sin(angle_b)
        # sweep=0 (CCW in SVG pixel space) corresponds to CCW in math space = interior
        d = f"M {sx:.2f} {sy:.2f} A {r:.2f} {r:.2f} 0 {large_arc} 0 {ex:.2f} {ey:.2f}"
        ET.SubElement(svg, "path", {
            **(extra_attrs or {}),
            "d": d,
            "stroke": stroke,
            "stroke-width": "1.5",
            "fill": "none",
        })


def _append_seg_slash(
    svg: ET.Element,
    a_id: str,
    b_id: str,
    pt,
    stroke: str,
    extra_attrs: dict[str, str] | None = None,
) -> None:
    """Draw a diagonal slash mark at the midpoint of segment AB.

    The slash is a short line drawn at 45° from the segment direction — visually
    distinct from the perpendicular tick mark.  This corresponds to the ``s``
    mark symbol in tkz-euclide's set ``["|", "||", "|||", "s", "s|", "s||"]``.
    """
    ax, ay = pt(a_id)
    bx, by = pt(b_id)
    mx, my = (ax + bx) / 2, (ay + by) / 2
    dx, dy = bx - ax, by - ay
    mag = math.hypot(dx, dy) or 1
    # Unit vector along the segment
    along_x, along_y = dx / mag, dy / mag
    # Perpendicular unit vector
    perp_x, perp_y = -dy / mag, dx / mag
    # Slash direction: bisect between along and perp (45° from segment)
    slash_x = (along_x + perp_x) / math.sqrt(2)
    slash_y = (along_y + perp_y) / math.sqrt(2)
    # Half-length of slash line
    half = _TICK_LEN
    ET.SubElement(svg, "line", {
        **(extra_attrs or {}),
        "x1": f"{mx - slash_x * half:.2f}",
        "y1": f"{my - slash_y * half:.2f}",
        "x2": f"{mx + slash_x * half:.2f}",
        "y2": f"{my + slash_y * half:.2f}",
        "stroke": stroke,
        "stroke-width": "1.5",
    })


def _append_seg_ticks(
    svg: ET.Element,
    a_id: str,
    b_id: str,
    pt,
    stroke: str,
    n_ticks: int,
    extra_attrs: dict[str, str] | None = None,
) -> None:
    """Draw n_ticks perpendicular tick marks at the midpoint of segment AB.

    No upper bound on n_ticks — strokes are evenly spaced along AB regardless
    of count (see MarkSegments.ticks)."""
    spacing = 4  # px between multiple ticks
    for (x1, y1), (x2, y2) in tick_mark_segments(pt(a_id), pt(b_id), n_ticks, _TICK_LEN, spacing):
        ET.SubElement(svg, "line", {
            **(extra_attrs or {}),
            "x1": f"{x1:.2f}",
            "y1": f"{y1:.2f}",
            "x2": f"{x2:.2f}",
            "y2": f"{y2:.2f}",
            "stroke": stroke,
            "stroke-width": "1.5",
        })


def _append_arc_ticks(
    svg: ET.Element,
    arc_id: str,
    sym: SymTable,
    gxy,
    scale: _Scale,
    stroke: str,
    n_ticks: int,
    extra_attrs: dict[str, str] | None = None,
) -> None:
    """Draw n_ticks tick marks straddling the arc's midpoint (radial on a
    circular arc, along the ellipse's own normal on an elliptical one).

    Unlike _append_seg_ticks, this takes the arc id and the raw gxy/scale
    projection rather than two point ids and pt(): arcs are drawn from raw
    coordinates and have no named endpoint helpers to resolve. tick_mark_arcs()
    works in geometry space, so the pixel constants convert by /scale — gxy is
    a uniform scale + y-flip, so the projected strokes come out the same
    visual size as _append_seg_ticks' (_TICK_LEN px half-length, 4px apart).
    """
    if isinstance(sym[arc_id], (EllipticalArc, EllipticalSector)):
        ecx, ecy, hr, vr, s_deg, e_deg, _sx, _sy = elliptical_arc_params(arc_id, sym)
        strokes = tick_mark_elliptical_arcs(
            ecx, ecy, hr, vr, s_deg, e_deg, n_ticks, _TICK_LEN / scale.sx, 4.0 / scale.sx
        )
    else:
        cx, cy, r, s_deg, e_deg, _sx, _sy = arc_params(arc_id, sym)
        strokes = tick_mark_arcs(
            cx, cy, r, s_deg, e_deg, n_ticks, _TICK_LEN / scale.sx, 4.0 / scale.sx
        )
    for (x1, y1), (x2, y2) in strokes:
        px1, py1 = gxy(x1, y1)
        px2, py2 = gxy(x2, y2)
        ET.SubElement(svg, "line", {
            **(extra_attrs or {}),
            "x1": f"{px1:.2f}",
            "y1": f"{py1:.2f}",
            "x2": f"{px2:.2f}",
            "y2": f"{py2:.2f}",
            "stroke": stroke,
            "stroke-width": "1.5",
        })


def _append_seg_chevrons(
    svg: ET.Element,
    a_id: str,
    b_id: str,
    pt,
    stroke: str,
    n_chevrons: int,
    extra_attrs: dict[str, str] | None = None,
) -> None:
    """Draw n_chevrons directional chevron marks at the midpoint of segment AB."""
    spacing = 4  # px between multiple chevrons
    for (x1, y1), (x2, y2) in chevron_mark_strokes(
        pt(a_id), pt(b_id), n_chevrons, _CHEVRON_TIP, _CHEVRON_BACK, _CHEVRON_WING, spacing
    ):
        ET.SubElement(svg, "line", {
            **(extra_attrs or {}),
            "x1": f"{x1:.2f}",
            "y1": f"{y1:.2f}",
            "x2": f"{x2:.2f}",
            "y2": f"{y2:.2f}",
            "stroke": stroke,
            "stroke-width": "1.5",
        })


# ---------------------------------------------------------------------------
# Label helpers
# ---------------------------------------------------------------------------

def _append_label(
    svg: ET.Element,
    x: float,
    y: float,
    text: str,
    color: str,
    anchor: str = "middle",
    extra_attrs: dict[str, str] | None = None,
    font_family: str = "serif",
    math_glyph: MathGlyph | None = None,
) -> None:
    """Append a label element to *svg*.

    If *math_glyph* is provided (a pre-rendered mathtext path), emit a ``<g>``
    containing a ``<path>`` using the glyph's ``d`` string, positioned so that
    the label is horizontally anchored per *anchor* and vertically centred on *y*.
    Otherwise, fall back to a ``<text>`` element with tspan LaTeX substitutions.
    """
    if math_glyph is not None:
        _append_math_label(svg, x, y, color, anchor, extra_attrs or {}, math_glyph)
    else:
        font_size = (extra_attrs or {}).get("font-size", _FONT_SIZE)
        el = ET.SubElement(svg, "text", {
            **(extra_attrs or {}),
            "x": f"{x:.2f}",
            "y": f"{y:.2f}",
            "font-family": font_family,
            "font-size": str(font_size),
            "fill": color,
            "text-anchor": anchor,
            "dominant-baseline": "central",
        })
        _build_tspans(el, text)


def _append_math_label(
    svg: ET.Element,
    x: float,
    y: float,
    color: str,
    anchor: str,
    extra_attrs: dict[str, str],
    glyph: MathGlyph,
) -> None:
    """Emit a mathtext glyph as a ``<g><path /></g>`` at the requested position.

    The path's local coordinate system has its origin at the left edge of the
    glyph bounding box, at the SVG pixel row corresponding to the top of the
    bounding box.  We apply a ``translate`` transform to position it correctly:

    * Horizontally: honour *anchor* (start/middle/end) relative to *x*.
    * Vertically: centre the glyph on *y* (matching ``dominant-baseline:central``
      used by the ``<text>`` path).
    """
    # Horizontal offset based on anchor
    if anchor == "middle":
        tx = x - glyph.x_min - glyph.width / 2
    elif anchor == "end":
        tx = x - glyph.x_min - glyph.width
    else:  # "start"
        tx = x - glyph.x_min

    # Vertical: centre glyph height on y
    ty = y - glyph.y_min - glyph.height / 2

    g = ET.SubElement(svg, "g", {
        **extra_attrs,
        "transform": f"translate({tx:.3f},{ty:.3f})",
    })
    ET.SubElement(g, "path", {
        "d": glyph.d,
        "fill": color,
    })


_ARC_TEXT_OFFSET = 8  # px — radial clearance from the curve to the glyph
                      # centers. Smaller than _LABEL_OFFSET (12) because the
                      # glyphs hug the curve instead of sitting as one box.


def _append_arc_text(
    svg: ET.Element,
    arc_id: str,
    sym: SymTable,
    gxy,
    scale: _Scale,
    text: str,
    color: str,
    *,
    side: str,
    pos: float,
    flip: bool | None,
    font_family: str,
) -> None:
    """Emit arc text as one rotated <text> per glyph inside a wrapper <g>.

    Emitted DIRECTLY into svg, not via pending_labels: _LabelPlacement has no
    rotation, and _resolve_label_collisions/_nudge_labels_from_lines translate
    placements freely, which would slide the glyph run off the curve.
    Consequences: arc text paints below every deferred label (they are all
    appended after the op loop), and the collision system cannot see it.

    Each glyph is guaranteed plain (no $, \\command, {}, _, ^) by the
    arc_text_is_layoutable() gate the caller already applied, so a glyph's
    text is set directly rather than routed through _build_tspans.
    """
    glyphs = arc_text_glyphs(text, _FONT_SIZE / scale.sx)  # advances in geometry units
    advances = [adv for _, adv in glyphs]
    offset = _ARC_TEXT_OFFSET / scale.sx
    if isinstance(sym[arc_id], (EllipticalArc, EllipticalSector)):
        ecx, ecy, hr, vr, s_deg, e_deg, _sx, _sy = elliptical_arc_params(arc_id, sym)
        layout = elliptical_arc_text_glyph_layout(
            ecx, ecy, hr, vr, s_deg, e_deg, advances,
            pos=pos, offset=offset, side=side, flip=flip,
        )
    else:
        cx, cy, r, s_deg, e_deg, _sx, _sy = arc_params(arc_id, sym)
        layout = arc_text_glyph_layout(
            cx, cy, r, s_deg, e_deg, advances,
            pos=pos, offset=offset, side=side, flip=flip,
        )
    g = ET.SubElement(svg, "g", {"data-role": "label-along-arc", "data-for": arc_id})
    boxes: list[tuple[float, float, float, float]] = []
    for (ch, adv), (gx_g, gy_g, rot_geo) in zip(glyphs, layout):
        px, py = gxy(gx_g, gy_g)
        rot_svg = -rot_geo  # gy() is y-flipped: screen-CCW == SVG rotate(-)
        w = adv * scale.sx  # advance back in px
        h = float(_FONT_SIZE)
        # AABB of a w x h box rotated about its own center.
        c, s = abs(math.cos(math.radians(rot_svg))), abs(math.sin(math.radians(rot_svg)))
        hx, hy = (w / 2) * c + (h / 2) * s, (w / 2) * s + (h / 2) * c
        boxes.append((px - hx, py - hy, px + hx, py + hy))
        if not ch.strip():
            continue  # whitespace advances the cursor, emits nothing
        el = ET.SubElement(g, "text", {
            "x": f"{px:.2f}",
            "y": f"{py:.2f}",
            "font-family": font_family,
            "font-size": str(_FONT_SIZE),
            "fill": color,
            "text-anchor": "middle",
            "dominant-baseline": "central",
            "transform": f"rotate({rot_svg:.2f},{px:.2f},{py:.2f})",
        })
        el.text = ch
    if boxes:
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[2] for b in boxes)
        y1 = max(b[3] for b in boxes)
        # Stamp the union of the ROTATED glyph AABBs on the WRAPPER ONLY.
        # find_out_of_bounds_labels() walks root.iter() and reports every
        # element carrying data-bbox, so stamping the children too would
        # multiply one overflow into N. Children stay bare.
        g.set("data-bbox", f"{x0:.2f},{y0:.2f},{x1:.2f},{y1:.2f}")
        g.set("data-label-text", text)


def _build_tspans(parent: ET.Element, text: str) -> None:
    """Parse LaTeX math markup and populate parent with text/tspan children."""
    # Strip outer $...$ delimiters
    stripped = text.strip()
    if stripped.startswith("$") and stripped.endswith("$") and len(stripped) > 1:
        stripped = stripped[1:-1]

    # Apply command substitutions (Greek letters, symbols)
    segments = _parse_latex(stripped)
    for seg in segments:
        kind = seg["kind"]
        content = seg["content"]
        if kind == "text":
            _append_text_run(parent, content)
        elif kind == "sub":
            _append_tspan(parent, content, baseline_shift="sub", font_size="70%")
        elif kind == "sup":
            _append_tspan(parent, content, baseline_shift="super", font_size="70%")
        elif kind == "overline":
            _append_tspan(parent, content, text_decoration="overline")
        elif kind == "bold":
            _append_tspan(parent, content, font_weight="bold")
        elif kind == "italic":
            _append_tspan(parent, content, font_style="italic")


def _append_text_run(parent: ET.Element, text: str) -> None:
    """Append characters from a plain-text run, italicising lone letters."""
    # Split into italic (single letter) and upright (everything else) runs
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isalpha() and (i == 0 or not text[i - 1].isalpha()) and (i + 1 >= len(text) or not text[i + 1].isalpha()):
            # Single isolated letter → italic
            span = ET.SubElement(parent, "tspan", {"font-style": "italic"})
            span.text = ch
        else:
            # Append to parent directly
            if len(parent) == 0:
                parent.text = (parent.text or "") + ch
            else:
                last = parent[-1]
                last.tail = (last.tail or "") + ch
        i += 1


def _append_tspan(
    parent: ET.Element,
    content: str,
    baseline_shift: str | None = None,
    font_size: str | None = None,
    text_decoration: str | None = None,
    font_weight: str | None = None,
    font_style: str | None = None,
) -> None:
    attrs: dict[str, str] = {}
    if baseline_shift:
        attrs["baseline-shift"] = baseline_shift
    if font_size:
        attrs["font-size"] = font_size
    if text_decoration:
        attrs["text-decoration"] = text_decoration
    if font_weight:
        attrs["font-weight"] = font_weight
    if font_style:
        attrs["font-style"] = font_style
    span = ET.SubElement(parent, "tspan", attrs)
    span.text = content


# ---------------------------------------------------------------------------
# LaTeX parser
# ---------------------------------------------------------------------------

# Greek letters and common symbols → Unicode
_LATEX_UNICODE: dict[str, str] = {
    # Lowercase Greek
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ",
    "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    # Uppercase Greek
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    # Geometry symbols
    "triangle": "△", "angle": "∠", "perp": "⊥", "parallel": "∥",
    "sim": "∼", "cong": "≅",
    # Math symbols
    "degree": "°", "circ": "°", "infty": "∞", "cdot": "·", "times": "×",
    "leq": "≤", "geq": "≥", "neq": "≠", "approx": "≈",
    "pm": "±", "sqrt": "√",
    # Arrows
    "rightarrow": "→", "to": "→", "Rightarrow": "⇒",
    "leftarrow": "←", "Leftarrow": "⇐",
    "leftrightarrow": "↔", "Leftrightarrow": "⟺",
    "longrightarrow": "⟶", "longleftarrow": "⟵",
    # Formatting that becomes invisible/plain
    "left": "", "right": "", ",": " ", ";": " ", "!": "",
    "text": "",  # \text{...} handled below
}


def _parse_latex(s: str) -> list[dict]:
    """Parse a LaTeX string (without outer $) into a list of segments.

    Each segment is a dict with keys:
      - ``kind``: "text" | "sub" | "sup" | "overline"
      - ``content``: the (already-converted) string content
    """
    segments: list[dict] = []
    i = 0
    current_text = ""

    def flush():
        nonlocal current_text
        if current_text:
            segments.append({"kind": "text", "content": current_text})
            current_text = ""

    while i < len(s):
        ch = s[i]

        if ch == "\\":
            # LaTeX command
            i += 1
            # Read command name (letters only, or a single non-letter)
            if i < len(s) and s[i].isalpha():
                j = i
                while j < len(s) and s[j].isalpha():
                    j += 1
                cmd = s[i:j]
                i = j
                # Check for \overline{...} and arc/hat commands
                if cmd in ("overline", "widehat", "widetilde", "hat", "bar", "vec") and i < len(s) and s[i] == "{":
                    inner, i = _read_braced(s, i)
                    flush()
                    segments.append({"kind": "overline", "content": _apply_substitutions(inner)})
                elif cmd in ("textbf", "mathbf", "boldsymbol") and i < len(s) and s[i] == "{":
                    inner, i = _read_braced(s, i)
                    flush()
                    segments.append({"kind": "bold", "content": _apply_substitutions(inner)})
                elif cmd in ("textit", "mathit", "emph") and i < len(s) and s[i] == "{":
                    inner, i = _read_braced(s, i)
                    flush()
                    segments.append({"kind": "italic", "content": _apply_substitutions(inner)})
                elif cmd == "text" and i < len(s) and s[i] == "{":
                    # \text{...} → plain text (upright)
                    inner, i = _read_braced(s, i)
                    current_text += inner
                elif cmd == "frac" and i < len(s) and s[i] == "{":
                    # \frac{num}{den} → Unicode fraction if common, else num/den
                    num, i = _read_braced(s, i)
                    if i < len(s) and s[i] == "{":
                        den, i = _read_braced(s, i)
                    else:
                        den = ""
                    num = _apply_substitutions(num.strip())
                    den = _apply_substitutions(den.strip())
                    frac_unicode = {
                        ("1", "2"): "½", ("1", "3"): "⅓", ("2", "3"): "⅔",
                        ("1", "4"): "¼", ("3", "4"): "¾", ("1", "5"): "⅕",
                        ("2", "5"): "⅖", ("3", "5"): "⅗", ("4", "5"): "⅘",
                        ("1", "6"): "⅙", ("5", "6"): "⅚", ("1", "8"): "⅛",
                        ("3", "8"): "⅜", ("5", "8"): "⅝", ("7", "8"): "⅞",
                    }
                    current_text += frac_unicode.get((num, den), f"{num}/{den}")
                else:
                    current_text += _LATEX_UNICODE.get(cmd, cmd)
            else:
                if i < len(s):
                    current_text += _LATEX_UNICODE.get(s[i], s[i])
                    i += 1

        elif ch == "_":
            flush()
            i += 1
            if i < len(s) and s[i] == "{":
                inner, i = _read_braced(s, i)
            elif i < len(s) and s[i] == "\\":
                inner, i = _read_latex_cmd(s, i)
            elif i < len(s) and (s[i].isalnum() or s[i] == "_"):
                j = i
                while j < len(s) and (s[j].isalnum() or s[j] == "_"):
                    j += 1
                inner = s[i:j]
                i = j
            elif i < len(s):
                inner = s[i]
                i += 1
            else:
                inner = ""
            segments.append({"kind": "sub", "content": _apply_substitutions(inner)})

        elif ch == "^":
            flush()
            i += 1
            if i < len(s) and s[i] == "{":
                inner, i = _read_braced(s, i)
            elif i < len(s) and s[i] == "\\":
                inner, i = _read_latex_cmd(s, i)
            elif i < len(s) and (s[i].isalnum() or s[i] == "_"):
                j = i
                while j < len(s) and (s[j].isalnum() or s[j] == "_"):
                    j += 1
                inner = s[i:j]
                i = j
            elif i < len(s):
                inner = s[i]
                i += 1
            else:
                inner = ""
            segments.append({"kind": "sup", "content": _apply_substitutions(inner)})

        elif ch in "${}":
            i += 1  # skip dollar signs and bare braces

        else:
            current_text += ch
            i += 1

    flush()
    return segments


def _read_latex_cmd(s: str, i: int) -> tuple[str, int]:
    """Read a \\cmd (and optional {arg}) starting at s[i] where s[i]=='\\'.
    Returns (reconstructed_string, new_i) for use with _apply_substitutions."""
    assert s[i] == "\\"
    i += 1
    j = i
    while j < len(s) and s[j].isalpha():
        j += 1
    cmd = s[i:j]
    i = j
    if i < len(s) and s[i] == "{":
        arg, i = _read_braced(s, i)
        return f"\\{cmd}{{{arg}}}", i
    return f"\\{cmd}", i


def _read_braced(s: str, i: int) -> tuple[str, int]:
    """Read {content} starting at s[i] (where s[i]=='{'). Return (content, new_i)."""
    assert s[i] == "{"
    depth = 0
    j = i
    start = i + 1
    while j < len(s):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[start:j], j + 1
        j += 1
    return s[start:], len(s)


def _apply_substitutions(s: str) -> str:
    """Apply Unicode substitutions to a short string (e.g. inside sub/sup)."""
    result = ""
    i = 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            i += 1
            j = i
            while j < len(s) and s[j].isalpha():
                j += 1
            cmd = s[i:j]
            result += _LATEX_UNICODE.get(cmd, cmd)
            i = j
        else:
            result += s[i]
            i += 1
    return result


# ---------------------------------------------------------------------------
# Grid and axes
# ---------------------------------------------------------------------------

def _append_grid(
    svg: ET.Element,
    canvas: ir.Canvas,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
    gxy,
) -> None:
    x_step, y_step = canvas.grid_steps()
    x_span = grid_span(xmin, xmax, x_step)
    y_span = grid_span(ymin, ymax, y_step)
    if x_span is None or y_span is None:
        return
    gxmin, gxmax = x_span
    gymin, gymax = y_span

    x = gxmin
    while x <= gxmax + 1e-9:
        px1, py1 = gxy(x, gymin)
        px2, py2 = gxy(x, gymax)
        ET.SubElement(svg, "line", {
            "x1": f"{px1:.2f}", "y1": f"{py1:.2f}",
            "x2": f"{px2:.2f}", "y2": f"{py2:.2f}",
            "stroke": "#ccc", "stroke-width": "0.5",
        })
        x += x_step

    y = gymin
    while y <= gymax + 1e-9:
        px1, py1 = gxy(gxmin, y)
        px2, py2 = gxy(gxmax, y)
        ET.SubElement(svg, "line", {
            "x1": f"{px1:.2f}", "y1": f"{py1:.2f}",
            "x2": f"{px2:.2f}", "y2": f"{py2:.2f}",
            "stroke": "#ccc", "stroke-width": "0.5",
        })
        y += y_step


def _append_axes(
    svg: ET.Element,
    canvas: ir.Canvas,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
    gxy,
    scale: _Scale,
    font_family: str = "serif",
    drawn_segments: list[tuple[float, float, float, float]] | None = None,
    axis_segments: list[tuple[float, float, float, float]] | None = None,
    tick_label_boxes: list[tuple[float, float, float, float]] | None = None,
    tick_strokes: list[tuple[float, float, float, float]] | None = None,
) -> None:
    has_x = ymin <= 0 <= ymax
    has_y = xmin <= 0 <= xmax

    def arrow_line(x1, y1, x2, y2, both_ends=False, end_head=True):
        attrs = {
            "x1": f"{x1:.2f}", "y1": f"{y1:.2f}",
            "x2": f"{x2:.2f}", "y2": f"{y2:.2f}",
            "stroke": "black", "stroke-width": "1.5",
        }
        if end_head:
            attrs["marker-end"] = "url(#arrow)"
        if both_ends:
            attrs["marker-start"] = "url(#arrow-start)"
        ET.SubElement(svg, "line", attrs)
        if drawn_segments is not None:
            drawn_segments.append((x1, y1, x2, y2))
        if axis_segments is not None:
            axis_segments.append((x1, y1, x2, y2))

    # Ensure arrow marker is defined
    _ensure_arrow_marker(svg)

    if has_x:
        px1, py1 = gxy(xmin, 0)
        px2, py2 = gxy(xmax, 0)
        arrow_line(px1, py1, px2, py2, both_ends=xmin < 0, end_head=xmax > 0)
        if canvas.show_axis_labels:
            ET.SubElement(svg, "text", {
                "x": f"{px2 + 8:.2f}", "y": f"{py2:.2f}",
                "font-family": font_family, "font-size": str(_FONT_SIZE),
                "font-style": "italic", "dominant-baseline": "central",
            }).text = "x"

    if has_y:
        px1, py1 = gxy(0, ymin)
        px2, py2 = gxy(0, ymax)
        arrow_line(px1, py1, px2, py2, both_ends=ymin < 0, end_head=ymax > 0)
        if canvas.show_axis_labels:
            ET.SubElement(svg, "text", {
                "x": f"{px2:.2f}", "y": f"{py2 - 8:.2f}",
                "font-family": font_family, "font-size": str(_FONT_SIZE),
                "font-style": "italic", "text-anchor": "middle",
            }).text = "y"

    x_tick_step, y_tick_step = canvas.tick_steps()
    TICK_PX = _TICK_PX
    # NunitoSans line boxes in Chromium are ~15px for 11px ticks and
    # ~19px for 14px point labels. Allow for the excess on both sides
    # of a tick, together with the existing 2px clearance.
    tick_half_height = _TICK_LABEL_FONT_SIZE / 2 + 3

    if (canvas.show_ticks or canvas.show_tick_labels) and has_x:
        for x in tick_values(xmin, xmax, x_tick_step):
            px, py = gxy(x, 0)
            if canvas.show_ticks:
                if tick_strokes is not None:
                    tick_strokes.append((px, py - TICK_PX, px, py + TICK_PX))
                ET.SubElement(svg, "line", {
                    "x1": f"{px:.2f}", "y1": f"{py - TICK_PX:.2f}",
                    "x2": f"{px:.2f}", "y2": f"{py + TICK_PX:.2f}",
                    "stroke": "black", "stroke-width": "1",
                })
            if canvas.show_tick_labels:
                label_text = fmt_label_num(x)
                tx, ty = px, py + TICK_PX + 4
                ET.SubElement(svg, "text", {
                    "x": f"{tx:.2f}", "y": f"{ty:.2f}",
                    "font-family": font_family, "font-size": str(_TICK_LABEL_FONT_SIZE),
                    "text-anchor": "middle", "dominant-baseline": "hanging",
                }).text = label_text
                if tick_label_boxes is not None:
                    w = max(len(label_text), 1) * _TICK_LABEL_FONT_SIZE * 0.65
                    cy = ty + _TICK_LABEL_FONT_SIZE / 2
                    tick_label_boxes.append((tx - w / 2, cy - tick_half_height, tx + w / 2, cy + tick_half_height))

    if (canvas.show_ticks or canvas.show_tick_labels) and has_y:
        for y in tick_values(ymin, ymax, y_tick_step):
            px, py = gxy(0, y)
            if canvas.show_ticks:
                if tick_strokes is not None:
                    tick_strokes.append((px - TICK_PX, py, px + TICK_PX, py))
                ET.SubElement(svg, "line", {
                    "x1": f"{px - TICK_PX:.2f}", "y1": f"{py:.2f}",
                    "x2": f"{px + TICK_PX:.2f}", "y2": f"{py:.2f}",
                    "stroke": "black", "stroke-width": "1",
                })
            if canvas.show_tick_labels:
                label_text = fmt_label_num(y)
                tx, ty = px - TICK_PX - 3, py
                ET.SubElement(svg, "text", {
                    "x": f"{tx:.2f}", "y": f"{ty:.2f}",
                    "font-family": font_family, "font-size": str(_TICK_LABEL_FONT_SIZE),
                    "text-anchor": "end", "dominant-baseline": "central",
                }).text = label_text
                if tick_label_boxes is not None:
                    w = max(len(label_text), 1) * _TICK_LABEL_FONT_SIZE * 0.65
                    tick_label_boxes.append((tx - w, ty - tick_half_height, tx, ty + tick_half_height))


def _ensure_arrow_marker(svg: ET.Element) -> None:
    """Add an arrowhead marker to <defs> if not already present."""
    defs = svg.find("{http://www.w3.org/2000/svg}defs")
    if defs is None:
        defs = svg.find("defs")
    if defs is None:
        defs = ET.SubElement(svg, "defs")
        # Insert defs before other elements
        svg.remove(defs)
        svg.insert(0, defs)
    # Check if arrow marker already exists
    for child in defs:
        if child.get("id") == "arrow":
            return
    start_marker = ET.SubElement(defs, "marker", {
        "id": "arrow-start",
        "markerWidth": "8", "markerHeight": "8",
        "refX": "6", "refY": "3",
        "orient": "auto-start-reverse",
    })
    ET.SubElement(start_marker, "path", {
        "d": "M0,0 L0,6 L8,3 z",
        "fill": "black",
    })
    marker = ET.SubElement(defs, "marker", {
        "id": "arrow",
        "markerWidth": "8", "markerHeight": "8",
        "refX": "6", "refY": "3",
        "orient": "auto",
    })
    ET.SubElement(marker, "path", {
        "d": "M0,0 L0,6 L8,3 z",
        "fill": "black",
    })


# ---------------------------------------------------------------------------
# Line / ray clipping
# ---------------------------------------------------------------------------

def _clip_line_to_bounds(
    x1: float, y1: float, x2: float, y2: float,
    xmin: float, xmax: float, ymin: float, ymax: float,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Clip an infinite line (defined by two points) to the bounding box.

    Returns (cx1, cy1, cx2, cy2) or (None, None, None, None) if no intersection.
    Uses parametric line-clipping (Cohen-Sutherland-like parameter approach).
    """
    dx = x2 - x1
    dy = y2 - y1
    t_vals: list[float] = []

    # Collect all t values where the line crosses a box edge
    for edge_val, is_x, sign in [
        (xmin, True, 1), (xmax, True, -1),
        (ymin, False, 1), (ymax, False, -1),
    ]:
        denom = dx if is_x else dy
        if abs(denom) > 1e-12:
            t = ((edge_val - (x1 if is_x else y1)) / denom)
            t_vals.append(t)

    if len(t_vals) < 2:
        return None, None, None, None

    t_vals.sort()
    # Take the two widest t values that stay within the box
    candidates = []
    for t in t_vals:
        px = x1 + t * dx
        py = y1 + t * dy
        if xmin - 1e-9 <= px <= xmax + 1e-9 and ymin - 1e-9 <= py <= ymax + 1e-9:
            candidates.append((t, px, py))

    if len(candidates) < 2:
        return None, None, None, None

    (_, ax, ay), (_, bx, by) = candidates[0], candidates[-1]
    return ax, ay, bx, by


def _clip_ray_to_bounds(
    ox: float, oy: float, dx_: float, dy_: float,
    xmin: float, xmax: float, ymin: float, ymax: float,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Clip a ray (from origin in direction (dx_, dy_)) to the bounding box.

    Returns (ox, oy, ex, ey) — the ray starts at its origin and ends at
    the first box edge it hits (or None if the origin is outside).
    """
    dx = dx_ - ox
    dy = dy_ - oy
    t_max = float("inf")

    for edge_val, is_x in [
        (xmin, True), (xmax, True),
        (ymin, False), (ymax, False),
    ]:
        denom = dx if is_x else dy
        if abs(denom) > 1e-12:
            t = (edge_val - (ox if is_x else oy)) / denom
            if t > 0:
                t_max = min(t_max, t)

    if t_max == float("inf"):
        return None, None, None, None

    ex = ox + t_max * dx
    ey = oy + t_max * dy
    return ox, oy, ex, ey


# ---------------------------------------------------------------------------
# Style helpers
# ---------------------------------------------------------------------------

# Map TikZ thickness keywords to stroke-width values
_STROKE_WIDTHS = {"thin": "0.75", "thick": "2.5", "very thick": "3.5", "ultra thick": "5"}


def _ordered_stroke_width(width: float | str | None) -> str:
    """An ``ir.OrderedPolygon``'s stroke width as an SVG attribute: ``None``
    is the ordinary draw width (``_stroke_attrs``'s default), a keyword maps
    as a draw style's ``thin`` / ``thick`` does."""
    if width is None:
        return "1.5"
    if isinstance(width, str):
        return _STROKE_WIDTHS[width]
    return fmt_num(width)


def _font_size_from_style(style_key: str | None, styles: dict) -> float | None:
    """Extract a font-size override from a style key, or None if not
    found -- same lookup pattern as _color_from_style()."""
    if not style_key:
        return None
    if style_key in styles:
        return styles[style_key].get("font-size")
    return None


def _clips_to_own_extent(style_key: str | None, styles: dict) -> bool:
    """True if this style opts a LineThrough/Ray out of canvas-bounds
    extension, rendering only between its own two defining points instead.

    Default (no style, or no "clip" property) is today's behavior: extend
    to the diagram's canvas bounds.
    """
    if not style_key or style_key not in styles:
        return False
    return styles[style_key].get("clip") == "own_extent"


def _slugify_color(color: str) -> str:
    """Turn a CSS color string into a safe SVG id fragment."""
    return re.sub(r"[^a-zA-Z0-9]+", "-", color.strip()).strip("-").lower() or "black"


def _ensure_colored_arrow_marker(svg: ET.Element | None, color: str, *, start: bool) -> str:
    """Ensure a marker whose arrowhead fill matches ``color`` exists in <defs>; return its id.

    Arrowheads must match the line's stroke color — a black arrowhead on a
    colored line reads as a rendering glitch and defeats color-based
    differentiation for colorblind viewers who rely on line color as the
    distinguishing cue rather than position alone.
    """
    base = "arrowhead-start" if start else "arrowhead"
    if color == "black":
        return base
    marker_id = f"{base}-{_slugify_color(color)}"
    if svg is None:
        return marker_id

    defs = svg.find("{http://www.w3.org/2000/svg}defs")
    if defs is None:
        defs = svg.find("defs")
    if defs is None:
        defs = ET.SubElement(svg, "defs")
        svg.remove(defs)
        svg.insert(0, defs)

    for child in defs:
        if child.get("id") == marker_id:
            return marker_id

    if start:
        marker = ET.SubElement(defs, "marker", {
            "id": marker_id,
            "markerWidth": "8", "markerHeight": "6",
            "refX": "0", "refY": "3",
            "orient": "auto-start-reverse",
        })
    else:
        marker = ET.SubElement(defs, "marker", {
            "id": marker_id,
            "markerWidth": "8", "markerHeight": "6",
            "refX": "8", "refY": "3",
            "orient": "auto",
        })
    ET.SubElement(marker, "path", {
        "d": "M 0 0 L 8 3 L 0 6 Z",
        "fill": color,
    })
    return marker_id


def _stroke_attrs(style_key: str | None, styles: dict, svg: ET.Element | None = None) -> dict[str, str]:
    """Return SVG attribute dict for stroke styling."""
    attrs: dict[str, str] = {"stroke": "black", "stroke-width": "1.5"}
    if not style_key:
        return attrs
    if style_key in styles:
        d = styles[style_key]
        if "color" in d:
            attrs["stroke"] = str(d["color"])
        if "thick" in d and d["thick"] is True:
            attrs["stroke-width"] = "2.5"
        if "thin" in d and d["thin"] is True:
            attrs["stroke-width"] = "0.75"
        if "line_width" in d:
            attrs["stroke-width"] = str(d["line_width"])
        if "dashed" in d and d["dashed"] is True:
            attrs["stroke-dasharray"] = "6,3"
        if "dotted" in d and d["dotted"] is True:
            attrs["stroke-dasharray"] = "2,3"
        if d.get("->") is True or d.get("<->") is True:
            end_id = _ensure_colored_arrow_marker(svg, attrs["stroke"], start=False)
            attrs["marker-end"] = f"url(#{end_id})"
        if d.get("<-") is True or d.get("<->") is True:
            start_id = _ensure_colored_arrow_marker(svg, attrs["stroke"], start=True)
            attrs["marker-start"] = f"url(#{start_id})"
        return attrs
    if bare_color_key(style_key):
        attrs["stroke"] = svg_color(style_key)
    return attrs


def _brace_svg_path(pts: dict[str, tuple[float, float]]) -> str:
    """Build an SVG cubic-Bezier path 'd' string for a curly brace from the
    key points returned by render_util.brace_quadratic_points (already
    transformed into SVG pixel space).

    brace_quadratic_points describes the brace as two mirror-image
    quadratic Bezier curves (start -> near1 -> tip, end -> near2 -> tip,
    each itself built from two smoothly-joined quadratics around its
    shoulder point). Each quadratic Q(P0, control, P1) has an exact cubic
    equivalent with control points P0 + 2/3*(control-P0) and
    P1 + 2/3*(control-P1) — used here to render the whole brace as four
    explicit "C" (cubic-Bezier) path commands.
    """
    def third(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
        return (a[0] + (b[0] - a[0]) * 2 / 3, a[1] + (b[1] - a[1]) * 2 / 3)

    def reflect(around: tuple[float, float], point: tuple[float, float]) -> tuple[float, float]:
        return (2 * around[0] - point[0], 2 * around[1] - point[1])

    start, far1, near1, tip, near2, far2, end = (
        pts["start"], pts["far1"], pts["near1"], pts["tip"], pts["near2"], pts["far2"], pts["end"],
    )
    reflect1 = reflect(near1, far1)  # control point for the near1 -> tip quadratic
    reflect2 = reflect(near2, far2)  # control point for the tip -> near2 quadratic

    def fmt(p: tuple[float, float]) -> str:
        return f"{p[0]:.2f},{p[1]:.2f}"

    segments = [
        (third(start, far1), third(near1, far1), near1),
        (third(near1, reflect1), third(tip, reflect1), tip),
        (third(tip, reflect2), third(near2, reflect2), near2),
        (third(near2, far2), third(end, far2), end),
    ]
    parts = [f"M {fmt(start)}"]
    for c1, c2, p in segments:
        parts.append(f"C {fmt(c1)} {fmt(c2)} {fmt(p)}")
    return " ".join(parts)


def _fill_attrs(
    style_key: str | None,
    styles: dict,
    opacity: float,
) -> tuple[str, float]:
    """Return (fill_color, fill_opacity) for a Fill op."""
    if style_key and style_key in styles:
        d = styles[style_key]
        color = d.get("fill") or d.get("color") or "blue"
        op = d.get("opacity", opacity)
        return str(color), float(op)
    if bare_color_key(style_key):
        # A bare color as the fill's style, as TikZ already honors it.
        return svg_color(style_key), opacity  # type: ignore[arg-type]
    return "blue", opacity


def _tilted_ellipse_screen(
    ell: RotatedEllipse, gxy, scale: _Scale,
) -> tuple[float, float, float, float, float]:
    """(cx, cy, rx, ry, phi_deg) of a tilted ellipse in SVG pixels; ``phi_deg``
    is the SVG ``rotate()`` angle of the ``rx`` axis. At equal axis units the
    axes are hradius/vradius times the scale and the angle is negated because
    SVG's y axis points down; under unequal units the screen image has
    different axes and angle (``screen_ellipse``)."""
    cx_s, cy_s = gxy(sympy_to_float(ell.center.x), sympy_to_float(ell.center.y))
    hr, vr = sympy_to_float(ell.hradius), sympy_to_float(ell.vradius)
    if scale.iso:
        return cx_s, cy_s, hr * scale.sx, vr * scale.sy, -ell.rotation_deg
    rx_s, ry_s, phi_deg = screen_ellipse(hr, vr, ell.rotation, scale.sx, scale.sy)
    return cx_s, cy_s, rx_s, ry_s, phi_deg


# Tilted ellipses are emitted at finer precision than the 2-decimal pixel grid of
# everything else: three decimals for lengths and the centre, five for the angle
# keeps the outline within about 0.002 px of the curve (a 2-decimal field alone
# can be 0.005 px off, so centre plus radius could reach 0.012 px).
def _tilt_deg(phi_deg: float) -> str:
    return f"{phi_deg:.5f}"


def _rotate_attr(phi_deg: float, cx_s: float, cy_s: float) -> str:
    return f"rotate({_tilt_deg(phi_deg)} {cx_s:.3f} {cy_s:.3f})"


def _obj_to_svg_subpath(
    obj_id: str,
    sym: dict,
    stmt_by_id: dict,
    gxy,
    scale: _Scale,
    poly_verts_fn,
    ellipse_params_fn,
) -> str | None:
    """Return an SVG path subpath string (closed with Z) for a single shape.

    Supports Polygon/Triangle, Circle, Ellipse (tilted too) and (elliptical)
    sectors. Returns None for unsupported types.
    """
    sym_obj = sym.get(obj_id)
    if sym_obj is None:
        return None

    if isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
        verts = poly_verts_fn(obj_id, stmt_by_id)
        first = verts[0]
        fx, fy = gxy(sympy_to_float(sym[first].x), sympy_to_float(sym[first].y))
        parts = [f"M {fx:.2f} {fy:.2f}"]
        for v in verts[1:]:
            vx, vy = gxy(sympy_to_float(sym[v].x), sympy_to_float(sym[v].y))
            parts.append(f"L {vx:.2f} {vy:.2f}")
        parts.append("Z")
        return " ".join(parts)

    if isinstance(sym_obj, spg.Circle):
        cx_g = sympy_to_float(sym_obj.center.x)
        cy_g = sympy_to_float(sym_obj.center.y)
        r_g = sympy_to_float(sym_obj.radius)
        cx_s, cy_s = gxy(cx_g, cy_g)
        rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
        # Circle as two semicircular arcs (SVG arc cannot do a full 360° in one command)
        return (
            f"M {cx_s - rx_s:.2f} {cy_s:.2f} "
            f"A {rx_s:.2f} {ry_s:.2f} 0 1 0 {cx_s + rx_s:.2f} {cy_s:.2f} "
            f"A {rx_s:.2f} {ry_s:.2f} 0 1 0 {cx_s - rx_s:.2f} {cy_s:.2f} Z"
        )

    if isinstance(sym_obj, RotatedEllipse):
        # Two half-ellipse arcs between the ends of the tilted hradius axis,
        # with the tilt in each arc's x-axis-rotation slot.
        _cx, _cy, rx_s, ry_s, phi_deg = _tilted_ellipse_screen(sym_obj, gxy, scale)
        phi = _tilt_deg(phi_deg)
        x0, y0 = gxy(*sym_obj.to_world(-sympy_to_float(sym_obj.hradius), 0.0))
        x1, y1 = gxy(*sym_obj.to_world(sympy_to_float(sym_obj.hradius), 0.0))
        return (
            f"M {x0:.3f} {y0:.3f} "
            f"A {rx_s:.3f} {ry_s:.3f} {phi} 1 0 {x1:.3f} {y1:.3f} "
            f"A {rx_s:.3f} {ry_s:.3f} {phi} 1 0 {x0:.3f} {y0:.3f} Z"
        )

    if isinstance(sym_obj, spg.Ellipse):
        cx_g, cy_g, a_g, b_g = ellipse_params_fn(obj_id, sym)
        cx_s, cy_s = gxy(cx_g, cy_g)
        rx_s = a_g * scale.sx
        ry_s = b_g * scale.sy
        return (
            f"M {cx_s - rx_s:.2f} {cy_s:.2f} "
            f"A {rx_s:.2f} {ry_s:.2f} 0 1 0 {cx_s + rx_s:.2f} {cy_s:.2f} "
            f"A {rx_s:.2f} {ry_s:.2f} 0 1 0 {cx_s - rx_s:.2f} {cy_s:.2f} Z"
        )

    if isinstance(sym_obj, Sector):
        cx_g, cy_g, r_g, start_deg, end_deg, sx_g, sy_g = arc_params(obj_id, sym)
        rx_s, ry_s = r_g * scale.sx, r_g * scale.sy
        end_rad = math.radians(end_deg)
        ex_g = cx_g + r_g * math.cos(end_rad)
        ey_g = cy_g + r_g * math.sin(end_rad)
        cx_s, cy_s = gxy(cx_g, cy_g)
        sx_s, sy_s = gxy(sx_g, sy_g)
        ex_s, ey_s = gxy(ex_g, ey_g)
        sweep_deg = end_deg - start_deg
        large_arc = 1 if sweep_deg > 180.0 else 0
        return (
            f"M {cx_s:.2f} {cy_s:.2f} "
            f"L {sx_s:.2f} {sy_s:.2f} "
            f"A {rx_s:.2f} {ry_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f} Z"
        )

    if isinstance(sym_obj, EllipticalSector):
        cx_g, cy_g, hr_g, vr_g, start_deg, end_deg, sx_g, sy_g = elliptical_arc_params(obj_id, sym)
        hr_s = hr_g * scale.sx
        vr_s = vr_g * scale.sy
        end_rad = math.radians(end_deg)
        ex_g = cx_g + hr_g * math.cos(end_rad)
        ey_g = cy_g + vr_g * math.sin(end_rad)
        cx_s, cy_s = gxy(cx_g, cy_g)
        sx_s, sy_s = gxy(sx_g, sy_g)
        ex_s, ey_s = gxy(ex_g, ey_g)
        sweep_deg = end_deg - start_deg
        large_arc = 1 if sweep_deg > 180.0 else 0
        return (
            f"M {cx_s:.2f} {cy_s:.2f} "
            f"L {sx_s:.2f} {sy_s:.2f} "
            f"A {hr_s:.2f} {vr_s:.2f} 0 {large_arc} 0 {ex_s:.2f} {ey_s:.2f} Z"
        )

    return None


# ---------------------------------------------------------------------------
# Label positioning
# ---------------------------------------------------------------------------

def _label_offset(pos: str | None, dist: float) -> tuple[float, float]:
    """Return (dx, dy) pixel offset for a given position keyword."""
    if not pos or pos == "auto":
        return 0.0, -dist
    pos_l = pos.lower()
    dx, dy = 0.0, 0.0
    if "above" in pos_l:
        dy = -dist
    if "below" in pos_l:
        dy = dist
    if "left" in pos_l:
        dx = -dist
    if "right" in pos_l:
        dx = dist
    if dx == 0 and dy == 0:
        dy = -dist  # default: above
    return dx, dy


def _pos_to_anchor(pos: str | None) -> str:
    """Map TikZ position keyword to SVG text-anchor."""
    if not pos or pos == "auto":
        return "middle"
    pos_l = pos.lower()
    if "left" in pos_l and "right" not in pos_l:
        return "end"
    if "right" in pos_l and "left" not in pos_l:
        return "start"
    return "middle"


# ---------------------------------------------------------------------------
# Incident-angle-based auto label placement
# ---------------------------------------------------------------------------

def _build_incident_angles(
    diagram: ir.DiagramIR,
    sym: SymTable,
    stmt_by_id: dict,
    coords: dict,
    helpers: dict,
) -> dict[str, list[float]]:
    """Return a map of point_id → list of edge angles (in geometry space, y-up).

    Only considers objects that are actually drawn (present as Draw ops in
    diagram.render).  Angles are in radians, computed with math.atan2 in the
    math/SymPy coordinate system (y increases upward).
    """
    result: dict[str, list[float]] = {}

    def _add(pid: str, angle: float) -> None:
        result.setdefault(pid, []).append(angle)

    def _geo(pid: str) -> tuple[float, float] | None:
        if pid in coords:
            return coords[pid]
        if pid in helpers:
            return helpers[pid]
        return None

    def _edge_angles(a_id: str, b_id: str) -> None:
        """Record the angles of edge a→b at both endpoints."""
        pa = _geo(a_id)
        pb = _geo(b_id)
        if pa is None or pb is None:
            return
        ax, ay = pa
        bx, by = pb
        if ax == bx and ay == by:
            return
        angle_ab = math.atan2(by - ay, bx - ax)
        _add(a_id, angle_ab)
        _add(b_id, angle_ab + math.pi)  # opposite direction at the other end

    for op in diagram.render:
        if not isinstance(op, ir.Draw):
            continue
        obj_id = op.obj
        if obj_id not in sym:
            continue
        sym_obj = sym[obj_id]

        if isinstance(sym_obj, spg.Segment):
            a, b = seg_endpoints(obj_id, stmt_by_id)
            _edge_angles(a, b)

        elif isinstance(sym_obj, spg.Line):
            # Infinite line: both directions occupied at each defining point.
            p1_id, p2_id = line_endpoints(obj_id, stmt_by_id, helpers)
            pa, pb = _geo(p1_id), _geo(p2_id)
            if pa is not None and pb is not None:
                ax, ay = pa
                bx, by = pb
                if not (ax == bx and ay == by):
                    angle_ab = math.atan2(by - ay, bx - ax)
                    _add(p1_id, angle_ab)
                    _add(p1_id, angle_ab + math.pi)
                    _add(p2_id, angle_ab)
                    _add(p2_id, angle_ab + math.pi)

        elif isinstance(sym_obj, spg.Ray):
            stmt = stmt_by_id.get(obj_id)
            if stmt is None:
                continue
            # Ray: source has one direction; direction-point has both
            if hasattr(stmt, "a") and hasattr(stmt, "b"):
                _edge_angles(stmt.a, stmt.b)
            else:
                p1_id, p2_id = line_endpoints(obj_id, stmt_by_id, helpers)
                _edge_angles(p1_id, p2_id)

        elif isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
            verts = poly_verts(obj_id, stmt_by_id)
            for i in range(len(verts)):
                _edge_angles(verts[i], verts[(i + 1) % len(verts)])

        elif isinstance(sym_obj, spg.Circle):
            # For each labeled point that lies on this circle, add both tangent
            # directions at that point (perpendicular to the radius).
            cx_g = sympy_to_float(sym_obj.center.x)
            cy_g = sympy_to_float(sym_obj.center.y)
            for lop in diagram.render:
                if not isinstance(lop, ir.LabelPoint) or lop.pos != "auto":
                    continue
                pc = _geo(lop.p)
                if pc is None:
                    continue
                px, py = pc
                # Check if point lies on circle (within tolerance)
                r_g = sympy_to_float(sym_obj.radius)
                if abs(math.hypot(px - cx_g, py - cy_g) - r_g) > 1e-6 * max(r_g, 1):
                    continue
                # Tangent is perpendicular to radius direction
                radius_angle = math.atan2(py - cy_g, px - cx_g)
                tangent = radius_angle + math.pi / 2
                _add(lop.p, tangent)
                _add(lop.p, tangent + math.pi)

    # Second pass: for each auto-labeled point, check if it lies on any drawn
    # line/segment/ray without being a defining endpoint.  If so, add that
    # object's direction as an incident angle.  This catches intersection
    # points and points that lie on lines defined through other points.
    auto_label_pids = [
        lop.p for lop in diagram.render
        if isinstance(lop, ir.LabelPoint) and (not lop.pos or lop.pos == "auto")
    ]
    drawn_objs = [
        (op.obj, sym[op.obj]) for op in diagram.render
        if isinstance(op, ir.Draw) and op.obj in sym
    ]
    for pid in auto_label_pids:
        pc = _geo(pid)
        if pc is None:
            continue
        px, py = pc
        for obj_id, sym_obj in drawn_objs:
            if isinstance(sym_obj, (spg.Segment, spg.Line, spg.Ray)):
                # Skip if this point is already a defining endpoint
                stmt = stmt_by_id.get(obj_id)
                if stmt is not None:
                    defining_pts = set()
                    for attr in ("a", "b", "p", "q", "through"):
                        v = getattr(stmt, attr, None)
                        if isinstance(v, str):
                            defining_pts.add(v)
                    if pid in defining_pts:
                        continue
                # Check if the point lies on this object
                p1 = sym_obj.p1
                p2 = sym_obj.p2
                x1, y1 = sympy_to_float(p1.x), sympy_to_float(p1.y)
                x2, y2 = sympy_to_float(p2.x), sympy_to_float(p2.y)
                dx, dy = x2 - x1, y2 - y1
                length = math.hypot(dx, dy)
                if length < 1e-12:
                    continue
                # Distance from point to the infinite line through p1-p2
                dist = abs(dy * (px - x1) - dx * (py - y1)) / length
                tol = 1e-6 * max(length, 1)
                if dist > tol:
                    continue
                # For Segment, also check that the point is between endpoints
                if isinstance(sym_obj, spg.Segment):
                    t = ((px - x1) * dx + (py - y1) * dy) / (length * length)
                    if t < -1e-6 or t > 1 + 1e-6:
                        continue
                line_angle = math.atan2(dy, dx)
                _add(pid, line_angle)
                _add(pid, line_angle + math.pi)

            elif isinstance(sym_obj, (spg.Triangle, spg.Polygon)):
                # Check if the point lies on any edge of the polygon
                verts = poly_verts(obj_id, stmt_by_id)
                if pid in verts:
                    continue  # already handled as a vertex in the first pass
                for i in range(len(verts)):
                    v1_id = verts[i]
                    v2_id = verts[(i + 1) % len(verts)]
                    pv1 = _geo(v1_id)
                    pv2 = _geo(v2_id)
                    if pv1 is None or pv2 is None:
                        continue
                    x1, y1 = pv1
                    x2, y2 = pv2
                    dx, dy = x2 - x1, y2 - y1
                    edge_len = math.hypot(dx, dy)
                    if edge_len < 1e-12:
                        continue
                    dist = abs(dy * (px - x1) - dx * (py - y1)) / edge_len
                    tol = 1e-6 * max(edge_len, 1)
                    if dist > tol:
                        continue
                    # Check point is between endpoints
                    t = ((px - x1) * dx + (py - y1) * dy) / (edge_len * edge_len)
                    if t < -1e-6 or t > 1 + 1e-6:
                        continue
                    edge_angle = math.atan2(dy, dx)
                    _add(pid, edge_angle)
                    _add(pid, edge_angle + math.pi)

    # Resolve aliases: if point X is an alias for point Y, copy Y's angles to X.
    for stmt in diagram.define:
        if isinstance(stmt, ir.PointAlias):
            ref_angles = result.get(stmt.ref, [])
            if ref_angles:
                result.setdefault(stmt.id, []).extend(ref_angles)

    return result


def _build_angle_mark_wedges(
    diagram: ir.DiagramIR,
    sym: SymTable,
    coords: dict,
    helpers: dict,
) -> dict[str, list[tuple[float, float]]]:
    """Return point_id → list of (start, start+size) angular spans (radians,
    geometry space, y-up) occupied by a mark_angles/mark_right_angles arc at
    that point's vertex.  ``start`` is normalised to [0, 2π); size is in
    (0, 2π).  Used so auto label placement avoids bisecting a gap that an
    angle arc is drawn in.
    """
    TWO_PI = 2 * math.pi

    def _geo(pid: str) -> tuple[float, float] | None:
        if pid in coords:
            return coords[pid]
        if pid in helpers:
            return helpers[pid]
        return None

    result: dict[str, list[tuple[float, float]]] = {}
    for op in diagram.render:
        if not isinstance(op, (ir.MarkAngles, ir.MarkRightAngles)):
            continue
        which = getattr(op, "which", "interior")
        for angle in op.angles:
            po = _geo(angle.o)
            pa = _geo(angle.a)
            pb = _geo(angle.b)
            if po is None or pa is None or pb is None:
                continue
            ox, oy = po
            d_a = math.atan2(pa[1] - oy, pa[0] - ox)
            d_b = math.atan2(pb[1] - oy, pb[0] - ox)
            d_a %= TWO_PI
            d_b %= TWO_PI
            s1 = (d_b - d_a) % TWO_PI  # CCW span a -> b
            if s1 <= math.pi:
                interior = (d_a, d_a + s1)
                exterior = (d_b, d_b + (TWO_PI - s1))
            else:
                interior = (d_b, d_b + (TWO_PI - s1))
                exterior = (d_a, d_a + s1)
            span = interior if which == "interior" else exterior
            result.setdefault(angle.o, []).append(span)
    return result


def _angle_in_wedges(angle: float, wedges: list[tuple[float, float]]) -> bool:
    TWO_PI = 2 * math.pi
    a = angle % TWO_PI
    for start, end in wedges:
        if (a - start) % TWO_PI < (end - start):
            return True
    return False


def _auto_label_direction(
    angles: list[float],
    wedges: list[tuple[float, float]] | None = None,
) -> float:
    """Return the angle (geometry space, y-up) of the largest gap between edges.

    - No edges → default to straight up (π/2).
    - One edge angle → place label on the opposite side.
    - Multiple → find the largest angular gap and bisect it, skipping gaps
      whose bisector falls inside a drawn angle-mark wedge (``wedges``).
    """
    if not angles:
        return math.pi / 2  # above

    # Normalise all angles to [0, 2π)
    TWO_PI = 2 * math.pi
    normed = sorted(a % TWO_PI for a in angles)

    if len(normed) == 1:
        return (normed[0] + math.pi) % TWO_PI

    # Compute gaps between consecutive sorted angles (wrapping around),
    # largest first, and pick the first one whose bisector clears any
    # angle-mark wedge at this point.
    n = len(normed)
    gaps = []
    for i in range(n):
        a1 = normed[i]
        a2 = normed[(i + 1) % n]
        gap = (a2 - a1) % TWO_PI
        bisector = (a1 + gap / 2) % TWO_PI
        gaps.append((gap, bisector))
    gaps.sort(key=lambda g: g[0], reverse=True)

    if wedges:
        for gap, bisector in gaps:
            if not _angle_in_wedges(bisector, wedges):
                return bisector

    return gaps[0][1]


def _angle_to_offset(angle: float, dist: float) -> tuple[float, float]:
    """Convert a geometry-space angle to an SVG pixel offset (dx, dy).

    SVG y-axis is flipped relative to geometry space, so we negate the sin
    component.
    """
    return math.cos(angle) * dist, -math.sin(angle) * dist


def _angle_to_anchor(angle: float) -> str:
    """Map a geometry-space label angle to an SVG text-anchor value."""
    # Normalise to (-π, π]
    a = (angle + math.pi) % (2 * math.pi) - math.pi
    # Roughly above/below (within ±45° of vertical) → "middle"
    if math.pi / 4 < a <= 3 * math.pi / 4:
        return "middle"   # above
    if -3 * math.pi / 4 <= a < -math.pi / 4:
        return "middle"   # below
    # Left half-plane → "end" (text ends at the point)
    if abs(a) > math.pi / 2:
        return "end"
    # Right half-plane → "start"
    return "start"


def _point_to_segment_distance(
    px: float, py: float,
    x1: float, y1: float,
    x2: float, y2: float,
) -> tuple[float, float, float]:
    """Return (distance, nearest_x, nearest_y) from point to line segment."""
    dx, dy = x2 - x1, y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq < 1e-12:
        return math.hypot(px - x1, py - y1), x1, y1
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    nx, ny = x1 + t * dx, y1 + t * dy
    return math.hypot(px - nx, py - ny), nx, ny


def _bbox_center(lp: _LabelPlacement) -> tuple[float, float]:
    """The label bbox's true center -- NOT (lp.x, lp.y) for start/end-anchored
    labels, where the anchor sits at an edge of the bbox, not its middle.
    Every obstacle-clearance check measures from here, not the anchor,
    so a start-anchored label sitting just right of a vertical line isn't
    spuriously pushed half its width further away (the origin-label bug)."""
    bx0, by0, bx1, by1 = _label_bbox(lp)
    return (bx0 + bx1) / 2, (by0 + by1) / 2


def _iteratively_nudge_from_obstacles(
    labels: list[_LabelPlacement],
    obstacles: list,
    clearance: Callable[[float, float, _LabelPlacement, object], tuple[float, float, float] | None],
    max_rounds: int = 4,
) -> None:
    """Shared driver for every "push labels off a drawn obstacle" pass
    (straight lines/segments, circles' rings, ...).

    ``clearance(cx, cy, lp, obstacle)`` is this one obstacle kind's own
    distance/direction math: given the label's current bbox center, return
    None if already clear, else ``(dx, dy, deficit)`` -- ``dx, dy`` the unit
    push direction, ``deficit`` the additional distance still needed along
    it (the support-function/margin computation is the caller's job; this
    driver applies the actual move, including the shared overshoot so the
    re-check passes without float jitter).

    Two obstacles that pull a label in conflicting directions (e.g. a label
    pinched between two overlapping circles, a case ``_nudge_labels_from_circles``'s
    own motivating scenario can produce) can make a naive "apply every nudge
    found, every round" loop bounce between two positions forever without
    ever fully clearing either one. Guarded against generally here, not just
    for this one obstacle kind: every round, record each label's total
    deficit (summed over every still-violated obstacle) and its position;
    once the round budget is spent (by convergence or by exhausting
    ``max_rounds``), snap every label back to the best (lowest-total-deficit)
    position it visited at any point. Output is then never worse than the
    best state the loop actually reached, whether it converged cleanly,
    cycled between two bad compromises, or was cut off mid-wobble -- without
    needing to detect a repeated position exactly, which float jitter from
    the overshoot term would make unreliable anyway.
    """
    def _total_deficit(lp: _LabelPlacement) -> float:
        cx, cy = _bbox_center(lp)
        total = 0.0
        for obstacle in obstacles:
            result = clearance(cx, cy, lp, obstacle)
            if result is not None:
                total += result[2]
        return total

    best: dict[int, tuple[float, tuple[float, float]]] = {
        id(lp): (_total_deficit(lp), (lp.x, lp.y)) for lp in labels
    }

    for _ in range(max_rounds):
        moved = False
        for lp in labels:
            for obstacle in obstacles:
                cx, cy = _bbox_center(lp)
                result = clearance(cx, cy, lp, obstacle)
                if result is None:
                    continue
                dx, dy, deficit = result
                lp.x += dx * (deficit + _NUDGE_EPS)
                lp.y += dy * (deficit + _NUDGE_EPS)
                moved = True
            score = _total_deficit(lp)
            if score < best[id(lp)][0]:
                best[id(lp)] = (score, (lp.x, lp.y))
        if not moved:
            break

    for lp in labels:
        _, (bx, by) = best[id(lp)]
        lp.x, lp.y = bx, by


def _is_bounding_ray(lp: _LabelPlacement, segment: tuple[float, float, float, float]) -> bool:
    """Is `segment` drawn along one of this angle label's own bounding rays (through its
    vertex, parallel to the ray)? Those rays must not push the label: in a thin wedge
    pushing away from one ray drives the label across the other."""
    if lp.wedge_rays is None or lp.pin_point is None:
        return False
    x1, y1, x2, y2 = segment
    length = math.hypot(x2 - x1, y2 - y1)
    if length < 1e-9:
        return False
    sx, sy = (x2 - x1) / length, (y2 - y1) / length
    vx, vy = lp.pin_point
    off_line = abs((vx - x1) * sy - (vy - y1) * sx)
    if off_line > 1.0:
        return False
    return any(abs(sx * uy - sy * ux) < 0.02 for ux, uy in lp.wedge_rays)


def _fit_angle_label_radius(lp: _LabelPlacement, r0: float, r_max: float) -> float:
    """Distance from the vertex, along the bisector, at which an angle label's box clears
    both bounding rays by _ANGLE_RAY_MARGIN. Keeps r0 if it already does; otherwise the
    nearest larger radius that does (up to r_max); if none fits, a stand-off just past
    the arc rather than a position outside the wedge."""
    assert lp.wedge_rays is not None and lp.wedge_half is not None
    sin_half = math.sin(lp.wedge_half)

    def clears(r: float) -> bool:
        for ux, uy in lp.wedge_rays:
            nx, ny = -uy, ux
            need = abs(lp.width_est / 2 * nx) + abs(lp.height_est / 2 * ny) + _ANGLE_RAY_MARGIN
            if r * sin_half < need:
                return False
        return True

    if clears(r0):
        return r0
    r = r0
    while r < r_max:
        r += 1.0
        if clears(r):
            return r
    return _ANGLE_LABEL_R_MIN


def _clamp_angle_labels_to_wedge(labels: list[_LabelPlacement]) -> None:
    """Last pass: an angle label whose center ended up outside its wedge (pushed there by
    label-collision or another obstacle) moves back onto the bisector at its current distance."""
    for lp in labels:
        if lp.wedge_half is None or lp.pin_point is None or lp.ideal_dir is None:
            continue
        vx, vy = lp.pin_point
        cx, cy = _bbox_center(lp)
        rx, ry = cx - vx, cy - vy
        dist = math.hypot(rx, ry)
        dx, dy = lp.ideal_dir
        off = abs(math.atan2(rx * dy - ry * dx, rx * dx + ry * dy))
        if dist > 1e-9 and off <= lp.wedge_half:
            continue
        r = max(dist, _ANGLE_LABEL_R_MIN)
        lp.x += (vx + dx * r) - cx
        lp.y += (vy + dy * r) - cy


def _segment_clearance(
    cx: float, cy: float, lp: _LabelPlacement, segment: tuple[float, float, float, float],
    is_axis: bool = False,
) -> tuple[float, float, float] | None:
    """One straight line/segment's clearance verdict for a label currently
    centered at (cx, cy). None if already clear of it."""
    if _is_bounding_ray(lp, segment):
        return None
    x1, y1, x2, y2 = segment
    dist, near_x, near_y = _point_to_segment_distance(cx, cy, x1, y1, x2, y2)

    # Compute the nudge direction first — needed for the support function.
    if dist < 1e-6:
        # Label center is on the segment; push 90° CCW from it.
        sdx, sdy = x2 - x1, y2 - y1
        smag = math.hypot(sdx, sdy) or 1.0
        dx, dy = -sdy / smag, sdx / smag
    else:
        # Push away from the nearest point on the segment.
        dx, dy = (cx - near_x) / dist, (cy - near_y) / dist

    # A point label belongs on its own point's side of a canvas axis. If the
    # bbox center is on the other side (typically a few px past an axis the
    # ideal placement straddles) and the nearest-side push would shunt it a
    # decent distance across, push toward the owner's side instead. An owner
    # on the axis itself (e.g. the origin) has no side, so the nearest-side
    # rule above stands, as it does for small pokes across and for ordinary
    # drawn segments (where the requested ``pos`` wins over staying on side).
    flipped = False
    if is_axis and lp.owner_point is not None:
        ox, oy = lp.owner_point
        o_dist, o_near_x, o_near_y = _point_to_segment_distance(ox, oy, x1, y1, x2, y2)
        if o_dist > _OWNER_SIDE_MIN_DIST:
            ux, uy = (ox - o_near_x) / o_dist, (oy - o_near_y) / o_dist
            if dist >= 1e-6 and dx * ux + dy * uy < 0:
                half = abs(lp.width_est / 2 * dx) + abs(lp.height_est / 2 * dy)
                # "A decent distance": the label pokes at least
                # _AXIS_FLIP_MIN_POKE across the axis, so the nearest-side
                # push would carry it clean across. A smaller poke is moved
                # the short way as before.
                if half - dist >= _AXIS_FLIP_MIN_POKE:
                    dx, dy = ux, uy
                    flipped = True

    # Support function: extent of the label bbox in the nudge direction.
    # This is the minimum center-to-segment distance for the bbox to clear.
    half_extent = abs(lp.width_est / 2 * dx) + abs(lp.height_est / 2 * dy)
    min_dist = half_extent + _NUDGE_MARGIN

    if flipped:
        # The center is `dist` on the wrong side, so it must travel that far
        # to reach the line before clearing it by min_dist on the owner's side.
        return dx, dy, min_dist + dist
    if dist >= min_dist:
        return None
    return dx, dy, min_dist - dist


def _circle_clearance(
    cx: float, cy: float, lp: _LabelPlacement, circle: tuple[float, float, float, bool],
) -> tuple[float, float, float] | None:
    """One drawn circle's clearance verdict for a label currently centered
    at (cx, cy): measures from the circle's drawn boundary
    (``|dist_to_center - radius|``) rather than from a straight segment, and
    nudges radially -- outward (away from the center) if the label sits
    outside the circle, inward if it sits inside -- whichever direction
    actually increases distance from the ring itself. None if already clear.

    Exempt when lp.pin_point itself already sits on this ring: a label
    pinned to a point that's genuinely on the circle (e.g. an angle's
    vertex) will always start "too close to the ring" from the inside, and
    "increases distance from the ring" for an inside point means push
    toward the center -- exactly backwards for a label that belongs at that
    vertex, not deep in the shape's interior.

    ``circle``'s ``full`` flag (see ``_nudge_labels_from_circles``) scales
    down how much clearance a circle that's only an arc/sector's
    over-approximated full extent gets to demand: nothing is actually drawn
    along most of that ring, so demanding the same clearance as a real
    stroke lets a dense cluster of decorative arcs around one construction
    point collectively out-muscle a label that has better reasons for
    sitting where it does."""
    ring_cx, ring_cy, r, full = circle
    if lp.pin_point is not None:
        pin_dist = math.hypot(lp.pin_point[0] - ring_cx, lp.pin_point[1] - ring_cy)
        if abs(pin_dist - r) < _RING_PIN_TOLERANCE:
            return None
    dx_c, dy_c = cx - ring_cx, cy - ring_cy
    dist_to_center = math.hypot(dx_c, dy_c)
    if dist_to_center < 1e-6:
        # Label center exactly on the circle's own center -- push in an
        # arbitrary but stable direction.
        dx_c, dy_c, dist_to_center = 0.0, -1.0, 1.0
    else:
        dx_c, dy_c = dx_c / dist_to_center, dy_c / dist_to_center
    outside = dist_to_center >= r
    # Direction that increases distance from the ring:
    dx, dy = (dx_c, dy_c) if outside else (-dx_c, -dy_c)

    half_extent = abs(lp.width_est / 2 * dx) + abs(lp.height_est / 2 * dy)
    min_dist = half_extent + _NUDGE_MARGIN
    if not full:
        min_dist *= _WEAK_RING_CLEARANCE_FACTOR
    dist_to_ring = abs(dist_to_center - r)

    if dist_to_ring >= min_dist:
        return None
    return dx, dy, min_dist - dist_to_ring


def _nudge_labels_from_lines(
    labels: list[_LabelPlacement],
    drawn_segments: list[tuple[float, float, float, float]],
    axis_segments: list[tuple[float, float, float, float]] = (),
) -> None:
    """Nudge labels whose bbox overlaps or is too close to a drawn line or segment.

    ``axis_segments`` (the subset of ``drawn_segments`` that are canvas axes)
    additionally keep a point label on its own point's side; see
    ``_segment_clearance``."""
    axes = frozenset(axis_segments)
    _iteratively_nudge_from_obstacles(
        labels, drawn_segments,
        lambda cx, cy, lp, seg: _segment_clearance(cx, cy, lp, seg, is_axis=seg in axes),
    )


def _nudge_labels_from_circles(
    labels: list[_LabelPlacement],
    drawn_circles: list[tuple[float, float, float, bool]],
) -> None:
    """Nudge labels whose bbox overlaps or is too close to a drawn circle's ring.

    ``drawn_circles`` includes an arc's or sector's FULL circle, not just its
    drawn sweep (see the call site in ``ir_to_svg``), flagged ``full=False``
    -- real bug: the incident-angle auto-placement in
    ``_auto_label_direction`` only knows about edges/circles a point is
    itself ON, so a point surrounded by several OTHER overlapping
    circles/arcs (e.g. two compass-construction circles sharing a center
    region) had nothing to stop its label from landing right on top of one
    of their rings. Treating an arc as its full circle here is a deliberate
    over-approximation: a label in the angular gap where the arc isn't
    actually drawn still gets pushed clear, which costs little against the
    much more common case of a real ring sitting right where the label would
    otherwise land. The ``full`` flag tempers that over-approximation --
    see ``_circle_clearance``'s own docstring -- so a dense cluster of
    unfilled arcs/sectors (e.g. decorative ticks around a construction
    circle, never drawn as full rings) doesn't out-muscle a label's own,
    better-justified placement the way an equally dense cluster of real
    drawn circles legitimately would.
    """
    _iteratively_nudge_from_obstacles(labels, drawn_circles, _circle_clearance)


def _newton_refine_ellipse_param(qx: float, qy: float, hr: float, vr: float, t: float, max_iterations: int) -> float:
    """One Newton's-method run on g(t) = 0 (see _nearest_point_on_ellipse's
    docstring for the derivation), starting from angle t. g has up to four
    roots on an ellipse (the curve's two axes of symmetry each contribute a
    local min AND a local max of distance), so this alone can converge to
    the wrong one depending on the starting angle -- the caller runs it from
    several starts and picks the actual-nearest result, this function just
    does the local root-polish."""
    for _ in range(max_iterations):
        sin_t, cos_t = math.sin(t), math.cos(t)
        g = (vr * vr - hr * hr) * sin_t * cos_t + hr * qx * sin_t - vr * qy * cos_t
        g_prime = (
            (vr * vr - hr * hr) * (cos_t * cos_t - sin_t * sin_t)
            + hr * qx * cos_t + vr * qy * sin_t
        )
        if abs(g_prime) < 1e-12:
            break
        step = g / g_prime
        t -= step
        if abs(step) < 1e-10:
            break
    return t


def _nearest_point_on_ellipse(
    px: float, py: float, cx: float, cy: float, hr: float, vr: float,
    max_iterations: int = 20, phi: float = 0.0,
) -> tuple[float, float]:
    """The closest point on an ellipse (center (cx, cy), semi-axes hr, vr,
    the hr axis at screen angle ``phi`` radians; 0 is axis-aligned) to
    (px, py). A tilt rotates the point into the ellipse's own frame, solves
    there, and rotates the answer back; phi == 0 takes the arithmetic below
    unchanged.

    Unlike a circle, there's no closed form: minimizing squared distance to
    (px, py) over the parametric angle t (the boundary point at parameter t
    is (cx + hr·cos t, cy + vr·sin t)) means solving g(t) = 0 where
    g(t) = (vr²−hr²)·sin t·cos t + hr·qx·sin t − vr·qy·cos t (qx, qy being
    (px, py) in the ellipse's centered frame) via Newton's method -- but g
    has up to four roots (both the nearest AND farthest boundary point along
    each of the ellipse's two symmetry axes are critical points of the
    distance function), so Newton's method can converge to the wrong one
    depending on the starting angle, especially for a point well inside an
    eccentric ellipse. Guarded against by running it from several starting
    angles (the point's own parametric angle -- exact, zero-iteration
    convergence when hr == vr, i.e. a circle -- plus the four axis-aligned
    angles as a fixed, cheap spread) and keeping whichever converged result
    is actually closest to (px, py), not just whichever root Newton found
    first.
    """
    if phi:
        cos_p, sin_p = math.cos(phi), math.sin(phi)
        dx, dy = px - cx, py - cy
        lx, ly = _nearest_point_on_ellipse(
            dx * cos_p + dy * sin_p, -dx * sin_p + dy * cos_p, 0.0, 0.0, hr, vr, max_iterations,
        )
        return cx + lx * cos_p - ly * sin_p, cy + lx * sin_p + ly * cos_p
    qx, qy = px - cx, py - cy
    if hr < 1e-9 or vr < 1e-9:
        t = math.atan2(qy, qx)  # degenerate axis; nothing to converge toward
        return cx + hr * math.cos(t), cy + vr * math.sin(t)

    starts = [math.atan2(qy / vr, qx / hr), 0.0, math.pi / 2, math.pi, 3 * math.pi / 2]
    best_d2 = None
    best = None
    for t0 in starts:
        t = _newton_refine_ellipse_param(qx, qy, hr, vr, t0, max_iterations)
        bx, by = hr * math.cos(t), vr * math.sin(t)  # centered frame, matches qx/qy
        d2 = (qx - bx) ** 2 + (qy - by) ** 2
        if best_d2 is None or d2 < best_d2:
            best_d2, best = d2, (bx, by)
    bx, by = best
    return cx + bx, cy + by


def _ellipse_clearance(
    cx: float, cy: float, lp: _LabelPlacement, ellipse: _DrawnEllipse,
) -> tuple[float, float, float] | None:
    """One drawn ellipse's clearance verdict for a label currently centered
    at (cx, cy) -- the non-circular counterpart to _circle_clearance.

    The push direction is normalize(point − nearest_boundary_point): this is
    the gradient of "distance to the nearest boundary point", valid on
    both sides of the boundary without an explicit inside/outside branch
    (for a true circle this reduces to exactly _circle_clearance's radial
    direction, since a circle's nearest point always lies along the
    center-point line -- the general ellipse case needs the actual nearest
    point because that's no longer true once hr != vr)."""
    ecx, ecy, hr, vr, *tilt = ellipse
    nx, ny = _nearest_point_on_ellipse(cx, cy, ecx, ecy, hr, vr, phi=tilt[0] if tilt else 0.0)
    dx_raw, dy_raw = cx - nx, cy - ny
    dist_to_ring = math.hypot(dx_raw, dy_raw)
    if dist_to_ring < 1e-6:
        # Label center exactly on the boundary -- push in an arbitrary but
        # stable direction. (A point exactly at the ellipse's own center
        # does NOT land here except for a vanishingly small ellipse: its
        # nearest point is a genuine min(hr, vr) away, handled by the normal
        # branch below.)
        dx, dy = 0.0, -1.0
    else:
        dx, dy = dx_raw / dist_to_ring, dy_raw / dist_to_ring

    half_extent = abs(lp.width_est / 2 * dx) + abs(lp.height_est / 2 * dy)
    min_dist = half_extent + _NUDGE_MARGIN

    if dist_to_ring >= min_dist:
        return None
    return dx, dy, min_dist - dist_to_ring


def _nudge_labels_from_ellipses(
    labels: list[_LabelPlacement],
    drawn_ellipses: list[_DrawnEllipse],
) -> None:
    """Nudge labels whose bbox overlaps or is too close to a drawn ellipse's
    boundary -- the non-circular counterpart to _nudge_labels_from_circles,
    for Ellipse/EllipticalArc/EllipticalSector (an elliptical arc/sector
    contributes its FULL ellipse, not just its drawn sweep, same
    over-approximation convention as the circular case)."""
    _iteratively_nudge_from_obstacles(labels, drawn_ellipses, _ellipse_clearance)


_TICK_LABEL_PADDING = 2.0


def _near_tick(box: tuple[float, float, float, float], tick: tuple[float, float, float, float]) -> bool:
    left, top, right, bottom = tick
    pad = _TICK_LABEL_PADDING
    return _bboxes_overlap(box, (left - pad, top - pad, right + pad, bottom + pad))


def _nudge_labels_from_fixed_boxes(
    labels: list[_LabelPlacement],
    boxes: list[tuple[float, float, float, float]],
) -> None:
    """Push movable labels (point/segment/angle/free-text) clear of fixed
    obstacle boxes — axis tick labels — that never move themselves.

    Tick labels are drawn immediately in _append_axes rather than through
    this module's deferred pending_labels pipeline, so without this pass
    other labels have no way to even detect them, let alone avoid them: a
    segment's length label sits at its midpoint, and that midpoint commonly
    lands exactly on a tick position (e.g. a segment from 0 to 400 with
    grid_step=50 has its midpoint, 200, fall exactly on the "200" tick).
    """
    padding = _TICK_LABEL_PADDING
    for _ in range(4):
        moved = False
        for lp in labels:
            bb = _label_bbox(lp)
            for tick in boxes:
                if not _near_tick(bb, tick):
                    continue
                bx0, by0, bx1, by1 = tick
                bcx, bcy = (bx0 + bx1) / 2, (by0 + by1) / 2
                # The extents below are measured from the box centre. The SVG
                # anchor can be on either edge and moves by the same delta.
                cx, cy = _bbox_center(lp)
                dx, dy = cx - bcx, cy - bcy
                dist = math.hypot(dx, dy)
                if dist < 1e-6:
                    dx, dy, dist = 0.0, -1.0, 1.0
                else:
                    dx, dy = dx / dist, dy / dist
                label_extent = abs(lp.width_est / 2 * dx) + abs(lp.height_est / 2 * dy)
                box_extent = abs((bx1 - bx0) / 2 * dx) + abs((by1 - by0) / 2 * dy)
                min_dist = label_extent + box_extent + padding
                if dist >= min_dist:
                    continue
                nudge = min_dist - dist + 0.5
                lp.x += dx * nudge
                lp.y += dy * nudge
                lp.nudged_by_tick = True
                bb = _label_bbox(lp)
                moved = True
        if not moved:
            break


def _bisector_angle(da: float, db: float) -> float:
    """Return the bisector angle of two rays at angles da and db (geometry space, y-up).

    Uses CCW angular difference from da to db so the result correctly bisects
    the interior arc even when the angles straddle the ±π discontinuity.
    """
    diff = (db - da) % (2 * math.pi)
    return da + diff / 2


# Spots along a segment, as fractions of its length, a crowded label may slide to, nearest the
# midpoint first (it is tried first); each is tried on both sides of the segment. They stop short
# of a quarter and three quarters: on a diameter those are a radius's midpoint, where a label reads
# as the radius's. The fine steps let it stay as close to the middle as the clutter allows.
_SEGMENT_LABEL_SLOTS = (0.5,) + tuple(
    0.5 + sign * 0.03 * k for k in range(1, 7) for sign in (-1, 1))
# A farther slot replaces a nearer one only if it is this much (px of push) less crowded.
_SLOT_MIN_GAIN = 0.5


@dataclass
class _LabelObstacles:
    """What a label's spot is scored against (see ``_label_crowding``): the drawn lines,
    circles and ellipses, the fixed tick-label boxes and the other labels placed so far."""
    segments: list
    circles: list
    ellipses: list
    boxes: list
    labels: list
    # Indices into ``circles`` of the rings that only over-approximate something (an angle mark's
    # arc): scored by ``_label_crowding``, but not a real overlap for ``_hard_conflicts``.
    approx_rings: frozenset = frozenset()
    # The chords of the angle marks' real arcs: a real overlap for ``_hard_conflicts``, and
    # scored by ``_label_crowding`` for an angle label (whose own mark and neighbours' marks it
    # sits beside); other labels are scored against the over-approximating ring as before.
    mark_chords: tuple = ()
    canvas_size: tuple[float, float] | None = None
    tick_strokes: tuple[tuple[float, float, float, float], ...] = ()
    drawn_points: tuple[tuple[float, float], ...] = ()


def _label_crowding(
    lp: _LabelPlacement, x: float, y: float, obs: _LabelObstacles,
    anchor: str | None = None, skip_segment: tuple[float, float, float, float] | None = None,
    labels_only: bool = False,
) -> float:
    """How obstructed ``lp`` is with its anchor at (x, y): the distance the nudge passes would
    still have to push it off the drawn lines, circles and ellipses, plus an overlap penalty for
    every tick-label box and other label it covers. 0 = free. ``labels_only`` counts just that
    overlap penalty (text on text, which no line clearance excuses). ``lp`` is left where it was."""
    saved = (lp.x, lp.y, lp.anchor)
    lp.x, lp.y = x, y
    if anchor is not None:
        lp.anchor = anchor
    own = ()
    if skip_segment is not None:
        ax, ay, bx, by = skip_segment
        own = ((ax, ay, bx, by), (bx, by, ax, ay))
    total = 0.0
    for seg in () if labels_only else (*obs.segments, *(obs.mark_chords if lp.pin_point is not None else ())):
        if seg in own:
            continue
        verdict = _segment_clearance(x, y, lp, seg)
        if verdict is not None:
            total += verdict[2]
    for circle in () if labels_only else obs.circles:
        verdict = _circle_clearance(x, y, lp, circle)
        if verdict is not None:
            total += verdict[2]
    for ellipse in () if labels_only else obs.ellipses:
        verdict = _ellipse_clearance(x, y, lp, ellipse)
        if verdict is not None:
            total += verdict[2]
    box = _label_bbox(lp)
    for other_box in [*obs.boxes, *(_label_bbox(o) for o in obs.labels if o is not lp)]:
        if _bboxes_overlap(box, other_box):
            total += 1.0 + min(box[2], other_box[2]) - max(box[0], other_box[0]) \
                + min(box[3], other_box[3]) - max(box[1], other_box[1])
    lp.x, lp.y, lp.anchor = saved
    return total


def _pick_segment_label_slot(
    lp: _LabelPlacement,
    segment: tuple[float, float, float, float],
    normal: tuple[float, float],
    side: float,
    obs: _LabelObstacles,
    slots: tuple[float, ...] = _SEGMENT_LABEL_SLOTS,
) -> None:
    """Move ``lp``, a straight segment's label, to the least crowded spot that
    keeps it attached to the segment, in place. ``slots`` are the fractions along
    the segment to try: the label's requested ``pos`` alone when it has one (it may
    switch sides but never slides away from where it was asked to sit).

    ``lp`` starts at the segment's midpoint, one label offset to the side the
    point-count vote prefers (``side``, ``normal`` the unit perpendicular). If
    an obstacle (another drawn line, circle or ellipse, or a label already placed)
    would push it there, the later nudge passes move it away from the obstacle
    by whatever distance it takes, which can leave it floating in a
    neighbouring wedge, far from its segment. So first try the other slots
    along the segment and both sides, always one label offset from the
    segment: the side with less obstruction overall first, the midpoint first
    within a side. The first unobstructed spot wins, else the least obstructed
    one. A label whose default spot is already unobstructed is not moved."""
    ax, ay, bx, by = segment
    nx, ny = normal
    default_xy = (lp.x, lp.y)
    if _label_crowding(lp, *default_xy, obs, skip_segment=segment) == 0:
        return
    spots = {
        sgn: [
            (ax + (bx - ax) * t + nx * _LABEL_OFFSET * sgn, ay + (by - ay) * t + ny * _LABEL_OFFSET * sgn)
            for t in slots
        ]
        for sgn in (side, -side)
    }
    scores = {
        sgn: [_label_crowding(lp, x, y, obs, skip_segment=segment) for x, y in xy]
        for sgn, xy in spots.items()
    }
    sides = sorted((side, -side), key=lambda sgn: sum(scores[sgn]))  # stable: ties keep ``side`` first
    best, best_xy = None, default_xy
    for k in range(len(slots)):
        for sgn in sides:
            if best is None or scores[sgn][k] < best - _SLOT_MIN_GAIN:
                best, best_xy = scores[sgn][k], spots[sgn][k]
        if best == 0:
            break
    lp.x, lp.y = best_xy


# A point label's box sits this far (px, edge to point) from its point: closer than the dot
# plus a hair and it covers the dot, farther than twice the label offset it no longer reads
# as that point's. A segment label whose centre is farther than this from its segment's line
# (or whose projection falls well past either end) no longer reads as that segment's.
_POINT_LABEL_MIN_GAP = _POINT_RADIUS + 1.5
_POINT_LABEL_MAX_GAP = 20.0
# A name nearly midway between dots is ambiguous even if slightly
# closer to its owner. Prefer a lead of half the usual label offset.
_POINT_LABEL_LEAD = _LABEL_OFFSET / 2
# Between the max gap and this, a label comes back unless the spot beside its point would put it
# on top of other labels where it now is not: a label a little far from its point in clear space
# (an annotation text on a point) reads better than one beside it covering its neighbours' text.
# (Lines do not count here: a label touching a line beside its point is still its point's.)
# Beyond this it is detached for good.
_POINT_LABEL_HARD_GAP = 40.0
_SEGMENT_LABEL_MAX_DRIFT = 20.0
_ANGLE_LABEL_MAX_GAP = 45.0
_ANGLE_GUIDE_MAX_RADIUS = 210  # bounded extension for narrow wedges
_PARALLEL_LABEL_LEAD = 6.0
_RADIUS_TOL = 1.5
_SEGMENT_LABEL_T_RANGE = (-0.15, 1.15)


def _bbox_gap_to_point(box: tuple[float, float, float, float], px: float, py: float) -> float:
    """Distance from (px, py) to the box (0 when it is inside)."""
    return math.hypot(max(box[0] - px, 0.0, px - box[2]), max(box[1] - py, 0.0, py - box[3]))


def _label_box_at(lp: _LabelPlacement, x: float, y: float, anchor: str) -> tuple[float, float, float, float]:
    """Bounds at a candidate anchor, leaving the placement unchanged."""
    saved = (lp.x, lp.y, lp.anchor)
    lp.x, lp.y, lp.anchor = x, y, anchor
    box = _label_bbox(lp)
    lp.x, lp.y, lp.anchor = saved
    return box


# Distances (px, anchor from the point) a re-seated point label is tried at: the usual label
# offset, then half as far again for a wide label (a long text used as a point label) that does
# not fit beside its point at the first.
_POINT_LABEL_RINGS = (_LABEL_OFFSET, _LABEL_OFFSET * 1.5)


def _point_label_slots(with_ticks: bool) -> Iterator[tuple[int, float, float, str]]:
    for ring, dist in enumerate(_POINT_LABEL_RINGS):
        for k in range(8):
            angle = k * math.pi / 4
            yield ring, dist, angle, _angle_to_anchor(angle)
    if with_ticks:
        # A coordinate pair may need to clear a whole row of numbers.
        # Try above and below with either edge facing a nearby vertical
        # axis, including steep diagonals to clear both axes' numbers.
        ring, dist = len(_POINT_LABEL_RINGS), 2 * _LABEL_OFFSET
        angle = math.atan2(3, 2)
        for sign in (-1, 1):
            for anchor in ("middle", "start", "end"):
                yield ring, dist, sign * math.pi / 2, anchor
            yield ring, dist, sign * angle, "start"
            yield ring, dist, sign * (math.pi - angle), "end"


def _reattach_point_label(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    px, py = lp.owner_point  # type: ignore[misc]
    box = _label_bbox(lp)
    gap = _bbox_gap_to_point(box, px, py)
    on_tick = any(_near_tick(box, tick) for tick in obs.boxes)
    tick_repair = lp.nudged_by_tick or on_tick
    neighbours = [other.owner_point for other in obs.labels
                  if other.owner_point is not None and other.owner_point != lp.owner_point] if tick_repair else []
    # The final tick nudge can itself push a label back onto an axis
    # or make it look like it belongs to the next point.
    on_line = lp.nudged_by_tick and any(_box_hits_segment(box, seg, shrink=-2) for seg in obs.segments)
    ambiguous = any(_bbox_gap_to_point(box, *point) <= gap for point in neighbours)
    if _POINT_LABEL_MIN_GAP <= gap <= _POINT_LABEL_MAX_GAP and not (on_tick or on_line or ambiguous):
        return
    cx, cy = _bbox_center(lp)
    current = math.atan2(-(cy - py), cx - px)  # geometry-space angle of the label from its point
    current_overlap = _label_crowding(lp, lp.x, lp.y, obs, labels_only=True)
    best = None
    for ring, dist, angle, anchor in _point_label_slots(tick_repair):
        ox, oy = _angle_to_offset(angle, dist)
        x, y = px + ox, py + oy
        # a tall glyph's box can still touch the dot at this distance: stand it off
        clearance = _bbox_gap_to_point(_label_box_at(lp, x, y, anchor), px, py)
        if clearance < _POINT_LABEL_MIN_GAP + 1:
            x += math.cos(angle) * (_POINT_LABEL_MIN_GAP + 1 - clearance)
            y -= math.sin(angle) * (_POINT_LABEL_MIN_GAP + 1 - clearance)
        candidate = _label_box_at(lp, x, y, anchor)
        distance = _bbox_gap_to_point(candidate, px, py)
        if distance > _POINT_LABEL_MAX_GAP or any(
            _bbox_gap_to_point(candidate, *point) <= distance for point in neighbours
        ):
            continue
        # A soft crowding score can favour covering a tick over sitting near
        # a line. Keep the nudge pass's clearance, even on the final move.
        if any(_near_tick(candidate, tick) for tick in obs.boxes):
            continue
        if tick_repair and _hard_conflicts(lp, x, y, obs, anchor=anchor):
            continue
        turn = abs((angle - current + math.pi) % (2 * math.pi) - math.pi)
        key = (_label_crowding(lp, x, y, obs, anchor=anchor), ring, turn)
        if best is None or key < best[0]:
            best = (key, x, y, anchor)
    if best is None:
        return
    _, bx, by, banchor = best
    if (
        _POINT_LABEL_MAX_GAP < gap <= _POINT_LABEL_HARD_GAP
        and _label_crowding(lp, bx, by, obs, anchor=banchor, labels_only=True) > current_overlap
    ):
        return  # only a little far, and beside its point it would cover other labels' text
    lp.x, lp.y, lp.anchor = bx, by, banchor


class _PointSlot(NamedTuple):
    x: float
    y: float
    anchor: str
    box: tuple[float, float, float, float]


def _point_slot_blocked(lp: _LabelPlacement, box: tuple[float, float, float, float], obs: _LabelObstacles) -> bool:
    """Allow for the extra height of plain text when checking nearby strokes and labels."""
    left, top, right, bottom = box
    extra = 0 if lp.math_glyph else 2.5
    visible = (left, top - extra, right, bottom + extra)
    if any(_bbox_gap_to_point(visible, *dot) < _POINT_RADIUS for dot in obs.drawn_points):
        return True
    if lp.owner_point is not None and _bbox_gap_to_point(visible, *lp.owner_point) < _POINT_RADIUS:
        return True
    if any(_box_hits_segment(visible, seg, shrink=0) for seg in (*obs.segments, *obs.tick_strokes)):
        return True
    padded = _padded_text_box(box)
    return any(_bboxes_overlap(padded, _label_bbox(other))
               for other in obs.labels if other is not lp)


def _clear_point_slots(
    lp: _LabelPlacement, obs: _LabelObstacles, neighbours: list[tuple[float, float]],
    *, require_lead: bool = False,
) -> list[_PointSlot]:
    """Rank feasible positions against everything outside the group."""
    assert lp.owner_point is not None
    px, py = lp.owner_point
    choices = []
    for ring, dist, angle, anchor in _point_label_slots(with_ticks=True):
        ox, oy = _angle_to_offset(angle, dist)
        x, y = px + ox, py + oy
        candidate = _label_box_at(lp, x, y, anchor)
        distance = _bbox_gap_to_point(candidate, px, py)
        if not _POINT_LABEL_MIN_GAP <= distance <= _POINT_LABEL_MAX_GAP:
            continue
        nearest = min((_bbox_gap_to_point(candidate, *point) for point in neighbours), default=math.inf)
        # A wide coordinate pair can span several points on the same line.
        # Allow a tie only directly above/below its owner, as a last choice.
        tied = nearest <= distance + 1e-6
        if tied and (nearest < distance - 1e-6 or anchor != "middle" or abs(x - px) > 1e-6):
            continue
        if any(_near_tick(candidate, tick) for tick in obs.boxes) or _point_slot_blocked(lp, candidate, obs):
            continue
        if _hard_conflicts(lp, x, y, obs, anchor=anchor):
            continue
        if any(_ellipse_clearance((candidate[0] + candidate[2]) / 2, y, lp, e) for e in obs.ellipses):
            continue
        ambiguous = nearest - distance < _POINT_LABEL_LEAD
        if require_lead and ambiguous:
            continue
        # Align the name with its dot when choosing among clear alternatives.
        # A diagonal can still look midway between two closely spaced dots.
        diagonal = abs(ox) > 1e-6 and abs(oy) > 1e-6
        key = (ambiguous, tied, ring, diagonal, math.hypot(x - lp.x, y - lp.y))
        choices.append((key, _PointSlot(x, y, anchor, candidate)))
    return [slot for _, slot in sorted(choices)]


def _slide_point_label(
    lp: _LabelPlacement, obs: _LabelObstacles, anchors: set[tuple[float, float]],
) -> bool:
    """Ease an axial label around an approaching dot, without edit history.

    On a row of dots, slide above the owner, then past it as space runs
    out. On a column, slide to the left. Use the same position on the
    reverse edit. Obstacles or competing owners defer to the slot search.
    """
    assert lp.owner_point
    px, py = lp.owner_point
    dx, dy = lp.x - px, lp.y - py
    if math.isclose(abs(dx), _LABEL_OFFSET) and abs(dy) < 1e-6:
        horizontal, sign = True, math.copysign(1, dx)
        half, rise = lp.width_est / 2, lp.height_est / 2 + 5
    elif math.isclose(abs(dy), _LABEL_OFFSET) and abs(dx) < 1e-6 and lp.anchor == "middle":
        horizontal, sign = False, math.copysign(1, dy)
        half = lp.height_est / 2 + (0 if lp.math_glyph else 2.5)
        rise = lp.width_est / 2 + 5
    else:
        return False
    along, across = (px, py) if horizontal else (py, px)
    distance = math.inf
    for dot in obs.drawn_points:
        u, v = dot if horizontal else dot[::-1]
        gap = sign * (u - along)
        if gap > 0 and abs(v - across) <= _POINT_RADIUS:
            distance = min(distance, gap)

    # Keep the leading end clear of the competing dot. First center the
    # name on the owner. Once two offsets and the ownership margin fit
    # (plus a pixel for rounding), slide back along the requested axis,
    # then reduce the perpendicular lift by 2 px per pixel of separation.
    reach = half + _LABEL_OFFSET if horizontal else _LABEL_OFFSET
    start = half + 2 * _LABEL_OFFSET + _POINT_LABEL_LEAD + 1
    if distance >= start + reach + rise / 2 or distance < _POINT_LABEL_LEAD:
        return False
    advance = min(0.0, distance - half - _LABEL_OFFSET) + min(reach, max(0.0, distance - start))
    lift = rise - 2 * max(0.0, distance - start - reach)
    u, v = along + sign * advance, across - lift
    x, y = (u, v) if horizontal else (v, u)
    box = _label_box_at(lp, x, y, "middle")
    own = _bbox_gap_to_point(box, px, py)
    if not _POINT_LABEL_MIN_GAP <= own <= _POINT_LABEL_MAX_GAP:
        return False
    if any(_bbox_gap_to_point(box, *p) < own + _POINT_LABEL_LEAD for p in anchors if p != lp.owner_point):
        return False
    if (_point_slot_blocked(lp, box, obs) or _hard_conflicts(lp, x, y, obs, anchor="middle")
            or any(_near_tick(box, b) for b in obs.boxes)
            or any(_ellipse_clearance(x, y, lp, e) for e in obs.ellipses)):
        return False
    lp.x, lp.y, lp.anchor = x, y, "middle"
    return True


def _repair_point_cluster(
    lp: _LabelPlacement, obs: _LabelObstacles, points: list[_LabelPlacement],
    anchors: set[tuple[float, float]],
) -> None:
    """Resolve blocked or misleading labels without disturbing clear neighbours.

    Try one label first. If two facing labels have swapped sides, neither
    may be able to move alone. Include up to two nearby owners and commit
    only a complete, nonoverlapping assignment. No further nudges follow.
    """
    owner = lp.owner_point
    assert owner is not None
    box = _label_bbox(lp)
    gap = _bbox_gap_to_point(box, *owner)
    others = [o for o in points if o.owner_point is not None and o.owner_point != owner]
    nearest = min((_bbox_gap_to_point(box, *p) for p in anchors if p != owner), default=math.inf)
    # If the current placement is merely ambiguous, keep it unless we
    # can get a clear lead without displacing any other label.
    optional = gap < nearest and gap <= _POINT_LABEL_MAX_GAP and not _point_slot_blocked(lp, box, obs)
    if optional and nearest - gap >= _POINT_LABEL_LEAD:
        return

    nearby = [] if optional else sorted(others, key=lambda o: math.dist(owner, o.owner_point))
    group = []
    for member in [lp, *nearby[:2]]:
        if math.dist(owner, member.owner_point) > 3 * _POINT_LABEL_MAX_GAP:
            break
        group.append(member)
        external = replace(obs, labels=[o for o in obs.labels if all(o is not g for g in group)])
        choices = []
        for label in group:
            neighbours = [p for p in anchors if p != label.owner_point]
            choices.append(_clear_point_slots(label, external, neighbours, require_lead=optional))
        for slots in itertools.product(*choices):
            if any(_bboxes_overlap(_padded_text_box(a.box), b.box) for a, b in itertools.combinations(slots, 2)):
                continue
            for label, slot in zip(group, slots):
                label.x, label.y, label.anchor = slot.x, slot.y, slot.anchor
            return


def _is_radius(seg: tuple[float, float, float, float], obs: _LabelObstacles) -> bool:
    """Does ``seg`` join a drawn circle's centre to a point on its ring?"""
    ax, ay, bx, by = seg
    for i, (cx, cy, r, full) in enumerate(obs.circles):
        if not full or i in obs.approx_rings:
            continue
        for (px, py), (qx, qy) in (((ax, ay), (bx, by)), ((bx, by), (ax, ay))):
            if math.hypot(px - cx, py - cy) <= _RADIUS_TOL and abs(math.hypot(qx - cx, qy - cy) - r) <= _RADIUS_TOL:
                return True
    return False


def _padded_text_box(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    # Allow for two line boxes taller than the estimated em (NunitoSans
    # 14px measures 19px in Chromium), plus a small gutter.
    left, top, right, bottom = box
    return left - 2, top - 6, right + 2, bottom + 6


def _place_prism_base_label(
    svg: ET.Element, op: ir.PrismBaseLabel,
    pt: Callable[[str], tuple[float, float]], mode: PrismBaseLabelMode,
    filled: set[str], obstacles: _LabelObstacles, warnings: list[str] | None,
) -> None:
    """Fit a generated base label after dimensions settle. Never move other text."""
    a, b, c = map(pt, op.corners)
    mx, my = (b[0] + c[0]) / 2, (b[1] + c[1]) / 2
    bottom = max(a[1], b[1], c[1], b[1] + c[1] - a[1])
    lp = _make_label_placement(mx, my, op.text, "black", "middle",
                               {"data-role": "label-free-text", "data-for": op.centroid_of})
    # Project the text rectangle onto both edge normals. Opposite sides
    # of a parallelogram have the same unnormalised separation (area).
    u, v = [(x - a[0], y - a[1]) for x, y in (b, c)]
    area = abs(u[0] * v[1] - u[1] * v[0])
    height = lp.height_est + (0 if lp.math_glyph else 5)
    fits = all(abs(dy) * lp.width_est + abs(dx) * height <= area for dx, dy in (u, v))
    # External text may extend the viewBox just like other labels.
    obs = replace(obstacles, canvas_size=None,
                  segments=[*obstacles.segments, *obstacles.tick_strokes])
    if (filled.isdisjoint(op.covering_faces) and fits
            and _segment_slot_clear(lp, mx, my, obs)):
        obs.labels.append(lp)
        return

    route = None
    if mode == "leader":
        route = _base_leader_route(lp, a, b, c, bottom, height, obs)
    if route:
        x, y, ex, ey = route
        lp.x, lp.y = ex, ey + 4 + height / 2
        attrs = {"data-for": op.centroid_of, "data-role": "base-leader"}
        ET.SubElement(svg, "line", attrs, x1=fmt_num(x), y1=fmt_num(y),
                      x2=fmt_num(ex), y2=fmt_num(ey), stroke="#405C72", **{"stroke-width": "1"})
        ET.SubElement(svg, "circle", {"data-role": "base-tip", "data-for": op.centroid_of},
                      cx=fmt_num(x), cy=fmt_num(y), r="1.7", fill="#405C72")
        obstacles.segments.append(route)
    else:
        # Search locally below the prism. A blocked leader uses this path too.
        start = bottom + 10 + height / 2
        positions = [start + offset for offset in range(0, 121, 4)]
        for y in positions:
            lp.y = y
            if _segment_slot_clear(lp, mx, lp.y, obs):
                break
        else:
            # If a stroke blocks the entire column, protect text first.
            lp.y = min(positions, key=lambda y: (
                _label_crowding(lp, mx, y, obs, labels_only=True),
                _hard_conflicts(lp, mx, y, obs),
                _label_crowding(lp, mx, y, obs),
            ))
            _warn(warnings, f"No clear caption below '{op.centroid_of}'")
    lp.attrs["data-base-placement"] = "leader" if route else "caption"
    obs.labels.append(lp)


def _base_leader_route(
    lp: _LabelPlacement, a: tuple[float, float], b: tuple[float, float],
    c: tuple[float, float], bottom: float, height: float, obs: _LabelObstacles,
) -> tuple[float, float, float, float] | None:
    """Try short outward leaders from the two visible lower edges only."""
    boxes = [_padded_text_box(_label_bbox(other)) for other in obs.labels] + obs.boxes
    candidates = []
    for end in (b, c):
        edge = (*a, *end)
        reverse = (*end, *a)
        if edge not in obs.segments and reverse not in obs.segments:
            continue
        ux, uy = end[0] - a[0], end[1] - a[1]
        length = math.hypot(ux, uy)
        inside = ux * (lp.y - a[1]) - uy * (lp.x - a[0])
        for i in range(1, 10):
            t = i / 10
            if min(t, 1 - t) * length < 2:
                continue
            x, y = a[0] + t * ux, a[1] + t * uy
            for dx in range(-24, 25, 6):
                for dy in range(16, 53, 6):
                    ex, ey = x + dx, y + dy
                    if ey < bottom:
                        continue
                    normal = ux * dy - uy * dx
                    distance = math.hypot(dx, dy)
                    if inside * normal >= 0 or abs(normal) < .4 * length * distance:
                        continue
                    cost = distance + abs(ex - lp.x) * .34 + abs(t - .5) * 14
                    candidates.append((cost, (x, y, ex, ey), edge, reverse))

    for _, route, edge, reverse in sorted(candidates):
        x, y, ex, ey = route
        if any(_box_hits_segment(box, route, shrink=-2) for box in boxes):
            continue
        if not _segment_slot_clear(lp, ex, ey + 4 + height / 2, obs):
            continue
        # Check a narrow corridor around the leader, excluding its own edge.
        other = replace(obs, segments=[s for s in obs.segments if s not in (edge, reverse)])
        probe = replace(lp, width_est=4, height_est=4)
        steps = math.ceil(math.dist((x, y), (ex, ey)) / 2)
        for i in range(steps + 1):
            px, py = x + (ex - x) * i / steps, y + (ey - y) * i / steps
            if _hard_conflicts(probe, px, py, other) or any(
                _ellipse_clearance(px, py, probe, ellipse) for ellipse in other.ellipses
            ):
                break
        else:
            return route
    return None


def _segment_slot_clear(lp: _LabelPlacement, x: float, y: float, obs: _LabelObstacles) -> bool:
    """Check the actual box, including the owning stroke and the final note positions."""
    box = _label_box_at(lp, x, y, lp.anchor)
    left, top, right, bottom = box
    if obs.canvas_size is not None:
        w, h = obs.canvas_size
        if left < 2 or top < 3 or right > w - 2 or bottom > h - 3:
            return False
    padded = _padded_text_box(box)
    if any(_bboxes_overlap(padded, _label_bbox(other)) for other in obs.labels if other is not lp):
        return False
    if any(_near_tick(box, tick) for tick in obs.boxes):
        return False
    if any(_ellipse_clearance(x, y, lp, ellipse) for ellipse in obs.ellipses):
        return False
    if any(_box_hits_segment((left, top - 3, right, bottom + 3), seg, shrink=0)
           for seg in obs.segments):
        return False
    return _hard_conflicts(lp, x, y, obs) == 0


def _unblocked_segment_slot(
    lp: _LabelPlacement, obs: _LabelObstacles, length: float, side: float, *, detached: bool,
) -> tuple[float, float] | None:
    """Local alternatives when the soft crowding winner would cover something."""
    assert lp.attach_segment and lp.attach_normal and lp.attach_slots
    ax, ay, bx, by = lp.attach_segment
    nx, ny = lp.attach_normal
    slots = lp.attach_slots
    # A short edge can have all its central slots covered by one note.
    # Extend the search by at most 20px along the edge, never past an end,
    # off an explicit fraction, or toward a diameter's radius midpoints.
    if detached and len(slots) > 1 and not any(
        full and abs(2 * r - length) < _RADIUS_TOL
        and math.hypot(cx - (ax + bx) / 2, cy - (ay + by) / 2) < _RADIUS_TOL
        for cx, cy, r, full in obs.circles
    ):
        lo, hi = min(slots), max(slots)
        slots += tuple(
            t for step in range(4, 21, 4)
            for t in (lo - step / length, hi + step / length)
            if 0 <= t <= 1
        )
    # If the note spans the edge, allow one extra line of text on the
    # original side. A pinned fraction can only move along the normal.
    offsets = (_LABEL_OFFSET, _LABEL_OFFSET - 1, _SEGMENT_LABEL_MAX_DRIFT)
    if detached:
        offsets += (3 * _LABEL_OFFSET, 2 * _SEGMENT_LABEL_MAX_DRIFT)
    for offset in offsets:
        for t in slots:
            x = ax + (bx - ax) * t + nx * offset * side
            y = ay + (by - ay) * t + ny * offset * side
            if _segment_slot_clear(lp, x, y, obs):
                return x, y
    return None


def _separate_parallel_dimension(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    """Prefer a clear association with the owning edge over a near tie."""
    if not (lp.attach_segment and lp.attach_normal and lp.attach_slots):
        return
    ax, ay, bx, by = lp.attach_segment
    nx, ny = lp.attach_normal
    # Compare finite parallel strokes only. Collinear pieces of the same
    # edge and short chords approximating curves are not competing edges.
    parallels = []
    for seg in obs.segments:
        x1, y1, x2, y2 = seg
        if (abs((x2 - x1) * nx + (y2 - y1) * ny) < 1e-6
                and abs((x1 - ax) * nx + (y1 - ay) * ny) > 1
                and math.hypot(x2 - x1, y2 - y1) >= _LABEL_OFFSET):
            parallels.append(seg)
    if not parallels:
        return

    def ambiguous(x: float, y: float) -> bool:
        own = _point_to_segment_distance(x, y, ax, ay, bx, by)[0]
        return any(_point_to_segment_distance(x, y, *s)[0] < own + _PARALLEL_LABEL_LEAD - 1e-6 for s in parallels)

    if not ambiguous(lp.x, lp.y) or _is_radius(lp.attach_segment, obs):
        return
    side = 1 if (lp.x - ax) * nx + (lp.y - ay) * ny >= 0 else -1
    # Try the current side first, including a slightly tighter stand-off.
    # A numeric position has just one legal fraction on either side.
    minimum = abs(nx) * lp.width_est / 2 + abs(ny) * (lp.height_est / 2 + 2.5) + 1.5
    if minimum > _SEGMENT_LABEL_MAX_DRIFT:
        return
    offsets = (_LABEL_OFFSET, minimum) if minimum < _LABEL_OFFSET else (minimum,)
    for sign in (side, -side):
        for offset in offsets:
            for t in lp.attach_slots:
                x = ax + (bx - ax) * t + sign * nx * offset
                y = ay + (by - ay) * t + sign * ny * offset
                if ambiguous(x, y) or not _segment_slot_clear(lp, x, y, obs):
                    continue
                box = _label_box_at(lp, x, y, lp.anchor)
                if any(_bbox_gap_to_point(box, *dot) < _POINT_RADIUS + 3 for dot in obs.drawn_points):
                    continue
                if any(_box_hits_segment(box, s, shrink=-2) for s in obs.tick_strokes):
                    continue
                lp.x, lp.y = x, y
                return


def _reattach_segment_label(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    ax, ay, bx, by = lp.attach_segment  # type: ignore[misc]
    length = math.hypot(bx - ax, by - ay)
    if length < 1e-9:
        return
    cx, cy = _bbox_center(lp)
    t = ((cx - ax) * (bx - ax) + (cy - ay) * (by - ay)) / length ** 2
    signed = ((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / length
    detached = not (
        abs(signed) <= _SEGMENT_LABEL_MAX_DRIFT and _SEGMENT_LABEL_T_RANGE[0] <= t <= _SEGMENT_LABEL_T_RANGE[1])
    # A radius's label must not sit on anything either (its own circle's ring, another radius
    # or label): the radii of one circle crowd its centre, where the nudge passes detach labels.
    radius = _is_radius(lp.attach_segment, obs)  # type: ignore[arg-type]
    here = _hard_conflicts(lp, lp.x, lp.y, obs, skip_segment=lp.attach_segment) if radius else 0
    nx, ny = lp.attach_normal  # type: ignore[misc]
    # which way the label's side of the segment is along the normal
    side_now = 1.0 if (cx - ax) * nx + (cy - ay) * ny >= 0 else -1.0
    if not detached and here == 0:
        # Nominal boxes can be disjoint while the visible lines of text
        # overlap. Only reconsider an attached label beside a free note.
        padded = _padded_text_box(_label_bbox(lp))
        if not radius and any(other.attrs.get("data-role") == "label-free-text"
                              and _bboxes_overlap(padded, _label_bbox(other)) for other in obs.labels):
            spot = _unblocked_segment_slot(lp, obs, length, side_now, detached=False)
            if spot is not None:
                lp.x, lp.y = spot
        return
    best = None
    for order, (t_slot, sgn) in enumerate((t_, s_) for t_ in lp.attach_slots for s_ in (side_now, -side_now)):  # type: ignore[union-attr]
        x = ax + (bx - ax) * t_slot + nx * _LABEL_OFFSET * sgn
        y = ay + (by - ay) * t_slot + ny * _LABEL_OFFSET * sgn
        hard = _hard_conflicts(lp, x, y, obs, skip_segment=lp.attach_segment) if radius else 0
        key = (hard, _label_crowding(lp, x, y, obs, skip_segment=lp.attach_segment), order)
        if best is None or key < best[0]:
            best = (key, x, y)
    if best is None or not (detached or best[0][0] < here):
        return
    _, x, y = best
    if not radius and not _segment_slot_clear(lp, x, y, obs):
        # Near misses at the ends of many strokes can outweigh a real text
        # overlap in the soft score. Never undo an already readable layout.
        alternative = _unblocked_segment_slot(lp, obs, length, side_now, detached=True)
        if alternative is not None:
            x, y = alternative
        else:
            # If every slot is blocked, prefer a readable detached label.
            # Only accept a compromise that removes a real conflict without
            # increasing the overlap with text.
            if _hard_conflicts(lp, x, y, obs) >= _hard_conflicts(lp, lp.x, lp.y, obs):
                return
            if _label_crowding(lp, x, y, obs, labels_only=True) > _label_crowding(
                lp, lp.x, lp.y, obs, labels_only=True
            ):
                return
    lp.x, lp.y = x, y


# Fractions along an arc's sweep a re-seated arc label may sit at, the middle first.
_ARC_LABEL_SLOTS = (0.5,) + tuple(0.5 + sign * 0.1 * k for k in range(1, 4) for sign in (-1, 1))
# An arc's label whose box is farther than this from the arc's curve no longer reads as its label.
_ARC_LABEL_MAX_GAP = 20.0


def _set_arc_attachment(
    lp: _LabelPlacement, stmt: Any, arc_id: str, sym: SymTable, gxy, scale: _Scale,
    pos: float | None, side: float,
) -> None:
    """Record on ``lp`` the circular arc or sector it labels (``pos`` None: any slot along the
    sweep may do), so ``_reattach_labels`` can put it back beside it. Elliptical arcs and any
    drawing with unequal axis scales are left to the nudge passes."""
    if not scale.iso or not isinstance(stmt, (ir.ArcCenterStartEnd, ir.SectorCenterStartEnd)):
        return
    cx, cy, r, start_deg, end_deg, _sx, _sy = arc_params(arc_id, sym)
    cxs, cys = gxy(cx, cy)
    lp.attach_arc = (cxs, cys, r * scale.sx, start_deg, end_deg)
    lp.attach_arc_side = side
    lp.attach_arc_slots = _ARC_LABEL_SLOTS if pos is None else (min(1.0, max(0.0, float(pos))),)


def _arc_spot(arc: tuple[float, float, float, float, float], t: float, off: float) -> tuple[float, float]:
    """The point at fraction ``t`` along the arc's sweep, ``off`` px outward (negative: inward)."""
    cx, cy, r, start_deg, end_deg = arc
    ang = math.radians(start_deg + t * (end_deg - start_deg))
    return cx + (r + off) * math.cos(ang), cy - (r + off) * math.sin(ang)


def _angle_mark_chords(
    a: tuple[float, float], o: tuple[float, float], b: tuple[float, float], n_arcs: int,
) -> list[tuple[float, float, float, float]]:
    """Chords along the arcs ``_append_angle_arc`` draws (SVG px), one polyline per concentric
    arc: the mark's real extent."""
    angle_a = math.atan2(a[1] - o[1], a[0] - o[0])
    angle_b = math.atan2(b[1] - o[1], b[0] - o[0])
    extent = (angle_a - angle_b) % (2 * math.pi)  # sweep=0 runs the screen angle downwards
    steps = max(3, int(extent / (math.pi / 12)) + 1)
    chords = []
    for i in range(n_arcs):
        r = _ANGLE_ARC_R + i * 5
        pts = [(o[0] + r * math.cos(angle_a - extent * k / steps), o[1] + r * math.sin(angle_a - extent * k / steps))
               for k in range(steps + 1)]
        chords.extend((p[0], p[1], q[0], q[1]) for p, q in zip(pts, pts[1:]))
    return chords


def _hard_conflicts(
    lp: _LabelPlacement, x: float, y: float, obs: _LabelObstacles,
    anchor: str | None = None, skip_segment: tuple[float, float, float, float] | None = None,
) -> int:
    """How many things ``lp``'s box would sit on with its anchor at (x, y): drawn lines or arc
    strokes crossing it, drawn rings it straddles, tick-label boxes and other labels it overlaps.
    Unlike ``_label_crowding`` (a push distance, which a label merely near a line also scores)
    this counts only real overlaps, so 0 means the label touches nothing. ``lp`` is left as it was."""
    saved = (lp.x, lp.y, lp.anchor)
    lp.x, lp.y = x, y
    if anchor is not None:
        lp.anchor = anchor
    box = _label_bbox(lp)
    own = ()
    if skip_segment is not None:
        ax, ay, bx, by = skip_segment
        own = ((ax, ay, bx, by), (bx, by, ax, ay))
    n = 0
    for seg in (*obs.segments, *obs.mark_chords):
        if seg not in own and _box_hits_segment(box, seg):
            n += 1
    for i, (cx, cy, r, full) in enumerate(obs.circles):
        if not full or i in obs.approx_rings:
            continue  # an arc's or sector's circle: only its chords are drawn
        near = _bbox_gap_to_point(box, cx, cy)
        far = max(math.hypot(px - cx, py - cy) for px in (box[0], box[2]) for py in (box[1], box[3]))
        n += near < r - 0.5 and far > r + 0.5
    for other in [*obs.boxes, *(_label_bbox(o) for o in obs.labels if o is not lp)]:
        n += _bboxes_overlap(box, other)
    lp.x, lp.y, lp.anchor = saved
    return n


def _leader_clear(
    route: tuple[float, float, float, float], lp: _LabelPlacement, obs: _LabelObstacles,
) -> bool:
    """Check a narrow corridor along a leader, including its endpoints."""
    x, y, ex, ey = route
    # Both endpoints lie on the same ray within the label search radius.
    # Reject invalid geometry before a bad projection can explode the sample count.
    length = math.hypot(ex - x, ey - y)
    if not length <= max(_ANGLE_GUIDE_MAX_RADIUS, _POINT_LABEL_MAX_GAP):
        return False
    if any(_box_hits_segment(_padded_text_box(_label_bbox(other)), route, shrink=0)
           for other in obs.labels if other is not lp):
        return False
    if any(_point_to_segment_distance(*dot, *route)[0] < _POINT_RADIUS + 1 for dot in obs.drawn_points):
        return False
    probe = _LabelPlacement(x, y, "", lp.color, "middle", width_est=4, height_est=4)
    steps = max(1, math.ceil(length / 2))
    for i in range(steps + 1):
        px, py = x + (ex - x) * i / steps, y + (ey - y) * i / steps
        if _hard_conflicts(probe, px, py, obs) or any(
            _ellipse_clearance(px, py, probe, ellipse) for ellipse in obs.ellipses
        ):
            return False
    return True


def _draw_leader(svg: ET.Element, lp: _LabelPlacement) -> None:
    assert lp.leader
    x, y, ex, ey = lp.leader
    if lp.free_origin is not None:
        ET.SubElement(svg, "line", {
            "data-role": "note-leader", "data-guide": lp.attrs["data-guide"],
            "x1": fmt_num(x), "y1": fmt_num(y), "x2": fmt_num(ex), "y2": fmt_num(ey),
            "stroke": "#405C72", "stroke-width": "1", "stroke-dasharray": "3 2",
        })
        return
    role = "point-leader" if lp.owner_point else "angle-leader"
    ET.SubElement(svg, "line", {
        "data-role": role, "data-for": lp.attrs["data-for"],
        "x1": fmt_num(x), "y1": fmt_num(y), "x2": fmt_num(ex), "y2": fmt_num(ey),
        "stroke": "#405C72", "stroke-width": "1",
        "stroke-dasharray": "3 2" if role == "angle-leader" else "none",
    })


def _guide_close_point(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    """Link a still ambiguous point name to the exposed side of its dot."""
    owner = lp.owner_point
    if not owner or owner not in obs.drawn_points:
        return
    # Coordinates printed to two decimals can coincide even when the
    # construction produced slightly different floating-point values.
    dots = [p for p in obs.drawn_points if math.dist(p, owner) > .01]
    box = _label_bbox(lp)
    gap = _bbox_gap_to_point(box, *owner)
    if not any(_bbox_gap_to_point(box, *p) < gap + _POINT_LABEL_LEAD - 1e-6 for p in dots):
        return

    px, py = owner
    cx, cy = _bbox_center(lp)
    external = replace(obs, labels=[o for o in obs.labels if o is not lp],
                       segments=[*obs.segments, *obs.tick_strokes])
    # Try the current box first. Additional slots leave enough space
    # between the dot and the nearest edge of the text for a short line.
    candidates = [(cx, cy)]
    for radius in (14, 19):
        for i in range(16):
            dx, dy = _angle_to_offset(i * math.pi / 8, 1)
            x = px + radius * dx + (math.copysign(lp.width_est / 2, dx) if abs(dx) > .01 else 0)
            y = py + radius * dy + (math.copysign(lp.height_est / 2, dy) if abs(dy) > .01 else 0)
            candidates.append((x, y))
    centered = replace(lp, anchor="middle")
    for x, y in sorted(candidates, key=lambda p: math.dist(p, (cx, cy))):
        box = _label_box_at(lp, x, y, "middle")
        distance = _bbox_gap_to_point(box, px, py)
        if not 11 <= distance <= _POINT_LABEL_MAX_GAP:
            continue
        if any(_bbox_gap_to_point(box, *p) < distance - 1e-6 for p in dots):
            continue
        if not _segment_slot_clear(centered, x, y, external):
            continue
        # The nearest point on the box determines the leader direction.
        dx = (min(max(px, box[0]), box[2]) - px) / distance
        dy = (min(max(py, box[1]), box[3]) - py) / distance
        # A line must exit toward the exposed side, even if dots overlap.
        if any((qx - px) * dx + (qy - py) * dy > 1e-6 for qx, qy in dots
               if math.hypot(qx - px, qy - py) < 2 * _POINT_RADIUS):
            continue
        end = distance - 3
        # A little extra inset can clear the fan of incident strokes.
        for start in (_POINT_RADIUS + 1.5, _POINT_RADIUS + 4):
            route = (px + start * dx, py + start * dy, px + end * dx, py + end * dy)
            if end - start >= 4 and _leader_clear(route, lp, external):
                lp.x, lp.y, lp.anchor = x, y, "middle"
                lp.leader = route
                obs.segments.append(route)
                return


def _guide_acute_angle(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    """Use the bisector beyond the local search only if the path back is clear."""
    if lp.wedge_half is None or not 0 < lp.wedge_half < math.pi / 4:
        return
    assert lp.pin_point and lp.ideal_dir
    vx, vy = lp.pin_point
    dx, dy = lp.ideal_dir
    box = _label_bbox(lp)
    gap = _bbox_gap_to_point(box, vx, vy)
    if gap <= _ANGLE_LABEL_MAX_GAP and not _hard_conflicts(lp, lp.x, lp.y, obs):
        return

    # A thin wedge may only have room beyond the ends of its finite
    # arms. Keep the center in the wedge and stop at the first clear box.
    others = replace(obs, labels=[o for o in obs.labels if o is not lp],
                     segments=[*obs.segments, *obs.tick_strokes])
    # The guide can run close to the arms in a thin wedge, never across
    # an unrelated stroke. Start just beyond the angle mark.
    corridor = replace(others, segments=[s for s in others.segments if not _is_bounding_ray(lp, s)])
    extent = min(lp.width_est / (2 * abs(dx)) if dx else math.inf,
                 (lp.height_est / 2 + 3) / abs(dy) if dy else math.inf)
    for radius in range(36, _ANGLE_GUIDE_MAX_RADIUS + 1, 2):
        x, y = vx + dx * radius, vy + dy * radius
        if not _segment_slot_clear(lp, x, y, others):
            continue
        box = _label_box_at(lp, x, y, "middle")
        if any(_box_hits_segment(box, seg, shrink=-2) for seg in others.segments):
            continue
        if any(_bbox_gap_to_point(box, *dot) < _POINT_RADIUS + 3 for dot in obs.drawn_points):
            continue
        end = radius - extent - 4
        if end > _ANGLE_LABEL_MAX_GAP:
            # Clear any concentric marks actually crossing the bisector.
            start = _ANGLE_ARC_R + 5
            for chord in obs.mark_chords:
                r = math.hypot(chord[0] - vx, chord[1] - vy)
                if r <= _ANGLE_ARC_R + 15 and _point_to_segment_distance(
                    vx + r * dx, vy + r * dy, *chord
                )[0] < 1:
                    start = max(start, r + 5)
            if start >= end:
                return
            route = (vx + dx * start, vy + dy * start, vx + dx * end, vy + dy * end)
            if not _leader_clear(route, lp, corridor):
                return
            lp.leader = route
            obs.segments.append(route)
        lp.x, lp.y = x, y
        return


def _reattach_angle_label(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    """An angle label farther than ``_ANGLE_LABEL_MAX_GAP`` from its vertex, or sitting on a
    drawn line, an angle mark's arc, a ring or another label, goes to the spot inside its
    wedge with the fewest such overlaps (then the least crowded, nearest the bisector, nearest
    the vertex): bisector-centred first, then off-axis within the wedge, at stand-offs from just
    past the arc mark outward."""
    vx, vy = lp.pin_point  # type: ignore[misc]
    dx, dy = lp.ideal_dir  # type: ignore[misc]
    half = lp.wedge_half or 0.0
    gap = _bbox_gap_to_point(_label_bbox(lp), vx, vy)
    here = _hard_conflicts(lp, lp.x, lp.y, obs)
    detached = gap > _ANGLE_LABEL_MAX_GAP
    if here == 0 and not detached:
        return
    r_max = lp.angle_r_max or _ANGLE_LABEL_R
    base = math.atan2(dy, dx)
    best = None
    for turn_i, frac in enumerate((0.0, -0.3, 0.3, -0.6, 0.6)):
        ang = base + frac * half
        ux, uy = math.cos(ang), math.sin(ang)
        r = _ANGLE_LABEL_R_MIN
        while r <= r_max + 1e-9:
            x, y = vx + ux * r, vy + uy * r
            if _bbox_gap_to_point(_box_at(lp, x, y), vx, vy) <= _ANGLE_LABEL_MAX_GAP:
                key = (_hard_conflicts(lp, x, y, obs), _label_crowding(lp, x, y, obs), turn_i, r)
                if best is None or key < best[0]:
                    best = (key, x, y)
            r += 3.0
    if best is None:
        return
    if best[0][0] < here or (detached and best[0][0] == here):
        lp.x, lp.y = best[1], best[2]


def _box_at(lp: _LabelPlacement, x: float, y: float) -> tuple[float, float, float, float]:
    """``lp``'s box with its anchor at (x, y), ``lp`` left as it was."""
    saved = (lp.x, lp.y)
    lp.x, lp.y = x, y
    box = _label_bbox(lp)
    lp.x, lp.y = saved
    return box


def _arc_gap(lp: _LabelPlacement) -> float:
    """The distance from ``lp``'s box to the arc it labels (sampled every ~2 px)."""
    cx, cy, r, start_deg, end_deg = lp.attach_arc  # type: ignore[misc]
    box = _label_bbox(lp)
    n = max(2, int(abs(math.radians(end_deg - start_deg)) * r / 2.0) + 1)
    return min(
        _bbox_gap_to_point(box, *_arc_spot((cx, cy, r, start_deg, end_deg), k / n, 0.0))
        for k in range(n + 1)
    )


def _reattach_arc_label(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    """An arc's or sector's label farther than ``_ARC_LABEL_MAX_GAP`` from the arc, or sitting on
    a drawn line, ring, stroke or another label, goes to the slot along the arc (and side of it)
    with the fewest overlaps, then the least crowded, outside first and the middle first."""
    arc = lp.attach_arc
    gap = _arc_gap(lp)
    here = _hard_conflicts(lp, lp.x, lp.y, obs)
    detached = gap > _ARC_LABEL_MAX_GAP or gap < 0.5
    if here == 0 and not detached:
        return
    best = None
    for order, (t, sgn) in enumerate((t_, s_) for t_ in lp.attach_arc_slots for s_ in (lp.attach_arc_side, -lp.attach_arc_side)):  # type: ignore[union-attr]
        # stand off far enough that the box itself (not just its centre) clears the arc: a wide
        # label beside a slanted stretch of arc reaches back over it at the plain label offset
        ang = math.radians(arc[3] + t * (arc[4] - arc[3]))  # type: ignore[index]
        half = abs(lp.width_est / 2 * math.cos(ang)) + abs(lp.height_est / 2 * math.sin(ang))
        x, y = _arc_spot(arc, t, max(_LABEL_OFFSET, half + 3.0) * sgn)  # type: ignore[arg-type]
        key = (_hard_conflicts(lp, x, y, obs), _label_crowding(lp, x, y, obs), order)
        if best is None or key < best[0]:
            best = (key, x, y)
    if best is not None and (best[0][0] < here or (detached and best[0][0] == here)):
        lp.x, lp.y = best[1], best[2]


def _inside_convex(p, points) -> bool:
    turns = [(x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1)
             for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])]
    return min(turns) >= -1e-7 or max(turns) <= 1e-7


def _anchor_triangle_names(
    notes: list[_LabelPlacement], polygons: Iterator[list[tuple[float, float]]], obs: _LabelObstacles,
) -> bool:
    """Match a complete set of triangle names to a subdivided convex polygon.

    A numbered annotation close to a diagonal can be on the wrong side of
    it. Match the whole set by proximity, or by vertex names when supplied.
    A partial set or ambiguous panel keeps its authored positions.
    """
    names = [lp for lp in notes if not lp.prefer_corner and re.fullmatch(r"[△Δ](?:[A-Za-z]{3}|[0-9]+)", lp.text)]
    if not names:
        return False
    vertices = {lp.owner_point: lp.text for lp in obs.labels if lp.owner_point is not None}
    edges = {frozenset((seg[:2], seg[2:])) for seg in obs.segments}
    matched = False
    for points in polygons:
        # Bound the assignment search to at most six names (720 permutations).
        if not 4 <= len(points) <= 8:
            continue

        if not all(_inside_convex(p, points) for p in points):
            continue  # concave or self-intersecting
        group = [lp for lp in names if lp.free_origin and _inside_convex(lp.free_origin, points)]
        if len(group) != len(points) - 2 or len({lp.text for lp in group}) != len(group):
            continue
        faces = [tri for tri in itertools.combinations(points, 3)
                 if all(frozenset(edge) in edges for edge in itertools.combinations(tri, 2))]
        if len(faces) != len(group):
            continue
        centers = [(sum(x for x, _ in face) / 3, sum(y for _, y in face) / 3) for face in faces]

        def cost(order: tuple[int, ...]) -> float:
            total = 0.0
            for lp, i in zip(group, order):
                if lp.free_outline and not _inside_outline(lp.free_outline, *centers[i]):
                    return math.inf
                name = lp.text[1:]
                if not name.isdigit() and set(name) != {vertices.get(p) for p in faces[i]}:
                    return math.inf
                assert lp.free_origin is not None
                total += math.dist(lp.free_origin, centers[i]) ** 2
            return total

        order = min(itertools.permutations(range(len(group))), key=cost)
        if math.isfinite(cost(order)):
            for lp, i in zip(group, order):
                lp.free_origin = centers[i]
                lp.free_face = faces[i]
                lp.free_panel = points
            matched = True
    return matched


def _anchor_owner(lp: _LabelPlacement, obj, obj_id: str, sym, gxy, scale: _Scale) -> None:
    """Remember a named closed shape even if its outline was never stroked."""
    if lp.prefer_corner:
        lp.attrs.update({"data-shape": obj_id, "data-placement": "corner"})
    else:
        lp.attrs["data-centroid-of"] = obj_id
    if isinstance(obj, spg.Polygon):
        points = [gxy(float(p.x), float(p.y)) for p in obj.vertices]
        lp.free_outline = [a + b for a, b in zip(points, points[1:] + points[:1])]
        # A concave polygon's vertex average can lie outside the face.
        if not _inside_outline(lp.free_outline, lp.x, lp.y):
            ys = sorted({y for _, y in points})
            spans = [(min(right-left, high-low), (left+right)/2, mid)
                     for low, high in zip(ys, ys[1:])
                     for mid in [(low+high)/2]
                     for left, right in _scan_intervals(lp.free_outline, mid)]
            if spans:
                _, lp.x, lp.y = max(spans)
    elif isinstance(obj, RotatedEllipse):
        cx, cy, rx, ry, phi = _tilted_ellipse_screen(obj, gxy, scale)
        lp.free_oval = (cx, cy, rx, ry, math.radians(phi))
    elif isinstance(obj, spg.Ellipse):
        lp.free_oval = (lp.x, lp.y, float(obj.hradius)*scale.sx, float(obj.vradius)*scale.sy)
    elif isinstance(obj, (Sector, EllipticalSector)):
        if isinstance(obj, Sector):
            cx, cy, rx, start, end, *_ = arc_params(obj_id, sym)
            ry = rx
        else:
            cx, cy, rx, ry, start, end, *_ = elliptical_arc_params(obj_id, sym)
        chords = _sweep_chords(gxy, cx, cy, rx, ry, start, end)
        center = gxy(cx, cy)
        lp.free_outline = [center + chords[0][:2], *chords, chords[-1][2:] + center]
        # The average of the endpoints and center is on the wrong side
        # for a reflex sector and on the diameter for a semicircle.
        if end - start >= 180 - 1e-8:
            mid = math.radians((start + end) / 2)
            lp.x, lp.y = gxy(cx + .5*rx*math.cos(mid), cy + .5*ry*math.sin(mid))


def _inside_owner(lp: _LabelPlacement, box: tuple[float, float, float, float]) -> bool:
    if lp.free_outline:
        left, top, right, bottom = box
        return (_inside_outline(lp.free_outline, (left+right)/2, (top+bottom)/2)
                and not any(_box_hits_segment(box, edge, shrink=0) for edge in lp.free_outline))
    if lp.free_oval:
        return all(_ellipse_side(x, y, lp.free_oval) < 0
                   for x in box[::2] for y in box[1::2])
    return True


def _ellipse_side(x: float, y: float, ellipse: _DrawnEllipse) -> float:
    """Signed normalized squared radius for a full ellipse in screen space."""
    cx, cy, rx, ry, *angle = ellipse
    if not rx or not ry:
        return 0.
    x, y = x - cx, y - cy
    if angle:
        c, s = math.cos(angle[0]), math.sin(angle[0])
        x, y = c*x + s*y, c*y - s*x
    return (x/rx)**2 + (y/ry)**2 - 1


def _overflows_ellipse(box, obs: _LabelObstacles) -> bool:
    # Clearance along the nearest normal can miss a corner of a wide
    # label inside a curved boundary. Check the complete rectangle.
    left, top, right, bottom = box
    return any(
        _ellipse_side((left + right) / 2, (top + bottom) / 2, ellipse) < 0
        and any(_ellipse_side(x, y, ellipse) >= 0 for x in (left, right) for y in (top, bottom))
        for ellipse in obs.ellipses
    )


def _crosses_boundary(
    origin: tuple[float, float], x: float, y: float, obs: _LabelObstacles,
) -> bool:
    """Would moving from the authored point to this slot leave its region?"""
    ox, oy = origin
    dx, dy = x - ox, y - oy
    for ax, ay, bx, by in obs.segments:
        sx, sy = bx - ax, by - ay
        det = dx * sy - dy * sx
        if abs(det) < 1e-9:
            continue
        t = ((ax - ox) * sy - (ay - oy) * sx) / det
        u = ((ax - ox) * dy - (ay - oy) * dx) / det
        # A note authored on a stroke has no preferred side.
        if 0 < t < 1 and 0 <= u <= 1 and _point_to_segment_distance(ox, oy, ax, ay, bx, by)[0] > 1e-6:
            return True
    for i, (cx, cy, radius, full) in enumerate(obs.circles):
        if not full or i in obs.approx_rings:
            continue
        if (math.hypot(ox - cx, oy - cy) - radius) * (math.hypot(x - cx, y - cy) - radius) < -1e-8:
            return True
    for ellipse in obs.ellipses:
        side = _ellipse_side(ox, oy, ellipse)
        if abs(side) > 1e-9 and side * _ellipse_side(x, y, ellipse) < 0:
            return True
    return False


def _free_slot_clear(lp: _LabelPlacement, x: float, y: float, obs: _LabelObstacles) -> bool:
    assert lp.free_origin is not None
    box = _label_box_at(lp, x, y, lp.anchor)
    return (
        _inside_owner(lp, box)
        and not _crosses_boundary(lp.free_origin, x, y, obs)
        and not _overflows_ellipse(box, obs)
        and _segment_slot_clear(lp, x, y, obs)
        and not any(_bbox_gap_to_point(box, *p) < _POINT_RADIUS + 2 for p in obs.drawn_points)
        and not any(_box_hits_segment(box, seg, shrink=-1) for seg in obs.tick_strokes)
    )


# A bounded search around the *original* position. A nudge can already
# have put a label across a diagonal, in a different triangle.
_FREE_OFFSETS = sorted(
    ((dx, dy) for dx in range(-48, 49, 3) for dy in range(-48, 49, 3)
     if dx * dx + dy * dy <= 48 ** 2),
    key=lambda v: v[0] ** 2 + v[1] ** 2,
)


def _slot_pair_cost(a: Slot, b: Slot) -> tuple[int, int]:
    overlap = _bboxes_overlap(a.box, b.box)
    conflicts = int(not overlap and _bboxes_overlap(_padded_text_box(a.box), b.box))
    for route, box in ((a.route, b.box), (b.route, a.box)):
        if route and _box_hits_segment(box, route, shrink=-1):
            conflicts += 1
    if a.route and b.route and _routes_cross(a.route, b.route):
        conflicts += 1
    return int(overlap), conflicts


def _routes_cross(a, b) -> bool:
    def straddles(line, other):
        x, y, u, v = line
        ax, ay, bx, by = other
        return (((u-x)*(ay-y) - (v-y)*(ax-x)) *
                ((u-x)*(by-y) - (v-y)*(bx-x))) < 0

    return straddles(a, b) and straddles(b, a)


def _fallback_slot(lp, pt, fixed):
    """Compare imperfect positions too, including the old nudge result."""
    box = _label_box_at(lp, *pt, lp.anchor)
    pairs = sum(_bboxes_overlap(box, _label_bbox(other)) for other in fixed.labels)
    hits = _hard_conflicts(lp, *pt, fixed) - pairs
    wrong_side = not _inside_owner(lp, box) or _crosses_boundary(lp.free_origin, *pt, fixed)
    dots = sum(_bbox_gap_to_point(box, *p) < _POINT_RADIUS + 2 for p in fixed.drawn_points)
    return Slot(pt, box, pairs, 1 + hits + dots + 4 * wrong_side, math.dist(pt, lp.free_origin))


def _inline_slots(lp: _LabelPlacement, fixed: _LabelObstacles) -> list[Slot]:
    assert lp.free_origin is not None
    ox, oy = lp.free_origin
    current = (lp.x, lp.y)
    if lp.free_face:
        # Match the vertical line clearance in _segment_slot_clear. Convert
        # box centers back to anchors for left/right aligned text.
        left, _, right, _ = _label_box_at(lp, 0, 0, lp.anchor)
        points = ((x - (left + right) / 2, y) for x, y in
                  triangle_slots(lp.free_face, lp.width_est, lp.height_est + 6))
    else:
        points = ((ox + dx, oy + dy) for dx, dy in _FREE_OFFSETS)

    slots = []
    for pt in itertools.chain((current, lp.free_origin), points):
        if not _free_slot_clear(lp, *pt, fixed):
            continue
        box = _label_box_at(lp, *pt, lp.anchor)
        # Prefer a small gutter to shaving the last few pixels off a move.
        gap = 0
        for pad in (1, 2, 3):
            if any(_box_hits_segment(box, seg, shrink=-pad) for seg in fixed.segments):
                break
            gap = pad
        slots.append(Slot(pt, box, cost=math.dist(pt, lp.free_origin) + 4 * (3 - gap)))
        if len(slots) >= 64:
            break

    # Keep alternatives in different directions for labels competing for
    # the same space. Include distant positions even on an open canvas.
    if not lp.free_face:
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            for radius in (12, 21, 30, 45):
                pt = ox + dx * radius, oy + dy * radius
                if _free_slot_clear(lp, *pt, fixed):
                    slots.append(Slot(pt, _label_box_at(lp, *pt, lp.anchor), cost=radius + 12))
    # Reserve space in the shortlist for the extremes. Keeping only the
    # nearest slots can leave every alternative on the same line of text.
    result = []
    if slots:
        ranked = sorted(slots, key=lambda s: s.cost)
        extremes = [max(ranked, key=lambda s: sign * s.point[axis])
                    for axis in (0, 1) for sign in (-1, 1)]
        axial = [s for s in ranked if s.point[0] == ox or s.point[1] == oy]
        for slot in [ranked[0], *extremes, *axial[:7], *ranked]:
            if all(math.dist(slot.point, other.point) >= 2 for other in result):
                result.append(slot)
                if len(result) == 16:
                    break
    if not result:
        # A label too big for its region should still stay associated with it.
        # Sample compromises on both axes, retaining the original as a candidate.
        fallback = [current, lp.free_origin]
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            for radius in (4, 12, 24):
                pt = ox + dx * radius, oy + dy * radius
                if not _crosses_boundary(lp.free_origin, *pt, fixed):
                    fallback.append(pt)
        result = [_fallback_slot(lp, pt, fixed) for pt in fallback]
    return result


def _joint_place(moving, obs, candidates):
    # Only fixed placements reserve space. Sort by geometry to make placement
    # independent of the order in which the labels were authored.
    moving.sort(key=lambda lp: (lp.free_origin, lp.text, lp.anchor))
    pending = {id(lp) for lp in moving}
    fixed = replace(obs, labels=[lp for lp in obs.labels if id(lp) not in pending])
    options = [candidates(lp, fixed) for lp in moving]
    for lp, choice in zip(moving, choose_slots(options, _slot_pair_cost)):
        lp.x, lp.y = choice.point
        lp.leader = choice.route


def _note_callouts(lp: _LabelPlacement, fixed: _LabelObstacles) -> list[Slot]:
    """External slots with a visible connection to the intended region."""
    assert lp.free_origin is not None
    ox, oy = lp.free_origin
    # Keep the best inline compromise available when a route is obstructed.
    inline = _fallback_slot(lp, (lp.x, lp.y), fixed)
    if _free_slot_clear(lp, lp.x, lp.y, fixed):
        inline = Slot((lp.x, lp.y), inline.box)
    reserved = [_label_bbox(other) for other in fixed.labels] + fixed.boxes
    guides = [other.leader for other in fixed.labels if other.leader]
    # An authored note can start on a dot. Start the line just
    # beyond its rim, keeping matched triangle anchors exact.
    inset = 0.0
    if not lp.free_face:
        for px, py in fixed.drawn_points:
            gap = math.hypot(px - ox, py - oy)
            if gap < _POINT_RADIUS + 1:
                inset = max(inset, gap + _POINT_RADIUS + 1)
    routes = []
    # Sample outward in each direction. A name placed in its neighbor's
    # triangle would remain ambiguous even with a leader. Leave the panel.
    # A wide caption may need most of the search radius just to
    # clear its own anchor. Allow extra reach for its half-width.
    reach = 120 if lp.free_face else 120 + min(120, math.ceil(lp.width_est / 2))
    for i in range(24):
        theta = i * math.pi / 12
        dx, dy = math.cos(theta), math.sin(theta)
        for radius in range(12, reach + 1, 4):
            x, y = ox + radius * dx, oy + radius * dy
            if lp.free_panel and _inside_convex((x, y), lp.free_panel):
                continue
            box = _label_box_at(lp, x, y, lp.anchor)
            if any(_box_hits_segment(box, seg, shrink=-2) for seg in fixed.segments):
                continue
            if _overflows_ellipse(box, fixed) or not _segment_slot_clear(lp, x, y, fixed):
                continue
            if any(_bbox_gap_to_point(box, *p) < _POINT_RADIUS + 2 for p in fixed.drawn_points):
                continue
            if any(_box_hits_segment(box, seg, shrink=-1) for seg in fixed.tick_strokes):
                continue
            left, top, right, bottom = box
            ex, ey = min(max(left, ox), right), min(max(top, oy), bottom)
            length = math.hypot(ex - ox, ey - oy)
            if length < 6:
                continue
            if length - inset < 6:
                continue
            route = (ox + (ex-ox)*inset/length, oy + (ey-oy)*inset/length, ex, ey)
            if any(_box_hits_segment(b, route, shrink=-1) for b in reserved):
                continue
            if any(_point_to_segment_distance(*p, *route)[0] < _POINT_RADIUS + 1
                   for p in fixed.drawn_points):
                continue
            if any(_routes_cross(route, seg) for seg in (*guides, *fixed.tick_strokes)):
                continue
            crossings = sum(_routes_cross(route, seg) for seg in fixed.segments)
            routes.append(Slot((x, y), box, cost=length + radius/4 + 24*crossings, route=route))
            break
    return [inline, *sorted(routes, key=lambda slot: slot.cost)[:12]]


def _guide_free_text(obs: _LabelObstacles) -> tuple[int, int]:
    moving = [lp for lp in obs.labels if lp.free_origin and not _free_slot_clear(lp, lp.x, lp.y, obs)]
    original = {id(lp): (lp.x, lp.y) for lp in moving}
    _joint_place(moving, obs, _note_callouts)
    routes = []
    for lp in moving:
        if not lp.leader:
            continue
        # If no mutually clear combination survived the bounded search,
        # restore the inline layout so no route runs through another label.
        hits = any(_box_hits_segment(_label_bbox(other), lp.leader, shrink=-1)
                   for other in obs.labels if other is not lp)
        if hits or any(_routes_cross(route, lp.leader) for route in routes):
            for label in moving:
                label.x, label.y = original[id(label)]
                label.leader = None
                label.attrs.pop("data-guide", None)
            break
        lp.attrs["data-guide"] = str(len(routes))
        routes.append(lp.leader)
    return _note_score(obs)


def _note_score(obs: _LabelObstacles) -> tuple[int, int]:
    boxes = [_label_bbox(lp) for lp in obs.labels]
    pairs = sum(_bboxes_overlap(a, b) for i, a in enumerate(boxes) for b in boxes[:i])
    blocked = sum(not _free_slot_clear(lp, lp.x, lp.y, obs) for lp in obs.labels
                  if lp.free_origin and not lp.leader)
    return pairs, blocked


def _prefer_corner(lp: _LabelPlacement, obs: _LabelObstacles) -> None:
    """Choose the anchor after point and line labels settle. Retain the center fallback."""
    # A line crossing the shape need not separate the name from its owner.
    # Check the candidate itself against the final obstacles and its owner.
    fixed = replace(obs, labels=[other for other in obs.labels if other is not lp])
    for gap in (10, 6):
        for x, y in corner_slots(lp.free_outline, lp.width_est, lp.height_est, gap):
            candidate = replace(lp, free_origin=(x, y))
            if _free_slot_clear(candidate, x, y, fixed):
                lp.free_origin = (x, y)
                lp.x, lp.y = x, y
                return


def _place_free_text(
    obs: _LabelObstacles, polygons: Iterator[list[tuple[float, float]]], *, retry: bool,
) -> tuple[int, int]:
    """Repair residual free-text collisions against the final stroke and label positions."""
    notes = [lp for lp in obs.labels if lp.free_origin is not None]
    if not notes:
        return 0, 0
    for lp in notes:
        if lp.prefer_corner and lp.free_outline:
            _prefer_corner(lp, obs)
    triangles = _anchor_triangle_names(notes, polygons, obs)
    if not retry and not triangles and not any(
        (lp.prefer_corner and not _free_slot_clear(lp, lp.x, lp.y, obs))
        or not _inside_owner(lp, _label_bbox(lp))
        or _crosses_boundary(lp.free_origin, lp.x, lp.y, obs)
        or _overflows_ellipse(_label_bbox(lp), obs)
        or _hard_conflicts(lp, lp.x, lp.y, obs)
        for lp in notes
    ):
        return 0, 0

    moving = [lp for lp in notes if not _free_slot_clear(lp, lp.x, lp.y, obs)]
    if moving:
        _joint_place(moving, obs, _inline_slots)

    return _note_score(obs)


def _reattach_labels(labels: list[_LabelPlacement], obs: _LabelObstacles) -> None:
    """Last pass, after every nudge and collision pass: a point label that ended up on its dot
    or far from it, or a straight segment's label far from its segment, goes back to the
    least crowded spot beside what it labels (8 compass slots around a point; the slots along
    a segment, both sides), judged against the other labels' final positions. The nudge passes
    push a label away from whatever it overlaps by however much it takes, which in a crowded
    centre (a circle's, with radii and angle labels) detaches it from its object."""
    for lp in labels:
        if lp.attrs.get("data-role") == "label-point" and lp.owner_point is not None:
            _reattach_point_label(lp, obs)
        elif lp.attach_segment is not None and lp.attach_normal is not None and lp.attach_slots:
            _reattach_segment_label(lp, obs)
        elif lp.attrs.get("data-role") == "label-angle" and lp.pin_point is not None and lp.ideal_dir is not None:
            _reattach_angle_label(lp, obs)
        elif lp.attach_arc is not None and lp.attach_arc_slots:
            _reattach_arc_label(lp, obs)
    points = [lp for lp in labels if lp.owner_point is not None]
    # Unlabeled dots compete for ownership too, but have no text to move.
    anchors = set(obs.drawn_points)
    anchors.update(lp.owner_point for lp in points if lp.owner_point is not None)
    for lp in points:
        if not _slide_point_label(lp, obs, anchors):
            _repair_point_cluster(lp, obs, points, anchors)


def _segment_label_side(
    mx: float, my: float,
    nx: float, ny: float,
    other_points: list[tuple[float, float]],
) -> float:
    """Return +1 or -1 for the perpendicular side that has less nearby weight.

    (mx, my) is the midpoint of the segment in SVG pixel space.
    (nx, ny) is the unit CCW perpendicular vector in SVG pixel space.
    Positive side = direction of (nx, ny).

    Each point's vote is weighted by 1/(distance+1) so a close point
    (e.g. the opposite triangle vertex) outweighs many distant ones.
    """
    pos_weight = 0.0
    neg_weight = 0.0
    for px, py in other_points:
        proj = (px - mx) * nx + (py - my) * ny
        dist = math.hypot(px - mx, py - my) + 1.0
        w = 1.0 / dist
        if proj > 0:
            pos_weight += w
        else:
            neg_weight += w
    # Place label on the side with lower weighted presence
    return -1.0 if pos_weight > neg_weight else 1.0


@functools.cache
def _load_font(family: str):
    """Load the bundled ``family`` Regular TTF for measuring. A family whose
    file is not bundled falls back to NunitoSans; None only if NunitoSans (or
    the library) is unavailable, and callers then use the flat rule."""
    if not FontConfig(family=family).file_path("Regular").is_file():
        if family == _FALLBACK_FAMILY:
            return None
        return _load_font(_FALLBACK_FAMILY)
    try:
        from matplotlib.ft2font import FT2Font

        path = FontConfig(family=family).file_path("Regular")
        if not path.is_file():
            return None
        font = FT2Font(str(path))
        font.set_size(_MEASURE_PT, 72)
        return font
    except Exception:
        return None


_MEASURE_PT = 140
# Em width charged per character the bundled font lacks (browser fallback
# glyphs for arrows/Greek measure ~0.7-1.0 em).
_MISSING_GLYPH_EM = 1.0
# Font family of the render in progress (set by ir_to_svg for its duration);
# None means "use default_font_config()". A contextvar rather than a parameter
# because _estimate_text_width is reached through many nested placement
# helpers; it is per-thread/task, so concurrent renders do not leak into each
# other.
_MEASURE_FAMILY: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_MEASURE_FAMILY", default=None)
_FALLBACK_FAMILY = "NunitoSans"
# FT2Font is not thread-safe (concurrent set_text aborts the process); the
# renderer is called from worker threads, so every use of the shared font
# object is serialized.
_MEASURE_LOCK = threading.Lock()


def _measure_text_em(family: str, text: str) -> float | None:
    """Advance width of ``text`` in em units from the bundled font, or None."""
    font = _load_font(family)
    if font is None:
        return None
    try:
        from matplotlib.ft2font import LoadFlags

        with _MEASURE_LOCK:
            # A glyph missing from the font is drawn by the browser in a
            # fallback font that is wider than .notdef, so measure each run
            # of covered characters and charge each missing one a
            # conservative _MISSING_GLYPH_EM.
            em = 0.0
            for covered, run in itertools.groupby(
                    text, key=lambda c: bool(font.get_char_index(ord(c)))):
                chars = "".join(run)
                if not covered:
                    em += len(chars) * _MISSING_GLYPH_EM
                    continue
                font.set_text(chars, 0, flags=LoadFlags.NO_HINTING)
                em += font.get_width_height()[0] / 64 / _MEASURE_PT
            return em
    except Exception:
        return None


def _estimate_text_width(text: str, font_size: float = _FONT_SIZE) -> float:
    """Rendered text width in SVG pixels for collision detection.

    Measured from the bundled font's real glyph advances (family from
    ``default_font_config()``), with a floor of 0.6 * font_size; falls back
    to a flat 0.65 * font_size per character if the font cannot be loaded.

    ``font_size`` defaults to ``_FONT_SIZE`` so every pre-existing caller
    keeps its prior behavior; a caller that knows the label will render at a
    different size can pass it explicitly."""
    # Strip dollar signs and LaTeX commands (each becomes ~1 char wide)
    t = text.strip()
    if t.startswith("$") and t.endswith("$"):
        t = t[1:-1]
    # Replace command sequences like \alpha, \theta with a single character
    t = re.sub(r"\\[a-zA-Z]+", "X", t)
    # Drop grouping chars
    t = re.sub(r"[{}_^]", "", t)
    family = _MEASURE_FAMILY.get() or default_font_config().family
    em = _measure_text_em(family, t)
    if em is None:
        return max(len(t), 1) * font_size * 0.65
    return max(em * font_size, 0.6 * font_size)


def _make_label_placement(
    x: float,
    y: float,
    text: str,
    color: str,
    anchor: str,
    attrs: dict[str, str],
    pin_point: tuple[float, float] | None = None,
    ideal_dir: tuple[float, float] | None = None,
) -> _LabelPlacement:
    """Build a ``_LabelPlacement``, using mathtext metrics when appropriate.

    If *text* is a math expression (as classified by :func:`label_needs_mathtext`),
    we render it via the mathtext engine to obtain an accurate bounding box and
    store the :class:`MathGlyph` for later emission.  Otherwise we fall back to
    the approximate char-count estimator and a plain ``<text>`` path.

    Either path reads a style-supplied ``attrs["font-size"]`` override (see
    ``_font_size_from_style``) so a shrunk label's reported width/height
    estimate reflects its actual rendered size -- these estimates are what
    ``assert_labels_in_canvas()`` and the collision-avoidance system in this
    module actually consume, so an estimate computed at the wrong font size
    would misjudge whether the label fits or collides.
    """
    font_size = float(attrs.get("font-size", _FONT_SIZE))
    if label_needs_mathtext(text):
        glyph = render_math_to_svg(text, font_size=font_size)
        if glyph is not None:
            return _LabelPlacement(
                x=x, y=y, text=text, color=color, anchor=anchor, attrs=attrs,
                width_est=glyph.width,
                height_est=glyph.height,
                math_glyph=glyph,
                pin_point=pin_point,
                ideal_dir=ideal_dir,
            )
    # Fallback: plain text path with approximate sizing
    return _LabelPlacement(
        x=x, y=y, text=text, color=color, anchor=anchor, attrs=attrs,
        width_est=_estimate_text_width(text, font_size),
        height_est=font_size,
        pin_point=pin_point,
        ideal_dir=ideal_dir,
    )


def _label_bbox(lp: _LabelPlacement) -> tuple[float, float, float, float]:
    """Return (x_min, y_min, x_max, y_max) for a label's approximate bounding box."""
    w = lp.width_est
    h = lp.height_est
    if lp.anchor == "middle":
        x0 = lp.x - w / 2
    elif lp.anchor == "end":
        x0 = lp.x - w
    else:
        x0 = lp.x
    y0 = lp.y - h / 2  # dominant-baseline: central
    return x0, y0, x0 + w, y0 + h


def _bboxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    """Return True if two AABBs intersect."""
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _dedup_coincident_labels(labels: list[_LabelPlacement]) -> None:
    """Two facing labels can share an anchor while labelling distinct points."""
    seen_positions: dict[tuple[float, float], list[tuple[float, float]]] = {}
    to_remove: list[int] = []
    for i, lp in enumerate(labels):
        if lp.owner_point is None:
            continue
        pos = (lp.x, lp.y)
        anchors = seen_positions.setdefault(lp.owner_point, [])
        if any(math.dist(pos, anchor) < 2.0 for anchor in anchors):
            to_remove.append(i)
        else:
            anchors.append(pos)
    for i in reversed(to_remove):
        del labels[i]


def _resolve_label_collisions(labels: list[_LabelPlacement], svg_w: float, svg_h: float) -> None:
    """Nudge overlapping labels apart in-place. O(n²) per pass, up to 6 passes.

    The first overlapping earlier label j found for each label i displaces both
    of them symmetrically (so no label is permanently anchored), then the scan
    moves on to the next i. Bounding boxes are computed once and refreshed only
    for the two labels a nudge moved.
    """
    padding = 2.0
    margin = _FONT_SIZE
    bboxes = [_label_bbox(lp) for lp in labels]
    padded = [
        (bb[0] - padding, bb[1] - padding, bb[2] + padding, bb[3] + padding)
        for bb in bboxes
    ]
    for _ in range(6):
        moved = False
        for i in range(len(labels)):
            bb_i = bboxes[i]
            for j in range(i):
                if not _bboxes_overlap(bb_i, padded[j]):
                    continue
                dx = labels[i].x - labels[j].x
                dy = labels[i].y - labels[j].y
                dist = math.hypot(dx, dy)
                if dist < 1e-6:
                    dx, dy, dist = 0.0, -1.0, 1.0
                # Push both labels apart by half the nudge each
                half = _FONT_SIZE * 0.8
                nx_step = (dx / dist) * half
                ny_step = (dy / dist) * half
                labels[i].x += nx_step
                labels[i].y += ny_step
                labels[j].x -= nx_step
                labels[j].y -= ny_step
                for k in (i, j):
                    lp = labels[k]
                    lp.x = max(margin, min(svg_w - margin, lp.x))
                    lp.y = max(margin, min(svg_h - margin, lp.y))
                    bb = _label_bbox(lp)
                    bboxes[k] = bb
                    padded[k] = (bb[0] - padding, bb[1] - padding,
                                 bb[2] + padding, bb[3] + padding)
                moved = True
                break  # label i moved; continue with the next label
        if not moved:
            break


def _project_onto_ray(
    px: float, py: float, ox: float, oy: float, dx: float, dy: float,
) -> tuple[float, float]:
    """Project (px, py) onto the ray from (ox, oy) in unit direction (dx, dy),
    clamped to the ray itself (t >= 0) rather than the full line -- a label
    should never be pulled "ideal-ward" past its own anchor point."""
    t = max((px - ox) * dx + (py - oy) * dy, 0.0)
    return ox + t * dx, oy + t * dy


def _label_clear_of_obstacles(
    lp: _LabelPlacement,
    drawn_segments: list[tuple[float, float, float, float]],
    drawn_circles: list[tuple[float, float, float, bool]],
    drawn_ellipses: list[_DrawnEllipse],
    fixed_boxes: list[tuple[float, float, float, float]],
    other_labels: list[_LabelPlacement],
) -> bool:
    """True if lp's current position violates none of the obstacle-avoidance
    checks the nudge passes above already enforce -- reusing their own
    clearance functions rather than re-deriving the thresholds, so this can
    never disagree with what those passes consider "clear"."""
    cx, cy = _bbox_center(lp)
    for segment in drawn_segments:
        if _segment_clearance(cx, cy, lp, segment) is not None:
            return False
    for circle in drawn_circles:
        if _circle_clearance(cx, cy, lp, circle) is not None:
            return False
    for ellipse in drawn_ellipses:
        if _ellipse_clearance(cx, cy, lp, ellipse) is not None:
            return False
    bb = _label_bbox(lp)
    padding = 2.0
    if any(_near_tick(bb, tick) for tick in fixed_boxes):
        return False
    for other in other_labels:
        if other is lp:
            continue
        other_pad_bb = _label_bbox(other)
        other_pad = (
            other_pad_bb[0] - padding, other_pad_bb[1] - padding,
            other_pad_bb[2] + padding, other_pad_bb[3] + padding,
        )
        if _bboxes_overlap(bb, other_pad):
            return False
    return True


def _gravitate_to_ideal_axis(
    labels: list[_LabelPlacement],
    drawn_segments: list[tuple[float, float, float, float]],
    drawn_circles: list[tuple[float, float, float, bool]],
    drawn_ellipses: list[_DrawnEllipse],
    fixed_boxes: list[tuple[float, float, float, float]],
    steps: int = 6,
) -> None:
    """Purely aesthetic final pass: pull a label with a known "ideal axis"
    (currently just LabelAngle's bisector, via pin_point + ideal_dir) back
    toward that axis, as far as it can go without reintroducing a violation
    the obstacle-nudge passes above just resolved.

    A ratchet, not a spring: binary-search the largest safe step from the
    label's current (already-clear) position toward its projection onto the
    ideal ray, keeping only candidates that stay clear of everything. This
    can only ever move a label closer to its ideal axis, never fight with
    the obstacle-avoidance passes or reopen a violation -- so, unlike a
    literal spring force, it can't introduce oscillation between this pass
    and the ones before it.
    """
    for lp in labels:
        if lp.pin_point is None or lp.ideal_dir is None:
            continue
        ox, oy = lp.pin_point
        dx, dy = lp.ideal_dir
        start_x, start_y = lp.x, lp.y
        target_x, target_y = _project_onto_ray(start_x, start_y, ox, oy, dx, dy)
        if math.hypot(target_x - start_x, target_y - start_y) < 1e-6:
            continue  # already on the axis
        if not _label_clear_of_obstacles(lp, drawn_segments, drawn_circles, drawn_ellipses, fixed_boxes, labels):
            # Shouldn't happen this late, but don't move a label whose
            # current position we can't confirm is actually safe.
            continue
        lo, hi = 0.0, 1.0
        best_x, best_y = start_x, start_y
        for _ in range(steps):
            mid = (lo + hi) / 2
            lp.x = start_x + (target_x - start_x) * mid
            lp.y = start_y + (target_y - start_y) * mid
            if _label_clear_of_obstacles(lp, drawn_segments, drawn_circles, drawn_ellipses, fixed_boxes, labels):
                best_x, best_y = lp.x, lp.y
                lo = mid
            else:
                hi = mid
        lp.x, lp.y = best_x, best_y


# ---------------------------------------------------------------------------
# Internal utilities
# ---------------------------------------------------------------------------

def _circle_center_id(circle_id: str, stmt_by_id: dict) -> str | None:
    """Return the named center point ID for a circle DefStmt, if available."""
    stmt = stmt_by_id.get(circle_id)
    if stmt is None:
        return None
    if isinstance(stmt, ir.CircleCenterPoint):
        return stmt.center
    if isinstance(stmt, ir.CircleCenterRadius):
        return stmt.center
    # A construction whose computed centre is registered under a derived id
    # (e.g. CircleTangentAt) declares it in the registry; CircleThrough3 has
    # no named center point.
    return DERIVED_REGISTRY.center_id(stmt)


def _geo_coord(
    pid: str,
    coords: dict[str, tuple[float, float]],
    helpers: dict[str, tuple[float, float]],
) -> tuple[float, float]:
    if pid in coords:
        return coords[pid]
    if pid in helpers:
        return helpers[pid]
    raise KeyError(f"Point {pid!r} not in coords or helpers")


def _warn(warnings: list[str] | None, msg: str) -> None:
    logger.warning(msg)
    if warnings is not None:
        warnings.append(msg)
