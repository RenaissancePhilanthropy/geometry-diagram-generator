# recipe/catalog.py
"""Recipe catalog loader and prompt builders.

Recipes are YAML files in recipe/recipes/. Each file has:
  name, description, tags, context, setup, example, notes

`setup` (list of DSL op dicts): prerequisite objects for the recipe; NOT sent to LLM.
`example` (dict with 'construction' key): the pattern being taught; sent to LLM.
`context` (str): one-sentence prose describing what's given; sent to LLM.
`notes` (list of str): non-obvious caveats; sent to LLM if non-empty.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel


_RECIPES_BASE = Path(__file__).parent / "recipes"


def _catalog_dir(catalog: str = "default") -> Path:
    """Resolve the directory for a named recipe catalog."""
    d = (_RECIPES_BASE / catalog).resolve()
    # Reject path traversal
    if _RECIPES_BASE.resolve() not in d.parents:
        raise ValueError(f"Invalid catalog name: {catalog!r}")
    if not d.is_dir():
        raise FileNotFoundError(f"Recipe catalog {catalog!r} not found at {d}")
    return d


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

class RecipeSummary(BaseModel):
    """One-liner entry for the selection catalog."""
    id: str
    name: str
    description: str
    tags: list[str] = []


class Recipe(BaseModel):
    """Full recipe loaded from YAML."""
    name: str
    description: str
    tags: list[str] = []
    context: str
    setup: list[dict[str, Any]] = []   # DSL op dicts; NOT sent to LLM
    example: dict[str, Any]            # RecipeDSL fragment; sent to LLM
    notes: list[str] = []


class RecipeSelection(BaseModel):
    """Output from the recipe selection model."""
    selected_recipes: list[str] = []
    unmatched_concepts: list[str] = []
    confidence: str = "high"  # "high" | "medium" | "low"
    is_geometry_request: bool = True


# ---------------------------------------------------------------------------
# Catalog loading
# ---------------------------------------------------------------------------

def _load_all_recipes(catalog: str = "default") -> dict[str, Recipe]:
    """Load all YAML files from the named catalog directory."""
    recipes: dict[str, Recipe] = {}
    for path in sorted(_catalog_dir(catalog).glob("*.yaml")):
        with path.open() as f:
            data = yaml.safe_load(f)
        recipe = Recipe.model_validate(data)
        if recipe.name in recipes:
            raise ValueError(
                f"Duplicate recipe name {recipe.name!r} in catalog {catalog!r} "
                f"(second definition in {path.name})"
            )
        recipes[recipe.name] = recipe
    return recipes


_CATALOG_CACHE: dict[str, dict[str, Recipe]] = {}


def _get_cache(catalog: str = "default") -> dict[str, Recipe]:
    if catalog not in _CATALOG_CACHE:
        _CATALOG_CACHE[catalog] = _load_all_recipes(catalog)
    return _CATALOG_CACHE[catalog]


def clear_cache() -> None:
    """Clear the recipe catalog cache (primarily for testing)."""
    _CATALOG_CACHE.clear()


def _parse_catalogs(catalog: str) -> list[str]:
    """Split 'default,genexam' → ['default', 'genexam']."""
    return [c.strip() for c in catalog.split(",") if c.strip()]


def load_catalog(catalog: str = "default") -> list[RecipeSummary]:
    """Return catalog as a flat list of RecipeSummary objects.

    ``catalog`` may be a comma-separated list of catalog names,
    e.g. ``"default,genexam"``.  Recipes from later catalogs are appended;
    duplicates (same name) are silently skipped (first wins).
    """
    seen: set[str] = set()
    result: list[RecipeSummary] = []
    for cat in _parse_catalogs(catalog):
        for r in _get_cache(cat).values():
            if r.name not in seen:
                seen.add(r.name)
                result.append(RecipeSummary(
                    id=r.name,
                    name=r.name.replace("_", " ").title(),
                    description=r.description,
                    tags=r.tags,
                ))
    return result


def load_recipe(name: str, catalog: str = "default") -> Recipe:
    """Load a full recipe by name from one or more catalogs (comma-separated).

    Searches catalogs in order; raises KeyError if not found in any.
    Returns a deep copy, so callers may mutate it without corrupting the cache.
    """
    for cat in _parse_catalogs(catalog):
        cache = _get_cache(cat)
        if name in cache:
            return cache[name].model_copy(deep=True)
    all_names = sorted(
        n for cat in _parse_catalogs(catalog) for n in _get_cache(cat)
    )
    raise KeyError(f"Recipe {name!r} not found. Available: {all_names}")


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------

def build_selection_prompt(user_request: str, catalog: list[RecipeSummary]) -> str:
    """Build the prompt for the recipe selection model."""
    catalog_text = "\n".join(
        f"- {entry.id}: {entry.description} [tags: {', '.join(entry.tags)}]"
        for entry in catalog
    )
    return (
        "You are selecting geometry construction recipes relevant to a user's request.\n\n"
        f"User request: {user_request}\n\n"
        "Available recipes:\n"
        f"{catalog_text}\n\n"
        "First, judge whether the request centers on a geometric figure — a shape, angle, circle, "
        "triangle, polygon, or set of coordinate points — that a diagram could depict. This includes "
        "numeric formula-application problems about such figures (e.g. \"the radius is 15 ft, find "
        "the arc length\", \"solve for the midpoint of BC\"), not just requests literally phrased as "
        "\"draw this\" — the underlying object still has depictable geometric properties. Only judge "
        "it as not a geometry request when there is no depictable geometric object at all (abstract "
        "proofs with no figure, probability/algebra word problems, unrelated requests). Also judge this "
        "from what is actually being asked for, not from whether the wording happens to reuse words "
        "that also appear in this catalog (e.g. \"recipe\") — those words are this system's internal "
        "vocabulary for its own templates, not evidence about the request's subject matter.\n\n"
        "Then, only if it is a geometry request, select the recipes most relevant to it. "
        "For each selected recipe, the ID must exactly match one of the available recipe IDs above.\n\n"
        "Respond with JSON only:\n"
        '{"is_geometry_request": true|false, "selected_recipes": [...], '
        '"unmatched_concepts": [...], "confidence": "high"|"medium"|"low"}\n\n'
        "If is_geometry_request is false, leave selected_recipes and unmatched_concepts empty — "
        "do not list any part of the non-geometry request as an unmatched concept."
    )


def build_generation_prompt_static_block(dsl_docs: str) -> str:
    """The leading section of the generation prompt: the DSL reference.

    This text is identical on every call (dsl_docs is always the DSL_DOCS
    constant), so callers that want Anthropic prompt caching should mark it
    as its own cached content block rather than resending it uncached inside
    the full concatenated prompt.
    """
    return (
        "You are a geometry diagram assistant. Generate a RecipeDSL JSON object "
        "that describes the requested diagram.\n\n"
        f"DSL Reference:\n{dsl_docs}"
    )


def build_generation_prompt(
    user_request: str,
    recipes: list[Recipe],
    dsl_docs: str,
) -> str:
    """Build the prompt for the DSL generation model.

    The `setup` field of each recipe is NOT included (it's for tests only).
    The `context` + `example` of each recipe IS included.
    """
    sections: list[str] = [build_generation_prompt_static_block(dsl_docs)]

    if recipes:
        sections.append("## Relevant Construction Examples\n")
        for recipe in recipes:
            example_json = json.dumps(recipe.example, indent=2)
            notes_text = ""
            if recipe.notes:
                notes_text = "\nNotes:\n" + "\n".join(f"- {n}" for n in recipe.notes)
            sections.append(
                f"### {recipe.name.replace('_', ' ').title()}\n"
                f"Context: {recipe.context}\n"
                f"Example construction:\n```json\n{example_json}\n```"
                f"{notes_text}"
            )

    sections.append(f"## User Request\n{user_request}")
    sections.append(
        "## Output\nRespond with a valid RecipeDSL JSON object only. "
        "Do not include markdown fences or explanations."
    )

    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# DSL documentation string (sent to LLM in every generation prompt)
# ---------------------------------------------------------------------------

DSL_DOCS = """\
RecipeDSL is a JSON object with these top-level fields:
- mode: "abstract" (default) or "grid" — only affects whether triangle/rectangle/
  regular_polygon/polygon_from_* vertices get solver-chosen coordinates (abstract)
  or must be placed by hand (grid). Every OTHER point — a lone segment's endpoints,
  a circle's center, the P/Q in perpendicular_bisector/midpoint/angle_bisector,
  etc. — is never auto-created in either mode: place it with an explicit
  {"op":"point","id":...,"coords":[x,y]} op before referencing it anywhere.
- construction: ordered list of ops (each has "op" and "id")
- annotations: optional batch flags and explicit marks/labels

## Foundation ops
- triangle: {op, id, vertices:[P,Q,R], spec:{angle_P, angle_Q, side_PQ, ...}}

## triangle op

spec keys ALWAYS use this triangle's own vertex IDs from `vertices` (never fixed
letters like A/B/C unless the vertices themselves are literally named A/B/C):

