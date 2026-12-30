"""Tests for the python_full strategy's prompt-assembly."""
from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions
from geometry_diagrams.pydsl.stub import generate_stub


def test_build_python_full_instructions_embeds_live_stub_text():
    """The API reference in the prompt must come from generate_stub() at call
    time, not a stale hand-copied string — a signature/docstring change to
    any pydsl op should update this prompt automatically."""
    instructions = build_python_full_instructions()
    assert generate_stub() in instructions


def test_build_python_full_instructions_states_the_mandatory_draw_rule():
    instructions = build_python_full_instructions()
    assert "draw(obj)" in instructions
    assert "draw_points" in instructions


def test_build_python_full_instructions_states_the_sandbox_constraint():
    instructions = build_python_full_instructions()
    assert "no imports" in instructions


def test_python_full_instructions_document_new_shape_primitives():
    from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions

    text = build_python_full_instructions()
    for name in ("ray(", "ellipse(", "regular_polygon(", "rectangle(", "walk("):
        assert name in text, f"instructions missing mention of {name}"
    assert "polygon() closes the shape automatically" in text


def test_python_full_instructions_document_styling():
    from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions

    text = build_python_full_instructions()
    for name in ("color", "thick", "dashed", "arrow_start", "fill("):
        assert name in text, f"instructions missing mention of {name}"


def test_python_full_instructions_warn_against_shadowing_api_names():
    """A model writing `incircle = incircle(tri)` is a confirmed, reproducible
    sandbox hard-error ("Cannot assign to name ... would erase the existing
    tool!") — the instructions must warn against reusing any API function
    name as a variable name, not just this one example."""
    text = build_python_full_instructions()
    assert "incircle" in text.lower()
    assert "erase the existing tool" in text


def test_python_full_instructions_document_marks_and_fill_holes():
    from geometry_diagrams.strategies.instructions_python_full import build_python_full_instructions

    text = build_python_full_instructions()
    for name in ("mark_equal(", "mark_parallel(", "mark_right_angle(", "holes="):
        assert name in text, f"instructions missing mention of {name}"


def test_python_full_instructions_encourage_assert_usage_after_non_obvious_steps():
    """The 'encouraged' condition the ticket-05 eval comparison measures
    against baseline: a Rules paragraph nudging assert_* usage after a
    construction step whose correctness isn't obvious from the construction
    alone, naming at least one concrete assert_* example."""
    text = build_python_full_instructions()
    assert "isn't obvious from the construction steps" in text
    assert "assert_distinct_points" in text
    assert "raises immediately" in text


def test_build_python_full_instructions_omits_cookbook_section_by_default():
    """Ticket 08's regression requirement: with include_cookbook left at its
    default (False), the prompt must be byte-identical to before this
    ticket — in particular, no '## Cookbook (experimental)' section at all."""
    text = build_python_full_instructions()
    assert "## Cookbook (experimental)" not in text


def test_build_python_full_instructions_omits_cookbook_section_when_explicitly_false():
    text = build_python_full_instructions(include_cookbook=False)
    assert "## Cookbook (experimental)" not in text


def test_build_python_full_instructions_appends_cookbook_section_when_true():
    """Proves the wiring works end-to-end before any real cookbook helper
    exists (ticket 08) — the section header must appear, appended after the
    rest of the prompt."""
    without = build_python_full_instructions(include_cookbook=False)
    with_cookbook = build_python_full_instructions(include_cookbook=True)
    assert "## Cookbook (experimental)" in with_cookbook
    # Additive only: everything from the default prompt must still be present.
    assert without in with_cookbook


def test_cookbook_section_documents_the_three_ticket_09_helpers():
    text = build_python_full_instructions(include_cookbook=True)
    for name in ("def unit_grid(", "def array_of(", "def tick_marks("):
        assert name in text, f"cookbook section missing {name}"


def test_cookbook_section_documents_the_ticket_10_bar_helpers():
    text = build_python_full_instructions(include_cookbook=True)
    for name in ("def bar(", "def bars("):
        assert name in text, f"cookbook section missing {name}"


def test_cookbook_section_documents_the_ticket_11_table_grid_helper():
    text = build_python_full_instructions(include_cookbook=True)
    assert "def table_grid(" in text, "cookbook section missing def table_grid("


def test_cookbook_section_documents_the_ticket_12_oblique_point_helper():
    text = build_python_full_instructions(include_cookbook=True)
    assert "def oblique_point(" in text, "cookbook section missing def oblique_point("


def test_cookbook_section_documents_the_manual_hidden_edge_convention():
    """Ticket 12's acceptance criteria: the prompt must explicitly tell the
    script author that there is no depth/occlusion concept in the IR, so
    THEY must decide which edges to mark dashed=True as hidden."""
    text = build_python_full_instructions(include_cookbook=True)
    assert "depth/occlusion concept" in text
    assert "dashed=True" in text


def test_cookbook_section_documents_the_chart_axes_helper():
    text = build_python_full_instructions(include_cookbook=True)
    assert "def chart_axes(" in text, "cookbook section missing def chart_axes("


def test_cookbook_section_documents_the_chart_axes_true_value_label_convention():
    """chart_axes() maps point PLACEMENT only — the prompt must tell the
    script author to keep label text as the true, unmapped data value."""
    text = build_python_full_instructions(include_cookbook=True)
    assert "PLACEMENT ONLY" in text
    assert "TRUE, unmapped data value" in text


def test_prompt_guides_angle_support_and_point_identity():
    text = build_python_full_instructions()
    assert "Draw both arms" in text and "draw(segment(O, T))" in text
    assert "draw the extension" in text
    assert "assert_coincident_points" in text
