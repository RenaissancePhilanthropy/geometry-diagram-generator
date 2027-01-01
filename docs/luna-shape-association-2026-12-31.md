# Luna shape association pilot · 2026-12-31

Keep the default unchanged. The instruction reliably elicited explicit references,
which make shape identity available to the renderer. Visual benefits varied.
In particular, two faces that project onto the same area can still look like
one face with two labels.

## Experiment

At 5db02d7, both arms used [the short construction instruction](luna-short-2026-12-31.md).
Only the shape arm appended the following text through `extra_instructions`.

> For text naming a shape, region or face, use label_text(text, centroid_of=shape). For a subdivision or projected face, use a triangle or polygon of its existing vertices without drawing it again. Keep dimensions on their segments and use at= for captions or explicitly positioned text.

Both arms ran fresh on five curriculum requests and three new ones, three
times each. The runner alternated submission order with concurrency four.
Settings were python_full, openai-responses:gpt-6-luna, low reasoning effort,
8192 maximum tokens, caching enabled, up to three attempts and direct SVG.
The three new requests check for required region names. The evaluation used
no model judge. Repeat numbers pair independent samples for review.

| Metric | Short | Shape |
|---|---:|---:|
| SVGs | 24 | 24 |
| Benchmark passes | 21 | 24 |
| Retries | 3 | 0 |
| Free-text labels | 94 | 107 |
| Explicit centroid references | 0 | 65 |
| Target drawings with a centroid reference | 0/18 | 16/18 |
| Free-text guides | 3 | 8 |
| Label box overlaps | 0 | 0 |
| SVG widths above 730 px | 3 | 4 |
| Output tokens | 23,107 | 21,305 |
| Estimated USD | 0.01480126 | 0.01354093 |

The total was $0.02834219. All three benchmark gains came from one
request, the prism projection check. All three control retries came from
the plane request. Eight selected prompts provide little evidence for
a general pass-rate or cost change. Centroid counts exclude point,
segment and arc labels, including sector names attached via `.label()`.

## Visual review

I inspected the 48 SVGs side by side with arm names available. The table
counts explicit references in the shape arm across three repeats.
The short arm had none on any request.

| Request | References | Findings |
|---|---:|---|
| Plane P | 3 | All inside the plane. In repeats 2 and 3, P sits close to the line label l. A corner can be clearer. |
| Polygon subdivisions | 27 | All triangle names matched their referenced vertices. Both arms already placed the names well. Formula captions stayed separate. |
| Right and oblique prisms | 16 | Repeat 1 named only two of three lateral faces per prism and placed both names in the same apparent region. Repeat 2 used guides. Repeat 3 named the faces explicitly but some vertex sequences were out of order, e.g. BCEF on polygon BCFE. |
| Split rectangle | 4 | Both arms placed Orchard and Meadow correctly in every repeat. Shape repeat 2 used coordinates. |
| Box faces | 9 | Both arms placed Front, Top and Side plausibly. Hidden-edge conventions varied. |
| Circle sectors | 6 | Shape repeats 1 and 3 placed Gold on a black fill from unsupported gold!45 and gold!50 mixes. The color warnings were accurate. The SVG text check passed despite the invisible name. Short repeat 1 drew only a semicircle. |

The two dimension controls produced no centroid labels in either arm.
Every rotation drawing kept six r and four h labels. The shape arm added
captions in all three repeats, compared with one control. All composite
drawings contained the requested dimension values. Several omitted a
visible hemisphere even though the benchmark passed.

A follow-up should limit guidance to **requested** region names and
test whether labels for overlapping projected faces need guides pointing
to distinguishable areas. Check fill and text contrast separately.

## Reproduction

Run `python -m evals.shape_association` to preview, `--run` to generate
missing records with paid calls, or `--report` to rebuild the gallery
offline. The local gallery is `evals/results/luna-shape-association/index.html`.
Expand Label anchors to compare the authored text with the referenced
vertices or coordinates. The saved records and SVGs stay local.

## Refinement · 2026-12-31

The third arm retained the same short construction instruction and replaced
the original shape paragraph with this wording.

> Only add requested labels and captions. For a requested shape, region or face name, use label_text(text, centroid_of=shape). For a subdivision or projected face, use its existing vertices in boundary order to define an undrawn triangle or polygon. Keep dimensions on their segments. Use at= for captions, explicit positions and a plane's name, placing the latter just inside a clear corner away from lines and points.

Run `python -m evals.shape_association --refined-only` to generate only
missing refined records. The gallery now compares all three arms. I reused
the earlier 48 records, ran 24 fresh generations later and reviewed all
24 SVGs. The same examples informed the wording, so this is exploratory.

| Metric | Original shape | Refined |
|---|---:|---:|
| Benchmark passes | 24/24 | 24/24 |
| Retries | 0 | 1 |
| Free-text labels | 107 | 77 |
| Explicit centroid references | 65 | 46 |
| Guides | 8 | 8 |
| Label box overlaps | 0 | 0 |
| Widths above 730 px | 4 | 2 |
| Output tokens | 21,305 | 21,494 |
| Estimated USD | 0.01354093 | 0.01377176 |

For the plane, all three refined P boxes were fully inside the parallelogram.
The first two used coordinates near the upper-left corner. Their box centers
were 20.7 and 22.7 SVG pixels from the nearest vertex. The third used the
plane centroid, 149.7 px from the nearest vertex. The original shape arm
used centroids in all three drawings (147.3, 162.8 and 141.2 px). A coordinate
loses the explicit plane reference because the API accepts exactly one anchor.

The remaining changes explain why the reference count alone is misleading.

- The prism request says to mark lateral faces. Two refined scripts filled all
  six lateral polygons instead of adding repetitive text. The first repeat used six
  explicit references. Projected faces can still overlap visually.
- For named subdivisions, box faces and sectors, 39 of 51 requested names
  used centroid references, down from 46. The refined arm used 18/27 for
  polygon triangles, 6/6 for Orchard and Meadow, 9/9 for box faces and 6/9
  for sectors. One polygon repeat used coordinates throughout. All three
  refined sector drawings had readable names, but the instruction made no
  color changes and the unsupported color issue remains open.
- All three rotation drawings retained the six r and four h labels and
  omitted extra shape captions. All three original shape drawings added
  captions. Composite solids still had problems, including missing
  hemispheres in repeats 2 and 3.

Keep the default unchanged. The narrower caption rule is promising.
To keep shape identity while giving plane names a corner preference,
consider a placement hint on an explicit shape reference.

## Corner placement replay

Replayed the nine saved plane diagrams by changing only P's anchor to
`corner_of` on the existing plane polygon. This is the IR produced by
`label_text("P", shape=plane, placement="corner")`. Run
`python -m evals.shape_association --corners` to build the comparison
at `evals/results/luna-shape-association/corners/index.html` offline.

All nine retained the plane reference and placed the full text box inside
the plane without label overlaps or clipping. The distance from the center
of P to the nearest vertex ranged from 19.6 to 20.9 SVG pixels. Each
drawing had a usable upper-left corner. Separate tests cover obstructed
corners and the interior fallback. This replay measures layout only.
Whether Luna chooses the new API from the updated prompt remains untested.
