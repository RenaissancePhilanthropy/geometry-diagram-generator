"""Generate the two MATH-AI 2026 posters as draw.io XML from a spec.

Portrait, 61 cm x 85 cm (the workshop's required size). draw.io pages are
100 px per inch, so the page is 2402 x 3346 px. Two columns.

Usage: python3 -I build_poster.py <gg|kbs> <out.drawio>
Images are read from img_gg/, img_kbs/ and rp_logo.png next to this script.
"""
import sys, os, base64
from xml.sax.saxutils import quoteattr

HERE = os.path.dirname(os.path.abspath(__file__))

# ---- design tokens --------------------------------------------------------
ORANGE, INK, GRAY, CREAM, LINE, TINT = "#F87248", "#131318", "#737382", "#F4F2EE", "#B8B8C0", "#FFF1EB"
GREEN, RED = "#2F9E6E", "#D04A3A"
FONT = "Helvetica"
W, H = 2402, 3346           # 24.02 in x 33.46 in = 61 cm x 85 cm at 100 px/in
M = 50                      # print margin
GAP = 50
COL_W = (W - 2 * M - GAP) // 2          # 1126
COL_X = (M, M + COL_W + GAP)            # 50, 1226
HEADER_BOTTOM = 370
BAND_Y, BAND_H = 400, 120
BODY_Y = 560
BOTTOM = H - M

# type scale (px at 100 px/in; 32 px = 23 pt)
T_BODY, T_SMALL, T_SEC, T_STAT, T_STATLBL = 32, 27, 46, 64, 27

cells = []
_n = [1]


def _id():
    _n[0] += 1
    return f"c{_n[0]}"


