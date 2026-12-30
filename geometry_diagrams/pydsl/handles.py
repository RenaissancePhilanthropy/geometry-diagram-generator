# geometry_diagrams/pydsl/handles.py
"""Thin typed handles returned by pydsl API functions.

A handle wraps an internal id (auto-generated or model-supplied for
identity-carrying points) and never requires the model to re-derive
geometric parts from raw point references — see Triangle/Polygon for the
accessor pattern that replaces the DSL's string-id threading.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# Escape letters Python's own string-literal parser recognizes for control
# characters that are never legitimate inside label text (unlike \n/\r/\t,
# which could plausibly be real whitespace) — mapping from the resulting
# control byte back to the letter that produced it. Used only to attempt
# reconstruction of a corrupted LaTeX macro name; see _UNSAFE_CONTROL_CHARS
# below for the full set of bytes this function rejects.
_CONTROL_CHAR_TO_ESCAPE_LETTER = {
    "\a": "a",  # BEL, 0x07
    "\b": "b",  # BS,  0x08
    "\f": "f",  # FF,  0x0C
    "\v": "v",  # VT,  0x0B
}

# The full set of bytes this function treats as illegitimate in label text.
# Broader than _CONTROL_CHAR_TO_ESCAPE_LETTER: empirically (2026-08-07,
# replaying google.gemma-4-31b's curriculum-eval failure scripts), most
# control bytes reaching this code are NOT the four Python-escape letters —
# they're raw control bytes (0x01, 0x02, 0x03, 0x0f, 0x1a, 0x1b, 0x1d, ...)
# the model emitted directly, apparently mangled attempts at a degree sign
# or ANSI styling, with no backslash-letter to reconstruct. \t/\n/\r are
# excluded since they could plausibly be real whitespace.
_UNSAFE_CONTROL_CHARS = "".join(
    chr(c) for c in range(0x20) if chr(c) not in "\t\n\r"
) + "\x7f"
_CONTROL_CHAR_RE = re.compile("[" + re.escape(_UNSAFE_CONTROL_CHARS) + "]" + r"[A-Za-z]*")


def _sanitize_label_text(text: str, fn_name: str) -> str:
    """Reject (or, where possible, repair) non-printable control bytes in
    label text before they reach the renderer, where they produce a bare
    "SVG is not valid XML" failure with no indication of the actual cause.

    Two distinct corruption sources produce these bytes, both confirmed via
    real eval failures: (1) a script that writes a LaTeX-style command like
    "\\angle ABD" in a normal (non-raw) Python string literal has the
    backslash silently consumed by Python's own parser as an escape
    sequence before this code ever sees the text — "\\angle" (backslash +
    "a" + "ngle") becomes a literal BEL control character followed by
    "ngle". (2) some models emit an arbitrary raw control byte directly
    (not from a recognized Python escape letter), with no reconstructible
    macro name at all.

    For (1), putting the control character's escape letter back and
    matching the result against geometry_diagrams.ir.to_svg's own
    _LATEX_UNICODE table (the same substitution to_svg.py would have made
    had the model wrapped it in $...$) silently repairs it to the correct
    Unicode symbol. Everything else raises a clear error rather than let a
    mystery control character reach the renderer.

    Also normalizes embedded \\n/\\t/\\r to a plain space: a script author
    may hand-insert a literal "\\n" as an intended line break (e.g. a face
    label "Front\\n4 x 3"), but SVG <text> has no notion of an embedded
    newline -- passing one straight through renders as a stray literal
    character, not an actual line break. This runs after the control-character
    repair above and is unaffected by it: _CONTROL_CHAR_RE explicitly excludes
    \\t/\\n/\\r from the bytes it matches, so the two steps never interact."""
    from geometry_diagrams.ir.to_svg import _LATEX_UNICODE

    def _replace(match: "re.Match") -> str:
        raw = match.group(0)
        letter = _CONTROL_CHAR_TO_ESCAPE_LETTER.get(raw[0])
        if letter is not None:
            macro = letter + raw[1:]
            symbol = _LATEX_UNICODE.get(macro)
            if symbol is not None:
                return symbol
            hint = (
                "Python's string-literal parser silently consumes an "
                "unescaped backslash before a recognized escape letter "
                "(\\a, \\b, \\f, \\v, ...), corrupting a LaTeX-style "
                f"command before this code ever sees it — did you mean "
                f"'\\{macro}'? Escape the backslash as '\\\\{macro}' if so."
            )
        else:
            hint = (
                "this isn't a Python string-escape letter, so no LaTeX "
                "command can be reconstructed from it — remove it or "
                "replace it with the symbol you intended."
            )
        raise ValueError(
            f"{fn_name}(): text contains a non-printable control character "
            f"(byte {ord(raw[0]):#04x}). {hint} Use the Unicode symbol "
            "directly instead of a LaTeX command (e.g. ∠, ⊥, ∥, °, √, ≤, "
            "≥, →, α, θ, π)."
        )

    text = _CONTROL_CHAR_RE.sub(_replace, text)
    return text.replace("\n", " ").replace("\t", " ").replace("\r", " ")


def _record_literal_point(builder: "object", x: float, y: float) -> "Point":
    """Record a new point_fixed def for a coordinate computed via Point
    arithmetic (e.g. `center + k * (source - center)`), the same way api.py's
    point() does — kept here rather than imported from api.py to avoid a
    handles<->api circular import. Takes `builder` explicitly (the caller's
    own captured `self._builder`) rather than calling get_builder(): this
    runs from inside Point.__add__/__sub__/__mul__, which execute as a
    script's own top-level statements, not nested inside a
    _bind_to_builder-wrapped tool call — get_builder()'s ambient contextvar
    is not set at that point when running inside the real sandbox."""
    from geometry_diagrams.ir.ir import PointFixed

    pid = builder._fresh_hidden_id("pt")
    builder._add(PointFixed(id=pid, x=x, y=y))
    builder._coord_floats[pid] = (float(x), float(y))
    return Point(id=pid, _builder=builder, _x=float(x), _y=float(y))


@dataclass(frozen=True)
class Point:
    id: str
    _builder: "object" = field(repr=False, compare=False)  # type is Builder; avoid a
                                                             # circular import at module load
    # Known directly for point(x, y) literals (and points derived from
    # them via +, -, *) — set at construction time. For every other
    # constructed point (point_on(), rotate_point(), intersection(),
    # etc.), _x/_y stay None and the public x/y properties below resolve
    # them on demand via the builder (see Builder._resolve_point), so
    # every point works the same way from the script's point of view.
    _x: float | None = None
    _y: float | None = None

    @property
    def x(self) -> float:
        """The x-coordinate. Available for any point once its position is
        fully determined by earlier script statements — point(x, y)
        literals, arithmetic derived from them, and constructed points
        (point_on(), rotate_point(), intersection(), etc.) alike. Raises
        only if the position genuinely can't be determined (e.g. a real
        geometric error in an earlier construction)."""
        if self._x is not None:
            return self._x
        return self._builder._resolve_point(self.id)[0]

    @property
    def y(self) -> float:
        """The y-coordinate. Same contract as x."""
        if self._y is not None:
            return self._y
        return self._builder._resolve_point(self.id)[1]

    def __add__(self, other: "Point") -> "Point":
        return _record_literal_point(self._builder, self.x + other.x, self.y + other.y)

    def __sub__(self, other: "Point") -> "Point":
        return _record_literal_point(self._builder, self.x - other.x, self.y - other.y)

    def __mul__(self, scalar: float) -> "Point":
        return _record_literal_point(self._builder, self.x * scalar, self.y * scalar)

    __rmul__ = __mul__

    def label(self, text: str, pos: str = "auto", show_coords: bool = False) -> None:
        """pos must be exactly "auto", "above", "below", "left", "right", "above left", "above right", "below left", or "below right" — e.g. p.label("A").

        No other spelling is accepted: not "top"/"bottom"/"upper"/"center",
        not a hyphenated form ("above-left"), not a compass abbreviation
        ("nw"/"sw")."""
        from geometry_diagrams.ir.ir import LabelPoint

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(
            LabelPoint(p=self.id, text=text, pos=pos, show_coords=show_coords)
        )


@dataclass(frozen=True)
class Line:
    id: str
    _builder: "object" = field(repr=False, compare=False)

    def label(self, text: str, pos: "float | None" = None) -> None:
        """Label this line with text, e.g. ell.label("ell"). pos (0-1, default 0.5) is how far along from its first defining point to its second the label sits."""
        from geometry_diagrams.ir.ir import LabelSegment

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelSegment(seg=self.id, text=text, pos=pos))


@dataclass(frozen=True)
class Ray:
    id: str
    _builder: "object" = field(repr=False, compare=False)

    def label(self, text: str, pos: "float | None" = None) -> None:
        """Label this ray with text, e.g. r.label("r"). pos (0-1, default 0.5) is how far along from its start to its second defining point the label sits."""
        from geometry_diagrams.ir.ir import LabelSegment

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelSegment(seg=self.id, text=text, pos=pos))


@dataclass(frozen=True)
class Arc:
    id: str
    _builder: "object" = field(repr=False, compare=False)

    def label(self, text: str, pos: "float | None" = None) -> None:
        """Label this arc with text, e.g. arc1.label("alpha"). pos (0-1, default 0.5) is how far along the arc from its start the label sits."""
        from geometry_diagrams.ir.ir import LabelSegment

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelSegment(seg=self.id, text=text, pos=pos))


@dataclass(frozen=True)
class Sector:
    id: str
    _builder: "object" = field(repr=False, compare=False)

    def label(self, text: str, pos: "float | None" = None) -> None:
        """Label this sector with text, placed near its curved edge, e.g. sec.label("S"). pos (0-1, default 0.5) is how far along the curved edge from its start the label sits."""
        from geometry_diagrams.ir.ir import LabelSegment

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelSegment(seg=self.id, text=text, pos=pos))


@dataclass(frozen=True)
class Segment:
    id: str
    _builder: "object" = field(repr=False, compare=False)

    def label(self, text: str, pos: "float | None" = None) -> None:
        """Label this segment with text, e.g. seg.label("r"). pos (0-1, default 0.5) is how far along from its first endpoint the label sits."""
        from geometry_diagrams.ir.ir import LabelSegment

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelSegment(seg=self.id, text=text, pos=pos))


def _polygon_area(vertices_xy: "list[tuple[float, float]]") -> float:
    """Shoelace-formula area of a simple polygon, given vertex coordinates
    in perimeter order as plain floats -- deliberately not a SymPy
    Polygon.area computation; see api.py's _sympy_polygon docstring for the
    (measured, order-of-magnitude) performance reason to avoid exact SymPy
    arithmetic for this kind of computation inside the sandboxed builder."""
    n = len(vertices_xy)
    signed_area = 0.0
    for i in range(n):
        x1, y1 = vertices_xy[i]
        x2, y2 = vertices_xy[(i + 1) % n]
        signed_area += x1 * y2 - x2 * y1
    return abs(signed_area) / 2.0


def _polygon_perimeter(vertices_xy: "list[tuple[float, float]]") -> float:
    """Sum of consecutive-vertex distances, wrapping the last vertex back
    to the first -- plain floats, same rationale as _polygon_area."""
    n = len(vertices_xy)
    total = 0.0
    for i in range(n):
        x1, y1 = vertices_xy[i]
        x2, y2 = vertices_xy[(i + 1) % n]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def _unsigned_angle_radians(
    ax: float, ay: float, ox: float, oy: float, bx: float, by: float
) -> float:
    """Unsigned angle at (ox, oy) in configuration a-o-b, in radians in
    [0, pi]. Same dot-product/acos formula and range as
    geometry_diagrams.ir.checks._angle_at (not a signed atan2-based angle
    -- no notion of clockwise vs. counterclockwise), reimplemented locally
    over plain floats so AngleRef.radians/.degrees don't need to force a
    SymPy compile. See test_pydsl_angle.py's cross-check against
    checks._angle_at for the same three points, which keeps the two
    conventions from silently drifting apart."""
    vax, vay = ax - ox, ay - oy
    vbx, vby = bx - ox, by - oy
    dot = vax * vbx + vay * vby
    mag_a = math.hypot(vax, vay)
    mag_b = math.hypot(vbx, vby)
    if mag_a < 1e-15 or mag_b < 1e-15:
        raise ValueError("Degenerate angle: vertex coincides with a leg point")
    cos_val = max(-1.0, min(1.0, dot / (mag_a * mag_b)))
    return math.acos(cos_val)


@dataclass(frozen=True)
class Triangle:
    id: str
    vertices: tuple[Point, Point, Point]
    _builder: "object" = field(repr=False, compare=False)  # type is Builder; avoid a
                                                             # circular import at module load

    @property
    def area(self) -> float:
        """This triangle's area (shoelace formula), computed from its
        (possibly still-resolving) vertex coordinates -- e.g. a vertex
        derived from an intersection resolves the same as a literal one."""
        return _polygon_area([(v.x, v.y) for v in self.vertices])

    @property
    def perimeter(self) -> float:
        """This triangle's perimeter: the sum of its three side lengths,
        computed from its (possibly still-resolving) vertex coordinates."""
        return _polygon_perimeter([(v.x, v.y) for v in self.vertices])

    def side(self, p: Point, q: Point) -> "Segment":
        """A whole side or a subsegment with both endpoints on the same side."""
        if p.id == q.id:
            raise ValueError("Triangle.side() needs two distinct points")
        if not {p.id, q.id} <= {v.id for v in self.vertices}:
            from geometry_diagrams.ir.checks import _linear_contains

            # Resolve constructed points (e.g. altitude feet) only on this path.
            self._builder._advance_sym()
            sym = self._builder._sym
            if sym[p.id] == sym[q.id]:
                raise ValueError("Triangle.side() needs two distinct points")
            if not any(
                all(_linear_contains(edge, sym[pt.id], 1e-9) for pt in (p, q))
                for edge in sym[self.id].sides
            ):
                raise ValueError(
                    "An endpoint is not a vertex and the points do not share a triangle side. "
                    "Use segment(p, q) for a separate segment."
                )
        return self._builder._get_or_create_segment(p.id, q.id)

    def angle_at(self, v: Point) -> "AngleRef":
        from geometry_diagrams.pydsl.handles import AngleRef  # Task 7

        vertex_ids = [vert.id for vert in self.vertices]
        if v.id not in vertex_ids:
            raise ValueError(f"{v.id!r} is not a vertex of triangle {self.id!r}")
        others = [pid for pid in vertex_ids if pid != v.id]
        return AngleRef(
            a=Point(id=others[0], _builder=self._builder),
            o=v,
            b=Point(id=others[1], _builder=self._builder),
            _builder=self._builder,
        )


@dataclass(frozen=True)
class Circle:
    id: str
    center: Point
    _radius_thunk: "object" = field(repr=False, compare=False)  # Callable[[], float | str]
    _builder: "object" = field(repr=False, compare=False)
    # True for circumcircle()/incircle() (their center is a PointTriangleCenter,
    # not a direct literal) — False for circle(). Gates regular_sectors(),
    # which requires a literal circle() so its radius is always plain numeric.
    _from_derived_center: bool = field(default=False, repr=False, compare=False)

    @property
    def radius(self) -> "float | str":
        return self._radius_thunk()

    def label(self, text: str) -> None:
        """Place a floating label at this circle's own center, e.g. c.label("O")."""
        from geometry_diagrams.ir.ir import LabelFreeText

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelFreeText(centroid_of=self.id, text=text))


