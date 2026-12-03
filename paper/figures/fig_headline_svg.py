"""Headline figure draft (3 Dec 2026, Andrea). NeuroAgent-9B is our model: Qwen3.5-9B trained with the policy reward,
0.06 per useless test (name chosen by Andrea, 3 Dec). Shows the share of ordered tests that the physicians' policy justifies, and
how many cases reach the right diagnosis with a given share of the required tests. Real data, NeuroBench test split
(119 cases x 3 seeds), draft policies (not reportable until physician approval). Awaiting Andrea's approval; where it
goes (Fig. 3 or Fig. 6) is still to decide.

Run:  uv run --no-project --with pillow python paper/figures/fig_headline_svg.py  (writes fig-headline.svg/.pdf)
Data: paper/results/case_stats/{headline,curves,intervals}.csv, written by paper/results/case_stats.py.

  a  justified orders, one bar per model with its 95% interval (cases resampled), Qwen3.5-9B set-ups at the top,
     larger untrained models below; correct diagnoses printed at the right of each row.
  b  correct diagnoses against useless tests per case (tests the policy does not ask for), one point per model
     with its 95% intervals (cases resampled), the Qwen3.5-9B set-ups only (same size, so the set-up is the only
     difference); up and to the left is better. Replaced the curve of right diagnoses
     by share of required tests on 3 Dec (Andrea): there imitation training and the panel lie above NeuroAgent-9B.
"""

from __future__ import annotations

import csv
from pathlib import Path

import svgkit as k
from svgkit import BASE, BLACK, GRID, MODEL_A, MODEL_B, MUTED, ROW, S, SKY

DATA = Path(__file__).resolve().parents[1] / "results" / "case_stats"
head = {r["model"]: r for r in csv.DictReader(open(DATA / "headline.csv"))}
dx = {r["model"]: float(r["mean"]) for r in csv.DictReader(open(DATA / "intervals.csv")) if r["metric"] == "diagnosis"}
curves: dict[str, list[tuple[float, float]]] = {}
for r in csv.DictReader(open(DATA / "curves.csv")):
    curves.setdefault(r["model"], []).append((float(r["threshold"]), float(r["share"])))

SFT = "#5A6068"   # imitation training: dark grey, distinct from the black of the larger models
# (key in case_stats, label, colour, dash)
SAME = [
    ("qwen-A", "NeuroAgent-9B", MODEL_A, None),
    ("qwen-panel", "Multi-agent panel", SKY, None),
    ("qwen-sft", "Imitation training", SFT, "3 5"),
    ("qwen-rules", "Rules in the prompt", BASE, "10 6"),
    ("qwen-untrained", "Untrained", BASE, None),
    ("qwen-B1", "Outcome reward, run 1", MODEL_B, None),
    ("qwen-B2", "Outcome reward, run 2", MODEL_B, "10 6"),
]
LARGE = [("qwen3.8-27b", "Qwen3.8-27B"), ("gemma-31b", "Gemma 4 31B"), ("granite-30b", "Granite 4.1 30B"),
         ("llama-70b", "Llama 3.3 70B (FP8)")]

A_W = 900
B_X, B_W = A_W + k.GAP, k.W - A_W - k.GAP
H = 760


def inner(x, y, w, h):
    cx, cy, cw, ch = x + k.PAD, y + k.HEAD, w - 2 * k.PAD, h - k.HEAD - k.PAD
    k.card(cx, cy, cw, ch)
    return cx, cy, cw, ch


def draw_a():
    k.panel(0, 0, A_W, H, "a", "Ordered tests that the physicians' policy justifies")
    cx, cy, cw, ch = inner(0, 0, A_W, H)
    rows = [(m, lab, col) for m, lab, col, _ in SAME] + [None] + [(m, lab, BLACK) for m, lab in LARGE]
    name_w = max(k.width(r[1]) for r in rows if r)
    dx_w = k.width("Correct diagnoses")
    x0 = cx + 24 + name_w + 18
    x1 = cx + cw - 24 - dx_w - 24
    top = cy + 40 + ROW
    bottom = cy + ch - 96
    k.text(cx + 24, cy + 40, "Qwen3.5-9B (9B parameters)", bold=True)
    k.text(cx + cw - 24, cy + 40, "Correct diagnoses", bold=True, anchor="end")
    step = (bottom - top) / len(rows)
    X = lambda v: x0 + v / 0.6 * (x1 - x0)          # axis 0-60%
    for v in (0, 0.2, 0.4, 0.6):
        k.line(X(v), top - 8, X(v), bottom, stroke=GRID, sw=1.2)
    for i, row in enumerate(rows):
        y = top + i * step + step / 2
        if row is None:
            k.text(cx + 24, y + S * 0.36, "Larger untrained models", bold=True)
            continue
        m, lab, col = row
        h = head[m]
        v, lo, hi = float(h["justified_share"]), float(h["ci_low"]), float(h["ci_high"])
        bh = step * 0.56
        k.rect(x0, y - bh / 2, X(v) - x0, bh, col, rx=3)
        k.line(X(lo), y, X(hi), y, stroke=MUTED if col != BLACK else "#7A828C", sw=1.6)
        k.line(X(lo), y - 7, X(lo), y + 7, stroke=MUTED, sw=1.6)
        k.line(X(hi), y - 7, X(hi), y + 7, stroke=MUTED, sw=1.6)
        k.text(X(hi) + 10, y + S * 0.36, f"{100 * v:.0f}%", bold=m == "qwen-A")
        k.text(x0 - 18, y + S * 0.36, lab, anchor="end", bold=m == "qwen-A")
        k.text(cx + cw - 24, y + S * 0.36, f"{100 * dx[m]:.0f}%", anchor="end", bold=m == "qwen-A")
    k.line(x0, bottom, x1, bottom)
    for v in (0, 0.2, 0.4, 0.6):
        k.line(X(v), bottom, X(v), bottom + 10)
        k.text(X(v), bottom + 10 + S * 1.05, f"{100 * v:.0f}", anchor="middle")
    k.text((x0 + x1) / 2, bottom + 10 + S * 2.4, "Justified orders (% of the tests ordered)", anchor="middle")