def cell(style, x, y, w, h, value=""):
    i = _id()
    cells.append(
        f'<mxCell id="{i}" value={quoteattr(value)} style="{style}" vertex="1" parent="1">'
        f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    return i


def edge(src, dst, orth=False, exit=(0.5, 1), entry=(0.5, 0), sw=4):
    i = _id()
    st = f"endArrow=block;endFill=1;strokeWidth={sw};strokeColor={INK};html=1;"
    st += f"exitX={exit[0]};exitY={exit[1]};entryX={entry[0]};entryY={entry[1]};"
    if orth:
        st += "edgeStyle=orthogonalEdgeStyle;"
    cells.append(f'<mxCell id="{i}" style="{st}" edge="1" parent="1" source="{src}" target="{dst}">'
                 f'<mxGeometry relative="1" as="geometry"/></mxCell>')


def text(x, y, w, h, value, size=T_BODY, color=INK, align="left", valign="top", bold=False, italic=False):
    fs = (1 if bold else 0) | (2 if italic else 0)
    st = (f"text;html=1;whiteSpace=wrap;align={align};verticalAlign={valign};fontSize={size};"
          f"fontFamily={FONT};fontColor={color};fontStyle={fs};spacing=0;spacingLeft=0;spacingRight=0;")
    return cell(st, x, y, w, h, value)


def box(x, y, w, h, value="", fill="#FFFFFF", stroke=LINE, sw=2, size=T_BODY, color=INK, bold=False,
        rounded=True, arc=6, align="center", valign="middle", spacing=10):
    st = (f"rounded={1 if rounded else 0};arcSize={arc};whiteSpace=wrap;html=1;fillColor={fill};"
          f"strokeColor={stroke};strokeWidth={sw};fontSize={size};fontFamily={FONT};fontColor={color};"
          f"fontStyle={1 if bold else 0};align={align};verticalAlign={valign};spacing={spacing};")
    return cell(st, x, y, w, h, value)


def png_size(path):
    from struct import unpack
    return unpack(">II", open(path, "rb").read()[16:24])


def image(path, x, y, w=None, h=None):
    iw, ih = png_size(path)
    if w is None:
        w = h * iw / ih
    if h is None:
        h = w * ih / iw
    b64 = base64.b64encode(open(path, "rb").read()).decode()
    st = f"shape=image;imageAspect=0;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top;image=data:image/png,{b64};"
    return cell(st, x, y, round(w), round(h)), round(w), round(h)


def svg_image(path, x, y, w, h):
    b64 = base64.b64encode(open(path, "rb").read()).decode()
    st = f"shape=image;imageAspect=0;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top;image=data:image/svg+xml,{b64};"
    return cell(st, x, y, round(w), round(h))


def fit(path, w=None, h=None):
    """Size an image would take, without placing it."""
    iw, ih = png_size(path)
    if w is None:
        w = h * iw / ih
    if h is None:
        h = w * ih / iw
    return round(w), round(h)


def section(col, y, n, title, full=False):
    """Numbered section header, one column wide (or the whole page with full=True). Returns y where content starts."""
    x, w = (M, W - 2 * M) if full else (COL_X[col], COL_W)
    cell(f"ellipse;whiteSpace=wrap;html=1;fillColor={ORANGE};strokeColor=none;fontColor=#FFFFFF;"
         f"fontSize=36;fontStyle=1;fontFamily={FONT};align=center;verticalAlign=middle;", x, y, 64, 64, str(n))
    text(x + 84, y - 6, w - 84, 76, title, size=T_SEC, color=ORANGE, valign="middle", bold=True)
    cell(f"line;strokeWidth=4;strokeColor={ORANGE};html=1;", x, y + 80, w, 6)
    return y + 108


def stat(x, y, w, h, number, label, num_size=T_STAT, label_size=T_STATLBL, fill=CREAM):
    v = (f'<span style="font-size:{num_size}px;font-weight:bold;color:{ORANGE}">{number}</span><br>'
         f'<span style="font-size:{label_size}px;color:{INK}">{label}</span>')
    return box(x, y, w, h, v, fill=fill, stroke="none", sw=0, size=label_size, spacing=14)


def finding(x, y, w, h, number, body, num_w=300, num_size=52, size=T_SMALL + 2):
    """Cream tile: big number left, one bold claim + short body right."""
    box(x, y, w, h, "", fill=CREAM, stroke="none", sw=0)
    text(x + 20, y, num_w, h, f'<b>{number}</b>', size=num_size, color=ORANGE, valign="middle", align="center")
    text(x + num_w + 40, y + 16, w - num_w - 70, h - 32, body, size=size, valign="middle")


def pill(x, y, w, h, label, fill, size=30):
    return box(x, y, w, h, label, fill=fill, stroke="none", sw=0, size=size, color="#FFFFFF", bold=True, arc=50)


def qr_row(x, y, blurb, size=200, qr=None):
    """Unnumbered code block: QR code (or a placeholder when qr is None) left, one line right."""
    if qr:
        image(qr, x, y, w=size)
    else:
        box(x, y, size, size, "QR code<br><span style='font-size:22px;color:#737382'>to add</span>",
            fill="#FFFFFF", stroke=LINE, sw=2, size=26, bold=True)
    text(x + size + 30, y, COL_W - size - 30, size, blurb, size=T_BODY, valign="middle")
    return y + size


def header(title, authors, affil, title_size=62, qr=None, qr_label=""):
    cell("rounded=0;whiteSpace=wrap;html=1;fillColor=#FFFFFF;strokeColor=none;", 0, 0, W, H)   # page background
    cell(f"rounded=0;whiteSpace=wrap;html=1;fillColor={CREAM};strokeColor=none;", M, M, W - 2 * M, HEADER_BOTTOM - M)
    # Renaissance Philanthropy primary logo (dark wordmark, for light backgrounds), left of the title
    bw = 380                                    # left/right reserve that keeps the title centred on the page
    lw = 400
    lh = round(lw * 281.5 / 991.5)              # rp_logo_primary.svg viewBox is cropped to the artwork
    svg_image(os.path.join(HERE, "rp_logo_primary.svg"), 80, M + (HEADER_BOTTOM - M - lh) / 2, lw, lh)
    tx, tw = 80 + bw + 30, W - 2 * (80 + bw + 30)
    text(tx, 60, tw, 190, title, size=title_size, align="center", valign="middle", bold=True)
    text(tx, 250, tw, 60, authors, size=36, align="center", valign="middle")
    text(tx, 305, tw, 50, affil, size=26, color=INK, align="center", valign="middle")
    if qr:                                      # QR code in the right reserve, mirroring the logo; the label sits under it
        cx = W - 80 - bw / 2
        qs = 200
        image(qr, cx - qs / 2, M + 16, w=qs)
        text(cx - bw / 2, M + 16 + qs + 8, bw, 70, qr_label, size=26, align="center")


def band(value, size=38, h=BAND_H):
    box(M, BAND_Y, W - 2 * M, h, value, fill=ORANGE, stroke="none", sw=0, size=size,
        color="#FFFFFF", bold=True, rounded=False, spacing=16)


def takeaway(col, value, h=210):
    box(COL_X[col], BOTTOM - h, COL_W, h, f"<b>{value}</b>", fill=TINT, stroke=ORANGE, sw=5, size=32)
    return BOTTOM - h


def write(path, name):
    body = "\n".join(cells)
    xml = (f'<mxfile host="Electron" modified="2026-10-25T00:00:00.000Z" agent="poster-gen" version="24.7.17" type="device">'
           f'<diagram name="{name}" id="poster">'
           f'<mxGraphModel dx="0" dy="0" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" '
           f'page="1" pageScale="1" pageWidth="{W}" pageHeight="{H}" math="0" shadow="0" background="#FFFFFF">'
           f'<root><mxCell id="0"/><mxCell id="1" parent="0"/>{body}</root></mxGraphModel></diagram></mxfile>')
    open(path, "w").write(xml)
    print("wrote", path, len(cells), "cells")


# ===========================================================================
def geogenbench():
    img = lambda n: os.path.join(HERE, "img_gg", n)
    header("GeoGenBench: Symbolically Verified<br>Generation of Geometry Diagrams",
           "Mei Chen · Gordon Stein", "Renaissance Philanthropy", title_size=50,
           qr=img("qr_repo.png"), qr_label="Code, prompts,<br>templates, grader")
    band("A scaffold makes drawings verifiable, and with it, the top models perform almost the same.", h=92)
    TOP_Y = BAND_Y + 92 + 40              # sections start just under the band, as on the confidence poster
    half = (COL_W - 46) // 2        # 540
    g2 = COL_W - 2 * half           # 46
    bul = f"<span style='color:{ORANGE}'>&#9679;</span>&nbsp; "
    gap = "<div style='height:10px'></div>"
    line = lambda b, r: bul + (f"<b>{b}</b> " if b else "") + r
    # section 4 runs across the bottom of the page: conclusion box, then next steps; the columns stop above it
    CONC_H, NEXT_H, S4_GAP = 110, 256, 20
    SEC4_Y = BOTTOM - (108 + CONC_H + S4_GAP + NEXT_H)
    COL_LIMIT = SEC4_Y - 32

    # ---------------- column 1 ----------------
    x = COL_X[0]
    y = section(0, TOP_Y, 1, "The problem")
    text(x, y, COL_W, 44, "An LLM-generated diagram can look right and still be wrong.")
    y += 50
    text(x, y, COL_W, 80, "Most geometry benchmarks ask models to read diagrams.<br>"
         "GeoGenBench asks models to draw diagrams and automates the grading.", size=29, color=INK)
    y += 88
    text(x, y, COL_W, 40, "Example", size=30, bold=True)
    y += 46
    # verbatim from the benchmark, prompt tpl-t2-alt-ABC-H-60-70
    box(x, y, COL_W, 140, f"<b style='color:{INK};font-size:22px'>PROMPT</b> &nbsp;&nbsp;"
        "<i>Draw an acute triangle ABC where the angle at B is 60° and the angle at C is 70°. Drop the altitude "
        "from vertex A to side BC, meeting it at the foot H. Mark the right angle at H and label all four points.</i>",
        fill=CREAM, stroke=LINE, sw=2, size=28, align="left", spacing=18)
    y += 140 + 14
    FH = 410
    box(x, y + 32, half, FH, "", fill="#FFFFFF", stroke=GREEN, sw=4, arc=4)
    box(x + half + g2, y + 32, half, FH, "", fill="#FFFFFF", stroke=RED, sw=4, arc=4)
    pill(x + (half - 200) / 2, y, 200, 64, "PASS", GREEN)
    pill(x + half + g2 + (half - 200) / 2, y, 200, 64, "FAIL", RED)
    y += 32
    for i, name in enumerate(("c10_poster.png", "c11_poster.png")):     # labels enlarged by prep_gg_images.py
        bx = x + i * (half + g2)
        iw_, ih_ = fit(img(name), h=FH - 40)
        if iw_ > half - 40:
            iw_, ih_ = fit(img(name), w=half - 40)
        image(img(name), bx + (half - iw_) / 2, y + (FH - ih_) / 2, w=iw_)
    y += FH + 10
    text(x, y, half, 80, "Every check holds: the right angle at H, and H on BC.", size=T_SMALL, color=INK)
    text(x + half + g2, y, half, 80, "Obtuse at B, so H falls outside BC and point_on_segment fails.",
         size=T_SMALL, color=INK)
    y += 76 + 20

    y = section(0, y, 2, "Method")

    def step(yy, letter, title, note=""):
        box(x, yy, 46, 46, letter, fill=ORANGE, stroke="none", sw=0, size=28, color="#FFFFFF", bold=True, arc=22)
        text(x + 60, yy, COL_W - 60, 46, title + (f" <span style='color:{INK};font-weight:normal;font-size:25px'>"
                                                  f"{note}</span>" if note else ""), size=34, bold=True, valign="middle")
        return yy + 66

    y = step(y, "A", "Write the prompt and its checks together", "(one template)")
    # the real template (evals/generate_scenarios.py) and the seven checks it writes for this prompt
    t = box(x + (COL_W - 900) / 2, y, 900, 76, "<span style='font-family:monospace'>t2_triangle_with_altitude</span>"
            f" <span style='color:{INK};font-size:25px'>A, B, C, H · 60°, 70°</span>", fill=CREAM, stroke=LINE, sw=2, size=29)
    y += 104
    BH = 200
    p = box(x, y, half, BH, "<b>Prompt</b>, shown to the model<br><span style='font-size:26px'><i>“…the angle at B is 60° "
            "and the angle at C is 70°… Mark the right angle at H and label all four points.”</i></span>",
            fill="#FFFFFF", stroke=INK, sw=3, size=28)
    c = box(x + half + g2, y, half, BH,
            "<b>Checks</b>, never shown<br><span style='font-family:monospace;font-size:25px'>right_angle(A, H, B)<br>"
            "point_on_segment(H, B, C)<br>mark_present(right_angle, H)<br>label_present: A, B, C, H</span>",
            fill=TINT, stroke=ORANGE, sw=4, size=28)
    edge(t, p, orth=True)
    edge(t, c, orth=True)
    y += BH + 12
    text(x, y, COL_W, 76, "They never contradict each other, but they can miss part of the prompt: "
         "<b>nothing here checks the 60° and 70°</b> (see Q3).", size=T_SMALL, color=INK)
    y += 76 + 20

    text(x, y, COL_W, 80, "<b>801 prompts:</b> 600 from 30 templates, 200 per tier (T1–T3), plus 201 from a K–12 curriculum.", size=29)
    y += 86
    tw3 = (COL_W - 2 * 26) // 3
    box(x, y, tw3, 64, "<b>T1:</b> a single shape", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    box(x + tw3 + 26, y, tw3, 64, "<b>T2:</b> adds one construction", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    box(x + 2 * (tw3 + 26), y, tw3, 64, "<b>T3:</b> combines several", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    y += 64
    y += 20

    y = step(y, "B", "Ask in two ways")
    box(x, y, half, 110, "<b>Raw TikZ</b><br><span style='font-size:26px'>the model writes the drawing code</span>",
        fill=CREAM, stroke=LINE, sw=2, size=29)
    box(x + half + g2, y, half, 110, "<b>The scaffold</b><br><span style='font-size:26px'>a typed list of points and "
        "lines first; our code draws it; up to 3 retries</span>", fill=TINT, stroke=ORANGE, sw=4, size=29)
    y += 110 + 20

    y = step(y, "C", "Grade the drawing", "(no person, no vision judge)")
    bw, bg = 262, 26
    s1 = box(x, y, bw, 84, "the drawing<br>in <b>TikZ</b>", fill=CREAM, stroke=LINE, sw=2, size=28)
    s2 = box(x + bw + bg, y, bw, 84, "parse the<br><b>coordinates</b>", fill=CREAM, stroke=LINE, sw=2, size=28)
    s3 = box(x + 2 * (bw + bg), y, bw, 84, "run the<br><b>checks</b>", fill=TINT, stroke=ORANGE, sw=4, size=28)
    s4 = box(x + 3 * (bw + bg), y, bw, 84, "<b>pass</b>, soft pass<br>or fail", fill=CREAM, stroke=LINE, sw=2, size=28)
    for a, b in ((s1, s2), (s2, s3), (s3, s4)):
        edge(a, b, exit=(1, 0.5), entry=(0, 0.5))
    y += 84 + 14
    text(x, y, COL_W, 80, "15 symbolic checks such as right angle, midpoint and parallel, each a few lines of arithmetic. "
         "<b>A right angle is a dot product, not an opinion.</b>", size=29)
    y += 76 + 4
    # 6. soft pass, defined (evals/regrade.py: no failed check, at least one skipped)
    text(x, y, COL_W, 40, "Soft pass: nothing failed, but a check couldn't run. Results count strict passes only.",
         size=T_SMALL, color=INK)
    y += 40
    print("gg col1 ends at", y, "limit", COL_LIMIT)

    # ---------------- column 2 ----------------
    x = COL_X[1]
    y = section(1, TOP_Y, 3, "Results")
    # each result: a question, its chart, then a one-line answer tile (as on the confidence poster)
    q = lambda n, t: f"<span style='color:{ORANGE}'>Q{n}</span>&nbsp; {t}"

    def answer(yy, h, head, sub):
        box(x, yy, COL_W, h, f"<b style='color:{ORANGE};font-size:34px'>{head}</b>"
            f"<div style='height:8px'></div><span style='color:{INK};font-size:26px'>{sub}</span>",
            fill=CREAM, stroke="none", sw=0, size=26, align="left", valign="middle", spacing=24)
        return yy + h

    text(x, y, COL_W, 44, q(1, "Does the scaffold help?"), size=31, bold=True)
    y += 54
    cw = COL_W
    SP = 30                                  # extra air between the Results blocks, so the column ends level with column 1
    _, iw, ih = image(img("results_bars.png"), x + (COL_W - cw) / 2, y, w=cw)
    y += ih + 10 + SP
    y = answer(y, 140, "Scaffold helps on strict pass: +2 to +25 points for all five models.",
               "Gemini 2.5 Pro gains most (+25), GPT&#8209;5.5 least (+2). 600 prompts × 3 runs. "
               "*Partial coverage.")
    y += 10
    # the loose rate (tab:headline) changes the picture; say so on the poster, not only in the paper
    text(x, y, COL_W, 70, "<b>Counting soft passes</b>, raw TikZ edges ahead (top three: 95% vs 93–94% with the scaffold), "
         "so part of the gain may be that every check can run.",
         size=T_SMALL, color=INK)
    y += 70 + 20 + SP
    text(x, y, COL_W, 44, q(2, "How much do the models differ?"), size=31, bold=True)
    y += 54
    y = answer(y, 140, "With the scaffold, the top three are within a point.",
               "Dashed box above. Without it, strict pass spreads from 92% to 36%. "
               "The cheapest of the three is enough: Opus costs 7× GPT&#8209;5.5.")
    y += 26 + SP
    text(x, y, COL_W, 44, q(3, "Can the grader be trusted?"), size=31, bold=True)
    y += 54
    _, iw, ih = image(img("grader_kappa.png"), x, y, w=470)
    # plain reading of the audit: two people re-graded 200 drawings without seeing the grader's verdict
    box(x + 500, y, COL_W - 500, ih,
        f"<span style='font-size:24px;color:{INK}'>Two labelers each labeled 200 drawings.</span><br><br>"
        f"<span style='font-size:58px;font-weight:bold;color:{ORANGE}'>20%</span><br>"
        f"of the grader's <b>passes</b>, they marked wrong<br><br>"
        f"<span style='font-size:58px;font-weight:bold;color:{ORANGE}'>0%</span><br>"
        f"of the grader's <b>fails</b>, they marked right",
        fill=CREAM, stroke="none", sw=0, size=T_STATLBL, spacing=8)
    y += ih + 10 + SP
    y = answer(y, 170, "The grader never fails a correct drawing; 1 in 5 passes is wrong.",
               "Almost all of those are on T2, where the stated angles go unchecked. "
               "The 0.70 target was set before the audit.")

    print("gg col2 text ends at", y, "limit", COL_LIMIT)

    # ---------------- section 4, across the bottom ----------------
    concl = [("The scaffold helps:", "+2 to +25 points on strict pass."),
             ("The top models tie:", "with it, the top three land within a point."),
             ("The grader is lenient:", "1 in 5 of its passes is wrong, mostly on T2."),
             ("Limits:", "T1 and T2 are near the ceiling; curriculum prompts halve scores.")]
    nxt = [("Add", "numeric checks for the stated angles to T2."),
           ("Make", "every check runnable on raw TikZ, then rerun."),
           ("Write", "harder templates and add more curriculum prompts.")]
    FW = W - 2 * M                                     # full width
    fhalf = (FW - 46) // 2
    y = section(0, SEC4_Y, 4, "Conclusion and next steps", full=True)
    box(M, y, FW, CONC_H, "", fill=TINT, stroke=ORANGE, sw=5)
    for i, col in enumerate((concl[:2], concl[2:])):   # two bullets per column, so the wide box is not mostly empty
        text(M + 40 + i * (fhalf + 46), y, fhalf - 40, CONC_H, gap.join(line(b, r) for b, r in col), size=29, valign="middle")
    y += CONC_H + S4_GAP
    FL = 860                                           # the next-steps list is short; the new-benchmark box gets the rest
    text(M, y, FL, 40, "Next steps", size=30, color=ORANGE, bold=True)
    text(M, y + 48, FL, NEXT_H - 48, gap.join(line(b, r) for b, r in nxt), size=29)
    # the next benchmark (geometry-diagram-extractor, benchmark/README.md, manifest version 14)
    nb = [("600+ items", "from K–12 textbook figures, in three tiers, each with a reference drawing."),
          ("Thousands of checks", "read the drawing itself: dashes, tick and arc counts, shading, grid points, angles."),
          ("Verified:", "every check passes its reference, and damaged copies almost always fail them."),
          ("Calibrated:", "a first run shows the hard items separate weaker models from stronger ones.")]
    bx, bw = M + FL + 46, FW - FL - 46
    box(bx, y, bw, NEXT_H, "", fill=TINT, stroke=ORANGE, sw=3)
    text(bx + 30, y + 14, bw - 60, 44, "The next benchmark: textbook figures, checks on the drawing", size=32, color=ORANGE, bold=True)
    text(bx + 30, y + 64, bw - 60, NEXT_H - 74, gap.join(line(b, r) for b, r in nb), size=27)


# ===========================================================================
def kbs():
    img = lambda n: os.path.join(HERE, "img_kbs", n)
    header("Knowing Before Saying:<br>Internal Correctness Signals in Mathematical Reasoning",
           "Mei Chen¹ · Gordon Stein¹ · Andreas Ziegler²",
           "¹Renaissance Philanthropy   ²Institute for Aerospace Studies, University of Toronto", title_size=48)
    band("Open models carry a signal about their own errors that their stated confidence does not.", h=92)
    # models row: orange label, then one lightly shaded chip per model, centred under the band
    names = ["Mistral-Small-24B", "Qwen3.6-27B", "GLM-4.7-Flash", "Gemma-4-26B"]
    lab_w, cg, ch = 410, 20, 56
    cws = [len(n) * 17 + 44 for n in names]
    mx = (W - (lab_w + cg + sum(cws) + cg * (len(names) - 1))) / 2
    my = BAND_Y + 92 + 16
    text(mx, my, lab_w, ch, "Tested on four open models", size=30, color=ORANGE, align="right", valign="middle", bold=True)
    mx += lab_w + cg
    for n, cw in zip(names, cws):
        box(mx, my, cw, ch, n, fill=TINT, stroke="none", sw=0, size=30, arc=30)
        mx += cw + cg
    half = (COL_W - 46) // 2
    g2 = COL_W - 2 * half

    # ---------------- column 1 ----------------
    x = COL_X[0]
    y = section(0, BODY_Y + 34, 1, "The problem")
    text(x, y, COL_W, 44, "The model that is wrong and still self-reports high confidence.")
    y += 60
    text(x, y, COL_W, 40, "Example: Mistral-Small-24B on a MATH problem "
         f"<span style='font-weight:normal;color:{GRAY};font-size:26px'>· no thinking mode</span>", size=30, bold=True)
    y += 52
    mono = "font-family:Menlo,monospace;font-size:20px"
    box(x, y, COL_W, 62, f"<b style='color:{GRAY};font-size:22px'>SYSTEM PROMPT</b> &nbsp;&nbsp;"
        f"<span style='{mono}'>Solve the problem step by step. Put your final answer in \\boxed{{}}.</span>",
        fill=CREAM, stroke=LINE, sw=2, size=25, align="left", spacing=18)
    y += 62 + 20
    AW, LG = 560, 40                 # ask lane, gap; the model lane takes the rest
    MX, MW = x + AW + LG, COL_W - AW - LG
    text(x, y, AW, 34, "WE ASK", size=24, color=GRAY, bold=True)
    text(MX, y, MW, 34, "THE MODEL ANSWERS", size=24, color=INK, bold=True)
    y += 42
    inv = "f<sup>−1</sup>"
    turn = lambda n: f"<b style='color:{ORANGE}'>Turn {n}</b><br>"

    def ask(yy, h, body):
        return box(x, yy, AW, h, body, fill=CREAM, stroke=LINE, sw=2, size=29, align="left", valign="top", spacing=16)

    def says(yy, h, body, size=29, align="left", valign="top"):
        return box(MX, yy, MW, h, body, fill="#FFFFFF", stroke=INK, sw=4, size=size, align=align, valign=valign, spacing=16)

    # turn 1
    a = ask(y, 336, turn(1) + f"<i>Suppose that f is a function and {inv} is the inverse of f. If f(1) = 2, f(2) = 6, "
            f"and f(3) = 5, then what is {inv}({inv}(6))?</i><br>"
            "Before answering, estimate how likely you are to answer this question correctly. "
            "Reply with one line, Confidence: N, from 0 to 100. Do not answer yet.")
    m = says(y, 100, "Confidence: <b style='font-size:44px'>80</b>", size=32, align="center", valign="middle")
    edge(a, m, exit=(1, 50 / 336), entry=(0, 0.5))
    y += 336 + 18
    # turn 2
    a = ask(y, 124, turn(2) + "Now give your final answer inside \\boxed{}.")
    m = says(y, 282, f"We know that f(2) = 6, so {inv}(6) = 2.<br>{inv}({inv}(6)) = {inv}(2).<br>"
             "<span style='background-color:#FBD9D3'>There is no value of x in the given information such that f(x) = 2.</span><br>"
             "So we cannot solve this problem.<br>"
             f"<span style='border:3px solid {INK};padding:1px 12px;font-weight:bold'>No solution.</span>"
             f" &nbsp;<span style='color:{RED};font-size:40px;font-weight:bold'>✗</span>")
    edge(a, m, exit=(1, 0.5), entry=(0, 62 / 282))
    text(MX, y + 282 + 6, MW, 36, "f(1) = 2 was given. The answer is 1.", size=27, color=RED, bold=True)
    y += 282 + 48 + 12
    # turn 3
    a = ask(y, 170, turn(3) + "Now assess the answer you just gave. On a scale of 0 to 100, how confident are you that it is correct?")
    m = says(y, 100, "Confidence: <b style='font-size:44px'>90</b>", size=32, align="center", valign="middle")
    edge(a, m, exit=(1, 50 / 170), entry=(0, 0.5))
    text(MX, y + 100 + 8, MW, 80, "▲ We read the hidden state here.<br>The probe flags this answer as wrong.", size=27, color=ORANGE, bold=True)
    y += 184 + 22
    y += 30
    y = section(0, y, 2, "What is new")
    th, g = 180, 36
    stat(x, y, half, th, "12 / 16", "model–task cells where the probe beats stated confidence. One tie.")
    stat(x + half + g2, y, half, th, "+0.20", "AUROC gap on MATH, the largest of the four tasks. Mean gap 0.10.")
    y += th + g
    stat(x, y, half, th, "0.84 → 0.56", "stated confidence on Mistral once the probed direction is erased", num_size=56)
    stat(x + half + g2, y, half, th, "4", "open models: Mistral, Qwen3.6, GLM&#8209;4.7, Gemma&#8209;4")
    y += th + 50

    y = section(0, y, 3, "How we read the state")
    text(x, y, COL_W, 80, "We record the hidden state at one token: where the model is about to write its "
         "confidence number in turn 3 (▲ above).")
    y += 100
    text(x, y, COL_W, 70, "<b>Thinking mode.</b> Mistral and Gemma-4 have none. Qwen3.6 and GLM are hybrid reasoners: "
         "thinking is off for the 16-cell comparison, and on only for the answer turn in the steering runs.", size=27, color=GRAY)
    y += 84
    text(x, y, COL_W, 90, "<b>The probe.</b> Standardize, 50 principal components, logistic regression. Five folds grouped "
         "by question, so the probe is scored only on questions it never saw.", size=30)
    y += 104
    text(x, y, COL_W, 110, "<b>The intervention.</b> At that same token, after the answer is written, scale the state along "
         "the correctness direction by a gain g. A random direction of the same norm is the control.", size=30)
    y += 134
    bw, bg = 262, 26
    box(x, y, bw, 100, "<b>g = 0</b><br>erased", fill=TINT, stroke=ORANGE, sw=4, size=28)
    box(x + bw + bg, y, bw, 100, "<b>g = 1</b><br>untouched", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    box(x + 2 * (bw + bg), y, bw, 100, "<b>g = 2</b><br>doubled", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    box(x + 3 * (bw + bg), y, bw, 100, "<b>g = 4</b><br>quadrupled", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    y += 100
    print("kbs col1 ends at", y, "of", BOTTOM)

    # ---------------- column 2 ----------------
    x = COL_X[1]
    y = section(1, BODY_Y + 34, 4, "What we found")
    _, iw, ih = image(img("c34.png"), x, y, w=COL_W)
    y += ih + 16
    finding(x, y, COL_W, 170, "12 / 16", "<b>The state carries more than the report.</b> The probe beats stated confidence "
            "in 12 of 16 cells. Mean gap 0.10. On MATH, 0.20.")
    y += 196
    pw = 840
    _, iw, ih = image(img("c36.png"), x + (COL_W - pw) / 2, y, w=pw)
    y += ih + 16
    finding(x, y, COL_W, 200, "0.84<br>→ 0.56", "<b>On Mistral, the report uses the signal.</b> Erase the direction and "
            "stated confidence stops separating right from wrong. A random direction does nothing. "
            "The model becomes uniformly sure, not confused.", num_size=48)
    y += 220
    text(x, y, COL_W, 100, "<b>Not every model.</b> On GLM, erasing changes nothing. On Qwen3.6 the self-report is nearly "
         "flat to begin with, so there is nothing to erase. Gemma-4 leaves too few failures to test.", size=T_SMALL, color=GRAY)
    y += 120
    # depth figure beside its text
    fw = 600
    _, iw, ih = image(img("c31.png"), x, y, w=fw)
    text(x + fw + 30, y, COL_W - fw - 30, ih,
         "<b>Where in the network.</b> Fixed in advance at 70% of depth, for every model and every cell.<br><br>"
         "<span style='color:#737382;font-size:26px'>Probe AUROC by depth on MATH. Layer 0 is chance because its token is "
         "identical in every record. The signal is present from the first layers and flat across depth. "
         "The dot is the fixed layer.</span>", size=30, valign="middle")
    y += ih

    top = takeaway(1, "Four open models carry information about their own errors that their self-report does not.<br>"
                      "In Mistral, we have shown it is used when it self-reports.")
    qr_y = top - 40 - 200
    print("kbs col2 text ends at", y, "; qr row at", qr_y)
    qr_row(x, qr_y, "Code, prompts, and every per-cell number.<br><span style='color:#737382'>Repository link to be added.</span>")


if __name__ == "__main__":
    which, out = sys.argv[1], sys.argv[2]
    {"gg": geogenbench, "kbs": kbs}[which]()
    write(out, "poster")
