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
