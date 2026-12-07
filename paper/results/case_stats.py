"""Case-level statistics of the paper's NeuroBench runs: confidence intervals, paired comparisons, classes of
correct diagnoses and per-condition means. Reads the per-case rewards.jsonl of every seed; stdlib only.

    python paper/results/case_stats.py --runs /eos/project-d/diagbox/dvc/aprotani/medical-agents/runs

Method (2 Dec 2026, Andrea's go-ahead for case-level intervals on every model):
- Each case is first averaged over its seeds, so the unit of resampling is the case (119 on the test set).
- 95% interval of a model's mean: percentile bootstrap over cases, 10,000 resamples, fixed seed.
- Paired comparison of two models on the same cases (the paper plan of 18 Nov, Andrea 3 Dec): the per-case
  difference with its bootstrap interval; P from the Wilcoxon signed-rank test, or for correct diagnoses from the
  exact McNemar test on right/wrong per case (right = right in at least 2 of the 3 seeds); Benjamini-Hochberg
  correction over every comparison of a figure (all metrics and pairs together).
- Classes of the episodes (each episode in exactly one class, first match wins): wrong diagnosis; correct but
  unsafe (a safety cap or safety < 1); correct, required work-up incomplete; correct, complete, with useless
  tests; correct, complete, no useless test. Episodes that did not finish count as wrong diagnosis.
- Headline measure (Andrea, 3 Dec 2026): the share of ordered tests that the physicians' policy justifies (pooled
  ratio; interval by resampling cases; paired Wilcoxon on per-case shares). Curves: share of episodes with the
  right diagnosis and at least a given share of the required tests, thresholds 0 to 1 by 0.05.
Policies are drafts until physician approval: nothing here is reportable yet.
MIMIC runs are never read here (they stay on rockhopper under their own rules).
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import random
import re
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
METRICS = {  # name -> how to read it from one rewards.jsonl line
    "scalar": lambda r: r["reward"]["scalar"],
    "diagnosis": lambda r: r["reward"]["diagnosis"],
    "required_action_coverage": lambda r: r["reward"]["required_action_coverage"],
    "unjustified_actions": lambda r: r["reward"]["unjustified_actions"],
    "tool_calls": lambda r: r["tool_calls"],
    "cost_usd": lambda r: r["total_cost_usd"],
    "safety": lambda r: r["reward"]["safety"],
}
CLASSES = ["wrong diagnosis", "correct, unsafe", "correct, required work-up incomplete",
           "correct, complete, useless tests", "correct, complete, no useless test"]
B, SEED = 10_000, 20261202
SEEDDIR = re.compile(r"(?:/seed-|-s)\d+$")

# Models: the rows of the paper's test-set tables (source = campaign, label as in summary.csv).
MODELS = {
    "qwen-untrained": ("inference_20261202", "test/untrained"),
    "qwen-A": ("inference_20261202", "test/policy-p06"),
    "qwen-B1": ("inference_20261202", "test/outcome-s1"),
    "qwen-B2": ("inference_20261202", "test/outcome-s2"),
    "qwen-rules": ("baselines_test_20261125", "qwen3.5-9b/rules"),
    "qwen-sft": ("sft_served_20261129", "test/v3"),
    "qwen-panel": ("baselines_test_20261125", "qwen3.5-9b/panel"),
    "qwen-no-test": ("baselines_test_20261125", "qwen3.5-9b/no-test"),
    "gemma-e4b": ("baselines_test_20261125", "gemma-4-e4b/untrained"),
    "granite-8b": ("baselines_test_20261125", "granite-4.1-8b/untrained"),
    "qwen3.8-27b": ("baselines_test_20261125", "qwen3.8-27b/untrained"),
    "qwen3.8-27b-rules": ("baselines_test_20261125", "qwen3.8-27b/rules"),
    "qwen3.8-27b-panel": ("baselines_test_20261125", "qwen3.8-27b/panel"),
    "gemma-31b": ("baselines_test_20261125", "gemma-4-31b/untrained"),
    "gemma-31b-rules": ("baselines_test_20261125", "gemma-4-31b/rules"),
    "gemma-31b-panel": ("baselines_test_20261125", "gemma-4-31b/panel"),
    "granite-30b": ("baselines_test_20261125", "granite-4.1-30b/untrained"),
    "granite-30b-rules": ("baselines_test_20261125", "granite-4.1-30b/rules"),
    "granite-30b-panel": ("baselines_test_20261125", "granite-4.1-30b/panel"),
    "llama-70b": ("llama_rerun_20261129", "llama-3.3-70b/untrained"),
    "llama-70b-rules": ("llama_rerun_20261129", "llama-3.3-70b/rules"),
    "llama-70b-panel": ("llama_rerun_20261129", "llama-3.3-70b/panel"),
    "qwen3.5-27b": ("baselines_test_20261125", "qwen3.5-27b/untrained"),
    "qwen3.5-27b-rules": ("baselines_test_20261125", "qwen3.5-27b/rules"),
    "qwen3.5-27b-panel": ("baselines_test_20261125", "qwen3.5-27b/panel"),
    "medgemma-26b": ("baselines_test_20261125", "medgemma-2-26b/untrained"),
    "qwen4-35b": ("baselines_test_20261125", "qwen4-35b/untrained"),
    "gpt-oss-120b": ("baselines_test_20261125", "gpt-oss-120b/untrained"),
    "glm-5.3-flash": ("baselines_test_20261125", "glm-5.3-flash/untrained"),
    "glm-5.3-flash-single": ("baselines_test_20261125", "glm-5.3-flash/single"),
    "qwen-free-order": ("free_order_test_20261203", "untrained"),
    "qwen-A-free-order": ("free_order_test_20261203", "policy-p06"),
    "qwen-B1-free-order": ("free_order_test_20261203", "outcome-s1"),
    "qwen-B2-free-order": ("free_order_test_20261203", "outcome-s2"),
}
# Families of paired comparisons (Benjamini-Hochberg within each): (figure, [(model, reference), ...]).
FAMILIES = {
    "fig3: the two rewards": [("qwen-A", "qwen-untrained"), ("qwen-B1", "qwen-untrained"),
                              ("qwen-B2", "qwen-untrained"), ("qwen-A", "qwen-B1"), ("qwen-A", "qwen-B2")],
    "fig6: where the gain comes from": [("qwen-A", "qwen-rules"), ("qwen-A", "qwen-sft"), ("qwen-A", "qwen-panel"),
                                        ("qwen-A", "qwen3.5-27b"), ("qwen-A", "qwen3.5-27b-rules"),
                                        ("qwen-A", "qwen3.5-27b-panel"),
                                        ("qwen-A", "qwen3.8-27b"), ("qwen-A", "qwen3.8-27b-rules"),
                                        ("qwen-A", "qwen3.8-27b-panel")],
    "fig2: untrained models against Qwen3.5-9B": [(m, "qwen-untrained") for m in
                                                  ("gemma-e4b", "granite-8b", "qwen3.5-27b", "qwen3.8-27b", "gemma-31b",
                                                   "granite-30b", "llama-70b", "gpt-oss-120b", "medgemma-26b",
                                                   "qwen4-35b", "glm-5.3-flash", "glm-5.3-flash-single")],
}


def load(runs: Path, campaign: str, label: str) -> dict[str, list[dict]]:
    """case_id -> one rewards line per seed."""
    out: dict[str, list[dict]] = {}
    base = str(runs / campaign / label)
    files = [f for f in glob.glob(base + "/*/rewards.jsonl") + glob.glob(base + "-s*/rewards.jsonl")
             if SEEDDIR.search(str(Path(f).parent)) and SEEDDIR.sub("", str(Path(f).parent)) == str(runs / campaign / label)]
    if not files:
        raise SystemExit(f"no rewards.jsonl for {campaign}/{label}")
    for f in sorted(files):
        for line in Path(f).read_text().splitlines():
            r = json.loads(line)
            out.setdefault(r["case_id"], []).append(r)
    return out


def classify(r: dict) -> str:
    w = r.get("reward") or {}
    if r.get("status") != "completed" or w.get("diagnosis", 0) < 1:
        return CLASSES[0]
    if w.get("caps_applied") or w.get("safety", 1) < 1:
        return CLASSES[1]
    if w.get("required_action_coverage_exact", 0) < 1:
        return CLASSES[2]
    if w.get("unjustified_actions", 0) > 0:
        return CLASSES[3]
    return CLASSES[4]


def per_case(data: dict[str, list[dict]], metric: str) -> dict[str, float]:
    return {c: statistics.fmean(METRICS[metric](r) for r in rs) for c, rs in data.items()}


def boot_ci(values: list[float], rng: random.Random) -> tuple[float, float]:
    n = len(values)
    means = sorted(statistics.fmean(rng.choices(values, k=n)) for _ in range(B))
    return means[int(0.025 * B)], means[int(0.975 * B) - 1]


def wilcoxon_p(diffs: list[float]) -> float:
    """Two-sided Wilcoxon signed-rank test: zero differences dropped, tied ranks averaged, normal
    approximation with tie correction and continuity correction (n >= 100 cases here)."""
    d = [x for x in diffs if abs(x) > 1e-12]
    n = len(d)
    if n == 0:
        return 1.0
    order = sorted(range(n), key=lambda i: abs(d[i]))
    ranks, ties, i = [0.0] * n, 0.0, 0
    while i < n:
        j = i
        while j + 1 < n and abs(abs(d[order[j + 1]]) - abs(d[order[i]])) < 1e-12:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        t = j - i + 1
        ties += t**3 - t
        i = j + 1
    w_plus = sum(r for r, x in zip(ranks, d) if x > 0)
    mean = n * (n + 1) / 4
    var = n * (n + 1) * (2 * n + 1) / 24 - ties / 48
    if var <= 0:
        return 1.0
    z = (abs(w_plus - mean) - 0.5) / math.sqrt(var)
    return min(1.0, math.erfc(max(z, 0.0) / math.sqrt(2)))


def mcnemar_p(a: list[int], b: list[int]) -> float:
    """Exact two-sided McNemar test on paired right/wrong outcomes (binomial on the discordant pairs)."""
    only_a = sum(x == 1 and y == 0 for x, y in zip(a, b))
    only_b = sum(x == 0 and y == 1 for x, y in zip(a, b))
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def benjamini_hochberg(ps: list[float]) -> list[float]:
    m = len(ps)
    order = sorted(range(m), key=ps.__getitem__, reverse=True)
    adjusted, running = [0.0] * m, 1.0
    for rank, i in enumerate(order):
        running = min(running, ps[i] * m / (m - rank))
        adjusted[i] = running
    return adjusted


def justified(r: dict) -> tuple[int, int]:
    """(ordered tests the policy justifies, ordered tests) of one episode: every test that claims a required or
    recommended criterion of the case policy is justified; the rest are the useless tests (`unjustified_actions`)."""
    calls = int(r["tool_calls"])
    return max(calls - int(r["reward"]["unjustified_actions"]), 0), calls


def justified_share(data: dict[str, list[dict]], cases: list[str]) -> float:
    """Headline measure (Andrea, 3 Dec 2026): share of all ordered tests that the physicians' policy justifies,
    pooled over the episodes of the given cases (ratio of sums, so a case with more orders weighs more)."""
    pairs = [justified(r) for c in cases for r in data[c]]
    total = sum(t for _, t in pairs)
    return sum(j for j, _ in pairs) / total if total else float("nan")


def per_case_justified(data: dict[str, list[dict]]) -> dict[str, float]:
    """Per case, over its seeds; cases with no test ordered in any seed are left out."""
    out = {}
    for c, rs in data.items():
        j, t = map(sum, zip(*(justified(r) for r in rs)))
        if t:
            out[c] = j / t
    return out


def curve(data: dict[str, list[dict]], step: float = 0.05) -> list[tuple[float, float]]:
    """Share of episodes with the right diagnosis AND at least t of the required tests, for t from 0 to 1."""
    eps = [r for rs in data.values() for r in rs]
    ok = lambda r: r.get("status") == "completed" and r["reward"]["diagnosis"] >= 1
    pts, t = [], 0.0
    while t <= 1 + 1e-9:
        pts.append((round(t, 2), sum(ok(r) and r["reward"]["required_action_coverage"] >= t - 1e-9 for r in eps) / len(eps)))
        t += step
    return pts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=HERE / "case_stats")
    args = ap.parse_args()
    args.out.mkdir(exist_ok=True)
    data = {m: load(args.runs, *src) for m, src in MODELS.items()}
    sizes = {m: (len(d), sorted({len(v) for v in d.values()})) for m, d in data.items()}

    rng = random.Random(SEED)
    intervals = []
    for m, d in data.items():
        for metric in METRICS:
            vals = list(per_case(d, metric).values())
            lo, hi = boot_ci(vals, rng)
            intervals.append({"model": m, "metric": metric, "cases": len(vals), "mean": statistics.fmean(vals),
                              "ci_low": lo, "ci_high": hi})

    comparisons = []
    for family, pairs in FAMILIES.items():
        rows = []
        for metric in METRICS:
            for a, b in pairs:
                pa, pb = per_case(data[a], metric), per_case(data[b], metric)
                common = sorted(set(pa) & set(pb))
                diffs = [pa[c] - pb[c] for c in common]
                lo, hi = boot_ci(diffs, rng)
                if metric == "diagnosis":  # right in at least 2 of the 3 seeds
                    test, p = "McNemar (majority of seeds)", mcnemar_p([int(pa[c] > 0.5) for c in common],
                                                                       [int(pb[c] > 0.5) for c in common])
                else:
                    test, p = "Wilcoxon signed-rank", wilcoxon_p(diffs)
                rows.append({"family": family, "metric": metric, "model": a, "reference": b, "cases": len(common),
                             "difference": statistics.fmean(diffs), "ci_low": lo, "ci_high": hi, "test": test, "p": p})
        for r, q in zip(rows, benjamini_hochberg([r["p"] for r in rows])):
            r["p_bh"] = q
        comparisons += rows

    headline = []  # justified share: pooled value, bootstrap interval over cases, paired tests on per-case shares
    for m, d in data.items():
        cases = sorted(d)
        boots = sorted(justified_share(d, rng.choices(cases, k=len(cases))) for _ in range(B))
        headline.append({"model": m, "justified_share": justified_share(d, cases),
                         "ci_low": boots[int(0.025 * B)], "ci_high": boots[int(0.975 * B) - 1]})
    for family, pairs in FAMILIES.items():
        rows = []
        for a, b in pairs:
            pa, pb = per_case_justified(data[a]), per_case_justified(data[b])
            common = sorted(set(pa) & set(pb))
            diffs = [pa[c] - pb[c] for c in common]
            lo, hi = boot_ci(diffs, rng)
            rows.append({"family": family, "metric": "justified_share", "model": a, "reference": b, "cases": len(common),
                         "difference": statistics.fmean(diffs), "ci_low": lo, "ci_high": hi,
                         "test": "Wilcoxon signed-rank", "p": wilcoxon_p(diffs)})
        comparisons += rows  # BH is recomputed below over the whole family, these rows included
    for family in FAMILIES:
        rows = [r for r in comparisons if r["family"] == family]
        for r, q in zip(rows, benjamini_hochberg([r["p"] for r in rows])):
            r["p_bh"] = q
    curves = [{"model": m, "threshold": t, "share": v} for m, d in data.items() for t, v in curve(d)]

    classes = []
    for m, d in data.items():
        episodes = [r for rs in d.values() for r in rs]
        for k in CLASSES:
            classes.append({"model": m, "class": k, "share": sum(classify(r) == k for r in episodes) / len(episodes),
                            "episodes": len(episodes)})

    conditions = []
    for m, d in data.items():
        by: dict[str, list[dict]] = {}
        for rs in d.values():
            by.setdefault(rs[0]["condition"], []).extend(rs)
        for cond, rs in sorted(by.items()):
            conditions.append({"model": m, "condition": cond, "cases": len({r["case_id"] for r in rs}),
                               **{k: statistics.fmean(METRICS[k](r) for r in rs) for k in METRICS}})

    for name, rows in (("intervals", intervals), ("comparisons", comparisons), ("classes", classes),
                       ("conditions", conditions), ("headline", headline), ("curves", curves)):
        with open(args.out / f"{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    (args.out / "sizes.json").write_text(json.dumps(sizes, indent=1))
    print(json.dumps(sizes))


if __name__ == "__main__":
    main()
