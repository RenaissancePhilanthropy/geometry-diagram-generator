"""The final label pass (``_reattach_labels``) also re-seats angle labels, circular arcs' and
sectors' labels and radius labels that the nudge passes left detached or sitting on something,
and scores against the angle marks' real arcs (see ``test_label_attachment.py`` for point and
segment labels)."""
from __future__ import annotations

import asyncio
import math

import pytest

from evals import label_report as lr
from geometry_diagrams.ir import to_svg as T
from geometry_diagrams.ir.renderer import SVGRenderer
from geometry_diagrams.strategies.python_full import _run_from_script


def _obs(**kw) -> T._LabelObstacles:
    return T._LabelObstacles(
        kw.get("segments", []), kw.get("circles", []), kw.get("ellipses", []), kw.get("boxes", []),
        kw.get("labels", []), kw.get("approx_rings", frozenset()), kw.get("mark_chords", ()),
    )


def _label(text: str, x: float, y: float, role: str) -> T._LabelPlacement:
    return T._make_label_placement(x=x, y=y, text=text, color="black", anchor="middle", attrs={"data-role": role})


# --- angle labels ----------------------------------------------------------------------------

VERTEX = (200.0, 200.0)


def _angle_label(x: float, y: float, deg_a: float = 20.0, deg_b: float = 70.0, text: str = "50°") -> T._LabelPlacement:
    """An angle label at (x, y) for a wedge from ``deg_a`` to ``deg_b`` (screen angles, y down) at VERTEX."""
    lp = _label(text, x, y, "label-angle")
    mid = math.radians((deg_a + deg_b) / 2)
    lp.pin_point = VERTEX
    lp.ideal_dir = (math.cos(mid), math.sin(mid))
    lp.wedge_rays = tuple((math.cos(math.radians(d)), math.sin(math.radians(d))) for d in (deg_a, deg_b))  # type: ignore[assignment]
    lp.wedge_half = math.radians(deg_b - deg_a) / 2
    lp.angle_r_max = 90.0
    return lp


def _in_wedge(lp: T._LabelPlacement, deg_a: float = 20.0, deg_b: float = 70.0) -> bool:
    cx, cy = T._bbox_center(lp)
    ang = math.degrees(math.atan2(cy - VERTEX[1], cx - VERTEX[0]))
    return deg_a <= ang <= deg_b


def _gap(lp: T._LabelPlacement) -> float:
    return T._bbox_gap_to_point(T._label_bbox(lp), *VERTEX)


def test_an_angle_label_far_from_its_vertex_comes_back_inside_its_wedge():
    mid = math.radians(45)
    lp = _angle_label(VERTEX[0] + 150 * math.cos(mid), VERTEX[1] + 150 * math.sin(mid))
    assert _gap(lp) > T._ANGLE_LABEL_MAX_GAP
    T._reattach_labels([lp], _obs(labels=[lp]))
    assert _gap(lp) <= T._ANGLE_LABEL_MAX_GAP
    assert _in_wedge(lp)


def test_an_unobstructed_angle_label_is_left_exactly_where_it_is():
    lp = _angle_label(VERTEX[0] + 33, VERTEX[1] + 30)
    before = (lp.x, lp.y)
    T._reattach_labels([lp], _obs(labels=[lp]))
    assert (lp.x, lp.y) == before


def test_an_angle_label_on_a_drawn_line_moves_off_it_and_stays_in_the_wedge():
    mid = math.radians(45)
    lp = _angle_label(VERTEX[0] + 40 * math.cos(mid), VERTEX[1] + 40 * math.sin(mid))
    # a line across the wedge at the label's distance: at least one clear stand-off remains beyond it
    cx, cy = lp.x, lp.y
    chord = (cx + 30 * math.cos(-mid), cy + 30 * math.sin(-mid), cx - 30 * math.cos(-mid), cy - 30 * math.sin(-mid))
    obs = _obs(segments=[chord], labels=[lp])
    assert T._hard_conflicts(lp, lp.x, lp.y, obs) >= 1
    T._reattach_labels([lp], obs)
    assert T._hard_conflicts(lp, lp.x, lp.y, obs) == 0
    assert _in_wedge(lp)


