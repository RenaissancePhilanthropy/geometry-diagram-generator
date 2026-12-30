"""Static repair only changes data references bound by an unambiguous assignment."""
import pytest

from geometry_diagrams.pydsl.reserved_names import rename_reserved_names


def test_preserves_tools_source_and_existing_names():
    script = (
        'before = tan(0)\r\n'
        'tan = tangent_line(circ, at=T)  # tan\r\n'
        'tan_obj = math.tan(0)\r\n'
        'tan.label("α tan"); draw(tan, color="tan")\r\n'
        'after = tan(1) + math.tan(2)\r\n'
    )
    expected = (
        'before = tan(0)\r\n'
        'tan_obj_ = tangent_line(circ, at=T)  # tan\r\n'
        'tan_obj = math.tan(0)\r\n'
        'tan_obj_.label("α tan"); draw(tan_obj_, color="tan")\r\n'
        'after = tan(1) + math.tan(2)\r\n'
    )
    assert rename_reserved_names(script, {"tan"}) == expected
    assert rename_reserved_names(expected, {"tan"}) == expected


def test_multiple_bindings_preserve_constructor_and_keyword_names():
    script = "circle = circle(O, 2); tan = tangent_line(circle=circle, at=T)\ndraw(tan)"
    assert rename_reserved_names(script, {"circle", "tan"}) == (
        "circle_obj = circle(O, 2); tan_obj = tangent_line(circle=circle_obj, at=T)\ndraw(tan_obj)"
    )


@pytest.mark.parametrize("script", [
    "tan = point(0, 0)\ntan = point(1, 1)",
    "if True:\n    tan = 2",
    "tan = 1\nvalues = [tan for tan in items]",
    "tan = 1\nf = lambda tan: tan",
    "tan = 1\ndef f():\n    return tan",
    "tan, x = pair",
    "tan = (",
    "tan = 1\ndel tan",
    "local = math.tan(0)",
])
def test_leave_ambiguous_or_unrelated_scripts_alone(script):
    assert rename_reserved_names(script, {"tan"}) == script