@dataclass(frozen=True)
class Ellipse:
    id: str
    center: Point
    _hradius_thunk: "object" = field(repr=False, compare=False)  # Callable[[], float]
    _vradius_thunk: "object" = field(repr=False, compare=False)  # Callable[[], float]
    _builder: "object" = field(repr=False, compare=False)

    @property
    def hradius(self) -> float:
        return self._hradius_thunk()

    @property
    def vradius(self) -> float:
        return self._vradius_thunk()

    def label(self, text: str) -> None:
        """Place a floating label at this ellipse's own center, e.g. e.label("E")."""
        from geometry_diagrams.ir.ir import LabelFreeText

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelFreeText(centroid_of=self.id, text=text))


@dataclass(frozen=True)
class Polygon:
    id: str
    vertices: tuple[Point, ...]
    _builder: "object" = field(repr=False, compare=False)

    @property
    def area(self) -> float:
        """This polygon's area (shoelace formula), computed from its
        (possibly still-resolving) vertex coordinates -- e.g. a vertex
        derived from an intersection resolves the same as a literal one."""
        return _polygon_area([(v.x, v.y) for v in self.vertices])

    @property
    def perimeter(self) -> float:
        """This polygon's perimeter: the sum of its side lengths,
        computed from its (possibly still-resolving) vertex coordinates."""
        return _polygon_perimeter([(v.x, v.y) for v in self.vertices])

    def side(self, v1: Point, v2: Point) -> "Segment":
        ids = [v.id for v in self.vertices]
        for name, pt in (("v1", v1), ("v2", v2)):
            if pt.id not in ids:
                raise ValueError(f"{pt.id!r} is not a vertex of polygon {self.id!r} ({name})")
        i1, i2 = ids.index(v1.id), ids.index(v2.id)
        n = len(ids)
        if abs(i1 - i2) % n not in (1, n - 1):
            raise ValueError(
                f"{v1.id!r} and {v2.id!r} are not adjacent vertices of polygon {self.id!r}"
            )
        return self._builder._get_or_create_segment(v1.id, v2.id)

    def angle_at(self, v: Point) -> "AngleRef":
        from geometry_diagrams.pydsl.handles import AngleRef  # Task 7

        ids = [vert.id for vert in self.vertices]
        if v.id not in ids:
            raise ValueError(f"{v.id!r} is not a vertex of polygon {self.id!r}")
        n = len(ids)
        i = ids.index(v.id)
        prev_id, next_id = ids[(i - 1) % n], ids[(i + 1) % n]
        return AngleRef(
            a=Point(id=prev_id, _builder=self._builder),
            o=v,
            b=Point(id=next_id, _builder=self._builder),
            _builder=self._builder,
        )


