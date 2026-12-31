"""Optional display-width fitting for the direct SVG renderer.

Only wrap independently positioned, labelled panels separated by blank columns.
Translate absolute coordinates together so data-bbox and hit testing still work.
"""
from __future__ import annotations

from xml.etree import ElementTree as ET

Box = tuple[float, float, float, float]
Item = tuple[Box, ET.Element]
_GAP = 24


def _points(el: ET.Element) -> list[tuple[float, float]]:
    return [tuple(map(float, pair.split(","))) for pair in el.attrib["points"].split()]


def _bounds(el: ET.Element) -> Box | None:
    a = el.attrib
    if "transform" in a or "marker-end" in a or "marker-start" in a:
        return None
    if el.tag == "text" and {"data-bbox", "x", "y"} <= a.keys() and all(
        child.tag == "tspan" and not {"x", "y"}.intersection(child.attrib) for child in el
    ):
        return tuple(map(float, a["data-bbox"].split(",")))
    if el.tag == "line" and a.get("data-type") == "segment":
        xs = [float(a[k]) for k in ("x1", "x2")]
        ys = [float(a[k]) for k in ("y1", "y2")]
    elif el.tag == "polygon":
        xs, ys = zip(*_points(el))
    elif el.tag in ("circle", "ellipse"):
        x, y = float(a["cx"]), float(a["cy"])
        rx = float(a["r"] if el.tag == "circle" else a["rx"])
        ry = float(a["r"] if el.tag == "circle" else a["ry"])
        return x - rx, y - ry, x + rx, y + ry
    elif el.tag == "path" and a.get("data-type") == "arc":
        # Horizontal diameter, axis-aligned half ellipse. Sweep determines the visible half.
        p = a["d"].split()
        if len(p) != 11 or p[0] != "M" or p[3] != "A" or p[6] != "0" or p[2] != p[10]:
            return None
        x, y, end = float(p[1]), float(p[2]), float(p[9])
        if abs(abs(end - x) - 2 * float(p[4])) > .021:
            return None
        ry = float(p[5])
        bottom = (end > x) == (p[8] == "0")
        return min(x, end), y if bottom else y - ry, max(x, end), y + ry if bottom else y
    else:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _translate(el: ET.Element, dx: float, dy: float) -> None:
    for key, shift in (("x", dx), ("y", dy), ("cx", dx), ("cy", dy),
                       ("x1", dx), ("x2", dx), ("y1", dy), ("y2", dy)):
        if key in el.attrib:
            el.set(key, f"{float(el.attrib[key]) + shift:.2f}")
    if el.tag == "polygon":
        el.set("points", " ".join(f"{x + dx:.2f},{y + dy:.2f}" for x, y in _points(el)))
    if el.tag == "path":
        p = el.attrib["d"].split()
        for i in (1, 9):
            p[i] = f"{float(p[i]) + dx:.2f}"
            p[i+1] = f"{float(p[i+1]) + dy:.2f}"
        el.set("d", " ".join(p))
    if "data-bbox" in el.attrib:
        box = map(float, el.attrib["data-bbox"].split(","))
        el.set("data-bbox", ",".join(f"{v + d:.2f}" for v, d in zip(box, (dx, dy, dx, dy))))


def _panels(svg: ET.Element, background: ET.Element) -> list[list[Item]]:
    items = []
    for el in svg:
        if el is background or el.tag == "defs":
            continue
        box = _bounds(el)
        if box is None:
            return []
        items.append((box, el))

    # Find gaps in the union of all ink, labels included. Require substantial
    # geometry on both sides so an isolated annotation never gets its own row.
    groups: list[list[Item]] = []
    # Allow for displaced captions and dimension labels on large canvases.
    gutter = max(_GAP, float(svg.attrib["width"]) / 30)
    right = float("-inf")
    for box, el in sorted(items, key=lambda t: t[0][0]):
        if box[0] - right >= gutter:
            groups.append([])
        groups[-1].append((box, el))
        right = max(right, box[2])
    for group in groups:
        if not any(el.tag == "text" for _, el in group):
            return []
        if not any(el.tag == "polygon" for _, el in group) and sum(
            el.tag in ("line", "path") for _, el in group
        ) < 3:
            return []
    return groups


def fit_display(svg: ET.Element, background: ET.Element, width: int) -> None:
    """Cap intrinsic width, preserving aspect ratio and a common scale across rows."""
    _, _, w, h = map(float, svg.attrib["viewBox"].split())
    if w <= width:
        return
    groups = _panels(svg, background)
    if len(groups) > 1:
        bounds = []
        for group in groups:
            left, top, right, bottom = zip(*(box for box, _ in group))
            bounds.append((min(left), min(top), max(right) - min(left), max(bottom) - min(top)))
        # Pack in reading order. An oversized panel sets the common row width.
        limit = max(width, max(b[2] for b in bounds) + _GAP)
        rows = []
        used = 0
        for i, (_, _, pw, _) in enumerate(bounds):
            if not rows or used + pw + _GAP > limit:
                rows.append([])
                used = 0
            rows[-1].append(i)
            used += pw + _GAP
        widths = [sum(bounds[i][2] + _GAP for i in row) for row in rows]
        w = max(widths)
        y = _GAP / 2
        for row, rw in zip(rows, widths):
            x = (w - rw + _GAP) / 2
            height = max(bounds[i][3] for i in row)
            for i in row:
                left, top, pw, ph = bounds[i]
                for _, el in groups[i]:
                    _translate(el, x - left, y - top + (height - ph) / 2)
                x += pw + _GAP
            y += height + _GAP
        h = y - _GAP / 2
        svg.set("viewBox", f"0 0 {w:.3f} {h:.3f}")
        background.attrib.update(x="0", y="0", width=f"{w:.3f}", height=f"{h:.3f}")
    scale = min(1., width / w)
    svg.set("width", f"{w * scale:.3f}")
    svg.set("height", f"{h * scale:.3f}")
