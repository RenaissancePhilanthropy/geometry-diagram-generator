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