@dataclass(frozen=True)
class Polyline:
    id: str
    vertices: tuple[Point, ...]
    _builder: "object" = field(repr=False, compare=False)

    def label(self, text: str) -> None:
        """Place a floating label at this polyline's own centroid, e.g. pl.label("P")."""
        from geometry_diagrams.ir.ir import LabelFreeText

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelFreeText(centroid_of=self.id, text=text))


@dataclass(frozen=True)
class AngleRef:
    a: Point
    o: Point
    b: Point
    _builder: "object" = field(repr=False, compare=False)

    @property
    def radians(self) -> float:
        """The unsigned angle at o between rays o->a and o->b, in radians
        in [0, pi] -- same convention geometry_diagrams.ir.checks._angle_at
        uses, so this value and one an angle-related Check reports for the
        same three points always agree. Resolves the same for a
        still-resolving point (e.g. one derived from an intersection) as
        for a literal one."""
        return _unsigned_angle_radians(
            self.a.x, self.a.y, self.o.x, self.o.y, self.b.x, self.b.y
        )

    @property
    def degrees(self) -> float:
        """`radians`, expressed in degrees."""
        return math.degrees(self.radians)

    def label(self, text: str, pos: "float | None" = None) -> None:
        """Label this angle with text, e.g. ref.label("theta")."""
        from geometry_diagrams.ir.ir import AnglePoints, LabelAngle

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelAngle(
            angle=AnglePoints(a=self.a.id, o=self.o.id, b=self.b.id),
            text=text, pos=pos,
        ))


