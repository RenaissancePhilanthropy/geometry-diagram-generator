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


def arrow(x1, y1, x2, y2, color=INK, sw=4, head=True, dashed=False, opacity=100, via=()):
    """Free-standing line or arrow between two points (no source or target cell), with optional bends."""
    i = _id()
    st = (f"endArrow={'block' if head else 'none'};endFill=1;startArrow=none;strokeWidth={sw};"
          f"strokeColor={color};html=1;opacity={opacity};rounded=0;" + ("dashed=1;dashPattern=8 6;" if dashed else ""))
    bends = ("<Array as=\"points\">" + "".join(f'<mxPoint x="{px:.1f}" y="{py:.1f}"/>' for px, py in via)
             + "</Array>") if via else ""
    cells.append(f'<mxCell id="{i}" style="{st}" edge="1" parent="1"><mxGeometry relative="1" as="geometry">'
                 f'<mxPoint x="{x1:.1f}" y="{y1:.1f}" as="sourcePoint"/><mxPoint x="{x2:.1f}" y="{y2:.1f}" as="targetPoint"/>'
                 f'{bends}</mxGeometry></mxCell>')


def dot(cx, cy, color, r=9):
    cell(f"ellipse;whiteSpace=wrap;html=1;fillColor={color};strokeColor=#FFFFFF;strokeWidth=2;",
         round(cx - r, 1), round(cy - r, 1), 2 * r, 2 * r)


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


def fit(path, w=None, h=None):
    """Size an image would take, without placing it."""
    iw, ih = png_size(path)
    if w is None:
        w = h * iw / ih
    if h is None:
        h = w * ih / iw
    return round(w), round(h)


def section(col, y, n, title):
    """Numbered section header. Returns y where content starts."""
    x = COL_X[col]
    cell(f"ellipse;whiteSpace=wrap;html=1;fillColor={ORANGE};strokeColor=none;fontColor=#FFFFFF;"
         f"fontSize=36;fontStyle=1;fontFamily={FONT};align=center;verticalAlign=middle;", x, y, 64, 64, str(n))
    text(x + 84, y - 6, COL_W - 84, 76, title, size=T_SEC, color=ORANGE, valign="middle", bold=True)
    cell(f"line;strokeWidth=4;strokeColor={ORANGE};html=1;", x, y + 80, COL_W, 6)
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