# label placement per point: (dx, dy, anchor) in units from the marker centre
PLACE = {
    "qwen-A": (20, -16, "start"), "qwen-panel": (10, -24, "end"), "qwen-sft": (-16, 8, "end"),
    "qwen-rules": (0, -24, "middle"), "qwen-untrained": (0, 34, "middle"), "qwen-B1": (-24, 32, "middle"),
    "qwen-B2": (0, 34, "middle"),
}
HOLLOW = {"qwen-rules", "qwen-B2"}


def draw_b():
    k.panel(B_X, 0, B_W, H, "b", "Right diagnoses without useless tests")
    cx, cy, cw, ch = inner(B_X, 0, B_W, H)
    px0, px1 = cx + 110, cx + cw - 36
    py0, py1 = cy + 48, cy + ch - 96
    XMAX, YMIN = 5.0, 0.75
    X = lambda v: px0 + v / XMAX * (px1 - px0)
    Y = lambda v: py1 - (v - YMIN) / (1 - YMIN) * (py1 - py0)
    iv = {}
    for r in csv.DictReader(open(DATA / "intervals.csv")):
        iv[(r["model"], r["metric"])] = (float(r["mean"]), float(r["ci_low"]), float(r["ci_high"]))
    for v in (0.75, 0.8, 0.85, 0.9, 0.95, 1.0):
        k.line(px0, Y(v), px1, Y(v), stroke=GRID, sw=1.2)
        k.line(px0 - 10, Y(v), px0, Y(v))
        k.text(px0 - 16, Y(v) + S * 0.36, f"{100 * v:.0f}", anchor="end")
    for t in range(6):
        k.line(X(t), py1, X(t), py1 + 10)
        k.text(X(t), py1 + 10 + S * 1.05, str(t), anchor="middle")
    k.line(px0, py1, px1, py1)
    k.line(px0, py0, px0, py1)
    k.text((px0 + px1) / 2, py1 + 10 + S * 2.4, "Useless tests per case (the policy does not ask for them)", anchor="middle")
    k.text(cx + 30, (py0 + py1) / 2, "Correct diagnoses (%)", anchor="middle", rotate=-90)
    k.text(px1 - 8, py0 + 6 + S * 0.72, "better", anchor="end", fill=MUTED)
    pts = [(m, lab, col, m in HOLLOW) for m, lab, col, _ in SAME]   # same size only: the set-up is the difference
    boxes = []
    for m, lab, col, hollow in pts:
        (x, xl, xh), (y, yl, yh) = iv[(m, "unjustified_actions")], iv[(m, "diagnosis")]
        k.line(X(xl), Y(y), X(xh), Y(y), stroke=MUTED, sw=1.4)
        k.line(X(x), Y(yl), X(x), Y(yh), stroke=MUTED, sw=1.4)
    for m, lab, col, hollow in reversed(pts):   # NeuroAgent-9B drawn last, on top
        (x, _, _), (y, _, _) = iv[(m, "unjustified_actions")], iv[(m, "diagnosis")]
        big = m == "qwen-A"
        shape = "square" if col == BLACK else "circle"
        if hollow:
            k.marker(X(x), Y(y), shape, "#FFFFFF", r=10, stroke=col, sw=3)
        else:
            k.marker(X(x), Y(y), shape, col, r=15 if big else 10)
        dx_, dy_, anc = PLACE[m]
        tx, ty = X(x) + dx_, Y(y) + dy_ + S * 0.36
        w = k.width(lab, big)
        x0 = tx if anc == "start" else tx - w if anc == "end" else tx - w / 2
        k.rect(x0 - 3, ty - S * 0.78, w + 6, S * 1.0, "#FFFFFF", rx=3)   # clears the interval lines under the label
        k.text(tx, ty, lab, anchor=anc, bold=big)
        boxes.append((lab, x0, ty - S * 0.75, x0 + w, ty + S * 0.2))
        assert px0 < x0 and x0 + w < px1 + 30, lab
    for a in range(len(boxes)):
        for b in range(a + 1, len(boxes)):
            A, B = boxes[a], boxes[b]
            assert A[3] < B[1] or B[3] < A[1] or A[4] < B[2] or B[4] < A[2], (A[0], B[0])


draw_a()
draw_b()
pdf = k.save(Path(__file__).with_name("fig-headline.svg"), H)
print(f"wrote {pdf} · 180 x {H / 10:.0f} mm")