def test_an_angle_label_never_ends_on_its_vertex_or_the_mark_arc():
    mid = math.radians(45)
    lp = _angle_label(VERTEX[0] + 100 * math.cos(mid), VERTEX[1] + 100 * math.sin(mid))
    chords = T._angle_mark_chords((VERTEX[0] + 34, VERTEX[1] + 94), VERTEX, (VERTEX[0] + 100, VERTEX[1] + 36), 2)
    obs = _obs(mark_chords=tuple(chords), labels=[lp])
    lp.x, lp.y = VERTEX[0] + 25 * math.cos(mid), VERTEX[1] + 25 * math.sin(mid)  # on the 2-arc mark
    assert T._hard_conflicts(lp, lp.x, lp.y, obs) >= 1
    T._reattach_labels([lp], obs)
    assert T._hard_conflicts(lp, lp.x, lp.y, obs) == 0
    assert _gap(lp) >= T._ANGLE_ARC_R - 1  # not on the vertex's dot, nor inside the mark


def test_an_angle_label_overlapping_another_label_moves_clear_of_it():
    mid = math.radians(45)
    lp = _angle_label(VERTEX[0] + 40 * math.cos(mid), VERTEX[1] + 40 * math.sin(mid))
    other = _label("x=3", lp.x, lp.y + 2, "label-segment")
    obs = _obs(labels=[lp, other])
    T._reattach_labels([lp], obs)
    assert not T._bboxes_overlap(T._label_bbox(lp), T._label_bbox(other))
    assert _in_wedge(lp)


def test_when_no_spot_in_the_wedge_is_free_a_far_label_is_not_traded_for_a_worse_one():
    """Lines cross every spot near the vertex but not the label's far one: it stays there."""
    mid = math.radians(45)
    lp = _angle_label(VERTEX[0] + 150 * math.cos(mid), VERTEX[1] + 150 * math.sin(mid))
    mesh = [(VERTEX[0] + k * 8.0, VERTEX[1] - 5, VERTEX[0] + k * 8.0, VERTEX[1] + 90) for k in range(0, 12)]
    mesh += [(VERTEX[0] - 5, VERTEX[1] + k * 8.0, VERTEX[0] + 90, VERTEX[1] + k * 8.0) for k in range(0, 12)]
    obs = _obs(segments=mesh, labels=[lp])
    before = (lp.x, lp.y)
    assert T._hard_conflicts(lp, *before, obs) == 0
    T._reattach_labels([lp], obs)
    assert (lp.x, lp.y) == before


def test_the_mark_ring_that_only_over_approximates_a_mark_is_not_a_real_overlap():
    lp = _label("P", VERTEX[0] + 20, VERTEX[1], "label-angle")  # straddles the r=20 ring
    ring = (VERTEX[0], VERTEX[1], 20.0, True)
    assert T._hard_conflicts(lp, lp.x, lp.y, _obs(circles=[ring])) == 1
    assert T._hard_conflicts(lp, lp.x, lp.y, _obs(circles=[ring], approx_rings=frozenset({0}))) == 0


def test_the_mark_chords_follow_the_drawn_arcs():
    chords = T._angle_mark_chords((200.0, 300.0), (200.0, 200.0), (300.0, 200.0), 2)  # a 90 degree mark, 2 arcs
    radii = {round(math.hypot(x - 200, y - 200)) for x, y, _, _ in chords}
    assert radii == {20, 25}
    assert all(y >= 200 - 1e-6 and x >= 200 - 1e-6 for x, y, _, _ in chords)  # inside the wedge, not the reflex side


# --- arc and sector labels -------------------------------------------------------------------

CENTRE = (200.0, 200.0)
ARC = (CENTRE[0], CENTRE[1], 100.0, 30.0, 80.0)  # screen px; geometry degrees CCW


