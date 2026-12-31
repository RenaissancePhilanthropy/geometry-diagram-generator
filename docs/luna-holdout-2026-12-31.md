# Luna construction-first holdout · 2026-12-31

**Keep the current default.** The added instruction gained four final passes out of 228, lost two first-attempt passes and cost 24.2% more. The larger improvement in the [seven-prompt pilot](luna-construction-first-2026-12-31.md) did not carry over consistently. [Per-prompt counts and costs](luna-holdout-2026-12-31.csv) include three repeats for each row.

## Design

From the 85-prompt Luna reliability sample, exclude the seven pilot prompts and the two rewritten requests (SSA and three squares). All 76 remaining requests match the prior prompt text. Both arms used the same corrected benchmarks and tolerances at `b27f4f0`. No scores were changed after review.

Run `python_full` with `openai-responses:gpt-6-luna`, low reasoning effort, 8192 max tokens, three attempts per generation, caching enabled, SVG and no model judge. Interleave independent samples, alternating the starting arm by prompt and repeat. Both arms shared six concurrent slots, up from three in the pilot. The only prompt change was the pilot's exact `extra_instructions` text. Each arm ran 228 generations.

## Results

| Measure | Standard | Construction-first |
|---|---:|---:|
| First-attempt passes | 195 (85.5%) | 193 (84.6%) |
| Passes recovered on retry | 18 | 24 |
| Final passes | 213 (93.4%) | 217 (95.2%) |
| Rendered SVGs | 227 | 227 |
| Generations retried | 20 | 25 |
| Total retries | 22 | 31 |
| Attempts reporting GeometricAssertionError | 5 | 13 |
| Final diagrams with recorded checks | 60 | 179 |
| Recorded checks | 174 | 798 |
| Input tokens | 2,134,580 | 2,242,468 |
| Output tokens | 136,339 | 177,166 |
| Estimated cost (USD) | 0.09152194 | 0.11364153 |

Total estimated cost was **$0.20516347** of $0.45. Both arms exhausted their three attempts on Simson line repeat 3, with sandbox timeouts and missing angle arms among the errors. The runs used the same concurrency, but timing can affect these failures.

| Suite | Standard first → final | Construction-first first → final |
|---|---:|---:|
| Stress | 33 → 34 / 36 | 31 → 36 / 36 |
| Generalization | 31 → 34 / 36 | 33 → 35 / 36 |
| Curriculum | 131 → 145 / 156 | 129 → 146 / 156 |

Eight prompts gained final passes, six lost passes and 62 tied. Resampling 76 prompts with replacement, keeping all six generations together per prompt (20,000 draws, Python random seed 11), gives a descriptive 95% interval of −1.8 to +5.7 percentage points around the +1.8-point final difference. The first-attempt difference was −0.9 points with an interval of −7.0 to +4.8. Both intervals include zero.

Pythagorean squares and rectangle rotation each moved from 1/3 to 3/3. The remaining gains and losses cancel in aggregate. The rectangle request calls DC both the bottom edge and the vertical rotation axis, while asking for height AD. The passing diagrams use different axes or vertex orders. Excluding this ambiguous prompt alone reduces the advantage to two passes out of 225.

## Drawing review

I inspected the rendered failures, compared selected passing diagrams and ran label and mark diagnostics across the 454 SVGs. This was a targeted review, not a blind visual score.

- Control Pythagorean repeat 3 marked a 53.13° angle as right. Control orthocenter repeat 1 passed despite three 0° right-angle marks. Five other unequal-length findings across the arms came from SAS similarity, where matching ticks on proportional sides were explicitly requested.
- A count screen on 29 prompts with explicit mark requests flagged four shortfalls. Construction-first rectangle diagonals repeat 3 passed without any of the four requested right-angle squares. Corresponding angles repeat 1 lacked matching parallel arrows. Control convex and concave quadrilaterals repeat 3 drew only one outline. Control circular segment 60° repeat 1 used numeric angle labels in place of arcs. Counts alone cannot verify placement or meaning.
- Label-box diagnostics found five overlaps in control and three in treatment, with no clipping. Some label failures were grading limitations. Construction-first dilation repeats 1 and 2 showed A″ as free text or as part of “A, A″”. The evaluator could not resolve the point. The third omitted the visible A″ label. The construction-first geometric mean diagram in repeat 2 omitted A, B and C.
- On triangular prisms repeat 3, the control passed with a very distracting dot grid. Treatment produced a cleaner drawing but failed for renaming the second prism's vertices.

The next experiment should isolate a shorter instruction to construct dependent points from their parent objects, with checks focused on relationships left unguaranteed. Track first-attempt success, total cost and missing marks. Correct the rotation prompt and review combined point labels before the next comparison.

Local files in `evals/results/luna-holdout-20261231/` include the selection, runner, raw records, SVGs, audit, summary CSV and filterable `index.html`. These generated files are ignored by Git.
