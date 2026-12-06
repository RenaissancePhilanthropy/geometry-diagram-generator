"""Poster-sized versions of two GeoGenBench figures.

Usage: python3 -I prep_gg_images.py
       (writes img_gg/c10_poster.png, c11_poster.png, grader_kappa.png, results_bars.png)

c10 / c11 (the PASS and FAIL drawings): the original renders have ~20 px point labels on a 900 px
canvas, which print at about 3 mm. This keeps every line and point where it is, thickens the strokes,
replaces each label with the same letter at twice the size in the same spot, and trims the margin.

grader_kappa.png replaces c41.png (agreement between the grader and the two raters, by tier) in the
poster palette with labels large enough to read. Numbers: paper/appendices/E_human_study.tex,
tab:human_subgroup (T1 0.651, T2 0.160, T3 0.796) and the pooled kappa = 0.455 against the
pre-registered 0.70.

results_bars.png replaces c44.png (strict pass rate, raw TikZ vs the scaffold) with larger type.
Numbers: paper/workshop_geogenbench.tex, tab:headline.
"""
import os
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
G = lambda n: os.path.join(HERE, "img_gg", n)
FONT = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"

# label centre in the original image (to erase), new centre (to draw), per drawing
LABELS = {
    "c10": [("A", (516, 131), (516, 96)), ("B", (124, 802), (104, 830)),
            ("H", (515, 802), (516, 840)), ("C", (776, 802), (796, 830))],
    "c11": [("A", (133, 108), (133, 70)), ("H", (133, 555), (133, 610)),
            ("B", (250, 555), (262, 592)), ("C", (797, 553), (808, 590))],
}


# FAIL drawing only: show the error in red. BC extended (dashed) from B out to H, and a ring around H,
# which lies off segment BC, so point_on_segment(H, B, C) fails. Original-image coordinates.
MARKS = {"c11": {"extend": ((279, 535), (133, 535)), "ring": ((133, 535), 38)}}
RED = (208, 74, 58)


