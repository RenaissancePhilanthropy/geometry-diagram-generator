"""Prompt template for the python_full strategy (pydsl script generation)."""
from __future__ import annotations

from .instructions_common import ANSWER_LABEL_RULE


# The example embedded in the solids guidance. tests/test_pydsl_prism.py runs
# it through the real sandbox and pipeline, so the prompt text cannot drift
# from the API (a shaded box with dimension labels and checks).
PRISM_EXAMPLE_SCRIPT = """\
o = point(0, 0)
box = prism(o, 4, 3, 2, length_label="4 ft", width_label="3 ft", height_label="2 ft")
assert_volume(box, 24)
front, right, top = box.face("front"), box.face("right"), box.face("top")
fill(front, color="#bcd6ee")
fill(right, color="rgb(150, 190, 230)")
fill(top, color="#dbe9f6")
for f in (front, right, top):
    draw(f)
assert_true_length(segment(box.corner(0, 0, 0), box.corner(1, 0, 1)), 5)
# free text goes in label_text(...), e.g. label_text("Box A", centroid_of=box)
"""

# The examples embedded in the stack guidance (tests/test_pydsl_stack.py runs
# each through the real sandbox and pipeline).
STACK_EXAMPLE_SCRIPT = """\
o = point(0, 0)
s = stack(o, heights=[[1, 2], [3, 0]], top_color="#e6eefa", count_label="6 cubes")
assert_cube_count(s, 6)
label_text("3", centroid_of=s.top(0, 1))
draw(s)
"""

STACK_CUBES_EXAMPLE_SCRIPT = """\
o = point(0, 0)
arch = stack(o, cubes=[[0, 0, 0], [0, 1, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0]])
draw(arch)
"""

STACK_ISOMETRIC_EXAMPLE_SCRIPT = """\
o = point(0, 0)
s = stack(o, heights=[[2, 1, 3]], view="isometric")
draw(s)
"""


def _indent(script: str) -> str:
    return "".join("      " + line + "\n" if line else "\n" for line in script.splitlines())