| Form | Required fields (P,Q,R stand for this triangle's own vertex IDs) | Example spec |
|------|----------------|--------------|
| SSS  | side_PQ, side_QR, side_RP | {"side_PQ": 4, "side_QR": 3, "side_RP": 5} |
| SAS  | two sides + included angle | {"side_PQ": 4, "angle_Q": 60, "side_QR": 3} |
| ASA  | two angles + included side | {"angle_P": 45, "side_PQ": 5, "angle_Q": 60} |
| AAS  | two angles + non-included side | {"angle_P": 45, "angle_Q": 60, "side_QR": 4} |
| right_at | right_angle_at + 2 constraints | {"right_angle_at": "Q", "side_PQ": 3, "side_QR": 4} |
| right_at (no scale) | right_angle_at alone, nothing else | {"right_angle_at": "Q"} — legs adjacent to the right angle default to 3 and 4 |
| equilateral | one side + at most one angle | {"side_PQ": 4}  — angles default to 60° |
| AAA (no scale) | two or three angles, no side | {"angle_P": 70, "angle_Q": 60} — one side defaults to 4 |

IMPORTANT: side_PQ names the actual segment between whichever vertices are literally
called P and Q in THIS triangle's `vertices` list — there is no positional slot
scheme, so never key a spec by fixed letters unless `vertices` itself uses those
exact letters. Either letter order is accepted for a side (side_PQ and side_QP name
the same segment) — but give each edge only once, not both orderings.
  NOT supported: SSA (ambiguous)
  The "no scale" rows above (bare right_angle_at, or angles with no side) only apply when
  NOTHING else was asked to constrain the shape or size — e.g. a prompt that just says "draw
  a triangle" or "a right triangle at B". A standard scale/shape is picked automatically in
  that case. If the prompt gives ANY explicit size (a side length, or another element's size
  the triangle must match), use that instead of the default.
  If the three vertices are already placed (point ops or an earlier construction), give an
  empty spec: the triangle takes their positions, and altitude/median/mark_angle work on it.
  A spec on placed points must agree with them. Placing only some of the vertices is an
  error. rectangle and polygon_from_* behave the same way.
- circle: {op, id, center, radius} or {op, id, center, through}
  Use this for ANY plain round shape — a circle circumscribed/inscribed in a
  triangle, a circle through given points, a dot, etc. Do NOT reach for "oval"
  below just to draw a circle.
- oval: axis-aligned non-circular oval ("ellipse" is accepted as a deprecated
  alias of the same op — prefer "oval"). Only use this when the shape is
  actually elongated, not for circles. Exactly one form:
    center_axes: {op, id, center:<pt_id>, hradius:<number>, vradius:<number>}
    bbox:        {op, id, bbox:[<corner1_id>, <corner2_id>]}
    foci:        {op, id, foci:[<f1_id>, <f2_id>], major_axis:<2a>}
             or  {op, id, foci:[<f1_id>, <f2_id>], through:<pt_id>}
    eccentricity:{op, id, center:<pt_id>, semi_major:<a>, eccentricity:<e>, orientation:"horizontal"|"vertical"}
  Example (Mathematics_15 — oval with center (1,3), horiz axis 3, vert axis 4):
    canvas: {op, id:"canvas", x_range:[-1,4], y_range:[0,8], axes:true, grid:true}
    center: {op:"point", id:"O", coords:[1,3]}
    oval: {op:"oval", id:"E", center:"O", hradius:1.5, vradius:2}
    label center with its coordinates: annotations.labels [{kind:"label_point", point:"O", text:"(1, 3)"}]
- polygon: {op, id, vertices:[...]}
- point: {op, id, coords:[x, y]}  (grid mode)
- rectangle: {op, id, vertices:[P,Q,R,S], spec:{side_PQ:<w>, side_QR:<h>}}
  Axis-aligned; first vertex=top-left, second=top-right, third=bottom-right,
  fourth=bottom-left, going clockwise. spec keys ALWAYS use this rectangle's own
  vertex IDs (e.g. for vertices [P,Q,R,S], use side_PQ/side_QR — never fixed
  letters like side_AB unless the vertices themselves are literally A/B/C/D).
  Either letter order is accepted (side_PQ and side_QP name the same segment) —
  give each edge only once. Provide at least two ADJACENT side lengths (e.g.
  side_PQ + side_QR); opposite sides alone are not sufficient. Optional rotation
  (degrees).
- regular_polygon: {op, id, center, radius, vertices:[...], start_angle?, star?}
  N equally-spaced points on a circle of the given radius, connected into a polygon
  (N = len(vertices)). Always provide explicit names in "vertices" — never guess
  positional/generated names — and reference those names in later ops.
  star:true connects every 2nd vertex instead (star polygon, e.g. pentagram) —
  requires odd N ≥ 5.

## Composite ops (auto-expand to multiple IR definitions)
- altitude: {op, id, from_vertex, triangle:<tri_id>, foot}  # preferred; or to_side:[P,Q]
  id = the altitude line; foot = the foot point on the base
- circumcircle: {op, id, of:<triangle_id>, center}
  center is an OUTPUT — this op creates that point (the circumcenter) for you.
  Do NOT define it beforehand and do NOT reference it in any earlier op; just
  name it here and it becomes available to every op that comes after.
- incircle: {op, id, of:<triangle_id>, center}
  Same as circumcircle: center is an OUTPUT (the incenter), created by this op.
  Do NOT pre-define it or reference it before this op runs.
- circle_tangent_at: {op, id, circle, point, radius, tangency?:"external"|"internal"}
  New circle of `radius`, tangent to the reference `circle` at boundary `point`
  (`point` must already lie on `circle`). tangency:"external" (default) sits the
  new circle outside the reference one, touching from opposite sides; "internal"
  sits it on the same side (nested inside or enclosing the reference circle,
  depending on `radius`). The new circle's center is an OUTPUT, addressable
  as "<id>_center" for later ops (e.g. a segment joining the two centers).
  Auto-generates a circles_tangent check on {circle, id} as a safety net.
- perpendicular_bisector: {op, id, of:[P,Q], mid}
  mid is an OUTPUT — this op creates that point (the midpoint of P,Q) for you;
  do not pre-define it or reference it before this op runs.
  P and Q are NOT auto-created — unlike triangle/rectangle/polygon vertices, which
  the op itself defines, of:[P,Q] here requires P and Q to already exist. In
  "abstract" mode that means placing them first with two point_free-style ops (or
  reusing points already defined by an earlier triangle/segment/etc.), e.g. for
  "segment AB and its perpendicular bisector through midpoint M":
    {op:"point", id:"A"} {op:"point", id:"B"}   # abstract mode still needs these two
    {op:"segment", id:"seg_AB", endpoints:["A","B"]}
    {op:"perpendicular_bisector", id:"pb", of:["A","B"], mid:"M"}
  This same rule applies to every op below that takes point IDs (midpoint's of,
  angle_bisector's vertex/ray1_toward/ray2_toward, segment's endpoints, etc.) —
  none of them create their point arguments; all of them require the points to
  already exist.
- angle_bisector: {op, id, vertex, ray1_toward, ray2_toward}
  Produces only a direction — an infinite line through vertex — with no natural endpoint of its own.
  ray1_toward and ray2_toward must be two points on TWO DIFFERENT rays; passing two points from the
  same ray collapses the "bisector" onto that ray (one half of the bisected angle measures 0°).
  To get a finite, drawable bisector ray/segment (e.g. when there is no triangle providing an opposite
  side to intersect with), connect ray1_toward and ray2_toward with a segment and intersect the
  bisector line with THAT segment using a "between" selector — this point always exists as long as
  ray1_toward/ray2_toward are genuine points on their rays (not the vertex itself):
    {op:"angle_bisector", id:"bis", vertex:"P", ray1_toward:"A", ray2_toward:"B"}
    {op:"segment", id:"chord_AB", endpoints:["A","B"], visible:false}
    {op:"intersection", id:"D", of:["bis","chord_AB"], selector:{"kind":"between","a":"A","b":"B"}}
  Never intersect the bisector with one of the original rays (or their defining lines/segments) to
  find an endpoint — two distinct lines through the same vertex only ever meet AT the vertex, so
  that intersection either fails outright or silently returns the vertex itself.
  Never use point_along to place a point directly on the bisector line — point_along requires an
  already-existing point in the target direction, and the bisector has none until the intersection
  step above creates one.
- centroid: {op, id, of:<triangle_id>}
- median: {op, id, from_vertex, triangle:<tri_id>, mid}  # preferred; or to_side:[P,Q]
  mid is an OUTPUT — this op creates that point (the midpoint of the opposite
  side) for you; do not pre-define it or reference it before this op runs.
- polygon_exterior: {op, id, base:[P,Q], ref_point, n, vertices:[v2,...]}
  n=4 for square, n=3 for equilateral triangle
- polygon_from_angles_and_sides: {op, id, vertices:[A,B,...], side_lengths:[...], angles:[...], center?:[x,y], rotation?:degrees}
  Standalone mode: side_lengths N values, angles N or N-1. Optional rotation (degrees CCW) spins the shape before centering.
  Edge-anchored mode: add base:[P,Q] (must equal vertices[0:2]) + ref_point:str.
    side_lengths: N-1 (omit base edge) or N (include base edge as [0] for validation).
    Polygon is placed on the OPPOSITE side of base edge from ref_point.
    Works with any already-defined points including intersections and midpoints.

## Derived ops (direct IR mapping)
- midpoint: {op, id, of:[P,Q]}
- intersection: {op, id, of:[obj1,obj2], selector:{kind,...}}
- perpendicular: {op, id, to_line, through}
- parallel: {op, id, to_line, through}
- line_through: {op, id, points:[A,B]}
- segment: {op, id, endpoints:[A,B]}
- reflection: {op, id, point, over}
- rotation: {op, id, point, center, angle}  (angle in degrees)
- point_on_segment: {op, id, segment:[A,B], ratio}  (ratio 0-1)
- point_along: {op, id, on, from, distance, toward}
  Places a point at an exact `distance` from point `from`, in the direction of
  point `toward` (both must already exist with known coordinates). `on` is
  context only (the line/segment/ray it conceptually lies on) — it is never
  resolved or validated, so it doesn't need to exist yet. Use this whenever a
  point must sit at a stated absolute distance (not a fraction) from another
  point — e.g. "mark M on ray AB with AM = 3" — instead of guessing coordinates
  by hand, which requires correctly computing the unit vector from `from`
  toward `toward` yourself (easy to get wrong whenever that direction isn't
  axis-aligned). Prefer `point_on_segment`'s ratio instead when the target is
  naturally a fraction of the segment (e.g. "1/3 of the way from A to B").
- point_external: {op, id, relative_to:<circle_id>, direction, distance_ratio}
  Places a point outside circle `relative_to`, at `distance_ratio` × its radius,
  in `direction` — either a cardinal ("left"/"right"/"above"/"below") or a
  numeric angle in degrees measured from the circle's center. Requires the
  circle to have been defined with a literal numeric radius ({op:circle,
  center, radius:<number>}); it cannot resolve the radius of a circle whose
  size is only known after solving (e.g. a circumcircle or incircle). Prefer
  this over a raw guessed coordinate whenever the direction is a specific
  angle (guessing means computing cos/sin by hand) or whenever the point must
  stay correctly placed if the circle's radius changes elsewhere.
- tangent_line: {op, id, circle, from_point, selector:{kind,...}}
  Tangent line(s) from an external point; selector picks among the two candidates.
  Alternate form — tangent AT a point already on the circle's boundary (no selector,
  since there's exactly one such tangent): {op, id, circle, at:<point_on_circle>}
- point_foot: {op, id, source, onto}
  Foot of the perpendicular dropped from `source` onto the line/segment `onto`.
  `onto` MUST be a segment/line/ray id — it CANNOT be a triangle id. To drop a
  foot onto one side of a triangle, first name that side as its own segment,
  e.g. {op:"segment", id:"seg_BC", endpoints:["B","C"]}, then use onto:"seg_BC".
  Does NOT auto-annotate the right angle — follow with an explicit mark_right_angle
  (source, id, other-endpoint-of-onto) to make it visible.

## Common annotation mistakes

### Right-angle mark triple must not be collinear
mark_right_angle(a, vertex, b) validates that the angle a-vertex-b is 90°.
If a, vertex, b are collinear (e.g. a=endpoint, vertex=foot, b=other_endpoint),
the angle is 180° and the check fails. One arm of the right angle must leave the line:
  WRONG: mark_right_angle(R, M, B)  ← if M is the midpoint of RB, all three are collinear
  RIGHT: mark_right_angle(perp_pt, M, B)  ← perp_pt is a point on the perpendicular bisector

### Central angle is twice the inscribed angle
When labeling the central angle at center O subtending arc BC:
  central angle B-O-C = 2 × inscribed angle B-A-C  (A on the major arc)
MarkAngle expects the actual angle value. If the inscribed angle is 40°,
specify 80° for the central angle — not 40°.

### mark_angle group asserts pairwise equality, not sum
Placing angles in the same mark_angle group asserts they are ALL equal to each other.
It cannot assert that one angle equals the SUM of others (e.g. exterior angle theorem).
For sum relationships, use label_angle annotations only — do not group the sum
and addends together:
  WRONG: mark_angle group=1 on angles 55°, 65°, and 120°  (55≠65≠120)
  RIGHT: label_angle for each, explain the sum relationship in a label_free_text

### A stated angle that may be inconsistent with the given sides
mark_angle's own "expected" is a pure geometric assertion — it is NEVER shown as
text (mark_angle only draws the arc). To actually DISPLAY the angle's value, use a
paired label_angle (see the label_angle entry above): omit its "text" to derive the
real value, or give the problem's stated value with "given":true if it isn't
expected to exactly match the constructed geometry. Do NOT rely on mark_angle's
"expected" for display — it draws nothing.

## selector (for intersection and tangent_line ops)

selector kinds — use the exact kind string from this table:

| Description | kind string | Required fields |
|-------------|-------------|-----------------|
| nearest to a point | "closest_to" | "p": "<point_id>" |
| above a line | "upper_of_line" | "a": "<pt>", "b": "<pt>" |
| below a line | "lower_of_line" | "a": "<pt>", "b": "<pt>" |
| by index (0=first) | "index" | "k": 0 |
| inside a triangle | "inside_triangle" | "tri": "<triangle_id>" |
| same side as a point | "same_side" | "line": ["<pt>", "<pt>"], "ref_point": "<pt>" |
| between two points | "between" | "a": "<pt>", "b": "<pt>" |
| beyond a point | "beyond" | "from_point": "<pt>", "past_point": "<pt>" |
| interior of a shape | "interior" | "polygon": "<shape_id>" |
| exterior of a shape | "exterior" | "polygon": "<shape_id>" |
| opposite side | "opposite_side" | "line_through": ["<pt>", "<pt>"], "ref_point": "<pt>" |
| point on object | "on_object" | "obj": "<object_id>" |
| chain (sequential) | "chain" | "rules": [<selector>, ...] |

Examples:
  selector: {"kind": "closest_to", "p": "P"}
  selector: {"kind": "upper_of_line", "a": "A", "b": "B"}
  selector: {"kind": "index", "k": 0}
  selector: {"kind": "chain", "rules": [{"kind": "upper_of_line", "a": "A", "b": "B"}, {"kind": "closest_to", "p": "P"}]}

IMPORTANT: every point/ID referenced in a selector (ref_point, p, obj, line endpoints) must
be a previously-defined construction ID. Never use placeholder names like "dummy".

### Secant from external point — getting near and far intersections in order

A secant from external point A through a circle hits two points C (near) and D (far),
with order A–C–D. Use two separate intersection ops:
  # C = nearer intersection (closer to A)
  {op:"intersection", id:"C", of:["secant_line","circle"], selector:{"kind":"closest_to","p":"A"}}
  # D = farther intersection (beyond C from A's perspective)
  {op:"intersection", id:"D", of:["secant_line","circle"], selector:{"kind":"beyond","from_point":"A","past_point":"C"}}

Do NOT use "index" for secant intersections — the index order is arbitrary and may vary.

### Ratio points on a segment — direction matters

point_on_segment ratio is measured from segment[0] toward segment[1]:
  ratio=0   → at segment[0]
  ratio=1   → at segment[1]
  ratio=0.5 → midpoint

For ratio strings "m:n", the point is m/(m+n) of the way from segment[0] to segment[1].

Examples:
  "M on BC with MC = 2·MB" → MB:MC = 1:2 → segment:["B","C"], ratio:"1:2"  (1/3 from B)
  "F on AD with AF:FD = 1:2"             → segment:["A","D"], ratio:"1:2"  (1/3 from A)
  "G on CN with NC = 3·GC" → GC:CN = 1:3 → segment:["C","N"], ratio:"1:3"  (1/4 from C)

A common mistake: writing ratio:"2:1" when the problem says MC=2·MB — that places M at 2/3
from B (i.e. MB=2·MC), which is the opposite. Always map the first ratio component to the
distance from segment[0].

## Annotations
- auto_draw_all: true (default) — draw all non-implicit objects
- auto_label_points: true (default) — label all named points
- auto_mark_right_angles: false (default) — add right-angle marks

### mark_angle_pair — corresponding/alternate angles at a transversal (PREFER over mark_angle for this)
  {"kind":"mark_angle_pair", "relation":"alternate_interior", "vertices":["G","H"],
   "rays_along":["A","D"], "group":2}
  For "two lines cut by a transversal" (or a triangle side acting as a transversal
  to a line through the opposite vertex): give the two vertices where the
  transversal crosses the lines, and — at EACH vertex — any ONE point on the
  OTHER line through that vertex. You do NOT need to figure out which specific
  ray is "the same side" or "opposite side" — a resolver computes that from
  real coordinates. Just name a real point on each of the two non-transversal
  lines; either point on that line works, the resolver picks the correct
  direction automatically.
  relation: "corresponding" | "alternate_interior" | "alternate_exterior"
  (co_interior/same-side-interior is NOT supported here — those angles are
  supplementary, not equal; use two separate label_angle entries instead.)
  Use the SAME group number on a "corresponding"/"alternate_interior"/
  "alternate_exterior" pair to tick-mark them as equal — do NOT also add
  mark_angle entries for the same angles; mark_angle_pair already emits both.

### mark_arcs — congruence ticks on an arc's curved edge
  {"kind":"mark_arcs", "arcs":["arc1"], "group":1}
  Radial tick marks across one or more already-defined "arc"/"sector" ids
  (for a sector, ticks land on its curved edge only, never its two radii).
  "group" shares mark_equal_lengths' group namespace: mark a chord and an
  arc with the SAME group number to tick-mark them as congruent to each
  other, e.g. a chord's endpoints subtending a marked arc.
    {"kind":"mark_equal_lengths", "segments":[["A","B"]], "group":1}
    {"kind":"mark_arcs", "arcs":["arc1"], "group":1}

### mark counts — single, double, triple marks
  {"kind":"mark_equal_lengths", "segments":[["A","B"],["C","D"]], "ticks":2}
  {"kind":"mark_proportional", "segments":[["A","B"],["D","E"]], "ticks":3}
  {"kind":"mark_parallel", "segments":[["A","B"],["C","D"]], "chevrons":2}
  "group" only says which segments share a mark and never sets how many marks are
  drawn. When the request says how many ("double arrows", "two tick marks"), give
  "ticks" / "chevrons" (an integer >= 1); segments that must look different get
  different counts. Without a count the marks follow the order of the groups.

### annotations.labels — explicit text callouts
  {"kind":"label_segment", "endpoints":["A","B"], "text":"c"}
      Text beside midpoint of segment AB (side lengths, etc.)
  {"kind":"label_point", "point":"A", "text":"A_1", "pos":"above"}
      Override the auto-generated label for point A. Omit "text" to keep
      the point id but change only "pos". pos ∈ {auto, above, below, left,
      right, above left, above right, below left, below right}.
  {"kind":"label_point", "point":"A", "show_coords": true}
      Append the point's compiled (x, y) coordinates to the label text.
      Useful for coordinate geometry problems. Combine with axes:true on
      the canvas for full coordinate-plane diagrams.
  {"kind":"label_along_arc", "arc":"arc1", "text":"60 degrees"}
      Text that follows an already-defined "arc"/"sector" id's curve, one
      rotated glyph at a time — unlike label_segment's arc handling, which
      places a single upright label near the arc's midpoint. Optional:
      side ("outside" default | "inside"), pos (0-1 fraction along the
      sweep, default 0.5), flip (null default auto-orients glyphs upright;
      true/false forces the orientation). For a sector, follows its curved
      edge only. A text with LaTeX/sub/superscripts falls back to a single
      unrotated label at the arc anchor.

Label objects do NOT take a "visible" field (that's a construction-op-only field).
To hide a point's label, either set visible:false on the point's own construction
op (suppresses draw + label together) or set auto_label_points:false and only add
label_point entries for the points you actually want labeled.

### Coordinate geometry canvas setup
For problems that require displaying x/y coordinates on a grid:
  canvas: {op:"canvas", id:"canvas", x_range:[-1,8], y_range:[-1,6],
           axes:true, show_tick_labels:true, show_axis_labels:true}
  Then use show_coords:true on label_point entries for each labeled point.
  Optional canvas styling (all default off / automatic): show_ticks (tick marks),
  show_tick_labels (numbers), show_axis_labels ("x"/"y" at the arrow tips),
  grid_step / tick_step (spacing, default 1), x_tick_step / y_tick_step /
  x_grid_step / y_grid_step (per-axis overrides), aspect (visual y-unit length
  relative to x-unit, for axes labeled in very different units).
  Keep step small enough that the range holds at most a few dozen ticks.

  {"kind":"label_angle", "a":"B", "vertex":"A", "b":"C"}
      Text inside the angle at vertex A formed by rays AB and AC. Shorthand
      form: {"kind":"label_angle", "at":"A", "of":"tri_ABC"}.
      Pair with a mark_angle to also draw the arc.
      OMIT "text" (as above) to auto-derive the label from the constructed
      geometry, e.g. "72°" — do this whenever the label is just this
      angle's measure; it can never disagree with the diagram, since it IS
      the diagram. Give an explicit numeric-degree "text" (e.g. "70°") to
      additionally validate it against the constructed geometry (same 5°
      tolerance as mark_angle's "expected") — set "given":true to skip that
      validation when the problem states a value that isn't expected to
      reproduce exactly (a rounded or approximate given):
        {"kind":"label_angle", "a":"B", "vertex":"A", "b":"C", "text":"70°", "given":true}
      An algebraic label ("x°", "2x") or angle numbering ("1", "2") is never
      validated regardless of "given" — there's no single value to check.
  {"kind":"label_free_text", "text":"S_1", "centroid_of":"poly1"}
      Place text at the centroid of a named polygon or triangle.
  {"kind":"label_free_text", "text":"s^{2} = r^{2} + h^{2}", "at":[3.0, 1.5]}
      Place text at explicit construction coordinates.
      text supports LaTeX: ^{2} (superscript), _{n} (subscript), \\pi, \\sqrt{3}.

### annotations.draws — explicit draw control (use when auto_draw_all=false or for styled elements)
  {"obj": "circle1"}                              — draw named object
  {"endpoints": ["A","B"], "style": "red"}        — draw segment with named color
  {"obj": "seg1", "style": {"dashed": true, "color": "blue"}}  — inline style dict
  NOTE: When auto_draw_all is true, objects in "draws" are NOT also auto-drawn — "draws" takes precedence.
  WARNING: When auto_draw_all is false, you MUST provide explicit draws for every element you want visible.

### annotations.styles — named style definitions
  styles: {"highlight": {"color": "red", "thick": true}}
  Style properties: color, dashed, dotted, thick, thin, opacity, "->", "<->", "<-"
  Arrow styles add arrowheads: {"->": true} for end arrow, {"<->": true} for both ends.

## Render ops (in construction list)
- fill: {op:"fill", id, obj:"poly1", opacity:0.3, style:{"color":"blue","fill":"cyan!20"}}
    Fills a closed shape (polygon, circle, triangle). Optional holes:[...] for cutouts.
- arc: {op:"arc", id, center:"O", start:"A", end:"B", reflex:false}
    Arc from A to B around center O. reflex:true for major arc (>180°).
- sector: {op, id, center, start, end, reflex?}  (fillable pie-slice region; fill with fill op)
- regular_sectors: {op, id, center, radius, n, start_angle?}  (N equal sectors; named {id}__0…{id}__{N-1}; spoke points {id}__r0…)

## Layout — multiple figures
Side-by-side: use separate constructions with offset centers and a wide canvas.
  E.g., two triangles: first at center:[1.5,2], second at center:[5.5,2], canvas width≥8.
  triangle, polygon_from_sides, and polygon_from_angles_and_sides all support center:[x,y].
  Each op must use distinct vertex names across all shapes in the diagram.

## checks (optional)

The `checks` field accepts a list of geometric assertions. Their shape is validated
at parse time; the assertions themselves are checked against the compiled geometry
after construction, before rendering — same as every auto-generated check below.

Supported check kinds:
  {"check": "distance", "points": ["A", "B"], "expected": 5.0}
  {"check": "parallel", "seg1": ["A", "B"], "seg2": ["C", "D"]}
  {"check": "perpendicular", "seg1": ["A", "B"], "seg2": ["B", "C"]}
  {"check": "angle_equals", "points": ["A", "B", "C"], "expected": 90.0}
  {"check": "collinear", "points": ["A", "B", "C"]}
  {"check": "on_circle", "point": "P", "circle": "c1"}
  {"check": "tangent", "obj1": "c1", "obj2": "L1"}  (obj1/obj2: one circle + one line/segment/ray,
  or two circles — order doesn't matter)

Note: The lowerer also auto-generates checks from some construction ops (triangles,
altitudes, circle_tangent_at, etc.) as a safety net. Checks in this field are
additional, explicit assertions on top of those.

## ID rules
- All IDs must be unique
- IDs starting with __ are reserved (used internally during lowering)

## There is no implicit ID creation
Every point/segment/line ID used anywhere — including inside a composite op's own
fields, e.g. perpendicular_bisector's of:[P,Q], midpoint's of:[P,Q], angle_bisector's
vertex/ray1_toward/ray2_toward — must already exist as the id of an earlier op in
`construction` (a point op, a vertex of a triangle/rectangle/polygon op, or the
output of another op like intersection). Concatenating two point names (e.g. "AC"
for the segment between A and C) does NOT reference an implicit segment — you must
create it first, e.g. {"op":"segment","id":"seg_AC","endpoints":["A","C"]}, or pass
of:["A","C"] directly to ops that take two point IDs (most composite ops do, and
don't require a separate segment op at all). Likewise there is no implicit "xaxis"/
"yaxis" — construct an axis as an explicit line, e.g. two point ops at (0,-k) and
(0,k) plus a line_through op, if you need to reference one.
"""


# ---------------------------------------------------------------------------
# Solids feature group: DSL documentation inserted only when "solids" is on
# ---------------------------------------------------------------------------

# Every concrete JSON shape the prism guidance shows. The guidance text below is
# built from these with json.dumps, and tests/test_recipe_prism.py validates,
# lowers and renders each one, so the docs cannot drift from the schema.
PRISM_EXAMPLES: dict[str, dict[str, Any]] = {
    "op": {"op": "prism", "id": "P", "origin": "O", "length": 4, "width": 3, "height": 2},
    "isometric_op": {"op": "prism", "id": "P", "origin": "O", "length": 3, "width": 3, "height": 3,
                     "unit_cubes": True, "view": "isometric"},
    "labels_op": {"op": "prism", "id": "P", "origin": "O", "length": 4, "width": 3, "height": 2,
                  "length_label": "4 ft", "width_label": "3 ft", "height_label": "2 ft",
                  "base_area_label": "12 sq ft"},
    "volume": {"check": "volume", "prism": "P", "expected": 24},
    "true_length": {"check": "true_length", "points": ["P_v000", "P_v101"], "expected": 5},
    "draws": {"draws": [{"obj": "P"}]},
    "hide_prism": {"visible": False},
    "no_auto_draw": {"auto_draw_all": False},
}
_EX = {k: json.dumps(v) for k, v in PRISM_EXAMPLES.items()}

_PRISM_OP_DOC = """\
- prism: {op, id, origin, length, width, height, unit_cubes?, vertex_names?, view?, depth_angle?, depth_scale?, side?,
  length_label?, width_label?, height_label?, base_area_label?}
  Rectangular box drawn as a parallel projection. origin = an EXISTING point id (a point op)
  at the front-bottom-left corner. length/width/height: positive numbers (or expressions).
  Public ids it creates: corners {id}_v{abc} (bits = length-max, height-max, width-max;
  {id}_v000 is the origin), or exactly eight vertex_names in that same order (000,001,010,011,
  100,101,110,111) -- named corners get point labels; edges {id}_e_{abc}_{abc} (smaller bit string
  first, e.g. P_e_000_100); faces {id}_front/_back/_left/_right/_top/_bottom (bottom = base).
  A segment, label_segment or check between two corners of ONE edge reuses that edge.
  Example: """ + _EX["op"]

_PRISM_CHECKS_DOC = """\
  """ + _EX["volume"] + """  (true volume length x width x height)
  """ + _EX["true_length"] + """  (true 3D length of an
  edge, face diagonal or space diagonal between two corners of one prism; not the drawn length)"""

_PRISM_GUIDANCE_DOC = """\

## prism guidance
- Vocabulary: length runs along the front bottom edge, width along the right bottom edge
  (the depth), height is vertical. side:"right" (default) shows the front, right and top faces;
  side:"left" shows front, left and top. The back, left (right for side:"left") and bottom
  faces and three edges are hidden (drawn dashed).
- Default view is oblique at 45 degrees, depth_scale 1/2. For wireframe-like figures pass
  depth_scale 2/3 (0.67). For unit-cube / isometric-looking figures use view:"isometric"
  (no depth_angle/depth_scale). To count cubes use unit_cubes:true with literal integer
  length/width/height, at most 100 each.
- When the request says "isometric" (isometric view, isometric drawing, isometric look), use view:"isometric"
  on the prism op; do not leave the default oblique view. Never add depth_angle/depth_scale to it.
  Example (isometric unit cube figure): """ + _EX["isometric_op"] + """
- Wireframe look: draw the prism id (auto_draw_all does this, or annotations """ + _EX["draws"] + """).
- Solid-shaded look (non-unit-cube prisms only): fill and draw the three visible FACE ids (P_front, P_right, P_top; P_left
  instead of P_right for side:"left") and either set the prism op """ + _EX["hide_prism"] + """ or annotations """ + _EX["no_auto_draw"] + """.
  Do NOT draw the prism id for a shaded solid: it strokes dashed hidden edges over the fills.
- For unit_cubes prisms, draw the prism id (auto_draw_all does this, or annotations """ + _EX["draws"] + """):
  that draw produces the cube gridlines (and no dashed hidden edges); drawing the faces separately
  shows no gridlines. Fills on the face ids still shade it. The fill-and-draw-the-face-ids advice
  above is for non-unit-cube solid-shaded looks only.
  Colors may be named, "rgb(r,g,b)", "hsv(h,s,v)" or "#rrggbb".
- Dimension labels: set length_label, width_label and height_label on the prism op (base_area_label for
  the base area). Each is used verbatim, so write the number with its unit and keep it short ("6 units",
  "6 ft"). The label lands on the correct visible edge outside the figure for any view and side, even
  when the prism is drawn through its faces. One label per dimension: do not also add label_segment or
  label_free_text for the same dimension. base_area_label sits on the base face: use it with a
  wireframe or shaded-base prism, not a solid-shaded one (its base is hidden). Example: """ + _EX["labels_op"] + """
  The labels are emitted when the solid is drawn: a draw of the solid id, or a draw/fill of one
  of its faces or edges (column top faces for a stack), triggers all of them, so draw the solid once (the prism id itself cannot be filled).
- Manual dimension labels (label_segment on two corners of an edge, e.g. P_v000, P_v100) are only for
  labels the fields cannot express. Put each number on the edge of its own dimension: the bit that
  differs between an edge's two corners says which (first = length, second = height, third = width).
  Use the silhouette edges, the edges on the drawn outline, which depend on `side`: length P_e_000_100 always; side right (default): height P_e_000_010, width
  P_e_100_101; side left: height P_e_100_110, width P_e_000_001. (The other edges of a dimension
  may be hidden or inside the figure, so their labels land badly.) A numeric label that differs
  from the edge's true length gives a warning.
  Words and units go in free-text labels (label_free_text, text or centroid_of:"P"); segment
  labels render in math mode.
- Label what the request states or clearly implies. A figure for a "find the volume" question shows the
  given dimensions, not the answer: add a volume or base_area_label only when the request gives that value
  or asks for it. The examples show the fields; use the ones the request calls for.
- The schematic case: when only a base area and a height are given (no length or width), choose
  plausible dimensions whose product matches (e.g. 10 x 6 for a base area of 60). The base-area label
  is the given value and the volume is what the item asserts; add a volume check for the stated volume.
- Draw and label accept the prism id, face ids and edge ids; fill accepts face ids but not the
  prism id (a typed error: fill the three visible face ids instead)."""

# Every concrete JSON shape the stack guidance shows (built into the text with
# json.dumps; tests/test_recipe_stack.py validates, lowers and renders each).
STACK_EXAMPLES: dict[str, dict[str, Any]] = {
    "op": {"op": "stack", "id": "S", "origin": "O", "heights": [[1, 2], [3, 0]]},
    "isometric_op": {"op": "stack", "id": "S", "origin": "O", "heights": [[2, 1, 3]],
                     "view": "isometric", "top_color": "#e6eefa"},
    "cubes_op": {"op": "stack", "id": "S", "origin": "O", "cubes": [[0, 0, 0], [0, 1, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0]]},
    "count_label_op": {"op": "stack", "id": "S", "origin": "O", "heights": [[1, 2], [3, 0]],
                       "count_label": "6 cubes"},
    "cube_count": {"check": "cube_count", "stack": "S", "expected": 6},
    "column_label": {"kind": "label_free_text", "text": "3", "centroid_of": "S_top_0_1"},
}
_SX = {k: json.dumps(v) for k, v in STACK_EXAMPLES.items()}

_STACK_OP_DOC = """\
- stack: {op, id, origin, heights?, cubes?, view?, depth_angle?, depth_scale?, side?, front_color?, side_color?, top_color?, count_label?}
  Irregular stack of unit cubes (one drawing unit each) drawn as a parallel projection. origin = an
  EXISTING point id (a point op) at the front-bottom-left corner. Give EXACTLY ONE of heights and cubes.
  heights[z][x] = number of cubes in the column at column x (left to right) of row z (rows run front
  to back), non-negative integers. cubes = [[x, y, z], ...] unit cubes (non-negative integers, no duplicates).
  At most 400 cubes and at most 20 cells along any axis. view/depth_angle/depth_scale/side are the prism's.
  front_color, side_color (the visible lateral face) and top_color are optional face colors.
  Public ids it creates: the stack id, and {id}_top_{x}_{z}, the top face of the column at (x, z)
  (no id for a column of height 0). The stack id works in draw and centroid (label) slots;
  fill a column top id (the stack id cannot be filled; set front_color/side_color/top_color on the stack).
  Example: """ + _SX["op"]

_STACK_CHECKS_DOC = """\
  """ + _SX["cube_count"] + """  (total number of cubes in a stack)"""

_STACK_GUIDANCE_DOC = """\

## stack guidance
- Use heights (rows front to back, columns left to right; heights[z][x]) when the item gives column heights
  (a "building plan", a top view with numbers, a list of stack heights).
- Use cubes ([x, y, z] triples) only for shapes a height map cannot express (an overhang such as the arch below: two pillars
  with a bridge cube over the empty cell between them); a cube set that floats gives a warning that it is not a height map.
  Example: """ + _SX["cubes_op"] + """
- A cube triple is [x, y, z]: x along the front (left to right), y = HEIGHT (up; the layer number, 0 is the
  bottom layer), z = DEPTH (front to back, 0 = front row). The arch cube by cube: [0,0,0] and [0,1,0]: left
  pillar, two cubes high; [2,0,0] and [2,1,0]: right pillar; [1,1,0]: the bridge, at height y=1 above the empty
  cell [1,0,0]. Never swap y and z: swapping y and z draws the stack lying flat instead of standing up.
- Never draw individual cubes by hand (no per-cube polygons or segments): one stack op draws them all with
  correct hidden faces. Limit: at most 400 cubes and at most 20 cells along any axis.
- Draw the stack id (auto_draw_all does this). Color faces with front_color/side_color/top_color on the op.
- For isometric requests set view:"isometric" on the stack op (no depth_angle/depth_scale).
  Example: """ + _SX["isometric_op"] + """
- For a stack's total use count_label on the stack op (verbatim text, number with its unit, e.g. "6 cubes"), but
  only when the request states that total or asks for it on the figure: a figure for a "how many cubes" question
  shows the stack, not the count. The label lands above the stack, once, when the stack is drawn (draw it once). Example: """ + _SX["count_label_op"] + """
- Label a column with a free-text label centered on its top face. Example: """ + _SX["column_label"] + """
  A label centered on the stack id itself lands at the middle of the bounding box, which can fall in a notch.
- When the prompt states the number of cubes, assert it: """ + _SX["cube_count"] + """"""

# (anchor line substring, text inserted after the first line containing it)
DSL_SOLIDS_INSERTIONS: list[tuple[str, str]] = [
    ("requires odd N \u2265 5.", _PRISM_OP_DOC + "\n" + _STACK_OP_DOC),
    ("or two circles \u2014 order doesn't matter)", _PRISM_CHECKS_DOC + "\n" + _STACK_CHECKS_DOC),
    ("additional, explicit assertions on top of those.", _PRISM_GUIDANCE_DOC + "\n" + _STACK_GUIDANCE_DOC),
]


def dsl_docs_for(features: "frozenset[str] | set[str] | None" = None) -> str:
    """The DSL reference for the enabled feature groups: ``DSL_DOCS`` unchanged
    (byte-identical) when ``solids`` is off, with the prism operation, its
    checks and the prism guidance inserted when it is on."""
    from ..features import tagged_insertions

    return tagged_insertions("solids", DSL_DOCS, DSL_SOLIDS_INSERTIONS, features or frozenset())
