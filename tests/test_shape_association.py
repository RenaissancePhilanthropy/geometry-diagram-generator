"""The offline pilot must pair the same requests and isolate arm instructions."""
import asyncio
from collections import Counter

from evals import shape_association as pilot


def test_paired_generation_and_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUTPUT", tmp_path)
    monkeypatch.setattr(pilot, "register_model_options", lambda *a, **kw: None)
    seen = []

    class Fake:
        async def run(self, *, extra_instructions):
            await asyncio.sleep(0)
            return extra_instructions

    async def scenario(case, name, model, repeat, directory, benchmark, **kwargs):
        await asyncio.sleep(0)
        instructions = await pilot.run._STRATEGY_MAP[name]().run()
        assert instructions == pilot.ARMS[directory.name]
        seen.append((case["id"], repeat, directory.name))
        return dict(scenario_id=case["id"], repeat_index=repeat, cost_usd=.0001,
                    gate_status="pass", svg_path=None, retries=0)

    monkeypatch.setitem(pilot.run._STRATEGY_MAP, "python_full", Fake)
    monkeypatch.setattr(pilot.run, "run_scenario", scenario)
    cases = pilot.selection()
    asyncio.run(pilot.generate(cases, ("refined",)))
    assert len(seen) == 24 and all(arm == "refined" for _, _, arm in seen)
    asyncio.run(pilot.generate(cases))
    asyncio.run(pilot.generate(cases))
    assert pilot.run._STRATEGY_MAP["python_full"] is Fake
    assert len(cases) == 8
    assert Counter(seen) == Counter((case["id"], repeat, arm) for case in cases
                                    for repeat in (1, 2, 3) for arm in ("short", "shape", "refined"))
    pilot.report(cases)
    assert (tmp_path / "index.html").read_text().count("<article>") == 72


def test_guide_is_not_a_second_label(tmp_path):
    svg = tmp_path / "sample.svg"
    svg.write_text("""<svg width="730" height="200" viewBox="0 0 730 200">
        <path data-role="note-leader" data-guide="0"/>
        <text data-role="label-free-text" data-centroid-of="t" data-guide="0">A</text>
        <text data-role="label-free-text">Caption</text>
    </svg>""")
    metrics = pilot.metrics(dict(svg_path=svg, gate_status="pass", retries=1, cost_usd=.001))
    assert (metrics["owners"], metrics["notes"], metrics["guides"], metrics["wide"]) == (1, 2, 1, 0)


def test_named_triangle_owner():
    diagram = dict(define=[dict(kind="triangle", id="t", a="a", b="b", c="c")],
                   render=[dict(kind="label_point", p=p, text=p.upper()) for p in "abc"] +
                          [dict(kind="label_free_text", text="Orchard", centroid_of="t")])
    assert list(pilot.references(dict(diagram_ir=diagram))) == ["Orchard → triangle A B C"]