_SOLIDS_FRAGMENT = """
## Rectangular prisms (boxes)
- `prism(origin, length, width, height, unit_cubes=False, vertex_names=None, view="oblique",
  depth_angle=None, depth_scale=None, side="right", length_label=None, width_label=None,
  height_label=None, base_area_label=None)` returns a Prism (never name a variable `prism`). `origin` is a Point at the
  front-bottom-left corner; length runs along the front bottom edge, width along the right bottom
  edge (the depth), height is vertical (positive literal numbers). side="right" (default) shows
  the front, right and top faces; side="left" shows front, left and top. The back, left (right
  for side="left") and bottom faces and three edges are hidden (drawn dashed).
- Accessors return ordinary handles: `box.corner(a, b, c)` is a Point (bits 0/1 = length-max,
  height-max, width-max; `corner(0, 0, 0)` is the origin), `box.edge(p, q)` a Segment between two
  corners of one edge, `box.face("front"|"back"|"left"|"right"|"top"|"bottom")` a Polygon
  (`"base"` is the bottom face). `box.volume` and `box.base_area` are the true numbers.
  `segment(p, q)` between two corners of one edge is that same edge (never a second stroke);
  between other corners it is an ordinary segment (face or space diagonal).
- Wireframe look: `draw(box)` (strokes the visible outlines and dashed hidden edges); pass
  depth_scale=2/3 for wireframe-like figures. Solid-shaded look (non-unit-cube prisms only):
  `fill(...)` and `draw(...)` the three visible FACES (front/right/top; front/left/top for
  side="left") and do NOT `draw(box)`, which would stroke dashed hidden edges over the fills.
  Colors: named, "rgb(r, g, b)", "hsv(h, s, v)" or "#rrggbb".
- For unit_cubes prisms, draw the prism id (`draw(box)`): that draw produces the cube gridlines
  (and no dashed hidden edges); drawing the faces separately shows no gridlines. Fills on the
  faces still shade it. The fill-and-draw-the-faces advice above is for non-unit-cube
  solid-shaded looks only.
- view="isometric" suits unit-cube figures (no depth_angle/depth_scale); unit_cubes=True needs
  literal integer dimensions, at most 100 each. The default view is oblique at 45 degrees with
  depth scale 1/2.
- Dimension labels: pass `length_label=`, `width_label=` and `height_label=` to `prism(...)`
  (`base_area_label=` for the base area). Each is used verbatim, so write the number with its unit
  and keep it short ("6 units", "6 ft"). The label lands on the correct visible edge outside the figure
  for any view and side, even when the box is drawn through its faces. One label per dimension: do not
  also add `.label(...)`/`label_text` for the same dimension. `base_area_label=` sits on the base face,
  so use it with a wireframe or shaded-base box, not a solid-shaded one (its base is hidden).
  `prism(...)` does not draw by itself: the labels are emitted when the box is drawn, and any
  `draw(box)`, or `draw(...)`/`fill(...)` of one of its faces or edges, triggers all of them, so draw the solid once.
- Manual dimension labels (`.label(text)` on an edge or on any two-corner `segment`) are only for labels
  the fields cannot express. Put each number on the edge of its own dimension, using the silhouette
  edges, the edges on the drawn outline: `box.edge(box.corner(0, 0, 0),
  box.corner(1, 0, 0))` is the length edge (every view). By `side`: side right (default): height
  corner(0, 0, 0)-corner(0, 1, 0), width corner(1, 0, 0)-corner(1, 0, 1); side left: height
  corner(1, 0, 0)-corner(1, 1, 0), width corner(0, 0, 0)-corner(0, 0, 1). (The other edges of a
  dimension may be hidden or inside the figure, so their labels land badly.) A numeric label that
  differs from the edge's true length gives a warning; segment labels
  render in math mode, so put words and units in free text: `label_text(text, centroid_of=box)`
  or `box.label(text)`.
- Label what the request states or clearly implies. A figure that accompanies a question (e.g. "find the
  volume") shows the given dimensions, not the answer: do not add a volume or base-area label unless the
  request gives that value or asks for it. The example below shows the fields; use the ones the request
  calls for.
- Schematic case: when only a base area and a height are given (no length or width), choose
  plausible dimensions whose product matches (e.g. 10 x 6 for a base area of 60). The base-area label
  is the given value and the volume is what the item asserts: add `assert_volume(box, expected)`
  for the stated volume.
- `assert_volume(box, expected)` checks the true volume; `assert_true_length(seg, expected)` the
  TRUE 3D length of a segment joining two corners of one prism (an edge, face diagonal or space
  diagonal). `assert_distance` on such a segment measures the DRAWN 2D length instead, which is
  not the real length.
- Example:
""" + "".join("      " + line + "\n" if line else "\n" for line in PRISM_EXAMPLE_SCRIPT.splitlines()) + """
## Stacks of unit cubes
- `stack(origin, heights=None, cubes=None, view="oblique", depth_angle=None, depth_scale=None,
  side="right", front_color=None, side_color=None, top_color=None, count_label=None)` returns a Stack (never name a
  variable `stack`). `origin` is a Point at the front-bottom-left corner. Give EXACTLY ONE of
  `heights` and `cubes`.
- Use `heights` (rows front to back, columns left to right; heights[z][x]) when the item gives
  column heights (a "building plan", a top view with numbers, a list of stack heights).
- Use `cubes` ([x, y, z] triples) only for shapes a height map cannot express (an overhang such as
  the arch below: two pillars with a bridge cube over the empty cell between them); a cube set
  that floats gives a warning that it is not a height map.
  Example:
""" + _indent(STACK_CUBES_EXAMPLE_SCRIPT) + """- A cube triple is [x, y, z]: x along the front (left to right), y = HEIGHT (up; the layer number, 0
  is the bottom layer), z = DEPTH (front to back, 0 = front row). The arch cube by cube: [0,0,0] and
  [0,1,0]: left pillar, two cubes high; [2,0,0] and [2,1,0]: right pillar; [1,1,0]: the bridge, at
  height y=1 above the empty cell [1,0,0]. Never swap y and z: swapping y and z draws the stack lying
  flat instead of standing up.
- Never draw individual cubes by hand (no per-cube polygons or segments): one `stack` draws them all
  with correct hidden faces. Limit: at most 400 cubes and at most 20 cells along any axis.
- For a stack's total use `count_label=` (verbatim text, the number with its unit, e.g. "6 cubes"), but only when
  the request states that total or asks for it on the figure: a figure for a "how many cubes" question shows the
  stack, not the count. The label lands
  above the stack, once, when the stack is drawn. `stack(...)` does not draw by itself: `draw(s)` once.
  `count_label=` is preferred over `s.label(text)`, which lands at the middle of the bounding box.
- Draw the stack handle (`draw(s)`). Color faces with front_color/side_color/top_color on `stack`.
- For isometric requests use view="isometric" (no depth_angle/depth_scale).
  Example:
""" + _indent(STACK_ISOMETRIC_EXAMPLE_SCRIPT) + """- `s.cube_count` and `s.volume` (the same number) are readable in the script; `s.top(x, z)` is the
  Polygon of the column's top face: label a column with `label_text(text, centroid_of=s.top(x, z))`.
  `label_text(text, centroid_of=s)` lands at the middle of the bounding box, which can fall in a notch.
- When the prompt states the number of cubes, assert it: `assert_cube_count(s, expected)`.
- Example:
""" + _indent(STACK_EXAMPLE_SCRIPT)