@dataclass(frozen=True)
class Median:
    id: str
    midpoint: Point
    segment: "Segment"


@dataclass(frozen=True)
class Altitude:
    id: str
    foot: Point
    line: Line
    segment: "Segment"


@dataclass(frozen=True)
class PerpendicularBisectorLine:
    id: str
    midpoint: Point
    line: Line


def _corner_bits(value, what: str) -> "tuple[int, int, int]":
    """Normalize a corner given as a (length, height, width) bit triple."""
    try:
        bits = tuple(value)
    except TypeError:
        bits = ()
    if len(bits) != 3 or any(b not in (0, 1) or isinstance(b, bool) for b in bits):
        raise ValueError(
            f"{what}: expected three 0/1 bits (length-max, height-max, width-max), got {value!r}"
        )
    return (int(bits[0]), int(bits[1]), int(bits[2]))


@dataclass(frozen=True)
class Prism:
    """A rectangular prism (box) drawn as a parallel projection. Its `id` is
    the prism's own id: `draw(prism)` draws the visible face outlines plus
    dashed hidden edges. `corner`/`edge`/`face` return ORDINARY Point/Segment/
    Polygon handles over the prism's derived ids."""
    id: str
    length: float
    width: float
    height: float
    _builder: "object" = field(repr=False, compare=False)
    # corner bits (length-max, height-max, width-max) -> corner point id
    _corner_ids: "dict" = field(repr=False, compare=False, default_factory=dict)

    @property
    def volume(self) -> float:
        """The true volume: length * width * height."""
        return self.length * self.width * self.height

    @property
    def base_area(self) -> float:
        """The true area of the base (bottom) face: length * width."""
        return self.length * self.width

    def corner(self, a: int, b: int, c: int) -> Point:
        """The corner Point at bits (a, b, c), each 0 or 1: a = length-max, b = height-max, c = width-max. corner(0, 0, 0) is the origin."""
        bits = _corner_bits((a, b, c), "Prism.corner()")
        return Point(id=self._corner_ids[bits], _builder=self._builder)

    def _bits_of(self, corner, what: str) -> "tuple[int, int, int]":
        if isinstance(corner, Point):
            for bits, cid in self._corner_ids.items():
                if cid == corner.id:
                    return bits
            raise ValueError(f"{what}: point {corner.id!r} is not a corner of prism {self.id!r}")
        return _corner_bits(corner, what)

    def edge(self, corner_a, corner_b) -> Segment:
        """The prism's own edge Segment between two corners that differ in exactly one bit. Each corner is a corner Point or a (a, b, c) bit triple."""
        from geometry_diagrams.ir.prism import edge_between

        p = self._bits_of(corner_a, "Prism.edge()")
        q = self._bits_of(corner_b, "Prism.edge()")
        edge = edge_between(self.id, self._corner_ids, self._corner_ids[p], self._corner_ids[q])
        if edge is None:
            raise ValueError(
                f"Prism.edge(): corners {p} and {q} are not the ends of one edge (they must "
                "differ in exactly one bit); use segment(a, b) for a face or space diagonal"
            )
        return Segment(id=edge, _builder=self._builder)

    def face(self, name: str) -> Polygon:
        """The face Polygon: 'front', 'back', 'left', 'right', 'top' or 'bottom' ('base' is the bottom face)."""
        from geometry_diagrams.ir.prism import FACE_NAMES, face_corners, face_id

        key = "bottom" if name == "base" else name
        if key not in FACE_NAMES:
            raise ValueError(
                f"Prism.face(): unknown face {name!r}; use one of "
                "'front', 'back', 'left', 'right', 'top', 'bottom' ('base' is the bottom face)"
            )
        verts = tuple(Point(id=self._corner_ids[b], _builder=self._builder) for b in face_corners(key))
        return Polygon(id=face_id(self.id, key), vertices=verts, _builder=self._builder)

    def label(self, text: str) -> None:
        """Place a floating free-text label at this prism's centroid, e.g. box.label("Box A"); for a dimension use the prism() label fields."""
        from geometry_diagrams.ir.ir import LabelFreeText

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelFreeText(centroid_of=self.id, text=text))