def _arc_label(x: float, y: float, slots=T._ARC_LABEL_SLOTS, text: str = "arc AB") -> T._LabelPlacement:
    lp = _label(text, x, y, "label-segment")
    lp.attach_arc, lp.attach_arc_side, lp.attach_arc_slots = ARC, 1.0, slots
    return lp


def test_an_arc_label_far_from_its_arc_comes_back_beside_it():
    lp = _arc_label(CENTRE[0], CENTRE[1] + 80)  # the circle's far side, inside it
    assert T._arc_gap(lp) > T._ARC_LABEL_MAX_GAP
    T._reattach_labels([lp], _obs(labels=[lp]))
    assert 0.5 <= T._arc_gap(lp) <= T._ARC_LABEL_MAX_GAP


def test_an_unobstructed_arc_label_is_left_exactly_where_it_is():
    x, y = T._arc_spot(ARC, 0.5, T._LABEL_OFFSET)
    lp = _arc_label(x, y, text="80")
    before = (lp.x, lp.y)
    T._reattach_labels([lp], _obs(labels=[lp]))
    assert (lp.x, lp.y) == before


def test_an_arc_label_on_its_curve_moves_off_it():
    x, y = T._arc_spot(ARC, 0.5, 0.0)
    lp = _arc_label(x, y)
    assert T._arc_gap(lp) < 0.5
    T._reattach_labels([lp], _obs(labels=[lp]))
    assert 0.5 <= T._arc_gap(lp) <= T._ARC_LABEL_MAX_GAP


def test_an_arc_label_sits_clear_of_a_ring_at_the_plain_offset_by_taking_another_slot_or_side():
    x, y = T._arc_spot(ARC, 0.5, T._LABEL_OFFSET)
    lp = _arc_label(x, y)
    ring = (CENTRE[0], CENTRE[1], 112.0, True)  # a drawn circle through the label's spot
    obs = _obs(circles=[ring], labels=[lp])
    assert T._hard_conflicts(lp, lp.x, lp.y, obs) >= 1
    T._reattach_labels([lp], obs)
    assert T._hard_conflicts(lp, lp.x, lp.y, obs) == 0
    assert T._arc_gap(lp) <= T._ARC_LABEL_MAX_GAP


def test_an_arc_label_avoids_another_label_in_its_slot():
    x, y = T._arc_spot(ARC, 0.5, T._LABEL_OFFSET)
    lp = _arc_label(x, y + 90)  # detached
    blocker = _label("blocker text", x, y, "label-segment")
    T._reattach_labels([lp], _obs(labels=[lp, blocker]))
    assert not T._bboxes_overlap(T._label_bbox(lp), T._label_bbox(blocker))
    assert T._arc_gap(lp) <= T._ARC_LABEL_MAX_GAP


def test_an_explicit_pos_is_the_only_slot_an_arc_label_uses():
    lp = _arc_label(CENTRE[0], CENTRE[1] + 80, slots=(0.25,))
    T._reattach_labels([lp], _obs(labels=[lp]))
    cx, cy = T._bbox_center(lp)
    # on the radial line through the 0.25 slot (30 + 0.25 * 50 = 42.5 degrees), outside or inside the arc
    assert math.degrees(math.atan2(-(cy - CENTRE[1]), cx - CENTRE[0])) == pytest.approx(42.5, abs=0.5)


def test_a_label_with_no_arc_recorded_is_left_to_the_nudge_passes():
    lp = _label("e", 10, 10, "label-segment")
    assert lp.attach_arc is None
    before = (lp.x, lp.y)
    T._reattach_labels([lp], _obs(labels=[lp]))
    assert (lp.x, lp.y) == before


# --- radius labels ---------------------------------------------------------------------------

def _radius_label(x: float, y: float, slots) -> T._LabelPlacement:
    lp = _label("r", x, y, "label-segment")
    lp.attach_segment, lp.attach_normal, lp.attach_slots = (200.0, 200.0, 300.0, 200.0), (0.0, -1.0), slots
    return lp


