# Luna baseline for Python full · 2026-12-30

**231 of 255 runs passed (90.6%).** The 85 prompts each ran three times. Seventy prompts passed all three times. Nine passed twice, three passed once, and three never passed. Scores below use the original deterministic gates. A passing score can still hide visual problems.

| Suite | Prompts | First attempt | Final | SVGs | Estimated USD |
|---|---:|---:|---:|---:|---:|
| Stress | 13 | 38/39 | 38/39 | 39 | 0.0116 |
| Generalization | 12 | 29/36 | 32/36 | 34 | 0.0137 |
| Geometry curriculum sample | 60 | 152/180 | 161/180 | 175 | 0.0879 |
| **Total** | **85** | **219/255** | **231/255** | **248** | **0.1132** |

First attempt means a passing gate with zero retries. Of 19 runs that retried, 12 passed on the second attempt and seven exhausted all three attempts. The other 17 failures rendered successfully but failed independent checks. Those checks run after generation and give the model no opportunity to retry.

## What the failures tell us

- **Review three benchmark cases before comparing models.** All nine runs for these prompts failed. The SSA ambiguity case asks for two intersections where the perpendicular distance from B to the ray is 8 sin(40°) ≈ 5.14, greater than the circle radius of 5. Luna correctly identified the conflict three times. For polygon diagonals and right versus oblique prisms, the prompt reuses vertex names across panels and the verifier reports ambiguous references. The polygon diagrams also have crowded or overlapping text. Keep these results separate when interpreting model quality.
- **Check subsegment usage.** Five attempts tried to use a triangle’s side method with a nonvertex, four on the geometric-mean altitude problem and one on a midsegment problem. A foot D on AB calls for `segment(A, D)`. A useful first experiment is targeted feedback on this error, followed by replay against the saved scripts.
- **Prefer constructed points.** One triangle-proportionality script placed D and E by eye. DE was parallel to BC but both endpoints missed the sides. One cyclic quadrilateral used approximate coordinates off the circle. Another made P and O coincide and only O appeared in the SVG. A parallel-line diagram assigned identical coordinates to C and D.
- **Angle-arm validation caught nine attempts across six runs.** Three runs recovered. Two failures ended on missing arms and one ended on an assertion. The older generalization baseline passed 119/120. Applying just the new arm check to the saved final diagrams flags 13 more, ten Simson lines and three tangent-secant diagrams. The resulting 106/120 (88.3%) is close to this run’s 32/36 (88.9%). This retrospective check does not simulate retries. The repeat count and concurrency also changed.
- **Zero-distance assertions.** Three broken-plate attempts rejected numerical noise at the origin. The replay below separates the comparison issue from the generated assertions.
- **Preserve label identity.** A same-side interior angle diagram used free text for E and F. Both were visible, but the verifier could not resolve them as points.

## Broken-plate investigation

In `geo-m2-t3-l2-gs-broken-plate-chord-1`, the perpendicular bisectors should meet at the circle center. The endpoints were constructed from floating-point angles. Replacing only the failing assertion with a binding for its segment and recompiling the IR gave these distances.

| Repeat | Attempt | Center to intersection | Relative tolerance |
|---:|---:|---:|---:|
| 2 | 2 | 4.83181332e-14 | 0.005 |
| 2 | 3 | 8.44155203e-15 | 0.000001 |
| 3 | 1 | 3.99109042e-15 | 0.005 |

[`DistanceEquals`](../geometry_diagrams/ir/checks.py) originally formatted both values to four decimals. It compares the difference to the larger magnitude multiplied by the tolerance. Against zero, any positive distance has relative error 1. Exact coincidence fails even earlier because [segment compilation](../geometry_diagrams/ir/to_sympy.py) requires different endpoints.

The last two scripts first asserted that these same points were distinct. That check originally scaled by the largest absolute coordinate of the pair. For a displacement of 1e-15 along y, a control at (0, 0) passed distinctness and the same control at (1, 0) failed it. The verdict depended on the choice of origin.

