"""Labels with characters the renderer's fonts lack (lowercase Greek, arrows, the angle and congruence
signs) must reach LaTeX as commands, or the glyph silently disappears from the TikZ render."""
from __future__ import annotations

import json
import re
import urllib.request

import pytest

from geometry_diagrams.ir import ir
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.ir.to_tikz import _escape_text_label, _to_latex, ir_to_tikz
from tests.availability import renderer_available


@pytest.mark.parametrize("text, expected", [
    ("θ = 30°", r"\theta{} = 30^\circ"),
    ("π r²", r"\pi{} r²"),
    ("α + β", r"\alpha{} + \beta{}"),
    ("∠ABC", r"\angle{}ABC"),
    ("A → B", r"A \rightarrow{} B"),
    ("Δ ABC ≅ Δ DEF", r"\Delta{} ABC \cong{} \Delta{} DEF"),
    ("√2", r"\sqrt{2}"),
    ("3x + 10", "3x + 10"),
])
def test_math_labels_turn_missing_glyphs_into_commands(text, expected):
    assert _to_latex(text) == expected


def test_a_command_already_written_is_left_alone():
    assert _to_latex(r"\theta + \alpha") == r"\theta + \alpha"


@pytest.mark.parametrize("text, expected", [
    ("θ = 30°", "${\\theta}$ = 30°"),
    ("Δ ABC ≅ Δ DEF", "Δ ABC ${\\cong}$ Δ DEF"),          # uppercase Greek is in the text font
    ("plain text", "plain text"),
    ("50% of $x$", "50% of $x$"),                           # already LaTeX: unchanged
])
def test_plain_text_labels_put_missing_glyphs_in_inline_math(text, expected):
    assert _escape_text_label(text) == expected


def _tikz(texts):
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-1, xmax=12, ymin=-1, ymax=len(texts)),
        define=[ir.PointFixed(id="O", x=0.0, y=0.0)],
        render=[ir.LabelPoint(p="O", text=texts[0])]
        + [ir.LabelFreeText(text=t, at=[5.0, float(i)]) for i, t in enumerate(texts)],
    )
    return ir_to_tikz(d, compile_defs(d))


@pytest.mark.skipif(not renderer_available(), reason="TikZ renderer container not running")
def test_the_container_has_no_missing_character_for_these_labels():
    tikz = _tikz(["θ = 30° and π r²", "α β γ δ ε", "∠ABC → A′", "Δ ABC ≅ Δ DEF", "x² − 1 ≥ 0"])
    request = urllib.request.Request(
        "http://localhost:8001/render", data=json.dumps({"tikz": tikz}).encode(),
        headers={"Content-Type": "application/json"})
    reply = json.loads(urllib.request.urlopen(request, timeout=120).read())
    assert reply.get("ok") is True
    assert not re.findall(r"Missing character: There is no (\S+)", reply.get("log", ""))