RING = (200.0, 200.0, 100.0, True)


def test_a_radius_label_astride_its_circle_moves_inward():
    lp = _radius_label(296.0, 188.0, T._SEGMENT_LABEL_SLOTS)  # beside the radius's end, on the ring
    obs = _obs(circles=[RING], labels=[lp])
    assert T._is_radius(lp.attach_segment, obs)
    assert T._hard_conflicts(lp, lp.x, lp.y, obs, skip_segment=lp.attach_segment) >= 1
    T._reattach_labels([lp], obs)
    assert T._hard_conflicts(lp, lp.x, lp.y, obs, skip_segment=lp.attach_segment) == 0
    assert abs(T._bbox_center(lp)[1] - 200) <= T._SEGMENT_LABEL_MAX_DRIFT


def test_a_radius_label_with_an_explicit_pos_keeps_its_slot_even_on_the_ring():
    lp = _radius_label(296.0, 188.0, (0.96,))
    obs = _obs(circles=[RING], labels=[lp])
    T._reattach_labels([lp], obs)
    assert T._bbox_center(lp)[0] == pytest.approx(200 + 100 * 0.96)


def test_an_unobstructed_radius_label_is_left_exactly_where_it_is():
    lp = _radius_label(250.0, 188.0, T._SEGMENT_LABEL_SLOTS)
    before = (lp.x, lp.y)
    T._reattach_labels([lp], _obs(circles=[RING], labels=[lp]))
    assert (lp.x, lp.y) == before


def test_an_ordinary_segment_label_is_not_checked_against_the_circles_it_does_not_join():
    lp = _radius_label(296.0, 188.0, T._SEGMENT_LABEL_SLOTS)
    lp.attach_segment = (150.0, 200.0, 310.0, 200.0)  # not a radius of RING
    obs = _obs(circles=[RING], labels=[lp])
    assert not T._is_radius(lp.attach_segment, obs)
    before = (lp.x, lp.y)
    T._reattach_labels([lp], obs)
    assert (lp.x, lp.y) == before


# --- end to end ------------------------------------------------------------------------------

HEAD = """
canvas(x_range=(-4.1, 4.1), y_range=(-3.8, 4.0))
O = point(0, 0)
circ = circle(O, 3)
draw(circ, thick=True)
"""


def _measure(script: str) -> dict:
    svg = asyncio.run(_run_from_script(script, SVGRenderer(embed_fonts=False))).svg
    return lr.measure_svg(svg)


def test_arc_labels_among_concentric_rings_end_off_their_arcs():
    m = _measure(HEAD + """
c2 = circle(O, 3.5); draw(c2); c3 = circle(O, 4.0); draw(c3)
A = point_on(circ, 20*math.pi/180); B = point_on(circ, 70*math.pi/180)
a = arc(circ, A, B); draw(a, thick=True); a.label("arc AB")
D = point_on(circ, 100*math.pi/180); E = point_on(circ, 150*math.pi/180)
a2 = arc(circ, D, E); draw(a2); a2.label("80°")
""")
    assert sum(1 for l in m["labels"] if "arc_gap" in l) == 2
    assert (m["arc_far"], m["arc_on_curve"]) == (0, 0)


def test_a_dense_fan_of_marked_angles_keeps_every_angle_label_near_its_vertex():
    m = _measure(HEAD + "".join(
        f"p{i} = point_on(circ, {i}*math.pi/9)\ns{i} = segment(O, p{i})\ndraw(s{i})\n" for i in range(18)) + """
w1 = angle(p0, O, p1); mark_angle(w1); w1.label("20°")
w2 = angle(p1, O, p2); mark_angle(w2); w2.label("20°")
w3 = angle(p2, O, p4); mark_angle(w3); w3.label("40°")
w4 = angle(p6, O, p8); mark_angle(w4); w4.label("40°")
""")
    assert m["angle_far"] <= 1  # the fan was 3 before the pass; a label with no free spot in its wedge may stay far
