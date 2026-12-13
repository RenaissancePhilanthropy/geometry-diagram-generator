"""dispatch_query / query_geometry_diagram answer a python_full figure by script variable name."""
import json

from geometry_diagrams.facade import query_geometry_diagram
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.pydsl.api import canvas, circle, point, triangle
from geometry_diagrams.pydsl.builder import get_builder, new_builder_context
from geometry_diagrams.strategies.structured import dispatch_query


def _figure():
    with new_builder_context():
        canvas(x_range=(-5, 5), y_range=(-5, 5), aspect=1.0)
        ctr = point(0, 0)
        circ = circle(ctr, 4.0)
        a, b, c = point(-4, 0), point(0, 4), point(0, -4)
        tri = triangle(a, b, c)
        ir = get_builder().build()
    ids = {"ctr": ctr.id, "circ": circ.id, "a_pt": a.id, "b_pt": b.id, "c_pt": c.id, "tri": tri.id}
    return ir, ids


def test_list_objects_empty_without_variable_ids():
    ir, _ = _figure()
    assert json.loads(dispatch_query(compile_defs(ir), "list_objects", {})) == {}


def test_list_objects_and_angle_by_variable_name():
    ir, ids = _figure()
    sym = compile_defs(ir)
    listed = json.loads(dispatch_query(sym, "list_objects", {}, variable_ids=ids))
    assert listed["a_pt"] == "Point" and listed["circ"] == "Circle" and listed["tri"] == "Triangle"
    ang = json.loads(dispatch_query(
        sym, "angle", {"vertex": "a_pt", "a": "b_pt", "b": "c_pt"}, variable_ids=ids))
    assert abs(ang["angle_degrees"] - 90.0) < 1e-6


def test_facade_list_objects_includes_variable_names():
    ir, ids = _figure()
    out = json.loads(query_geometry_diagram(
        None, "list_objects", diagram_ir=ir.model_dump(mode="json"), variable_ids=ids))
    assert out["ctr"] == "Point"