@dataclass(frozen=True)
class Stack:
    """A stack of unit cubes drawn as a parallel projection. Its `id` is the
    stack's own id: `draw(stack)` draws all visible cube faces. `top(x, z)`
    returns an ORDINARY Polygon handle over the column's derived top face."""
    id: str
    cube_count: int
    _builder: "object" = field(repr=False, compare=False)
    # column (x, z) -> its top face's four lattice point ids (face order)
    _tops: "dict" = field(repr=False, compare=False, default_factory=dict)

    @property
    def volume(self) -> int:
        """The volume in unit cubes (equal to cube_count)."""
        return self.cube_count

    def top(self, x: int, z: int) -> Polygon:
        """The top face Polygon of the column at column x (left to right) of row z (front to back); use it to place a label on that column."""
        key = (x, z)
        if key not in self._tops:
            cols = ", ".join(f"({cx}, {cz})" for cx, cz in sorted(self._tops, key=lambda k: (k[1], k[0])))
            raise ValueError(
                f"Stack.top(): no occupied column at (x={x}, z={z}); valid (x, z) columns are: {cols}"
            )
        from geometry_diagrams.ir.stack import top_face_id

        verts = tuple(Point(id=pid, _builder=self._builder) for pid in self._tops[key])
        return Polygon(id=top_face_id(self.id, x, z), vertices=verts, _builder=self._builder)

    def label(self, text: str) -> None:
        """Place a floating label at the middle of this stack's bounding box (can fall in a notch of a concave stack; use top(x, z) to label a column)."""
        from geometry_diagrams.ir.ir import LabelFreeText

        text = _sanitize_label_text(text, "label")
        self._builder._add_render(LabelFreeText(centroid_of=self.id, text=text))
