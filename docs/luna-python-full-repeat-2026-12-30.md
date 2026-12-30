# Luna Python full repeat · 2026-12-30

All 255 runs produced an SVG. The [previous baseline](luna-python-full-baseline-2026-12-30.md) produced 248. Final gate passes fell by two and first-attempt passes fell by 14. A retry recovered most generation errors, but the independent scenario checks run after generation and cannot trigger a retry.

| Suite | First-attempt passes before → after | Final passes before → after | SVGs before → after | Repeat cost (USD) |
|---|---:|---:|---:|---:|
| Stress | 38 → 37 | 38 → 38 | 39 → 39 | 0.010193 |
| Generalization | 29 → 30 | 32 → 35 | 34 → 36 | 0.012303 |
| Curriculum | 152 → 138 | 161 → 156 | 175 → 180 | 0.082208 |
| Total | 219 → 205 | 231 → 229 | 248 → 255 | 0.104704 |

First-attempt pass rate went from 85.9% to 80.4%. Final pass rate went from 90.6% to 89.8%. Of 85 prompts, nine gained passes, 11 lost passes and 65 had the same pass count. Three independent generations per prompt and several simultaneous changes make the two-pass difference inconclusive.

## Generation and checks

- Generation errors fell from 33 of 281 attempts to 27 of 282. More runs needed a retry (19 → 25), but fewer exhausted their attempts (7 → 0). Of 25 retried runs, 22 passed on attempt two and two on attempt three. One rendered on attempt two and failed a gate.
- The 27 errors comprised six missing angle arms, six failed assertions, five indentation errors, four invalid arc endpoints, three failed intersections, two unsupported label calls and one attempt to mark an infinite line parallel. No timeouts or reserved-name failures occurred.
- Post-render failures rose from 17 to 26. New examples include two equilateral triangles with unequal side lengths and two angle bisectors that missed the required direction. The next experiment should compare constructed points and checks of marked relationships against the current prompt, tracking first-attempt and final passes separately.
- Excluding the same three previously flagged prompts (SSA, polygon diagonals, right versus oblique prisms) gives 231/246 before and 227/246 after. One SSA run passed by explicitly changing the impossible radius 5 to 6. The verifier checked circle membership and equal lengths without enforcing the requested radius. Keep the raw scores for reproducibility.

## Targeted visual review

Reviewed the 15 SVGs for the five prompts below. Other passing diagrams were not individually reviewed. Automated checks found three label-box overlaps across two diagrams and no clipped label boxes. Those checks do not measure minimum readable text size.

| Prompt | Final passes before → after | Observations |
|---|---:|---|
| Tangent and secant | 2 → 3 | All three show the secant and radius. Two retries restored missing support for the mark. |
| Simson line | 2 → 3 | All three needed retries and retained all three right-angle marks. Repeats 2 and 3 are crowded near the top vertex. |
| Common external tangent | 2 → 3 | All passed first try. One used `external_tangent_points`. |
| Geometric mean altitude | 1 → 3 | All passed first try. Repeat 2 used `tri.side(A, D)`. Repeat 1 set the equations to `font_size=1.0`, making them practically invisible despite passing. |
| Broken plate | 1 → 1 | All rendered. Repeat 1 omitted the arc. Repeat 2 drew the wrong sweep with parallel chords. Repeat 3 recovered from coincident bisectors. |

Across the repeat, 23 attempt scripts used `assert_coincident_points`. Two orthocenter attempts incorrectly equated the orthocenter with the foot of an altitude. No zero-distance assertion failures recurred.

## Run conditions and artifacts

Revision `c4cb1db`. Identical selection, prompt text for all 85 user requests, seed 20261230, three repeats, concurrency three, `python_full`, `openai-responses:gpt-6-luna`, low reasoning, 8,192 output-token limit, SVG, default features, pre-assert off, no model judge. The generation instructions, DSL and retry context changed together. The unrelated local Meta provider override did not apply.

The runner priced all 255 records, with 2,410,801 input tokens and 154,361 output tokens. Estimated spend was $0.10470446 versus $0.113217 previously, within the $0.50 allocation. The driver was configured to stop scheduling at $0.43 to allow for in-flight calls. No records were skipped.

Local files under `evals/results/luna-reliability-20261230/` include `comparison.html` (38 prompts with a failure or retry in either run), `index.html` (all 255 results), `arms.png`, `targeted.png`, `runs.csv`, `attempts.csv`, the driver, comparison scripts and raw records. Results are gitignored.