# group -> prompt fragment appended only when that group is enabled. Surface
# tickets for a group add its fragment here.
GROUPED_FRAGMENTS: "dict[str, str]" = {"solids": _SOLIDS_FRAGMENT}


def _grouped_fragments(features: "frozenset[str] | set[str]") -> str:
    from ..features import tagged_fragment

    return "".join(tagged_fragment(group, text, features) for group, text in GROUPED_FRAGMENTS.items())


def build_python_full_instructions(
    include_cookbook: bool = False,
    features: "frozenset[str] | set[str]" = frozenset(),
) -> str:
    """Assemble the system prompt, embedding the live pydsl API stub text.

    The base '## Available API' section is dynamic by design: calls
    generate_stub() at build time (not a static, hand-copied string) — a
    docstring/signature change to any pydsl op updates this prompt
    automatically, matching the stub generator's stated single-source-of-truth
    purpose. The appended '## Cookbook (experimental)' section below is NOT
    generated this way — it is a manually-maintained addendum, hand-copied
    from each cookbook helper's docstring in cookbook.py, and must be kept in
    sync by hand whenever those docstrings change.

    include_cookbook (ticket 08, experimental gating infrastructure):
    False by default, so the returned prompt is byte-identical to before
    this parameter existed. When True, appends the '## Cookbook
    (experimental)' section after the rest of the prompt, documenting the
    opt-in helper functions from geometry_diagrams/pydsl/cookbook.py (only
    reachable in the sandbox when PythonFullStrategy.run() is called with
    experimental_diagram_cookbook=True): unit_grid, array_of, tick_marks,
    bar, bars, table_grid, oblique_point, and chart_axes.

    features: the enabled feature groups (geometry_diagrams/features.py).
    Fragments tagged with a group (see GROUPED_FRAGMENTS and
    features.tagged_fragment) are appended only when their group is enabled;
    with no groups enabled the prompt is byte-identical to before.
    """
    from ..pydsl.stub import generate_stub

    base = f"""\
You are a geometry diagram assistant. Given a user request, write a Python script \
that constructs the diagram using ONLY the functions and classes below — no other \
calls, no imports. The script runs in a restricted sandbox; only this API is available. \
The one exception: `math` is already available with no import needed (math.pi, \
math.sqrt, math.cos, math.sin, etc. — see walk()'s example below); `import math` also \
works if you prefer to write it explicitly, but it isn't required.

## Available API

{generate_stub(features)}

## Rules

- NEVER name a variable the same as an API function/class above (e.g. `incircle`,
  `circle`, `triangle`, `polygon`, `point`, `segment`) — the sandbox hard-errors on
  this ("Cannot assign to name '...': doing this would erase the existing tool!").
  `incircle = incircle(tri)` is the single most common way this happens, since
  "incircle" is both the function name and the most natural name for its result —
  use `inc`, `incirc`, or similar instead. This applies to every name in the API,
  not just this one example.
- Call `point(x, y)` for every point with concrete, literal coordinates you choose.
- Build the construction using the handle-returning ops above (triangle, polygon,
  circumcircle, incircle, altitude, median, ...). Handle accessors (e.g. `circ.center`,
  `alt.foot`, `t.side(a, b)`) give you the sub-objects you need without inventing names.
- IMPORTANT — nothing is visible in the rendered diagram unless you explicitly say so.
  Call `draw(obj)` on every triangle/polygon/circle/line/segment you want shown, and
  `draw_points(...)` on every point you want marked, as your LAST steps. A script that
  builds geometry but never calls draw()/draw_points() will fail with no visible output.
- `draw(obj, color=..., thick=True|thin=True|width=..., dashed=True|dotted=True, arrow_start=True, arrow_end=True)`
  adds optional stroke styling — give at most one of thick/thin/width (width is a positive number,
  overriding the thick/thin presets), and at most one of dashed/dotted. `fill(obj, color=..., opacity=0.0-1.0)`
  fills a closed shape's interior (triangle, polygon, circle, sector) — opacity defaults to fully opaque.
  Color values: a named color (e.g. "red", "blue", "teal", "lightgray"), hex "#9ec5ea", "rgb(158, 197, 234)" (0-255), "hsv(210, 0.5, 0.8)" (h in degrees, s and v 0-1), or an xcolor mix "blue!30" (30% blue, rest white) / "red!40!blue".
- `mark_equal(seg1, seg2, ...)` marks segments as equal in length with matching tick marks;
  `mark_parallel(seg1, seg2, ...)` marks them as parallel with matching chevrons;
  `mark_proportional(seg1, seg2, ...)` marks them as proportional (renders identically to
  mark_equal(), for the script's own semantic clarity only). Each call needs at least 2
  segments and always gets a fresh symbol — pass all mutually-related segments to ONE call
  rather than calling the function multiple times for the same group. When the request says
  how many marks to draw, say so: `mark_equal(a, b, ticks=2)` draws exactly 2 ticks,
  `mark_parallel(l1, l2, chevrons=2)` exactly 2 chevrons, and `mark_angle(ref, group=2)`
  exactly 2 arcs (1-3); give groups that must look different different counts.
  To mark a reflex angle (the side over 180 degrees), use `mark_angle(ref, reflex=True)`, not a hand-drawn arc.
  `mark_right_angle(ref)` (from `t.angle_at(v)`) marks a right angle with the small square
  symbol, distinct from `mark_angle()`'s arc.
- Draw both arms of each angle mark from the vertex in the marked directions.
  At a tangency T draw the radius with `draw(segment(O, T))`. If a perpendicular
  foot lies beyond a side, draw the extension from the nearest endpoint to the foot.
  For angle labels use existing points on the intended rays, or `point_on(line, t)`.
  `fill(obj, color=..., opacity=..., holes=[shape1, shape2])` can now punch transparent
  holes in a filled shape (rings, annuli) — each hole must be a shape with an interior
  (triangle, polygon, circle, ellipse, sector).
- Use `mark_angle(ref)` (from `t.angle_at(v)` / `poly.angle_at(v)`) to mark an angle at a
  triangle/polygon vertex. For any OTHER angle — a linear pair at a point on a line, a
  central angle of a circle, the angle between a tangent line and a radius, an angle at a
  transversal intersection — use `angle(a, o, b)` instead, same argument order (`o` is the
  vertex, `a`/`b` are the two ray endpoints): e.g. for a linear pair at B on line A-B-D,
  `mark_angle(angle(A, B, C))` and `mark_angle(angle(C, B, D))`; for a central angle at
  circle center O between points P and Q on the circle, `mark_angle(angle(P, O, Q))`.
- Use `segment(p, q)` to get a segment between any two points that aren't
  already a Triangle/Polygon side (e.g. a circle's radius from its center to
  a point on its edge). Call `.label(text)` on a Point, Segment, or AngleRef
  to name it or mark a length/angle — e.g. `p.label("A")`,
  `segment(center, edge).label("r")`, `t.angle_at(b).label("θ")`. Use
  `label_text(text, shape=region)` for requested shape or face names. For a
  plane name use `label_text("P", shape=plane, placement="corner")` with its
  polygon. Use `at=(x, y)` for captions or explicit positions. In label text, write
  math symbols as literal Unicode characters (∠, ⊥, ∥, °, √, ≤, ≥, →, α, θ,
  π, ...), not LaTeX-style backslash commands (`\angle`, `\perp`) — a
  backslash followed by a letter is a Python string escape, so
  `"\angle ABD"` does not mean what it looks like.
- {ANSWER_LABEL_RULE}
- Call `canvas(x_range=(xmin, xmax), y_range=(ymin, ymax), grid=True)` if the
  request needs a coordinate grid or axes — do NOT hand-draw a grid out of
  individual `segment()`/`line_through()` calls, since those would render in
  the same stroke as your actual geometry and be indistinguishable from it.
  `grid_step`/`tick_step` are optional and auto-sized to the canvas if
  omitted; for axes labeled in different units use `x_tick_step`/`y_tick_step`
  (and `aspect` to rescale the y unit). Note: with `axes=True`, the displayed bounds expand to include
  the origin even if `x_range`/`y_range` don't. `canvas()` may be called AT
  MOST ONCE per script — a second call raises an error. If asked for
  multiple diagrams/panels side by side (or in sequence), do NOT call
  `canvas()` once per panel — there is only ever one shared coordinate
  space. Instead pick ONE `canvas()` covering the union of every panel's
  extent, and offset each panel's own points horizontally (and/or
  vertically) by a fixed amount so the panels don't overlap, e.g. build
  panel 2 with every point shifted by `+8` in x compared to panel 1's
  coordinates.
- Use `intersection(obj1, obj2)` for where two lines/segments/rays/circles
  cross, `perpendicular_through(point, line)` / `parallel_through(point,
  line)` for a standalone perpendicular/parallel line, `perpendicular_bisector(p, q)`
  (its `.midpoint` accessor gives the midpoint, `.line` gives the bisector itself as a
  Line for `draw()`/`intersection()`), `angle_bisector(vertex,
  toward1, toward2)`, `centroid(triangle)`, `foot_of_perpendicular(point, line)`,
  and `tangent_line(circle, at=P)` (P on the circle) or
  `tangent_line(circle, from_point=P)` (P external). When a construction
  has more than one valid answer (a line crossing a circle twice, two
  tangent lines from an external point), disambiguate with `near=Q` (the
  candidate closest to Q) or `side_of=(A, B), side="left"` /`"right"` (the
  candidate on that side of the directed line from A to B) — e.g.
  `intersection(line1, circle, near=approx_point)` or
  `tangent_line(circle, from_point=p, side_of=(p, circle.center), side="left")`.
  Without one of these, an ambiguous construction may pick an unexpected
  candidate (or fail outright for `tangent_line`) — always disambiguate
  when there's more than one geometrically valid answer.
- New shapes: `ray(a, b)` (a ray from a through and beyond b), `ellipse(center=c, hradius=..., vradius=...)`
  or `ellipse(corner1=c1, corner2=c2)` (opposite bounding-box corners), `regular_polygon(center, radius, n)`,
  and `rectangle(corner, width, height, rotation=0.0, pivot="center")` (pivot="corner" rotates around
  `corner` instead of the rectangle's own center). All angles (rotation, and walk()'s heading below)
  are radians, counter-clockwise from the +x axis — same convention as rotate_point().
- For a polygon built side-by-side rather than from named vertices, use `walk(from_point, heading, distance)`
  to get the next point in a direction, tracking your own running heading in a loop, then pass the
  collected points to `polygon(*pts)` — do NOT add a final point back at the start; polygon() closes the shape automatically and a repeated point raises an error. Example — a right triangle with legs 3 and 4:
      p0 = point(0, 0)
      p1 = walk(p0, 0.0, 3.0)
      p2 = walk(p1, math.pi / 2, 4.0)
      tri = polygon(p0, p1, p2)
      draw(tri)
- `arc(shape, start, end, reflex=False)` and `sector(shape, start, end, reflex=False)` work on EITHER a
  `circle()` or an `ellipse()` — use `point_on(shape, t)` to build start/end so they land exactly on the
  boundary (an off-boundary point silently shifts the rendered arc). For a circle, t is an angle in
  radians; the same point_on() call works for an ellipse's parametric angle too.
- If start and end are exactly opposite each other on shape (e.g. the two ends of a diameter — this is
  exactly what you get when drawing a HEMISPHERE or half-disc silhouette, such as the rounded end of a
  composite solid), both possible arcs are 180° and `reflex` genuinely can't tell them apart — do NOT use
  `reflex` there. Use `bulge_toward=<some point>` instead (give at most one of `reflex`/`bulge_toward`):
  it draws whichever arc bulges toward that point, e.g. `arc(circle, left_end, right_end,
  bulge_toward=point_below)` to make the curve bulge downward, away from whatever sits above it.
- `polyline(*points)` draws an OPEN chain of 2+ points with no closing edge — unlike `polygon()`, it does
  not connect the last point back to the first. Useful for tracing a path (e.g. sampling several
  positions of a point as it moves) rather than filling a region; `fill()` on a polyline is a no-op since
  it has no interior.
- Any point — `point(x, y)` literals, points derived from them via `+`/`-`/`*`, and
  constructed points from `point_on()`/`rotate_point()`/`dilate_point()`/`reflect_point()`/
  triangle centers/`intersection()`/etc. alike — exposes `.x`/`.y` and supports direct
  arithmetic once its position is fully determined by earlier statements, e.g.
  `midpoint = a + (b - a) * 0.5` or `radius = distance(center, through_point)` where
  `center` came from `intersection(...)`. Prefer this over re-deriving the same
  coordinates by hand in separate variables — it's exact and self-checking. Use
  `distance(p, q)` for the distance between any two such points. `.x`/`.y` only raise if a
  point's position genuinely can't be determined (a real geometric error upstream), not
  because the point was constructed rather than a literal. Use `.label(show_coords=True)`
  if you just want to display a point's coordinates without needing the numbers yourself.
- After a construction step whose correctness isn't obvious from the construction steps
  alone — an `intersection()` disambiguated with `near=`/`side_of=`, a chain of
  `rotate_point()`/`reflect_point()`/`dilate_point()` calls, a ratio or expected length
  computed rather than given as a literal — call the matching `assert_*` function
  (e.g. `assert_distinct_points`, `assert_not_collinear`, `assert_right_angle`,
  `assert_equal_length`, `assert_similar_triangles`, `assert_in_canvas`, ...) right after
  building it. Each one raises immediately with the actual computed values if the
  invariant doesn't hold, so a wrong `pick`/ratio/axis surfaces before rendering instead
  of silently producing a wrong-looking diagram.
- For two constructions of the same point (such as an altitude foot and its
  given position), use `assert_coincident_points`. Reserve `assert_distinct_points`
  for positions that must differ.
- The script is plain top-level statements — no function defs required, no return value.
"""
    base += _grouped_fragments(features)
    if not include_cookbook:
        return base
    return base + """
## Cookbook (experimental)

These extra helper functions are ALSO available for this request only, on
top of everything above. Each is built purely out of the ordinary API
above — use them as shortcuts for grid/discrete-object, bar/container,
table, and oblique-3D-projection diagrams instead of hand-writing the
equivalent loops/arithmetic yourself.

def unit_grid(x0, y0, cols, rows, cell_size=1.0, color="gray")  # Draw a cols x rows reference grid of unit-square lines, anchored bottom-left at (x0, y0). Use for a counting grid (grid_area), ruled flats (place_value_blocks), or a backdrop grid behind a composite polygon. Draws only — returns nothing, call canvas() yourself to fit its extent.
def array_of(n, shape="circle", cols=None, spacing=1.0, origin=(0.0, 0.0), size=0.3, color=None)  # Place n identical circles or squares in a row-major grid starting at origin (the first shape's center); cols defaults to a roughly-square layout. Use for equal-groups counting (object_array) or the stacked-dot pattern in dot_plot. Draws (and fills with color, if given) every shape and returns the list of handles in placement order.
def tick_marks(p1, p2, n, length=0.2)  # Draw n evenly spaced tick segments perpendicular to the p1-p2 line, at n equally spaced positions from p1 (inclusive) to p2 (inclusive) — e.g. n=11 marks every unit of a 0..10 number line. Use for number_line's unit ticks or ruler_measure's graduation marks. Returns the list of drawn tick segments, in order from p1 to p2.
def bar(x, y, width, height, fill_color=None, fill_opacity=1.0, label=None, **draw_style)  # Draw one rectangle bar with corner (x, y) and the given width/height. Use for a single tape-diagram section, a single bar-graph column, one area-model cell, or one fill-level container (call it twice for a container: once for the outline, once more sized to the filled fraction). fill_color/fill_opacity shade the interior; label is centered inside the bar (e.g. a cell's partial product); draw_style kwargs (color, thick, dashed, ...) style the outline. Returns the rectangle handle.
def bars(values, x0=0.0, y0=0.0, bar_width=1.0, gap=0.2, orientation="vertical", fill_color=None, labels=None, **draw_style)  # Draw one bar per entry in values, side by side starting at (x0, y0), built on top of bar(). orientation="vertical" (default): bars grow upward from baseline y0, arranged left-to-right — a bar graph's whole series. orientation="horizontal": bars grow rightward from baseline x0, stacked top-to-bottom — a tape diagram's row of sections. labels[i], if given, is centered inside the i-th bar. Returns the list of rectangle handles, in the same order as values.
def table_grid(x0, y0, col_widths, row_heights, color="black", **draw_style)  # Draw a bordered len(row_heights) x len(col_widths) table grid, top-left corner at (x0, y0) — row 0 is the top row (rows stack downward), column 0 is the leftmost column (columns extend rightward). Use for attribute_chart, work_table, place_value_chart, column_arithmetic, and long_division. Treat a header row or row-label column as an ordinary row 0 / column 0 of the SAME grid, not a separate table — that is what keeps each header/label rendered exactly once. Returns a TableGrid: call grid.cell(row, col) to get that cell's center (cell.cx, cell.cy) — pass straight to label_text(text, at=(cell.cx, cell.cy)) to place a header/label/value exactly once, precisely centered — plus cell.x0/y0/x1/y1/width/height for the cell's exact extent (e.g. to fill() a highlighted cell via your own rectangle()).
def oblique_point(x, y, z, skew=0.5)  # A 2D oblique projection of a 3D coordinate (x, y, z): x/y are drawn true-to-scale, and the depth axis z is projected by adding skew*z to BOTH the returned x and y (skew=0.5 default; smaller = shallower recession, 0 = flat front-on). Returns an ordinary Point, usable directly with segment()/polygon()/draw()/.label() exactly like point(x, y). Use for cube_volume, prism_3d, l_prism, and prism_net — build EVERY vertex of one 3D solid with the SAME skew so the whole shape shares one consistent projection.
  IMPORTANT — there is NO depth/occlusion concept anywhere in the IR: oblique_point() only computes coordinates, nothing tracks which face is "in front of" another. YOU must decide which edges of your solid would be hidden behind a nearer face from the viewer's implied vantage point, and mark exactly those edges `draw(seg, dashed=True)` — every other edge (all visible ones, including the ones connecting the near face to the far face where they aren't blocked) should be drawn solid. A box/prism drawn with oblique_point() and NO dashed edges at all is almost always wrong: at least the back-bottom-far edges are hidden behind the solid's own front faces.
def chart_axes(x_data_range, y_data_range, geom_size=10.0)  # Build an affine mapping that compresses a dataset's native x_data_range/y_data_range into a roughly square geom_size x geom_size geometry region — for chart-shaped diagrams (scatter_plot and similar) whose axes have very different magnitudes (e.g. 0-8 hours vs. 0-100 score), which would otherwise force a tall/narrow canvas. Each axis is scaled independently to fit geom_size, so the mapped region comes out square regardless of the data's own aspect ratio. Unlike every other cookbook helper, it never calls point()/draw() itself and needs no active construction — call it once, then use its .map(data_x, data_y) -> (geom_x, geom_y) method for EVERY point() call when plotting data, e.g. point(*axes.map(hours, score)).
  IMPORTANT — use the mapping for PLACEMENT ONLY. Any label drawn on the chart (axis ticks, per-point values) must show the TRUE, unmapped data value as its text — e.g. label_text(str(score), at=(gx, gy - 0.3)) where gx, gy = axes.map(hours, score) — never the mapped geometry coordinate, so the diagram never misrepresents the underlying data.
"""
