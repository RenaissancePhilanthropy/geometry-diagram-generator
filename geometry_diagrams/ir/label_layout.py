"""Screen-space candidates and bounded joint search for SVG annotations."""
from __future__ import annotations

import math
from dataclasses import dataclass
from heapq import nsmallest
from typing import Callable, Iterator

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Triangle = tuple[Point, Point, Point]


def box_hits_segment(
    box: tuple[float, float, float, float], seg: tuple[float, float, float, float], shrink: float = 0.5,
) -> bool:
    """Does the segment cross the box (shrunk by ``shrink`` px a side)? Liang-Barsky clipping."""
    x0, y0, x1, y1 = box[0] + shrink, box[1] + shrink, box[2] - shrink, box[3] - shrink
    if x1 <= x0 or y1 <= y0:
        return False
    ax, ay, bx, by = seg
    t0, t1 = 0.0, 1.0
    for p, q in ((ax - bx, ax - x0), (bx - ax, x1 - ax), (ay - by, ay - y0), (by - ay, y1 - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def scan_intervals(outline: list[Box], y: float) -> Iterator[tuple[float, float]]:
    """Horizontal interior spans of a simple polygon, including concave faces."""
    crossings = sorted(ax + (bx - ax) * (y - ay) / (by - ay)
                       for ax, ay, bx, by in outline if (ay > y) != (by > y))
    return zip(crossings[::2], crossings[1::2])


def inside_outline(outline: list[Box], x: float, y: float) -> bool:
    return any(left < x < right for left, right in scan_intervals(outline, y))


def corner_slots(outline: list[Box], width: float, height: float, gap: float) -> Iterator[Point]:
    """Offset each adjacent edge inward so the text box clears it by the given gap.

    Intersect those offsets at convex vertices, in reading order (y down).
    Limit travel along each edge to keep a corner distinct from the center.
    """
    area = sum(x * v - y * u for x, y, u, v in outline)
    for i in sorted(range(len(outline)), key=lambda i: (outline[i][1], outline[i][0])):
        x, y, u, v = outline[i]
        a, b = outline[i - 1][:2]
        ax, ay, bx, by = a - x, b - y, u - x, v - y
        det = bx * ay - by * ax
        if area * det <= 0:
            continue

        def inset(dx, dy):
            return (abs(dy) * width / 2 + abs(dx) * height / 2 + gap * math.hypot(dx, dy)) / abs(det)

        t, r = inset(bx, by), inset(ax, ay)
        if max(t, r) >= .5:
            continue
        cx, cy = x + t * ax + r * bx, y + t * ay + r * by
        box = cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2
        if inside_outline(outline, cx, cy) and not any(
            box_hits_segment(box, edge, shrink=0) for edge in outline
        ):
            yield cx, cy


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
