"""Regressions for competing labels and very narrow valid placement regions."""
import itertools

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