def relabel(name, size=46, erase=15, pad=50, thicken=3):
    im = Image.open(G(name + ".png")).convert("L")
    d = ImageDraw.Draw(im)
    for _, (cx, cy), _ in LABELS[name]:
        d.rectangle((cx - erase, cy - erase, cx + erase, cy + erase), fill=255)
    im = im.filter(ImageFilter.MinFilter(thicken))           # strokes thicker on each side
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(FONT, size)
    for ch, _, (nx, ny) in LABELS[name]:
        d.text((nx, ny), ch, fill=0, font=font, anchor="mm")
    inv = im.point(lambda v: 255 if v < 215 else 0)
    x0, y0, x1, y1 = inv.getbbox()
    im = im.convert("RGB")
    mk = MARKS.get(name)
    if mk:
        d = ImageDraw.Draw(im)
        (ax_, ay_), (bx_, by_) = mk["extend"]
        dash, gapl = 16, 11
        n = int(abs(ax_ - bx_) // (dash + gapl)) + 1
        for i in range(n):                                   # dashed red extension of BC, B -> H
            xa = ax_ - i * (dash + gapl)
            xb = max(bx_, xa - dash)
            if xa <= bx_:
                break
            d.line((xa, ay_, xb, by_), fill=RED, width=7)
        (hx, hy), r = mk["ring"]
        d.ellipse((hx - r, hy - r, hx + r, hy + r), outline=RED, width=7)
        x0, y0 = min(x0, hx - r - 4), min(y0, hy - r - 4)
    im = im.crop((max(0, x0 - pad), max(0, y0 - pad), min(im.width, x1 + pad), min(im.height, y1 + pad)))
    im.save(G(name + "_poster.png"))
    print("wrote", name + "_poster.png", im.size)


def grader_chart():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ORANGE, INK, GRAY, LINE = "#F87248", "#131318", "#737382", "#B8B8C0"
    plt.rcParams.update({"font.family": "Liberation Sans", "axes.spines.top": False, "axes.spines.right": False,
                         "axes.edgecolor": LINE, "xtick.color": INK, "ytick.color": INK, "axes.labelcolor": INK})
    tiers = ["T1", "T2", "T3"]          # the tiers are spelled out right above this chart on the poster
    k = [0.651, 0.160, 0.796]
    fig, ax = plt.subplots(figsize=(4.4, 3.8), dpi=240)   # small figure, large type: placed ~560 px wide
    bars = ax.bar(range(3), k, width=0.62, color=["#C9C9D1", ORANGE, "#C9C9D1"], zorder=2)
    for b, v in zip(bars, k):
        cx = b.get_x() + b.get_width() / 2
        if v < 0.3:                                   # T2: label above the short orange bar
            ax.text(cx, v + 0.03, f"{v:.2f}", ha="center", va="bottom", fontsize=22, fontweight="bold", color=ORANGE)
        else:                                         # T1, T3: label inside the bar, clear of the lines
            ax.text(cx, v - 0.035, f"{v:.2f}", ha="center", va="top", fontsize=22, fontweight="bold", color=INK)
    # reference lines, labelled over the empty space above the T2 bar
    ax.axhline(0.70, color=INK, lw=1.8, ls=(0, (5, 4)), zorder=1)
    ax.text(1, 0.725, "target 0.70", ha="center", va="bottom", fontsize=16, color=INK)
    ax.axhline(0.455, color=GRAY, lw=1.8, ls=(0, (2, 3)), zorder=1)
    ax.text(1, 0.43, "all: 0.46", ha="center", va="top", fontsize=16, color=GRAY)
    ax.set_xticks(range(3))
    ax.set_xticklabels(tiers, fontsize=20, fontweight="bold")
    # what each tier is, under its name, so the chart reads on its own
    for i, sub in enumerate(["single\nshape", "+ one\nconstruction", "several\ncombined"]):
        ax.annotate(sub, xy=(i, 0), xycoords=("data", "axes fraction"), xytext=(0, -26),
                    textcoords="offset points", ha="center", va="top", fontsize=15, color=GRAY,
                    linespacing=1.0)
    ax.set_ylim(0, 1.0)
    ax.set_yticks([0, 0.5, 1.0])
    ax.set_yticklabels(["0", "0.5", "1"])
    ax.tick_params(axis="y", labelsize=17)
    ax.tick_params(axis="x", length=0)
    ax.set_ylabel("agreement with labelers (κ)", fontsize=17)
    ax.grid(axis="y", color="#ECECEF", lw=0.8, zorder=0)
    fig.tight_layout()
    fig.savefig(G("grader_kappa.png"), facecolor="white")
    plt.close(fig)
    print("wrote grader_kappa.png")


def results_chart():
    """Strict pass rate per model, raw TikZ vs the scaffold (paper tab:headline), replacing c44.png."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    ORANGE, INK, GRAY, LINE, BAR = "#F87248", "#131318", "#737382", "#B8B8C0", "#C9C9D1"
    plt.rcParams.update({"font.family": "Liberation Sans", "axes.spines.top": False, "axes.spines.right": False,
                         "axes.edgecolor": LINE, "xtick.color": INK, "ytick.color": INK, "axes.labelcolor": INK})
    models = ["GPT-5.5", "Claude Sonnet 4.6", "Claude Opus 4.7", "Gemini 2.5 Pro", "Claude Haiku 4.5", "Gemini 2.5 Flash"]
    raw = [91.9, 81.2, 71.6, 58.4, 70.5, 35.9]
    scaf = [94.1, 93.4, 93.3, 83.1, 75.3, None]          # Flash: blocked at the API (schema too large)
    fig, ax = plt.subplots(figsize=(6.6, 4.9), dpi=240)
    hb = 0.36
    for i, (r, sc) in enumerate(zip(raw, scaf)):
        yy = len(models) - 1 - i
        ax.barh(yy + hb / 2, r, height=hb, color=BAR, zorder=2)
        ax.text(r + 1, yy + hb / 2, f"{r:.0f}%", va="center", fontsize=13, color=GRAY)
        if sc is None:
            ax.text(1.5, yy - hb / 2, "blocked at the API", va="center", fontsize=13, color=GRAY, style="italic")
        else:
            ax.barh(yy - hb / 2, sc, height=hb, color=ORANGE, zorder=2)
            star = "*" if models[i] == "Gemini 2.5 Pro" else ""      # tab:headline: partial coverage (N = 1,140)
            ax.text(sc + 1, yy - hb / 2, f"{sc:.0f}%{star}", va="center", fontsize=13, color=ORANGE, fontweight="bold")
    # the three frontier models with the scaffold, within one point of each other
    top = len(models) - 1
    ax.add_patch(Rectangle((92.3, top - 2 - hb - 0.07), 16.7, 2 + hb + 0.09, fill=False, ec=ORANGE, lw=2,
                           ls=(0, (4, 3)), zorder=3, clip_on=False))
    ax.set_ylim(-0.8, len(models) - 0.4)
    ax.set_yticks(range(len(models)))
    ax.set_yticklabels(models[::-1], fontsize=15)
    ax.tick_params(axis="y", length=0)
    ax.set_xlim(0, 110)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.tick_params(axis="x", labelsize=14)
    ax.set_xlabel("strict pass rate (%)", fontsize=15)
    ax.grid(axis="x", color="#ECECEF", lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    h1 = plt.Rectangle((0, 0), 1, 1, color=BAR, label="raw TikZ")
    h2 = plt.Rectangle((0, 0), 1, 1, color=ORANGE, label="typed representation first (the scaffold)")
    fig.legend(handles=[h1, h2], loc="upper center", ncol=2, frameon=False, fontsize=14, bbox_to_anchor=(0.56, 1.0))
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(G("results_bars.png"), facecolor="white")
    plt.close(fig)
    print("wrote results_bars.png")


if __name__ == "__main__":
    relabel("c10", size=76, erase=15, thicken=5)
    relabel("c11", size=70, thicken=5)
    grader_chart()
    results_chart()
