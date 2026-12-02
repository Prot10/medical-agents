"""Case-level statistics of the paper's NeuroBench runs: confidence intervals, paired comparisons, classes of
correct diagnoses and per-condition means. Reads the per-case rewards.jsonl of every seed; stdlib only.

    python paper/results/case_stats.py --runs /eos/project-d/diagbox/dvc/aprotani/medical-agents/runs

Method (2 Dec 2026, Andrea's go-ahead for case-level intervals on every model):
- Each case is first averaged over its seeds, so the unit of resampling is the case (119 on the test set).
- 95% interval of a model's mean: percentile bootstrap over cases, 10,000 resamples, fixed seed.
- Paired comparison of two models on the same cases: the per-case difference, its bootstrap interval, and a
  two-sided sign-flip permutation P (10,000 flips). Holm's correction is applied within each figure's family.
- Classes of the episodes (each episode in exactly one class, first match wins): wrong diagnosis; correct but
  unsafe (a safety cap or safety < 1); correct, required work-up incomplete; correct, complete, with useless
  tests; correct, complete, no useless test. Episodes that did not finish count as wrong diagnosis.
Policies are drafts until physician approval: nothing here is reportable yet.
MIMIC runs are never read here (they stay on rockhopper under their own rules).
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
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
}
# Families of paired comparisons (Holm within each): (figure, [(model, reference), ...]).
FAMILIES = {
    "fig3: the two rewards": [("qwen-A", "qwen-untrained"), ("qwen-B1", "qwen-untrained"),
                              ("qwen-B2", "qwen-untrained"), ("qwen-A", "qwen-B1"), ("qwen-A", "qwen-B2")],
    "fig6: where the gain comes from": [("qwen-A", "qwen-rules"), ("qwen-A", "qwen-sft"), ("qwen-A", "qwen-panel"),
                                        ("qwen-A", "qwen3.8-27b"), ("qwen-A", "qwen3.8-27b-rules"),
                                        ("qwen-A", "qwen3.8-27b-panel")],
    "fig2: untrained models against Qwen3.5-9B": [(m, "qwen-untrained") for m in
                                                  ("gemma-e4b", "granite-8b", "qwen3.8-27b", "gemma-31b",
                                                   "granite-30b", "llama-70b")],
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


def sign_flip_p(diffs: list[float], rng: random.Random) -> float:
    observed = abs(sum(diffs))
    hits = sum(abs(sum(d if rng.random() < 0.5 else -d for d in diffs)) >= observed - 1e-12 for _ in range(B))
    return (hits + 1) / (B + 1)


def holm(ps: list[float]) -> list[float]:
    order = sorted(range(len(ps)), key=ps.__getitem__)
    adjusted, running = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(ps) - rank) * ps[i]))
        adjusted[i] = running
    return adjusted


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
        for metric in METRICS:
            rows = []
            for a, b in pairs:
                pa, pb = per_case(data[a], metric), per_case(data[b], metric)
                common = sorted(set(pa) & set(pb))
                diffs = [pa[c] - pb[c] for c in common]
                lo, hi = boot_ci(diffs, rng)
                rows.append({"family": family, "metric": metric, "model": a, "reference": b, "cases": len(common),
                             "difference": statistics.fmean(diffs), "ci_low": lo, "ci_high": hi,
                             "p": sign_flip_p(diffs, rng)})
            for r, p in zip(rows, holm([r["p"] for r in rows])):
                r["p_holm"] = p
            comparisons += rows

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
                       ("conditions", conditions)):
        with open(args.out / f"{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    (args.out / "sizes.json").write_text(json.dumps(sizes, indent=1))
    print(json.dumps(sizes))


if __name__ == "__main__":
    main()
