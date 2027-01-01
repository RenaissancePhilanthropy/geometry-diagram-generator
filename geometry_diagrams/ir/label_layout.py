"""Screen-space candidates and bounded joint search for SVG annotations."""
from __future__ import annotations

import math
from dataclasses import dataclass
from heapq import nsmallest
from typing import Callable, Iterator

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Triangle = tuple[Point, Point, Point]


def triangle_slots(face: Triangle, width: float, height: float) -> Iterator[Point]:
    """Sample the triangle of feasible box centers, even if it is subpixel.

    Each barycentric coordinate is distance from the opposite side divided
    by altitude. Reserve enough of each coordinate for the furthest corner
    of the box, then distribute the remaining weight between the vertices.
    """
    reserve = []
    sides = []
    for i, (x, y) in enumerate(face):
        a, b = face[i - 2]
        c, d = face[i - 1]
        nx, ny = b - d, c - a
        area2 = abs(nx * (x - a) + ny * (y - b))
        if area2 < 1e-9:
            return
        sides.append(math.hypot(nx, ny))
        reserve.append((abs(nx) * width + abs(ny) * height) / (2 * area2))
    room = 1 - sum(reserve)
    if room <= 0:
        return

    def center(weights):
        total = sum(weights)
        bary = [r + room * w / total for r, w in zip(reserve, weights)]
        return (sum(w * p[0] for w, p in zip(bary, face)),
                sum(w * p[1] for w, p in zip(bary, face)))

    # The incenter maximizes the smallest perpendicular clearance.
    yield center(sides)
    for i in range(1, 8):
        for j in range(1, 9 - i):
            yield center((i, j, 9 - i - j))


@dataclass(frozen=True)
class Slot:
    point: Point
    box: Box
    overlaps: int = 0
    conflicts: int = 0
    cost: float = 0
    route: Box | None = None


def choose_slots(
    options: list[list[Slot]], pair_cost: Callable[[Slot, Slot], tuple[int, int]],
) -> list[Slot]:
    """Minimize overlaps, region/stroke violations, leaders, then visual cost.

    Keep several competing partial layouts. A sole early choice can otherwise
    occupy the only valid spot for a later label. The beam bounds branching.
    """
    order = sorted(range(len(options)), key=lambda i: len(options[i]))
    beam = [((0, 0, 0, 0.), ())]
    for index in order:
        choices = []
        for (pairs, conflicts, leaders, cost), selected in beam:
            for slot in options[index]:
                p, c = pairs + slot.overlaps, conflicts + slot.conflicts
                for other in selected:
                    extra_pairs, extra_conflicts = pair_cost(slot, other)
                    p += extra_pairs
                    c += extra_conflicts
                key = (p, c, leaders + int(slot.route is not None), cost + slot.cost)
                choices.append((key, selected + (slot,)))
        beam = nsmallest(24, choices, key=lambda item: item[0])
    return [slot for _, slot in sorted(zip(order, beam[0][1]))]
