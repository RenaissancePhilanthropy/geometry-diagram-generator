# Mark correctness on the Luna holdout and short-prompt runs

Of 682 rendered drawings, 407 carried marks. Five drawings made incorrect
geometric claims and nine more used identical symbols for incompatible
groups. That is 14/407 marked drawings (3.4%). Ten of those 14 passed the
original benchmark, including all nine symbol conflicts. The sample
contains repeated requests across three prompt arms. These proportions
describe saved outputs, not independent estimates of deployment risk.

## Five incorrect drawings

| Case | What the marks say | What the geometry shows | Original gate |
| --- | --- | --- | --- |
| 112 | Three altitude feet have right-angle squares | ADH, BEH and CFH are all 0°. Each mark uses two rays along the altitude. Use one ray along the opposite side. | Pass, three warnings |
| 320 | Angle C is right | C is 53.13°. The right angle is at A. | Fail |
| 506 | Both marked angles are right | Both are 116.57°. The congruence arcs are correct. | Fail |
| 559 | Two tick pairs match the provided segments | AC measures 4.23 versus 5 and BC measures 2.98 versus 4. AB correctly measures 7. | Fail |
| 662 | Opposite arcs of the circle are congruent | Sweeps are 90° versus 120° and 90° versus 60°. BD misses the center. | Fail |

None of those prompts called for an intentionally inaccurate sketch.
The existing angle audit warned about all six incorrect squares. The
benchmark caught four of the five drawings through scenario checks.
Cases 559 and 662 had no pipeline warnings.

## Nine symbol conflicts

* Cases 87, 237, 239, 388, 389, 498 and 573 used the same single tick on
  a rectangle's diagonals and one pair of shorter sides. Case 237 also
  reused one chevron on perpendicular sides. Each individual call marked
  a valid pair.
* Cases 382 and 478 reused one tick for halves of different lengths in
  midpoint constructions. The midpoint placements themselves were valid.

All nine passed without warnings. Prioritize a check on the final tick
and chevron symbols across calls. Preserve explicit user requirements
and prefer assigning distinct counts when the count is unspecified.

## Eighteen contextual flags and three additional clutter examples

* Nine SAS similarity prompts explicitly requested matching ticks on
  corresponding sides of lengths 4 and 8, and 6 and 12. Seven scripts
  used equal-length groups and two used proportional groups. Treat these
  as a notation issue and prefer the proportional API for the intent.
  Both APIs currently give students the same visual cue.
* Nine drawings repeated ungrouped angle arcs to identify three angles
  in the exterior angle theorem or separate circle panels. Their prompts
  did not assert pairwise equality. Do not infer equality solely from
  repeated ungrouped arcs.
* All nine rectangle drawings put ticks and chevrons on the same four
  side midpoints. Seven are already in the symbol conflicts above.
  Cases 85 and 649 have valid groups but overprint both symbols. Case
  674 puts two chevron groups on the same vertical segment. These three
  additional drawings are included in the gallery for clutter review.

## Coverage and reproduction

Run `python -m evals.mark_review` with the two dated result directories
present. It compiles saved geometry and reads the original SVG marks,
without calling a model or rewriting any record. The output directory
`evals/results/luna-short-20261231/mark-review/` contains a self-contained
`index.html`, per-drawing `marks.jsonl` and reviewed `findings.jsonl`.
Case numbers index the holdout records followed by the short records,
starting at zero and keeping both unrendered records in the numbering.

The 1,451 marked targets matched the authored count in each drawing.
Individual strokes of a multi-tick symbol count as one marked target.
For this corpus the visible symbol is determined by family, stroke count
and color. Only interior angles, circular arcs and plain ticks occur here.
The audit does not verify that every required mark was present or check
whether every mark arm was drawn.

| Check | Targets or pair comparisons | Drawings checked | Drawings flagged before prompt review |
| --- | ---: | ---: | ---: |
| Right-angle square | 321 | 202 | 3 |
| Declared equal-length pair | 422 | 160 | 8 |
| Declared equal-angle pair | 190 | 95 | 0 |
| Same parallel call | 66 | 45 | 0 |
| Circular arc pair | 18 | 9 | 1 |
| Reused tick symbol across groups | 56 | 9 | 9 |
| Reused chevrons across calls | 4 | 1 | 1 |
| Matching ungrouped angle arcs | 52 | 22 | 9 |
| Proportional pair with unequal lengths | 4 | 2 | 2 |

Rows overlap. Counts use a 1° tolerance for angular differences and a
0.5% relative tolerance for lengths and radii. Parallel directions compare
modulo 180°. Arc congruence requires both matching radii and matching
sweeps. Pairwise comparisons within larger groups can yield many failures
in one drawing. The 32 flagged drawings were reviewed against the prompts
and scripts. The audit does not introduce a new generation gate.

## Pipeline validation replay

Replayed `collect_diagnostics` over all 682 stored diagrams with their
original requests. The new `mark_findings` contained 14 warnings in 11
drawings. These were ten symbol conflicts in nine drawings, two unequal
pairs in 559 and two incongruent arc pairs in 662. There were no other
mark findings. Together with the existing square warnings in 112, 320
and 506, this covers all 14 reviewed problems. These examples informed
the implementation, so the replay is a regression check. A fresh sample
is still needed to estimate false positives.

The audit reports a representative pair per conflicting symbol or
declared relation. It does not move overlapping marks, change tick
counts, infer equality from ordinary angle arcs, or fail a generation.

## Disambiguation experiment

Run `python -m evals.mark_disambiguation` after the mark audit. The offline
experiment writes `disambiguation.html` and `disambiguation.json` beside
the original audit. It operates on copies of the nine reviewed drawings.
The stored scripts, public renderer and generation behavior are unchanged.

Only case 239 could be repaired by changing automatically assigned counts.
Its diagonals received one tick by default, while one pair of sides
explicitly requested one tick and the other requested two. Assigning
three to the diagonals solved it. The other eight scripts explicitly
specified conflicting counts. None of their nine original requests
required those particular counts.

For each symbol family the experiment minimizes changed groups first,
then prefers more strokes on longer segments. The groups retain their
original members. Each independent group gets a distinct count even
when two unrelated pairs happen to measure the same in this drawing.

| Cases | Reassignment after prompt review |
| --- | --- |
| 87, 237, 239, 388, 389, 498, 573 | Three ticks on the diagonals. Keep one and two on opposite side pairs. |
| 237 only | Also change one pair of parallel sides to two chevrons. |
| 382 | Use one and two ticks on the halves of different sides. |
| 478 | Give the four pairs of halves distinct counts from one to four. |

All nine cleared both the IR audit and an independent check of the
rendered symbols. The 12 changed group counts still left 35 pairs of
touching mark sets in seven rectangles. Each side had ticks at its
chevron, and both diagonal tick sets shared the center. Separating these
sets along their owning segments by offsets of up to 22 SVG units left
zero intersecting or close pairs (within two SVG units), and no strokes
through label boxes. Every SVG element outside the segment marks was
unchanged.

These are selected examples with at most four groups per family. The
spacing trial only handles identical centers, and the request review was
manual. For production, reserve explicit counts when assigning automatic
ones. For conflicting explicit calls, prefer a targeted correction at
script generation or a reviewed repair so a later edit or rerender keeps
the same symbols. Changing only the final SVG would lose that agreement.
