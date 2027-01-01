"""Regressions for competing labels and very narrow valid placement regions."""
import itertools
from xml.etree import ElementTree as ET

from geometry_diagrams.ir import to_svg as svg
from geometry_diagrams.ir.label_layout import Slot, choose_slots, triangle_slots


def test_joint_choice_keeps_only_viable_slot_for_neighbor():
    def slot(x, cost=0):
        return Slot((x, 0), (x-5, -5, x+5, 5), cost=cost)

    # Both labels have two candidates. Greedily taking the first option
    # leaves no room for either of the neighbor's alternatives.
    choices = [[slot(0), slot(25, 2)], [slot(1), slot(-1, 1)]]
    assert [s.point for s in choose_slots(choices, svg._slot_pair_cost)] == [(25, 0), (1, 0)]


def test_feasible_center_can_be_between_pixel_positions():
    for face in itertools.permutations([(0, 0), (20.1, 0), (0, 20.1)]):
        x, y = next(triangle_slots(face, 10, 10))
        assert x > 5 and y > 5 and x + y + 10 < 20.1
        assert not list(triangle_slots(face, 11, 10))


def hexagon(reverse=False):
    # Screen geometry of the right panel in the 730px version of Luna 226.
    vertices = [(595, 71.75), (540.22, 103.375), (540.22, 166.625),
                (595, 198.25), (649.78, 166.625), (649.78, 103.375)]
    edges = list(zip(vertices, vertices[1:] + vertices[:1]))
    edges += [(vertices[0], v) for v in vertices[2:5]]
    labels = [svg._LabelPlacement(x, y, name, "black", "middle", owner_point=(x, y))
              for (x, y), name in zip(vertices, "ABCDEF")]
    for i, (width, x, y) in enumerate([(43.09, 568, 158), (43.85, 568, 161),
                                        (42.76, 615, 161), (40.04, 638, 72)], 1):
        face = [vertices[0], vertices[i], vertices[i+1]]
        origin = tuple(sum(axis)/3 for axis in zip(*face))
        labels.append(svg._LabelPlacement(x, y, "△A" + chr(65+i) + chr(66+i), "black",
                                         "middle", width_est=width, free_origin=origin))
    if reverse:
        labels.reverse()
        edges.reverse()
    obs = svg._LabelObstacles([a+b for a, b in edges], [], [], [], labels, canvas_size=(730, 315))
    return obs, vertices


def test_joint_repair_fits_inner_names_and_rejects_overlaid_fallback():
    results = []
    for reverse in (False, True):
        obs, vertices = hexagon(reverse)
        assert svg._place_free_text(obs, iter([vertices]), retry=True) == (0, 2)
        names = {lp.text: lp for lp in obs.labels if lp.free_origin}
        for name in ("△ACD", "△ADE"):
            lp = names[name]
            assert svg._free_slot_clear(lp, lp.x, lp.y, obs)
        for lp in names.values():
            assert not svg._crosses_boundary(lp.free_origin, lp.x, lp.y, obs)
        results.append({name: (lp.x, lp.y) for name, lp in names.items()})
    assert results[0] == results[1]


def test_guides_only_for_outer_names_and_no_routes_through_text():
    obs, vertices = hexagon()
    svg._place_free_text(obs, iter([vertices]), retry=True)
    assert svg._guide_free_text(obs) == (0, 0)
    guided = [lp for lp in obs.labels if lp.leader]
    assert {lp.text for lp in guided} == {"△ABC", "△AEF"}
    for lp in guided:
        assert lp.leader[:2] == lp.free_origin
        assert not svg._inside_convex((lp.x, lp.y), vertices)
        assert all(not svg._box_hits_segment(svg._label_bbox(o), lp.leader, shrink=-1)
                   for o in obs.labels if o is not lp)


def test_two_line_captions_can_move_beyond_nearest_candidates():
    def caption(y, width):
        return svg._LabelPlacement(100, 250, "caption", "black", "middle",
                                   width_est=width, free_origin=(100, y))

    first, second = caption(240, 160), caption(257, 70)
    obs = svg._LabelObstacles([(0, 236, 200, 236)], [], [], [], [first, second],
                              canvas_size=(200, 300))
    assert svg._place_free_text(obs, iter(()), retry=True) == (0, 0)
    assert 246 < first.y < second.y - 19
    assert first.x == second.x == 100


def small_square(width):
    from geometry_diagrams.ir import ir
    from geometry_diagrams.ir.to_sympy import compile_defs

    xy = {"A": (0, 0), "B": (1, 0), "C": (1, 1), "D": (0, 1)}
    diagram = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-width/2, xmax=width/2, ymin=-3, ymax=3),
        define=[*(ir.PointFixed(id=k, x=x, y=y) for k, (x, y) in xy.items()),
                ir.Polygon(id="square", points=list(xy)), ir.Segment(id="ac", a="A", b="C")],
        render=[ir.Draw(obj="square"), ir.Draw(obj="ac"),
                *(ir.LabelPoint(p=k) for k in xy),
                ir.LabelFreeText(text="△ABC", at=[.67, .33]),
                ir.LabelFreeText(text="△ACD", at=[.33, .67])],
    )
    return diagram, compile_defs(diagram)


def test_constrained_display_can_prefer_guides_to_shrinking_text():
    diagram, sym = small_square(10)
    full = ET.fromstring(svg.ir_to_svg(diagram, sym))
    assert float(full.get("width")) == 730
    assert not full.findall(".//*[@data-role='note-leader']")
    small = ET.fromstring(svg.ir_to_svg(diagram, sym, display_width_px=500))
    assert float(small.get("viewBox").split()[2]) == 500
    assert len(small.findall(".//*[@data-role='note-leader']")) == 2


def test_automatic_renderer_guides_when_no_scale_fits():
    diagram, sym = small_square(30)
    data = svg.ir_to_svg(diagram, sym)
    assert data == svg.ir_to_svg(diagram, sym)
    root = ET.fromstring(data)
    guides = root.findall(".//*[@data-role='note-leader']")
    labels = root.findall(".//*[@data-role='label-free-text']")
    assert len(guides) == len(labels) == 2
    assert {el.get("data-guide") for el in labels} == {el.get("data-guide") for el in guides}
