"""Python fluent API surface for the geometry construction pipeline (Phase 1a).

Re-exports handles and op functions so callers (and the stub generator) have
one place to introspect the public surface.
"""
from geometry_diagrams.pydsl.api import altitude, angle, angle_bisector, arc, canvas, centroid, circle, circumcircle, dilate_point, distance, draw, draw_brace, draw_points, ellipse, equation_steps, external_tangent_points, fill, foot_of_perpendicular, incircle, intersection, label_in_polygon, label_text, line_through, mark_angle, mark_equal, mark_parallel, mark_proportional, mark_right_angle, median, parallel_through, perpendicular_bisector, perpendicular_through, point, point_on, point_on_arc_between, polygon, polyline, prism, ray, rectangle, reflect_point, regular_polygon, regular_sectors, rotate_point, sector, segment, stack, stack_lines, tangent_circle, tangent_line, triangle, walk
from geometry_diagrams.pydsl.asserts import assert_angle_equal, assert_angle_value, assert_ccw, assert_centroid, assert_circles_tangent, assert_collinear, assert_congruent_arcs, assert_congruent_triangles, assert_convex, assert_distance, assert_distinct_objects, assert_coincident_points, assert_distinct_points, assert_equal_length, assert_equal_radius, assert_in_canvas, assert_labels_in_canvas, assert_min_distance, assert_not_collinear, assert_not_on, assert_not_parallel, assert_on, assert_opposite_side, assert_parallel, assert_perpendicular, assert_radius, assert_ratio_equal, assert_right_angle, assert_same_side, assert_similar_triangles, assert_tangent, assert_true_length, assert_volume, assert_cube_count
from geometry_diagrams.pydsl.handles import AngleRef, Altitude, Arc, Circle, Ellipse, Line, Median, PerpendicularBisectorLine, Point, Polygon, Polyline, Prism, Ray, Sector, Segment, Stack, Triangle
from geometry_diagrams.pydsl.cookbook import array_of, bar, bars, chart_axes, oblique_point, table_grid, tick_marks, unit_grid

__all__ = [
    "point",
    "line_through",
    "ray",
    "triangle",
    "polygon",
    "polyline",
    "regular_polygon",
    "regular_sectors",
    "rectangle",
    "segment",
    "distance",
    "external_tangent_points",
    "tangent_line",
    "tangent_circle",
    "circumcircle",
    "incircle",
    "circle",
    "ellipse",
    "arc",
    "sector",
    "intersection",
    "median",
    "altitude",
    "angle_bisector",
    "centroid",
    "foot_of_perpendicular",
    "parallel_through",
    "perpendicular_bisector",
    "perpendicular_through",
    "canvas",
    "angle",
    "mark_angle",
    "mark_equal",
    "mark_parallel",
    "mark_proportional",
    "mark_right_angle",
    "draw",
    "draw_brace",
    "draw_points",
    "fill",
    "label_text",
    "label_in_polygon",
    "equation_steps",
    "stack_lines",
    "point_on",
    "point_on_arc_between",
    "rotate_point",
    "reflect_point",
    "dilate_point",
    "walk",
    "Point",
    "Line",
    "Ray",
    "Segment",
    "Triangle",
    "Polygon",
    "Polyline",
    "Circle",
    "Ellipse",
    "Arc",
    "Sector",
    "Median",
    "PerpendicularBisectorLine",
    "Altitude",
    "AngleRef",
    "assert_coincident_points",
    "assert_distinct_points",
    "assert_distinct_objects",
    "assert_not_collinear",
    "assert_collinear",
    "assert_on",
    "assert_not_on",
    "assert_parallel",
    "assert_not_parallel",
    "assert_perpendicular",
    "assert_right_angle",
    "assert_angle_equal",
    "assert_equal_length",
    "assert_distance",
    "assert_ratio_equal",
    "assert_similar_triangles",
    "assert_tangent",
    "assert_opposite_side",
    "assert_same_side",
    "assert_centroid",
    "assert_convex",
    "assert_ccw",
    "assert_min_distance",
    "assert_congruent_triangles",
    "assert_equal_radius",
    "assert_radius",
    "assert_congruent_arcs",
    "assert_angle_value",
    "assert_circles_tangent",
    "assert_in_canvas",
    "assert_labels_in_canvas",
]

# Experimental diagram cookbook (diagram-kinds-poc): names of helper
# functions from geometry_diagrams.pydsl.cookbook, gated behind
# PythonFullStrategy.run()'s experimental_diagram_cookbook flag /
# sandbox.run_script()'s enable_cookbook flag. Deliberately kept OUT of
# __all__ above — these must never reach a sandboxed script unless the
# caller opts in (see cookbook.py's own docstring).
#
# Each name here must ALSO be importable as an attribute of this package
# (see the `from geometry_diagrams.pydsl.cookbook import ...` line above) —
# _sandbox_child.py's _build_tool_names does getattr(pydsl_module, name) for
# each of these, so a name added here without a matching import above
# raises AttributeError the moment enable_cookbook=True.
# Names added to the sandboxed scripting namespace only when their feature
# group (geometry_diagrams/features.py) is enabled. Empty groups are
# registered here so the surface tickets just append names; like
# COOKBOOK_NAMES, each name must be an attribute of this package.
GROUPED_NAMES: dict[str, list[str]] = {
    "solids": ["prism", "Prism", "assert_volume", "assert_true_length", "stack", "Stack", "assert_cube_count"],
}

COOKBOOK_NAMES: list[str] = [
    "unit_grid", "array_of", "tick_marks", "bar", "bars", "table_grid", "oblique_point", "chart_axes",
]
