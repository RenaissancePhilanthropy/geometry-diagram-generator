"""The review highlights displaced notes even when their final boxes are clear."""
from xml.etree import ElementTree as ET

from evals.display_review import _findings, _overlay
from geometry_diagrams.ir.to_svg import _LabelObstacles, _LabelPlacement


def note(x, y, text="note"):
    return _LabelPlacement(x, y, text, "black", "middle", width_est=10, free_origin=(x, y))


def audit(*labels):
    return list(_findings(_LabelObstacles([(50, 0, 50, 100)], [], [], [], labels)))


def test_wrong_region_without_collisions_and_linked_exception():
    label = note(80, 30, "A & B")
    label.free_origin = (20, 30)
    findings = audit(label)
    assert findings[0]["reasons"] == ["crossed boundary"]
    overlay = ET.fromstring(_overlay('<svg viewBox="0 0 100 100"/>', findings))
    assert overlay.find(".//circle").get("cx") == "20"
    assert overlay.find(".//title").text.startswith("A & B")
    label.leader = (20, 30, 75, 30)
    assert not audit(label)


def test_distinguish_strokes_overlaps_and_padding():
    assert not audit(note(20, 30))
    assert audit(note(50, 30))[0]["reasons"] == ["stroke through text box"]
    assert audit(note(50, 108))[0]["reasons"] == ["tight clearance"]
    assert [item["reasons"] for item in audit(note(20, 30), note(21, 30))] == [
        ["label overlap"], ["label overlap"]]
