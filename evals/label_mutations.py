"""Run a small, targeted mutation check with python -m evals.label_mutations.

Each worker changes one SVG function in memory. Only a test assertion counts
as detection. Errors, stale replacements and surviving mutations fail the run.
Run from the repository root. No model, server or extra test plugin needed.
"""

from __future__ import annotations

import inspect
from pathlib import Path
import subprocess
import sys

# One exact replacement inside the named function. Keep these representative
# of regressions a placement refactor could introduce.
MUTATIONS = {
    "signed angle guide extent": ("_guide_acute_angle", "2 * abs(dx)", "2 * dx"),
    "guide always ends right": ("_guide_acute_angle", "vx + dx * end", "vx + abs(dx) * end"),
    "angle ignores blocked route": (
        "_guide_acute_angle",
        "if not _leader_clear(route, lp, corridor):",
        "if False:",
    ),
    "guide ignores dots": ("_leader_clear", "for dot in obs.drawn_points", "for dot in ()"),
    "solid angle guide": ("_draw_leader", '"3 2"', '"none"'),
    "guide ends halfway": ("_draw_leader", "fmt_num(ex)", "fmt_num((x + ex) / 2)"),
    "parallel loses explicit fraction": (
        "_separate_parallel_dimension",
        "for t in lp.attach_slots:",
        "for t in (0.5,):",
    ),
    "parallel ignores dots": ("_separate_parallel_dimension", "for dot in obs.drawn_points", "for dot in ()"),
    "parallel ignores vertical edges": (
        "_separate_parallel_dimension",
        "if not parallels",
        "if not ny or not parallels",
    ),
    "point ignores blocked route": ("_guide_close_point", "and _leader_clear(route, lp, external)", ""),
    "vertical edits snap": (
        "_slide_point_label",
        "elif math.isclose(abs(dy)",
        "elif False and math.isclose(abs(dy)",
    ),
    "edits lose direction": ("_slide_point_label", "along + sign * advance", "along + advance"),
}


def _worker(name: str) -> int:
    import pytest
    from geometry_diagrams.ir import to_svg

    if name != "baseline":
        fn, old, new = MUTATIONS[name]
        src = inspect.getsource(getattr(to_svg, fn))
        if src.count(old) != 1:
            raise RuntimeError(f"Update stale mutation for {fn}: {old!r}")
        exec(compile(src.replace(old, new), f"<mutation: {name}>", "exec"), vars(to_svg))

    test_files = [
        Path("tests/test_svg_placement_cases.py").resolve(),
        Path("tests/test_svg_label_metamorphic.py").resolve(),
    ]

    class Check:
        failure = None

        def pytest_runtest_makereport(self, item, call):
            if (
                call.when == "call"
                and call.excinfo
                and call.excinfo.errisinstance(AssertionError)
                and call.excinfo.traceback[-1].path in test_files
            ):
                self.failure = item.nodeid

    check = Check()
    code = pytest.main(["-q", "-x", *map(str, test_files)], plugins=[check])
    if code == pytest.ExitCode.TESTS_FAILED and check.failure:
        print(check.failure)
        return 10
    return int(code)


def main() -> int:
    failed = 0
    for name in ("baseline", *MUTATIONS):
        result = subprocess.run(
            [sys.executable, "-m", "evals.label_mutations", name],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=120,
        )
        if name == "baseline" and not result.returncode:
            print(result.stdout.splitlines()[-1], flush=True)
        elif name != "baseline" and result.returncode == 10:
            print(f"Detected   {name}  {result.stdout.splitlines()[-1]}", flush=True)
        elif not result.returncode:
            print(f"Survived   {name}", flush=True)
            failed += 1
        else:
            print(result.stdout, file=sys.stderr)
            return 2
    print(f"{len(MUTATIONS) - failed}/{len(MUTATIONS)} detected")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(_worker(sys.argv[1]) if len(sys.argv) > 1 else main())