In diagnostic copies, replacing the zero-distance test with `assert_on(center, bisector.line)` for both bisectors and removing the two contradictory distinctness calls made all three scripts pass `verify_geometry_diagram`. The intersection construction remained in place. Original scores are unchanged.

After adding `assert_coincident_points`, all three scripts passed verification with that assertion in place of the zero-distance test, preserving each tolerance and removing the two contradictory calls. Rechecking all 32 stored distinctness assertions across 21 rendered diagrams from the expanded Luna and 10/3/1 baselines found no regressions. These were local replays. Whether Luna chooses the new assertion on its own remains untested.

## Generation reliability follow-up

The 33 failed **attempts** above include intermediate attempts on runs that eventually passed. Each saved script was replayed through the Python sandbox and SVG pipeline. Three ran unchanged. The remaining 30 ran after local edits to the scripts. This exercise checks which constructions the pipeline accepts. It does not measure whether Luna will generate those edits, whether the diagrams pass the independent scenario gates, or whether their layouts are clear.

| Original failure | Attempts | What changed |
|---|---:|---|
| Missing drawn arms | 9 | Three copies drew the radius, five extended a triangle side to a perpendicular foot, and one replaced the center with a different direction point because the chord midpoint was already the center. The prompt now covers radii and extensions. Missing strokes still fail. |
| Triangle subsegments | 5 | All five calls now work. Two scripts rendered unchanged. Three then needed `stack_lines` in free space because `equation_steps` requires its own canvas. |
| Zero-distance checks | 3 | Used the point assertion described above. |
| Unintended distinctness assertions | 3 | Two altitude feet and one intersection were intended to match known points. Used `assert_coincident_points`. Both altitude examples also needed `stack_lines`. |
| Tangency assertions | 3 | Used `A, B = external_tangent_points(c1, c2)` for the contact points. The side is left or right looking from the first center toward the second. |
| No intersection | 3 | Both pairs of parallel chords produced coincident bisectors. The compiler now explains why there is no unique crossing. The edited copies changed a chord endpoint. One also had contradictory assertions. The third case used a secant that missed the circle. |
| Angle labels | 2 | The validator now accepts the original script whose direction point lay beyond a visible segment. The other script needed points on the actual transversal. |
| Parallelism | 1 | Two named points had identical coordinates. Correcting the chord endpoint restored parallelism. |
| Degenerate polygon | 1 | Moved a collinear corner. The error now gives the corner index and coordinates of the offending triple. |
| Undefined name, indentation, duplicate canvas | 3 | Restored a triangle assignment swallowed by a comment, fixed indentation and tangent contacts, or used `stack_lines`, respectively. |

On a retry, the generator now receives the most recent failed script when it fits within 8,192 characters, alongside the error and any warnings. Longer scripts are omitted in full. This increases retry input tokens and leaves first attempts unaffected by the retry context. The first-attempt prompt also changed independently through the API reference and construction advice.

The local review gallery at `evals/results/luna-expanded-20261230/reliability/index.html` pairs each original failure with the replay SVG, script and diff. No model calls were made. Baseline scores remain unchanged.

## Visual review

Reviewed all 17 rendered failures and the passing SVG flagged for overlapping label boxes. Five label-box intersections appeared across four SVGs, with none outside their viewBox. The passing exterior-angle example (repeat 3 of `geo-m2-t2-l6-a64-exterior-angle-secant-tangent-1`) also has extended lines running through adjacent circles. A panel-aware visual check would catch an issue the current gates miss. The remaining passing SVGs did not receive individual visual review.

## Run conditions

