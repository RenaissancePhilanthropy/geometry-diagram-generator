# Luna label collisions and retries · 2026-12-31

[Three prompt variants](luna-short-2026-12-31.md) produced 682 SVGs. Eleven had overlapping label boxes, and all eleven passed the scenario gates. The eight short-prompt overlaps came from four images. A pair count can exaggerate the number of independent problems because three labels in one cluster can generate three pairs.

| Prompt | SVGs | Images with overlapping boxes | Pairs |
|---|---:|---:|---:|
| Standard | 227 | 4 | 5 |
| Long | 227 | 3 | 3 |
| Short | 228 | 4 | 8 |

The polygon-diagonals request accounted for 5 of 8 short pairs, 4 of 5 standard pairs and 1 of 3 long pairs. All three short polygon drawings had colliding triangle names. The remaining short pairs came from the cone and hemisphere sharing a radius, with “Radius 5” printed twice alongside “Cone height 7”. Fourteen of the sixteen pairs across all arms involved two free-text labels. Text boxes estimate the space occupied by glyphs. The counts do not capture every legibility issue.

## How the renderer moves the labels

I instrumented the [SVG layout loop](../geometry_diagrams/ir/to_svg.py#L625) on local copies, then verified that all eleven re-renders reproduced the saved label texts and final bounding boxes. The numbers below count pairs of intersecting label boxes at each stage. The middle columns refer to the last iteration.

| Short prompt | Initial | After label separation | After line clearance | Saved |
|---|---:|---:|---:|---:|
| Polygon repeat 1 | 8 | 0 | 2 | 2 |
| Polygon repeat 2 | 1 | 0 | 2 | 2 |
| Polygon repeat 3 | 4 | 0 | 1 | 1 |
| Composite solids repeat 1 | 0 | 0 | 3 | 3 |

All four reached zero collisions in the separation step on each of four iterations. Moving text away from strokes repeatedly brought labels back together. Even the triangle-centroid placements in repeat 3 were affected. The final attachment pass leaves free text alone.

The local standalone gallery at `evals/results/luna-short-20261231/label-review.html` shows these stages on the saved drawing, with optional box overlays and original images from all three runs. It also shows the remaining seven flagged images. Intermediate views translate text using the recorded box positions while retaining the final viewport and geometry. The generated gallery is ignored by Git.

A useful renderer experiment would choose positions for neighboring free-text labels together. Measure both label overlap and stroke clearance, and check that each triangle name remains inside its own triangle. Simply running separation one more time risks covering strokes.

## Assertions and selection

For each saved first attempt reporting GeometricAssertionError, I removed standalone assert_* calls in an offline copy and replayed the remaining script through the Python sandbox and the same scenario gates. No generations or model calls were added.

| Prompt | First attempts rejected by a geometry assertion | Of those, passed without assertions | Eventually passed with normal retries |
|---|---:|---:|---:|
| Standard | 5 | 1 | 5 |
| Long | 11 | 6 | 11 |
| Short | 3 | 3 | 3 |

The first-attempt pass counts would move from 195, 193 and 201 to 196, 199 and 204 in this limited replay. The short versus long gap would narrow from eight to five. Gate passage does not establish that the rejected geometry was correct. The replay holds scripts fixed and does not model changes in generation, later attempts or other types of errors.

Both exhausted generations were Simson line repeat 3, one standard and one long. Neither failed its first attempt on a geometry assertion. The long run did hit one on its second attempt. The short prompt produced one more SVG than either comparison arm, so extra render opportunities alone can account for at most one of its five additional final passes over standard, or its entire one-pass margin over long. There is no clear evidence of a general quality improvement.

## Free-text placement follow-up

At `2d0fa11`, re-rendering all 682 stored diagrams through the direct SVG
renderer changed 12 SVGs. The remaining 670 were byte-identical. The
ordered label roles and texts matched for every diagram, none had clipped
label boxes, and all passed the SVG sanity checks. No model calls were
needed. The original runs and their scores are unchanged.

| Measurement | Original | Updated |
|---|---:|---:|
| Overlapping label pairs involving free text | 15 | 0 |
| Other overlapping label pairs | 1 | 1 |
| Free-text boxes crossed by a line or polygon edge in the 12 changed drawings | 37 | 0 |
| Triangle names fully inside distinct faces across the nine polygon drawings | 20/81 | 81/81 |

The stroke check used the saved SVG line segments and polygon edges with
half a pixel of box tolerance. The triangle check used all four box corners
against the sides of each triangle from vertex A. Lettered labels had to
match the indicated vertices. Numbered labels had to occupy separate faces
in their own panel. The remaining overlap involves the angle caption
“exterior angle” and point B on the long instruction's first secant and
tangent drawing.

The twelve updated SVGs are 730–1420 pixels wide at natural size. Enlarging
the drawing preserves text size in SVG units, but a viewer that fits the
entire width into a small panel can make the text look smaller. The local
gallery at `evals/results/luna-short-20261231/free-text/index.html` shows
each original and its re-render. Open an image full screen to inspect it.

## Display width experiment

The ten outputs wider than 730 px represent three requests, with seven
repeats or variants of the polygon request. Treat this as a targeted
regression set. The results do not estimate general visual quality.

Run `python -m evals.display_review` with the saved holdout and short runs
in `evals/results`. It writes an HTML gallery and `results.csv` under
`luna-short-20261231/display-size/`. No model or renderer service is used.
The gallery uses intrinsic size up to the selected width. Each cell below
shows the median of the ten per-diagram median font sizes in CSS pixels,
followed by the median displayed height in pixels.

| Layout | 400 px | 500 px | 700 px |
| --- | ---: | ---: | ---: |
| Current automatic expansion | 5.3 / 175 | 6.6 / 219 | 9.2 / 306 |
| Compact at 1.5× (730 px) | 7.7 / 179 | 9.6 / 224 | 13.4 / 314 |
| Compact with leaders | 7.7 / 179 | 9.6 / 224 | 13.4 / 314 |
| Wrap panels | 14 / 855 | 14 / 879 | 14 / 631 |

These counts are per width. Uniform display scaling preserves intersections.

| Layout | Overlapping label pairs | Labels crossed by straight strokes | Added leaders | Correct triangle associations |
| --- | ---: | ---: | ---: | ---: |
| Current | 0 | 0 | 0 | 63/63 |
| Compact | 1 | 18 | 0 | 38/63 |
| Compact with leaders | 0 | 0 | 32 | 63/63 |
| Wrap panels | 0 | 0 | 0 | 63/63 |

For these ten drawings both compact variants start at the 730 px step.
The experimental leader pass tries nearby clear slots for blocked notes
and links displaced text to its original anchor with a dashed stroke.
The stroke metric checks label boxes against straight lines and polygon
edges with half a pixel of tolerance. It excludes the new guides and
curves. The association metric checks each full triangle label box or
the anchor end of its guide against the expected face. It does not judge
whether a person can follow a guide easily or infer a dimension's owner.
For example, the 3 in case 309 still sits far from the solid.

Wrapping works well when vertical scrolling is acceptable. At 500 px,
nine of ten diagrams reach a median 14 px. Case 443 has dots across
the width and a point leader, so it keeps its layout and scales down to
a median 7.3 px. Case 73 needs 1,271 px of height. If vertical space is
tight at 700 px, the leader prototype is worth a separate readability
review. Only wrapping ships as an option in the renderer.

A separate check applied the fitting pass to all 682 saved SVGs, using
the twelve updated files where available. It rearranged 26, 13 and 11
drawings at 400, 500 and 700 px respectively, all from multi-figure
requests. No rearranged drawing had an out-of-bounds label. Several
requests explicitly ask for side-by-side placement. Keep the option
unset when that arrangement must be preserved.

### Inspecting compact warnings

Toggle **Show compact warnings** in the display gallery and hover over a
box for its findings. Red highlights overlapping label boxes or boxes
crossed by a straight stroke. Amber highlights a note that crossed a
boundary on its way from the anchor (dot) to the displayed position.
Blue marks remaining clearance warnings. The gallery also writes
`compact-findings.json` with all reasons per label.

Of 32 flagged labels, 18 had a straight stroke through the estimated box
(including both labels in the one overlapping pair), 11 more crossed a
boundary without a box collision, and 3 more failed a clearance check.
One of the 18 also crossed a boundary. Case 225 has no box collisions,
but the hexagon's △ABC ended up in △ACD.

These checks read the renderer's placements before serialization. For a
matched triangle name the dot is its assigned face center. For other
notes it is the authored reference point. A boundary crossing is evidence
of possible displacement, especially in a subdivided polygon. It cannot
establish the meaning of arbitrary free text or whether a stroke in a 3D
projection is a meaningful boundary. All ten examples were selected for
already needing expansion, so this sample cannot estimate false positives.

### Why case 226 looks asymmetric

At the compact scale, the hexagon's △ABC and △AEF start at the correct
face centroids. Both are at y = 113.92 SVG units. The first straight-line
clearance pass moves △ABC down to y = 151.60, into △ACD, and △AEF up
to y = 71.73, outside the hexagon. Compact draws no leader for either
one. The separate Leaders experiment connects both to their centroids.

The clearance pass visits segments sequentially and retains the position
with the lowest total stroke clearance deficit. That score ignores face
ownership and other labels. In a replay of the first pass with only the
segment iteration order reversed, △ABC moved to y = 70.73 and △AEF
stayed at y = 113.92. The label widths matter too. Giving △AEF the
43.09-unit width of △ABC instead of its own 40.04 units in the reversed
pass sent it down to y = 151.85.

All four rounds of label separation were followed by another stroke
clearance pass. The final centers of △ABC and △ACD were just 0.37 units
apart horizontally and 3.01 vertically. The final region-aware search
found zero valid positions among 797 offsets for each of the four triangle
names, even with every other label removed from its obstacles. It retained
the displaced positions and reported a conflict. The automatic renderer
therefore continues to a larger scale. For a fixed width, use that signal
to try a different layout. Changing segment order alone merely changes
which placements are at risk.

### Rechecking the 797 candidate positions

Zero accepted grid points does not establish that a label cannot fit.
The search takes the first passing offset in distance order. If none
passes, it leaves the earlier nudge result in place without comparing it
with the rejected options. This explains how a severe overlap survives
the compact pass. The renderer uses the failure count to compare scales.

Two separate constraints matter in case 226. At 730 px the outer faces
ABC and AEF have vertical bases 63.25 units tall. For ABC, at a horizontal
distance d from BC toward A, the lower edge rises by d times √3. A
horizontal 14-unit-high box can span at most (63.25 − 14)/√3 ≈ 28.4
units, even without margins. The outer names are 43.1 and 40.0 units
wide. Neither can fit inside its face at that orientation and font size.

The inner names are different. Removing only the other blocked hexagon
names and testing offsets at 1-unit intervals in the same 48-unit radius
found seven valid positions for △ACD and ten for △ADE. The original
3-unit grid missed them. Occupying space with displaced labels can also
block a valid placement.

Run `python -m evals.display_search_review` after the gallery generator.
The experiment adds a repair pass before the same leader fallback in
each trial. It writes `search.json` and per-case SVGs beside the gallery.

| Repair before leaders | Callouts across seven drawings | Case 226 |
| --- | ---: | ---: |
| Original | 25 | 6 |
| Repeat unchanged search | 25 | 6 |
| 1-unit grid | 22 | 5 |
| Release blocked triangle positions | 24 | 6 |
| Both changes | 20 | 4 |
| Both plus ranking by stroke clearance | 20 | 4 |

All variants preserved 63/63 associations with no measured label overlaps
or straight strokes through boxes. Ranking moved the right edge of △ACD
from 0.34 to 1.34 units away from the central diagonal in case 226.
See `226-search-ranked.svg`. The experiment remains greedy and evaluates
more candidates than production. It does not establish global optimality.

## Joint placement in the SVG renderer

Run `python -m evals.joint_layout_review` with the archived display-size
gallery from the earlier experiment. The new four-way comparison is in
`display-size/joint/index.html`. It keeps the archived files unchanged.
The 730 px comparison forces the same geometry scale for every method.
The public renderer can instead expand the geometry or wrap panels.

| At 730 px across ten drawings | Callouts | Overlapping pairs | Boxes crossed by straight strokes | Correct triangle associations |
| --- | ---: | ---: | ---: | ---: |
| Original compact | 0 | 1 | 18 | 38/63 |
| Original callout prototype | 32 | 0 | 0 | 63/63 |
| Intermediate joint search, before callouts | 0 | 0 | 24 | 43/63 |
| Joint search with callouts | 27 | 0 | 0 | 63/63 |

The intermediate pass keeps oversized names near their own regions,
which can leave a stroke through text. Its remaining conflicts trigger
another scale or callouts. Across the seven polygon examples, the final
pass reduced callouts from 25 to 20. Case 226 went from six to four.
The two outer names on the hexagon have leaders and both inner names fit.
The other seven callouts across the ten examples concern the two composite
solids drawings and the dotted prism drawing.

At requested widths of 400, 500 and 700 px the automatic renderer kept
63/63 associations with zero measured pairs or straight stroke hits at
each width. It used five callouts on case 443 and none elsewhere. At
500 px the median label size in 443 increased from 7.3 to 9.6 CSS px.
With no width supplied, replaying all 682 SVGs changed six drawings, preserved the authored labels, and kept all labels
in bounds. One pre-existing overlap remains in the separate secant case.

For a local timing check, compile each of the ten diagrams once and warm
both renderers. Alternate the order of the old and new renderer over four
repetitions. The sum of the per-case median automatic rendering times
fell from 1,398 to 1,151 ms. The median case fell from 126 to 81 ms.
Cases 309, 443 and 537 took longer (120 to 175, 282 to 314 and 64 to
79 ms respectively). The timings exclude compilation and model calls.
This targeted sample overrepresents subdivided polygons and cannot
predict throughput across arbitrary requests.

## Free text and shape association

Compared with 8c873a1, the default SVG renderer changed 61 of 178
drawings with free text in the saved Luna holdout and short runs. The
replay used stored IR and the original record order, with no model calls.
Of 651 labels, 632 used coordinates and 19 used `centroid_of`.

| Measure | Before | After |
| --- | ---: | ---: |
| Unguided notes crossing a boundary | 65 | 0 |
| Free-text boxes intersecting a straight stroke or arc chord | 31 | 0 |
| Free-text callouts | 0 | 48 |
| Drawings wider than 730 px | 10 | 12 |

The local review is in `evals/results/luna-short-20261231/association/index.html`.
Compare 292 (lateral faces), 302 (cone and pyramid heights), 412 (long
caption) and 509 (still 1,420 px wide). The first two rows can overlap.
For each selected layout, compare the anchor and final text center using
`_crosses_boundary` including full ellipse membership, excluding notes
with a leader. Test the label box against the renderer's straight segments
and sweep chords with `_box_hits_segment`. The latter counts boxes, even
when a stroke only passes between glyphs. All 178 drawings preserved the
free-text strings in order, passed SVG and bounds checks, and had no
overlapping label boxes.

These are geometric indicators. A coordinate can already be in the wrong
face before layout, especially in projected solids. A guide preserves the
connection to that coordinate without validating the meaning of the text.