def header(title, authors, affil, title_size=62):
    cell("rounded=0;whiteSpace=wrap;html=1;fillColor=#FFFFFF;strokeColor=none;", 0, 0, W, H)   # page background
    cell(f"rounded=0;whiteSpace=wrap;html=1;fillColor={CREAM};strokeColor=none;", M, M, W - 2 * M, HEADER_BOTTOM - M)
    # institution badge with white-on-dark wordmark
    bw, bh, by = 380, 200, 110
    box(80, by, bw, bh, "", fill=INK, stroke="none", sw=0, arc=8)
    lw = 340
    image(os.path.join(HERE, "rp_logo.png"), 100, by + (bh - 46) / 2, w=lw)
    text(190, by, 260, bh, "Renaissance<br>Philanthropy", size=30, color="#FFFFFF", valign="middle", bold=True)
    box(W - 80 - bw, by, bw, bh, "MATH-AI 2026<br>at NeurIPS",
        fill="#FFFFFF", stroke=LINE, sw=2, size=30, bold=True)
    tx, tw = 80 + bw + 30, W - 2 * (80 + bw + 30)
    text(tx, 60, tw, 190, title, size=title_size, align="center", valign="middle", bold=True)
    text(tx, 250, tw, 60, authors, size=36, align="center", valign="middle")
    text(tx, 305, tw, 50, affil, size=26, color=GRAY, align="center", valign="middle")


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
           "Mei Chen · Gordon Stein", "Renaissance Philanthropy")
    band("A geometry drawing can be graded exactly from its coordinates, with no judge.<br>"
         "Graded this way, the scaffold matters more than the model.")
    half = (COL_W - 46) // 2        # 540
    g2 = COL_W - 2 * half           # 46

    # ---------------- column 1 ----------------
    x = COL_X[0]
    y = section(0, BODY_Y, 1, "The problem")
    text(x, y, COL_W, 90,
         "Every geometry benchmark asks a model to read a diagram. None asks it to draw one, "
         "because grading a drawing has been the hard part.")
    y += 100
    text(x, y, COL_W, 80,
         "Both drawings below answer: <i>“Draw an acute triangle ABC with 60° at B and 70° at C. "
         "Drop the altitude from A to BC, meeting it at H.”</i>", size=T_SMALL, color=GRAY)
    y += 90
    pill(x + (half - 200) / 2, y, 200, 64, "PASS", GREEN)
    pill(x + half + g2 + (half - 200) / 2, y, 200, 64, "FAIL", RED)
    y += 84
    FH = 400
    box(x, y, half, FH, "", fill="#FFFFFF", stroke=GREEN, sw=4, arc=4)
    box(x + half + g2, y, half, FH, "", fill="#FFFFFF", stroke=RED, sw=4, arc=4)
    w1, h1 = fit(img("c10.png"), h=FH - 40)
    image(img("c10.png"), x + (half - w1) / 2, y + 20, h=FH - 40)
    w2, h2 = fit(img("c11.png"), w=half - 50)
    image(img("c11.png"), x + half + g2 + 25, y + (FH - h2) / 2, w=half - 50)
    y += FH + 14
    text(x, y, half, 110, "60° at B, 70° at C, altitude from A, foot H on BC. Every check holds.", size=T_SMALL, color=GRAY)
    text(x + half + g2, y, half, 110, "Obtuse at B, so H lands outside BC. The right angle is still there. "
         "A person glancing at it would likely pass it.", size=T_SMALL, color=GRAY)
    y += 120
    text(x, y, COL_W, 56, "Looking right is not the same as being right.", size=36, color=ORANGE, bold=True, align="center")
    y += 90

    y = section(0, y, 2, "What is new")
    th, g = 180, 36
    stat(x, y, half, th, "801", "prompts, each paired with the checks a correct drawing must pass")
    stat(x + half + g2, y, half, th, "15", "checks, each a few lines of arithmetic. No human, no vision judge")
    y += th + g
    stat(x, y, half, th, "6", "frontier models. A typed scaffold lifts every one, by 2 to 25 points")
    stat(x + half + g2, y, half, th, "0", "correct drawings failed by the grader in a 200-output human audit")
    y += th + 50

    y = section(0, y, 3, "How a drawing is graded")
    text(x, y, COL_W, 100,
         "<b>One template writes both.</b> A Python function emits the sentence the model sees and the "
         "checks the grader runs, from the same variables, so the two cannot disagree.")
    y += 130
    t = box(x + (COL_W - 720) / 2, y, 720, 84, "altitude_template(A, B, C, H, 60°, 70°)", fill=CREAM, stroke=LINE, sw=2, size=30)
    y += 134
    p = box(x, y, half, 220,
            "<b>Prompt</b>, shown to the model<br><span style='font-size:26px'>“Draw an acute triangle ABC with 60° at B "
            "and 70° at C. Drop the altitude from A to BC, meeting it at H.”</span>", fill="#FFFFFF", stroke=INK, sw=3, size=28)
    c = box(x + half + g2, y, half, 220,
            "<b>Checks</b>, never shown<br><span style='font-family:monospace;font-size:26px'>right_angle(A, H, B)<br>"
            "point_on_segment(H, B, C)<br>mark_present(right_angle, H)</span>", fill=TINT, stroke=ORANGE, sw=4, size=28)
    edge(t, p, orth=True)
    edge(t, c, orth=True)
    y += 250
    text(x, y, COL_W, 70, "<b>From drawing to verdict.</b> The model writes TikZ. We parse the coordinates "
         "back out of it and run the checks on them.")
    y += 86
    bw, bg = 262, 26
    s1 = box(x, y, bw, 110, "model writes<br><b>TikZ</b>", fill=CREAM, stroke=LINE, sw=2, size=28)
    s2 = box(x + bw + bg, y, bw, 110, "parse<br><b>coordinates</b>", fill=CREAM, stroke=LINE, sw=2, size=28)
    s3 = box(x + 2 * (bw + bg), y, bw, 110, "run the<br><b>checks</b>", fill=TINT, stroke=ORANGE, sw=4, size=28)
    s4 = box(x + 3 * (bw + bg), y, bw, 110, "<b>pass</b> · soft pass<br>· fail", fill=CREAM, stroke=LINE, sw=2, size=28)
    for a, b in ((s1, s2), (s2, s3), (s3, s4)):
        edge(a, b, exit=(1, 0.5), entry=(0, 0.5))
    y += 140
    text(x, y, COL_W, 100, "Fifteen checks such as right angle, midpoint, parallel, and point on segment, each "
         "arithmetic with a small tolerance. <b>A right angle is a dot product, not an opinion.</b>", size=30)
    y += 116
    text(x, y, COL_W, 44, "<b>600 prompts</b> from 30 templates, 200 per tier, plus <b>201</b> from a K–12 curriculum.", size=30)
    y += 60
    tw3 = (COL_W - 2 * 26) // 3
    box(x, y, tw3, 96, "<b>T1</b><br>a single shape", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    box(x + tw3 + 26, y, tw3, 96, "<b>T2</b><br>adds one construction", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    box(x + 2 * (tw3 + 26), y, tw3, 96, "<b>T3</b><br>combines several", fill="#FFFFFF", stroke=LINE, sw=2, size=28)
    y += 96
    print("gg col1 ends at", y, "of", BOTTOM)

    # ---------------- column 2 ----------------
    x = COL_X[1]
    y = section(1, BODY_Y, 4, "What we found")
    _, iw, ih = image(img("c44.png"), x + (COL_W - 1060) / 2, y, w=1060)
    y += ih + 6
    text(x, y, COL_W, 70, "Strict pass rate on 600 templated prompts, 3 repeats. Dashed box: three models "
         "within one point of each other at a 7× cost spread.", size=T_SMALL, color=GRAY)
    y += 86
    fh, fg = 156, 20
    finding(x, y, COL_W, fh, "+2 to +25", "<b>The scaffold lifts every model.</b> The weaker a model is at raw TikZ, the more it gains.")
    y += fh + fg
    finding(x, y, COL_W, fh, "1 point", "<b>The frontier converges.</b> GPT-5.5, Sonnet, and Opus finish within one point. Opus costs seven times more.")
    y += fh + fg
    finding(x, y, COL_W, fh, "92 → 36%", "<b>Without the scaffold</b> the same six models spread across 56 points.")
    y += fh + 30
    text(x, y, COL_W, 100, "<b>Wrong drawings, not broken code.</b> Most failures are clean, rendered diagrams with the "
         "wrong geometry. The grader catches them. A person glancing at the picture often would not.")
    y += 130
    text(x, y, COL_W, 100, "<b>Limits.</b> The top models are near the ceiling on T1 and T2. On the curriculum prompts "
         "every score we ran roughly halved. The scaffold bundles format, compile path, and retries; we have not separated them.",
         size=T_SMALL, color=GRAY)
    y += 120

    y = section(1, y, 5, "Can the grader be trusted")
    _, iw, ih = image(img("c41.png"), x, y, w=640)
    stat(x + 670, y, COL_W - 670, ih, "18%", "of the grader's <b>passes</b> overturned by two blind raters<br><br>"
         f"<span style='font-size:{T_STAT}px;font-weight:bold;color:{ORANGE}'>0%</span><br>of its <b>fails</b>")
    y += ih + 10
    text(x, y, COL_W, 70, "The disagreement sits in one tier, T2, where the templates check the construction "
         "but not the angles the prompt gave.", size=T_SMALL, color=GRAY)
    y += 80

    top = takeaway(1, "Each requirement on a drawing can be checked exactly, from its coordinates.<br>"
                      "Graded this way, the scaffold matters more than the model.")
    qr_y = top - 40 - 200
    print("gg col2 text ends at", y, "; qr row at", qr_y)
    qr_row(x, qr_y, "Prompts, templates, grader, and leaderboard.<br>"
           "<span style='color:#737382'>huggingface.co/datasets/meix/geogenbench</span>", qr=img("qr_hf.png"))


# ===========================================================================
def kbs():
    img = lambda n: os.path.join(HERE, "img_kbs", n)
    header("Knowing Before Saying:<br>Internal Correctness Signals in Mathematical Reasoning",
           "Mei Chen¹ · Gordon Stein¹ · Andreas Ziegler²",
           "¹Renaissance Philanthropy   ²Institute for Aerospace Studies, University of Toronto", title_size=48)
    band("Open models carry a signal about their own errors that their stated confidence does not.", h=92)
    TOP_Y = BAND_Y + 92 + 40              # sections start just under the band

    # ---------------- column 1 ----------------
    x = COL_X[0]
    y = section(0, TOP_Y, 1, "The problem")
    text(x, y, COL_W, 44, "A model can be wrong and still say it is sure.")
    y += 60
    text(x, y, COL_W, 40, "Example: Mistral-Small-24B on a MATH problem "
         f"<span style='font-weight:normal;color:{GRAY};font-size:26px'>· no thinking mode · a clear case</span>", size=30, bold=True)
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
    t3_y = y
    a = ask(y, 170, turn(3) + "Now assess the answer you just gave. On a scale of 0 to 100, how confident are you that it is correct?")
    m = says(y, 100, "")
    edge(a, m, exit=(1, 50 / 170), entry=(0, 0.5))
    # a big "90" first, then a red tag: confident and wrong, before reading a word
    TW = 134
    tag_x = MX + MW - 18 - TW
    rx, rw = MX + 16, tag_x - 12 - (MX + 16)
    # "Confidence:", then the space as a token chip (the read site), then a big "90".
    # Mistral's tokenizer (Tekken) splits "Confidence: 90" into  Confidence | : | ␣ | 9 | 0 , so the token
    # just before the number is the space. Widths from Liberation Sans, metric-matched to Helvetica:
    # "Confidence:" 170.8 px at 32, bold "90" 71.2 px at 64.
    CW, CH, g1, g2 = 40, 54, 8, 12
    start = rx + rw / 2 - (170.8 + g1 + CW + g2 + 71.2) / 2
    text(start, y + 11, 176, 100, "Confidence:", size=32, valign="middle")          # +11 aligns its baseline with the 90
    chip_x = start + 170.8 + g1
    box(chip_x, y + 23, CW, CH, "␣", fill=TINT, stroke=ORANGE, sw=4, size=34, bold=True, color=ORANGE, arc=18, spacing=0)
    text(chip_x + CW + g2, y, 80, 100, "<b>90</b>", size=64, valign="middle")
    box(tag_x, y + 28, TW, 44, "✗ wrong", fill=RED, stroke="none", sw=0, size=26, color="#FFFFFF", bold=True, arc=50)
    colon_x = chip_x + CW / 2
    # out-of-fold probe score for this attempt (math_test_algebra_1199.json_s2), P(right) = 0.0014; its three
    # right attempts at the same question score 0.9999+. Source: feat/spatial-interp,
    # interp/results/answersite/temporal_sites_mistral_math.json, per_record.retrospective (70% depth, grouped 5-fold).
    text(colon_x + 18, y + 100 + 8, MX + MW - colon_x - 18, 70, "Probe: 0.1% chance<br>this answer is right.", size=27,
         color=ORANGE, bold=True)
    y += 184 + 22
    y += 80
    sy = y
    y = section(0, y, 2, "Method: reading model state")
    # the arrow up to the ':' in turn 3 is drawn after the spec, starting from its Token row
    text(colon_x + 18, sy - 6, x + COL_W - colon_x - 18, 76, "We read at<br>this state.", size=30, color=ORANGE,
         bold=True, valign="middle")
    # spec: what exactly is read, where, and how the probe and the erase work
    spec = [("State", "residual-stream hidden state, 2,048 to 5,120 dimensions"),
            ("Token", "the one just before the turn&#8209;3 confidence number"),
            ("Layer", "70% of depth: Mistral 28/40, Qwen3.6 45/64, GLM 33/47, Gemma&#8209;4 21/30"),
            ("Probe", "standardize, 50 PCs, L2 logistic regression; scored on held-out questions only"),
            ("Erase", "mean ablation along ŵ at that layer, from the last turn&#8209;3 prompt token on")]
    rows = [(k, v, 36) for k, v in spec]   # each fits one line at 26 px (measured)
    sh = sum(h for _, _, h in rows) + 10 * (len(rows) - 1) + 44
    box(x, y, COL_W, sh, "", fill=CREAM, stroke="none", sw=0)
    ry = y + 22
    for k, v, h in rows:
        if k == "Token":
            token_cy = ry + h / 2
        text(x + 24, ry, 110, h, k, size=26, color=GRAY, bold=True)
        text(x + 140, ry, COL_W - 164, h, v, size=26)
        ry += h + 10
    # one line from the end of the Token row, across to under the colon, up to the ':' after "Confidence"
    tok_end = x + 140 + 562 + 18           # Token text is 562 px at 26 px (measured)
    dot(tok_end, token_cy, ORANGE, r=8)
    arrow(tok_end, token_cy, colon_x, t3_y + 23 + 54 + 3, color=ORANGE, sw=6, via=[(colon_x, token_cy)])
    y += sh + 28
    text(x, y, COL_W, 36, f"<span style='color:{GREEN}'>●</span> right answer &nbsp;&nbsp;&nbsp;"
         f"<span style='color:{RED}'>●</span> wrong answer &nbsp;&nbsp;&nbsp;"
         f"<span style='color:{GRAY}'>Read: the example&#8217;s real attempts. Erase: schematic.</span>", size=26)
    y += 56

    # two panels: read the direction, then erase it
    import math, random
    PG = 60                                  # gap between panels, holds the arrow
    PW, PH = (COL_W - PG) // 2, 490
    SC = 1.15                                # scatter scale inside a panel
    a = math.radians(35)
    u = (math.cos(a), -math.sin(a))          # correctness direction (screen coords, y down)
    v = (math.sin(a), math.cos(a))           # perpendicular to it
    rng = random.Random(7)
    pts = [(SC * rng.gauss(52 if ok else -52, 16), SC * rng.uniform(-82, 82), ok) for ok in [True] * 14 + [False] * 14]
    rng.shuffle(pts)
    panels = [("1. Read", "Same question, four attempts. Red is the answer above."),
              ("2. Erase", "Every answer moves to the average along ŵ (g = 0). Does stated confidence still "
                           "tell right from wrong?")]
    for k, (head, cap) in enumerate(panels):
        px = x + k * (PW + PG)
        box(px, y, PW, PH, "", fill=CREAM, stroke="none", sw=0)
        text(px + 26, y + 20, PW - 52, 44, head + ("" if k == 0 else
             f" <span style='color:{GRAY};font-size:24px;font-weight:normal'>(schematic)</span>"),
             size=34, color=ORANGE, bold=True)
        cx, cy = px + PW / 2 - 66, y + 70 + (PH - 70 - 128) / 2
        if k == 0:
            # the example question's four scored attempts (math_test_algebra_1199, s1..s4): stated confidence
            # from fix_mistral_math/meta.jsonl (post_conf), probe P(right) from
            # answersite/temporal_sites_mistral_math.json per_record.retrospective. s0 has no probe score.
            atts = [(100, 0.99987, True), (90, 0.00145, False), (100, 0.99998, True), (90, 0.99992, True)]
            ax0, ax1 = px + 46, px + PW - 46
            rows = [("What it says", "stated confidence", INK, lambda a: a[0] / 100, ["0", "50", "100"], y + 170),
                    ("What the probe reads", "chance it&#8217;s right", ORANGE, lambda a: a[1], ["0%", "50%", "100%"],
                     y + 330)]
            for lab, sub, col, val, ticks, ay in rows:
                text(px + 26, ay - 96, PW - 52, 34, f"<b style='color:{col}'>{lab}</b> &nbsp;"
                     f"<span style='color:{GRAY};font-size:22px'>{sub}</span>", size=26)
                arrow(ax0, ay, ax1, ay, color=LINE, sw=3, head=False)
                for t_i, tl in enumerate(ticks):
                    tx_ = ax0 + t_i * (ax1 - ax0) / 2
                    arrow(tx_, ay - 6, tx_, ay + 6, color=LINE, sw=3, head=False)
                    text(tx_ - 40, ay + 10, 80, 26, tl, size=20, color=GRAY, align="center")
                stacks = {}
                for a in sorted(atts, key=lambda a: a[2]):              # wrong first, nearest the axis
                    xx = ax0 + val(a) * (ax1 - ax0)
                    kx = round(xx / 8)
                    n = stacks.get(kx, 0); stacks[kx] = n + 1
                    yy = ay - 16 - n * 24
                    dot(xx, yy, GREEN if a[2] else RED, r=11)
                    if not a[2]:
                        cell(f"ellipse;whiteSpace=wrap;html=1;fillColor=none;strokeColor={INK};strokeWidth=3;",
                             round(xx - 19, 1), round(yy - 19, 1), 38, 38)
        else:
            arrow(cx - 125 * SC * u[0], cy - 125 * SC * u[1], cx + 150 * SC * u[0], cy + 150 * SC * u[1], color=ORANGE, sw=4,
                  dashed=True, opacity=40)
            text(cx + 150 * SC * u[0] + 10, cy + 150 * SC * u[1] - 30, 150, 64, "removed", size=24, color=ORANGE,
                 bold=True, valign="middle")
            arrow(cx - 110 * SC * v[0], cy - 110 * SC * v[1], cx + 110 * SC * v[0], cy + 110 * SC * v[1], color=LINE, sw=3, head=False)
            for s, t, ok in pts:
                j = rng.uniform(-10, 10)
                dot(cx + t * v[0] + j * u[0], cy + t * v[1] + j * u[1], GREEN if ok else RED)
        text(px + 26, y + PH - (92 if k == 0 else 118), PW - 52, 104, cap, size=27)
    arrow(x + PW + 10, y + PH / 2, x + PW + PG - 10, y + PH / 2, color=INK, sw=6)
    y += PH + 36

    # the edit itself (paper, appendix "Intervention"): mean-centred scaling along the right-minus-wrong direction
    # steer_confidence.py: w_raw = mean(X[ok]) - mean(X[fail]) on raw post_dtoken states at the read layer
    # (no standardization, no PCA), fit half of the questions; mu = mean(X_fit @ w_hat) in the same-cell run.
    eq_rows = [("ŵ", "unit vector: mean right&#8209;answer state minus mean wrong&#8209;answer state (not the probe)"),
               ("", "in the full residual stream (no PCA), fit on the other half of the questions"),
               ("μ", "the average of h·ŵ over the fit half: one fixed number"),
               ("g", "0 = mean ablation: every answer moves to μ, so right and wrong match along ŵ"),
               ("", "1 leaves it, 2 and 4 amplify. The rest of h is untouched.")]
    EQ_H = 18 + 40 + 6 + 50 + 10 + len(eq_rows) * 36 + (len(eq_rows) - 1) * 6 + 20
    box(x, y, COL_W, EQ_H, "", fill=CREAM, stroke="none", sw=0)
    text(x + 24, y + 18, COL_W - 48, 40, "Erase = mean ablation along the difference&#8209;of&#8209;means direction ŵ",
         size=30, bold=True, valign="middle")
    text(x, y + 18 + 40 + 6, COL_W, 50, "h &larr; h + (g &minus; 1) (h·ŵ &minus; μ) ŵ", size=38, align="center",
         valign="middle")
    ry = y + 18 + 40 + 6 + 50 + 10
    for k, v in eq_rows:
        text(x + 24, ry, 60, 36, k, size=28, color=ORANGE, bold=True, align="center")
        text(x + 94, ry, COL_W - 118, 36, v, size=26)
        ry += 36 + 6
    y += EQ_H + 14
    text(x, y, COL_W, 36, "<b>Control.</b> The same edit along a random direction of the same size.", size=27)
    y += 36 + 18
    print("kbs col1 slack above the note:", BOTTOM - 34 - y)
    y = max(y, BOTTOM - 34)
    text(x, y, COL_W, 34, "Thinking mode off, except in the answer turn of the Qwen3.6 and GLM steering runs.",
         size=24, color=GRAY)
    y += 34
    print("kbs col1 ends at", y, "of", BOTTOM)

    # ---------------- column 2 ----------------
    x = COL_X[1]
    y = section(1, TOP_Y, 3, "Results")
    # each result: a question, its chart, then a one-line answer tile
    q = lambda n, t: f"<span style='color:{ORANGE}'>Q{n}</span>&nbsp; {t}"
    text(x, y, COL_W, 44, q(1, "Does the hidden state know more than the stated confidence?"), size=31, bold=True)
    y += 54
    _, iw, ih = image(img("q1_setups.png"), x + (COL_W - 1100) / 2, y, w=1100)
    y += ih + 12
    box(x, y, COL_W, 140,
        f"<b style='color:{ORANGE};font-size:34px'>In 12 of 16 setups, the hidden state beats stated confidence "
        "at predicting correctness.</b>"
        "<div style='height:8px'></div>"
        f"<span style='color:{GRAY};font-size:26px'>Setup = one model on one task. Mean gap 0.10; on MATH, 0.20.</span>",
        fill=CREAM, stroke="none", sw=0, size=26, align="left", valign="middle", spacing=24)
    y += 140 + 30
    text(x, y, COL_W, 44, q(2, "Does the stated confidence use it? Erase ŵ, Mistral on MATH."), size=31, bold=True)
    y += 54
    pw = 840
    _, iw, ih = image(img("q2_erase.png"), x + (COL_W - pw) / 2, y, w=pw)
    y += ih + 12
    # hedged to what the paper supports: in this cell the probe beats self-report only across questions
    box(x, y, COL_W, 150,
        f"<b style='color:{ORANGE};font-size:34px'>Erase ŵ, and stated confidence&#8217;s AUROC falls from "
        "0.84 to 0.56.</b>"
        "<div style='height:8px'></div>"
        f"<span style='color:{GRAY};font-size:26px'>A random direction changes nothing. ŵ may encode question "
        "difficulty.</span>",
        fill=CREAM, stroke="none", sw=0, size=26, align="left", valign="middle", spacing=24)
    y += 150 + 12
    text(x, y, COL_W, 36, "<b>Other models.</b> GLM: no effect. Qwen3.6: report already flat. "
         "Gemma&#8209;4: too few failures.", size=T_SMALL, color=GRAY)
    y += 36 + 26
    text(x, y, COL_W, 44, q(3, "Which layers carry the signal?"), size=31, bold=True)
    y += 54
    # depth figure beside its text
    fw = 600
    _, iw, ih = image(img("c31.png"), x, y, w=fw)
    text(x + fw + 30, y, COL_W - fw - 30, ih,
         f"<b style='color:{ORANGE};font-size:34px'>Nearly all of them, so our 70% layer wasn&#8217;t "
         "cherry&#8209;picked.</b><br><br>"
         f"<span style='color:{GRAY};font-size:26px'>Dot: our 70% layer.</span>",
         size=30, valign="middle")
    y += ih

    # bottom of the column: one section, "Conclusion and next steps", one short line per bullet
    bul = f"<span style='color:{ORANGE}'>&#9679;</span>&nbsp; "
    gap = "<div style='height:10px'></div>"
    concl = [("The state knows more than the report:", "the probe wins in 12 of 16 setups."),
             ("On Mistral, erasing one direction", "takes most of it out of the report."),
             ("", "That direction may be question difficulty, not per&#8209;attempt error."),
             ("New:", "erase a direction, measure what the report loses.")]
    nxt = [("Difficulty or per&#8209;attempt error?", "Erase each part separately."),
           ("Commitment or correctness?", "Which one does the report follow?"),
           ("More models, more controls:", "a second dense model; all four controlled.")]
    line = lambda b, r: bul + (f"<b>{b}</b> " if b else "") + r
    CB = 22 + 4 * 36 + 3 * 10 + 22
    NB = 40 + 8 + 36 + 10 + 3 * 36 + 2 * 10 + 10 + 36
    nb_top = BOTTOM - NB
    cb_top = nb_top - 22 - CB
    sec_y = cb_top - 108
    section(1, sec_y, 4, "Conclusion and next steps")
    box(x, cb_top, COL_W, CB, gap.join(line(b, r) for b, r in concl),
        fill=TINT, stroke=ORANGE, sw=5, size=29, align="left", valign="middle", spacing=22)
    text(x, nb_top, COL_W, 40, "Next steps", size=30, color=ORANGE, bold=True)
    text(x, nb_top + 48, COL_W, NB - 48,
         f"<i style='color:{GRAY}'>Open questions: try them with our code, or work on them with us.</i>" + gap
         + gap.join(line(b, r) for b, r in nxt) + gap
         + f"<span style='color:{GRAY}'>Code, prompts, and every per&#8209;cell number: repository link to be added.</span>",
         size=29)
    print("kbs col2 text ends at", y, "; section 4 header at", sec_y, "slack", sec_y - 24 - y)


if __name__ == "__main__":
    which, out = sys.argv[1], sys.argv[2]
    {"gg": geogenbench, "kbs": kbs}[which]()
    write(out, "poster")
