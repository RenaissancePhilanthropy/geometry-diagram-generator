# Construction-first instructions for Luna · 2026-12-31

On seven prompts selected for earlier construction failures, the added instruction raised first-attempt passes from 9 to 17 and final passes from 14 to 21. The seven additional passes came from three triangle prompts. All 42 runs rendered SVGs. **Keep the default unchanged until testing on unselected prompts.** The sample is small and enriched for cases the instruction addresses.

## Design

At `5d6298b`, run each prompt three times per arm with `python_full`, `openai-responses:gpt-6-luna`, low reasoning effort, 8192 max tokens, SVG, default three-attempt limit, concurrency 3, caching enabled and no judge. Interleave control and treatment, alternating which starts first. Each generation is independent. Both arms use the corrected incidence tolerances. The control uses the standard system prompt. Treatment appends the following via `extra_instructions`, taken from the [investigation](luna-geometry-investigation-2026-12-31.md).

> Construct dependent points from the objects they must lie on. Use the same construction for drawing and checking. Before drawing, verify each requested relationship that your construction does not guarantee. For equal ticks check lengths, for a bisector check both angles, and for a parallel cut check that each endpoint lies on its side as well as checking parallelism. For proportional or supplementary pairs verify the requested ratio or sum. Keep all requested labels and marks when correcting a failure.

## Results

Each cell shows first-attempt passes → final passes out of three.

| Prompt | Control | Construction-first |
|---|---:|---:|
| Equilateral triangle symmetry | 1 → 1 | 3 → 3 |
| Parallel lines in a circle | 1 → 3 | 0 → 3 |
| Inscribed quadrilateral | 2 → 3 | 3 → 3 |
| Congruent chords | 3 → 3 | 3 → 3 |
| Angle bisector application | 0 → 1 | 3 → 3 |
| Two external secants | 2 → 3 | 2 → 3 |
| Triangle proportionality | 0 → 0 | 3 → 3 |
| **Total** | **9 → 14** | **17 → 21** |

| Metric | Control | Construction-first |
|---|---:|---:|
| Final diagrams with recorded geometry checks | 5 | 21 |
| Recorded checks | 15 | 107 |
| Retries | 5 | 4 |
| Input tokens | 222,946 | 216,989 |
| Output tokens | 15,773 | 19,077 |
| Estimated USD | 0.01116311 | 0.01276310 |

The experiment cost an estimated **$0.02392621**. Treatment cost 14.3% more. Three treatment retries followed a failed assertion (two angle comparisons and one circle incidence), and one followed a missing angle arm. The three improved prompts passed first try throughout treatment, so retry recovery alone cannot explain the gain. The experiment combines construction guidance with verification and cannot separate their effects.

## Drawing review

I reviewed all 42 SVGs and checked selected measurements against the compiled figures. Automatic label checks reported no overlap or clipping. Passing the gate still leaves some instructional issues.

- In parallel lines, controls 1 and 2 marked 30°/150° and 45°/135° as equal. All six treatment pairs had matching measures. Treatment 2 reused the same wedge at A for both pairs, making the markings hard to distinguish. All three treatment runs needed a retry.
- Congruent chords treatment 1 and 2 used one tick for both chords and radii, implying additional equalities. The lengths were 4.589 vs 4 and 3.857 vs 3. Control 2 did this too. Treatment 3 labeled the central angles without matching arcs.
- The three treatment bisectors had the requested lengths 8, 12 and 6, equal halves near 47.54°, the proportion and an unknown on WZ. Each treatment secant figure had lengths 4, 9, 3 and 12 and all four intersections on the circle. Control 2 labeled internal lengths 5 and 9 in place of the requested totals 9 and 12.
- The inscribed quadrilaterals in treatment were squares or nearly rectangular. They satisfy the opposite-angle property but illustrate less of its generality.

Local artifacts are in `evals/results/luna-construction-20261231/`. Open `index.html` for side-by-side SVGs, attempts and warnings. The directory also contains `run_pair.py`, `records.jsonl` and `report.py`. These generated artifacts are ignored by Git.

For a broader comparison, hold out the seven targeted prompts and both rewritten prompts from the 85-prompt selection. That leaves 76 prompts × 3 repeats × 2 arms. Using the previous repeat's average cost and this pilot's relative premium gives roughly **$0.20**. At the pilot's higher average cost the estimate is **$0.26**. Check marking accuracy and omitted labels alongside geometry and retry rates.