- Revision `e41b836` including reserved-name repair and angle-arm validation. An existing uncommitted Meta-specific provider override did not apply to Luna.
- `openai-responses:gpt-6-luna`, low reasoning, 8,192 maximum output tokens per call. Default `python_full` generation prompt, SVG renderer, default features, pre-assert off, up to three attempts, three concurrent runs. No model judge. Zero recorded timeouts or reserved-name assignment errors in 281 attempts. The runner saves repaired scripts on sandbox success, so the number of silent renames is unknown.
- All stress and generalization cases. Curriculum cases sampled proportionally by module and difficulty tier with at least one from each of the twelve groups, Python 3.11 random seed 20261230. The list below fixes the exact selection.
- Runner estimates include cached input. All 255 records were priced. Recorded usage was 2,303,298 input and 173,555 output tokens. At [standard Luna rates](https://developers.openai.com/api/docs/models/gpt-6-luna) the same uncached tokens would cost $0.3171. The authorized budget was $0.50.
- Local artifacts under `evals/results/luna-expanded-20261230/` include `index.html`, `runs.csv`, `attempts.csv`, `selection.json`, the driver, raw JSONL and SVGs. Git excludes the results directory.

## Exact sample and repeat outcomes

P means first-attempt pass, R means pass after a retry, G means rendered but failed a gate, and F means generation exhausted its attempts. Each string follows repeat order 1–3.

### [stress](../evals/scenarios_stress.yaml)

| Scenario | Outcomes |
|---|---|
| `right-triangle` | PPP |
| `midpoint` | PPP |
| `equilateral-triangle` | PPP |
| `isosceles-triangle` | PPP |
| `square` | PPP |
| `perpendicular-bisector` | PPP |
| `median` | PPP |
| `exterior-angle` | PPP |
| `triangle-proportionality` | PPG |
| `pythagorean-theorem` | PPP |
| `cyclic-quadrilateral` | PPP |
| `euler-line` | PPP |
| `napoleon-theorem` | PPP |

### [generalization](../evals/scenarios_generalization.yaml)

| Scenario | Outcomes |
|---|---|
| `tangent-incircle-foot` | PPP |
| `altitude-circumcircle` | PPP |
| `cyclic-quadrilateral-diagonals` | GPG |
| `isosceles-trapezoid-circle` | PPP |
| `angle-in-semicircle` | PPP |
| `rhombus-diagonals` | PPP |
| `medial-triangle` | PPP |
| `chord-diameter-perpendicular` | PPP |
| `tangent-secant-external` | RPF |
| `kite-diagonals` | PPP |
| `varignon-parallelogram` | PPP |
| `simson-line` | RRF |

### [geometry_curriculum](../evals/scenarios_geometry_curriculum.yaml)

| Scenario | Outcomes |
|---|---|
| `geo-m1-t4-l1-hexagon-symmetry-1` | PPP |
| `geo-m1-t1-l1-tt-labeled-diagram-1` | PPP |
| `geo-m1-t3-l3-gs-perpendicular-bisector-RB-1` | PPP |
| `geo-m1-t3-l3-act33-angle-bisector-construction-1` | PPP |
| `geo-m1-t4-l2-sss-construction-1` | PPP |
| `geo-m1-t3-l2-gs-trapezoid-sequence-translations-1` | PRP |
| `geo-m1-t3-l1-act12-dilation-vs-translation-1` | PPG |
| `geo-m1-t4-l1-equilateral-triangle-symmetry-1` | RPP |
| `geo-m1-t4-l2-aas-congruence-1` | PPP |
| `geo-m1-t3-l2-act21-sequence-triangle-translations-1` | PPP |
| `geo-m1-t1-l3-a33-three-squares-diagonals-1` | PPP |
| `geo-m1-t3-l4-act43-center-of-rotation-perpendicular-bisectors-1` | PPP |
| `geo-m1-t3-l5-act51-composition-reflection-translation-triangle-1` | PPP |
| `geo-m1-t4-l2-sas-proof-circle-1` | PPP |
| `geo-m1-t4-l2-ssa-ambiguity-1` | GGG |
| `geo-m2-t2-l3-a32-polygon-diagonals-1` | GGG |
| `geo-m2-t2-l2-a22-same-side-interior-1` | PPG |
| `geo-m2-t3-l2-a1-tangent-circles-external-tangent-1` | RFP |
| `geo-m2-t2-l6-a62-inscribed-quadrilateral-1` | PPP |
| `geo-m2-t1-l4-a3-triangle-midsegment-1` | PPR |
| `geo-m2-t2-l2-a21-corresponding-angles-algebraic-1` | RGR |
| `geo-m2-t3-l1-a1-hl-proof-triangles-1` | PPP |
| `geo-m2-t2-l3-a31-exterior-angle-theorem-1` | PPP |
| `geo-m2-t3-l3-a2-rectangle-congruent-diagonals-1` | PPP |
| `geo-m2-t2-l1-a14-vertical-angle-theorem-proof-1` | PPP |
| `geo-m2-t2-l6-a62-inscribed-right-triangle-1` | PPP |
| `geo-m2-t3-l3-a4-proving-rhombus-from-diagonals-1` | PPP |
| `geo-m2-t3-l2-a3-congruent-chord-arc-theorem-1` | PPP |
| `geo-m2-t3-l3-a4-proving-parallelogram-from-sides-1` | PPP |
| `geo-m2-t3-l2-gs-broken-plate-chord-1` | PFF |
| `geo-m2-t1-l3-a3-inscribed-square-perpendicular-diameters-1` | PPP |
| `geo-m2-t1-l1-a2-parallel-lines-circle-2` | RGP |
| `geo-m2-t1-l1-a2-vertical-angles-circle-1` | PPP |
| `geo-m2-t1-l2-a0-convex-concave-diagonals-1` | PPR |
| `geo-m2-t2-l1-a11-segment-collinear-1` | PPP |
| `geo-m2-t2-l1-a12-right-angle-congruence-1` | PPP |
| `geo-m2-t1-l5-a0-concurrent-lines-circle-1` | PPP |
| `geo-m2-t2-l1-tt-central-vertical-angles-circle-1` | PPP |
| `geo-m2-t1-l5-a1-circumcenter-acute-triangle-1` | PPP |
| `geo-m2-t2-l6-a64-exterior-angle-secant-tangent-1` | PPP |
| `geo-m2-t1-l5-a4-orthocenter-acute-triangle-1` | PPP |
| `geo-m3-t1-l1-act14-similar-triangles-corresponding-parts-1` | PPP |
| `geo-m3-t1-l2-act23-sas-similarity-included-angle-1` | PPP |
| `geo-m3-t1-l4-act41-geometric-mean-altitude-theorem-1` | FFR |
| `geo-m3-t1-l6-act62-directed-segment-partition-coordinate-1` | PPP |
| `geo-m3-t1-l6-act63-partition-triangle-proportionality-coordinate-1` | PPP |
| `geo-m3-t1-l3-act33-angle-bisector-application-1` | PPP |
| `geo-m4-t1-l2-act21-circle-similarity-dilation-1` | PPP |
| `geo-m4-t1-l1-act12-two-secants-external-1` | PPP |
| `geo-m4-t1-l3-act32-segment-area-90deg-1` | PPP |
| `geo-m4-t2-l1-gs-rectangle-rotation-1` | PPP |
| `geo-m4-t2-l1-a11-rotation-solids-1` | PPP |
| `geo-m4-t1-l3-act32-segment-area-60deg-1` | PPP |
| `geo-m4-t2-l1-a12-stacking-shapes-1` | PPP |
| `geo-m4-t2-l1-a13-right-oblique-prisms-1` | GGG |
| `geo-m4-t1-l3-gs-sectors-parallelogram-1` | PPP |
| `geo-m4-t1-l1-gs-intersecting-chords-1` | PPP |
| `geo-m4-t1-l4-act41-circles-on-coordinate-plane-1` | PGP |
| `geo-m4-t1-l2-talktalk-ferris-wheel-1` | PPP |
| `geo-m4-t2-l3-a34-composite-solids-1` | PPP |
