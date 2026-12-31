# Luna geometry investigation · 2026-12-31

The repeat produced more SVGs, but seven additional runs had incorrect geometry, and another six had drawing or labeling issues. All 21 repeat failures came from the first generated script. Each passed generation and exited the retry loop before the independent scenario checks ran. Consequently, giving the model the prior script on retry could not help these 21 cases.

## Comparison

I compared the [expanded baseline](luna-python-full-baseline-2026-12-30.md) and [repeat](luna-python-full-repeat-2026-12-30.md) on the 84 unchanged requests, three generations each. I used the [corrected panel checks](scenario-data-review.md#december-2026-corrections-and-local-regrade), excluded the old SSA request and retained the original rendered label checks. Each failed run appears in one row, classified by the primary issue.

| Outcome | Before | Repeat |
|---|---:|---:|
| Passed first try | 225 | 208 |
| Passed after retry | 12 | 23 |
| Exhausted generation attempts | 7 | 0 |
| Incorrect point positions, lengths or angles | 3 | 10 |
| Plate arc missing or wrong sweep | 0 | 2 |
| Hidden chevrons or incorrect angle placement | 1 | 2 |
| Labels missing, unresolved or ambiguous | 4 | 5 |
| Prism panels with incorrect labels or no hidden edges | 0 | 2 |
| **Total passed** | **237/252** | **231/252** |

Seven prompts gained passes, twelve lost passes and 65 were unchanged. The difference is −2.4 percentage points. A descriptive paired bootstrap over prompts (84 prompts sampled with replacement per draw, all three repeats retained, Python random seed 11, 20,000 draws) gives a 95% interval of roughly −6.7 to +2.0 points. Several changes shipped together. These samples do not establish that the changes caused a regression.

## Ten construction failures in the repeat

Nine scripts stored no geometric checks. Equilateral repeat 3 checked that the medians met at O, which is true for any triangle with the correct centroid. Neither its ticks nor the other scripts' angle marks enforce the underlying relationships.

I added the relevant assertions to local copies, ran the Python sandbox and SVG pipeline, then reran each with the construction corrected and the assertions retained. **Nine original scripts failed the added assertions at default tolerance. All ten corrected copies rendered and passed their compiled properties and structural checks.** These were manual diagnostics, with no model calls or changes to recorded scores.

| Scenario and repeat | Measured issue | Diagnostic correction |
|---|---|---|
| Equilateral triangle symmetry 2, 3 | Sides 4.1183, 4.1183, 4. Height 3.6. | Use height 2√3 and derive the midpoints and centroid consistently. Check all three lengths. |
| Parallel lines in circle 1, 3 | C coincided with E, producing directions 30° apart. In repeat 3, C was 6.1966 from the center of a radius-5 circle. | Set C with `point_on`, construct the parallel diameter with `parallel_through` and intersect it with the circle. Check incidence and parallelism. |
| Inscribed quadrilateral 2 | All corners were about 3.245 from the center of a radius-3.5 circle. | Derive the radius from the corners. Check all four points on the circle. |
| Congruent chords 3 | Chords 4 and 3.3809 subtended 60° and 50° despite matching ticks and angle groups. | Rotate C by the first chord's sweep to construct D. Check both lengths and angles. |
| Angle bisector application 1, 3 | Marked halves measured 48.19°/24.09° and 47.49°/32.53°. Repeat 3 constructed a bisector but drew an unrelated segment to a guessed W. | Use XZ = 15 from the given ratio, construct Y by intersecting circles of radii 8 and 12, and intersect the actual bisector with XZ. Verify the givens and both angles. |
| Two external secants 3 | C missed line PD by 3.3425 units. | Use a shared direction for PC and PD at distances 3 and 12. Construct a circle through all four intersections. Check incidence and lengths. |
| Triangle proportionality 2 | DE was parallel to BC but each endpoint missed its side by 0.0239. | Use the same affine fraction 0.4 on AB and AC. Check both incidences and parallelism. |

### What the checks miss

- The proportionality case survives default `assert_on`. [Generation](../geometry_diagrams/ir/checks.py) allows 0.005 times the side length, about 0.0313 here. The [scenario check](../evals/check_types.py) uses 0.005 construction units. Both wrong points failed with `tol=1e-6`. For points constructed to lie on a side, a tight local tolerance is appropriate.
- A separate verifier issue surfaced. `point_on_segment` shares the infinite-line evaluator. It accepted (2, 0) on the segment (0, 0)–(1, 0). A scan of 189 passing segment assertions found no distance-sum excess above 0.01 units. This does not account for the observed drop.
- A full IR-only regrade gave 239 and 230 passes. It credited missing P and A″ labels in the earlier SVGs and missed the repeat's visible brace label h. [Regrade](../evals/regrade.py) reads authored label operations, whereas the live runner reads SVG label text. The comparison above preserves the live verdicts on unchanged checks.
- The three-squares prompt asks for 90° but its three adjacent wedges sum to arctan(3) ≈ 71.565°. The benchmark checks neither this sum nor actual stroke coverage. This prompt remains in both scores.

## Which safeguards would help?

I replayed the existing checks against each rendered IR's straight equality and parallel groups, right-angle marks and repeated explicit angle groups of the same sweep type. The repeat had 63 diagrams with straight equality groups, 20 with parallel groups, 67 with right-angle marks and 44 with repeated angle groups. These sets overlap.

- Mark checks would flag **six of the ten** construction failures. They would also flag an otherwise passing orthocenter diagram (repeat 2) whose three right-angle marks each measure 0°. The angle audit already warned about all three.
- A blanket equality rule would also flag all three SAS similarity diagrams in each run. The prompt asks for matching ticks on sides in a 1:2 ratio. Two earlier inscribed quadrilaterals use matching arcs for supplementary angles as requested. Explicit `mark_proportional` can express the first intent. Matching arc counts alone do not imply equality.
- Recorded equal-length checks fell from 19 diagrams to 6, parallel checks from 12 to 5 and distance checks from 5 to 0. Coincidence checks rose from 0 to 19. Any geometric check appeared in 57/245 earlier renders and 54/252 repeat renders. These observations motivate an experiment on which facts are checked.

## Recommended next experiment

Hold the model, retry policy and benchmark fixed. Compare the current prompt with this additional instruction on the seven affected prompts, then validate on the unchanged suite. Track first-attempt geometry failures, recovery, final gates and any dropped markings or labels. Keep the scenario predicates independent of generation.

> Construct dependent points from the objects they must lie on. Use the same construction for drawing and checking. Before drawing, verify each requested relationship that your construction does not guarantee. For equal ticks check lengths, for a bisector check both angles, and for a parallel cut check that each endpoint lies on its side as well as checking parallelism. For proportional or supplementary pairs verify the requested ratio or sum. Keep all requested labels and marks when correcting a failure.
