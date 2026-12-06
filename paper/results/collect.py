"""Collect every paper run on EOS into two tables; figures and tables of the paper read only these.

    uv run python paper/results/collect.py          # through ssh lxplus (valid Kerberos ticket)
    uv run python paper/results/collect.py --runs DIR   # a local copy or a mounted EOS path

runs.csv     one row per campaign, label and seed, invalid runs included and marked
summary.csv  mean and s.d. over seeds, valid runs only

Policies are drafts until physician approval: no number here is reportable yet (column policy_review).
Only summary.json files are read, never episodes. The campaigns are listed in campaigns.yaml.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import statistics
import subprocess
import tarfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
EOS = "/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs"
REWARD = ["scalar", "diagnosis", "required_action_coverage", "required_action_coverage_exact",
          "recommended_action_coverage", "tool_accuracy", "safety", "sequence", "stopping", "assessment",
          "cost_efficiency", "unjustified_actions"]
RUN = ["completion_rate", "mean_tool_calls", "mean_cost_usd", "mean_tokens", "invalid_actions_total"]
KEYS = ["campaign", "split", "label", "model", "profile"]
SEED = re.compile(r"(?:/seed-|-s)(\d+)$")


def summaries(campaigns: list[str], runs: Path | None) -> dict[str, dict]:
    """Path below runs/ (without summary.json) -> summary."""
    if runs:
        files = [file for name in campaigns for file in (runs / name).rglob("summary.json")]
        return {str(file.parent.relative_to(runs)): json.loads(file.read_text()) for file in files}
    command = f"cd {EOS} && find {' '.join(campaigns)} -name summary.json -print0 | tar -cf - --null -T -"
    data = subprocess.run(["ssh", "-o", "BatchMode=yes", "lxplus", command], check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return {str(Path(item.name).parent): json.load(archive.extractfile(item)) for item in archive if item.isfile()}


def row(path: str, summary: dict, campaigns: dict) -> dict:
    campaign, _, rest = path.partition("/")
    entry = campaigns[campaign]
    label = SEED.sub("", rest)
    split = entry["split"]
    if split == "from label":
        names = {"validation": "validation", "val": "validation", "train60": "train (60 cases)", "train": "train",
                 "test": "test", "thinking": "validation"}
        split = next(names[part] for part in label.split("/") if part in names)
    if label == "gate":
        split = "train (5 cases)"
    reason = next((why for prefix, why in (entry.get("invalid") or {}).items() if label.startswith(prefix)), "")
    reward = summary["mean_reward"]
    return {
        "campaign": campaign, "split": split, "label": label, "model": summary.get("model_id", f"scripted/{label}"),
        "profile": summary.get("profile", {}).get("profile_id", "scripted"), "seed": summary.get("seed", 0), "episodes": summary["episodes"],
        "valid": "no" if reason else "yes", "invalid_reason": reason, "policy_review": summary.get("policy_review", "draft (not reportable)"),
        "reward_version": "v3" if "unjustified_actions" in reward else "before v3",
        **{key: summary.get(key, "") for key in RUN}, **{key: reward.get(key, "") for key in REWARD},
    }


def write(name: str, rows: list[dict]) -> None:
    with (HERE / name).open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{name}: {len(rows)} rows")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, default=None, help="local runs/ directory instead of ssh")
    args = parser.parse_args()
    campaigns = yaml.safe_load((HERE / "campaigns.yaml").read_text())
    rows = [row(path, summary, campaigns) for path, summary in summaries(list(campaigns), args.runs).items()]
    rows.sort(key=lambda item: (item["campaign"], item["label"], item["seed"]))
    missing = {name for name, entry in campaigns.items() if not entry.get("pending")} - {item["campaign"] for item in rows}
    if missing:
        raise SystemExit(f"no summary found for {sorted(missing)}")
    write("runs.csv", rows)
    groups: dict[tuple, list[dict]] = {}
    for item in rows:
        if item["valid"] == "yes":
            groups.setdefault(tuple(item[key] for key in KEYS), []).append(item)
    table = []
    for key, group in groups.items():
        out = dict(zip(KEYS, key)) | {"reward_version": group[0]["reward_version"], "seeds": len(group), "episodes": group[0]["episodes"]}
        for measure in REWARD + RUN:
            values = [item[measure] for item in group if item[measure] != ""]
            out[f"{measure}_mean"] = round(statistics.fmean(values), 4) if values else ""
            out[f"{measure}_sd"] = round(statistics.stdev(values), 4) if len(values) > 1 else ""
        table.append(out)
    write("summary.csv", table)


if __name__ == "__main__":
    main()
