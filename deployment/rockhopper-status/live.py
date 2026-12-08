#!/usr/bin/env python3
"""NeuroAgent live page: machines, servers, runs in progress, and the numbers of the paper. Stdlib only (Python 3.9+).

  live.py report [OUT]        on a GPU machine (the RTX pod, in tmux `live`): every 20 s writes OUT (default
                              <EOS runs>/_live/<host>.json) with the GPU, the vLLM counters of localhost:8000, the
                              benchmark and GRPO processes with their progress, and the driver status files in /tmp
  live.py serve [PORT] [--public]
                              on rockhopper (cron, `run.sh`): reads every report on EOS and this machine's own GPU,
                              computes tokens per second from the counters, rebuilds the paper tables every 5 minutes
                              from the run summaries on EOS (results/collect.py --runs) and serves the page.
                              Alone it answers only to 127.0.0.1; --public answers to the CERN network and eduVPN.
  live.py once                one reading, printed as JSON

The tables are defined in tables.json next to this file: every cell is read from summary.csv, never typed by hand.
Nothing here holds a key or a login, and nothing here starts, stops or changes a run.
"""
from __future__ import annotations

import csv
import glob
import http.server
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULTS = ROOT / "results"
EOS_RUNS = Path("/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs")
LIVE_DIR = EOS_RUNS / "_live"
SPLIT_SIZE = {"test": 119, "validation": 60, "train": 419}
STATE: dict = {}
LOCK = threading.Lock()


# ----------------------------------------------------------------------------------------------- machine readings
def gpus() -> list[dict]:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                              "--format=csv,noheader,nounits"], stdout=subprocess.PIPE, text=True, timeout=20).stdout
    except Exception:
        return []
    rows = []
    for line in out.strip().splitlines():
        name, util, used, total = [x.strip() for x in line.split(",")]
        rows.append({"name": name, "util": float(util), "mem_used_gb": float(used) / 1024, "mem_total_gb": float(total) / 1024})
    return rows


def vllm_metrics(port: int = 8000) -> dict | None:
    try:
        text = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5).read().decode()
    except Exception:
        return None
    sums: dict = {}
    for line in text.splitlines():
        m = re.match(r"^vllm:(num_requests_running|num_requests_waiting|kv_cache_usage_perc|gpu_cache_usage_perc|"
                     r"generation_tokens_total|prompt_tokens_total|prefix_cache_hits_total|prefix_cache_queries_total)\{[^}]*\} (\S+)$", line)
        if m:
            sums[m[1]] = sums.get(m[1], 0.0) + float(m[2])
    if "kv_cache_usage_perc" not in sums and "gpu_cache_usage_perc" in sums:
        sums["kv_cache_usage_perc"] = sums["gpu_cache_usage_perc"]
    try:
        models = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=5).read())["data"]
        sums["models"] = ["base model" if "snapshots" in m["id"] else m["id"].split("/")[-1] for m in models]
    except Exception:
        pass
    return sums


def _arg(args: list[str], name: str, default=None):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


def processes() -> list[dict]:
    out = subprocess.run(["ps", "-eo", "pid,etimes,args"], stdout=subprocess.PIPE, text=True).stdout
    runs = []
    for line in out.splitlines()[1:]:
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, age, cmd = parts
        args = cmd.split()
        if "neuroagent.evaluation.benchmark" in cmd:
            output = _arg(args, "--output", "")
            if "--cases" in args:
                i = args.index("--cases") + 1
                total = 0
                while i < len(args) and not args[i].startswith("--"):
                    total, i = total + 1, i + 1
                split = "validation" if total == 60 else f"{total} cases"
            else:
                split = _arg(args, "--split", "?")
                total = SPLIT_SIZE.get(split, 0)
            done = len(glob.glob(os.path.join(output, "episodes", "*.json")))
            runs.append({"kind": "inference", "pid": int(pid), "age_s": int(age), "profile": _arg(args, "--profile"),
                         "model": _arg(args, "--served-model") or "base", "seed": _arg(args, "--seed"), "split": split,
                         "thinking": _arg(args, "--thinking-tokens"), "output": output, "done": done, "total": total})
        elif "neuroagent.training.train_grpo" in cmd:
            output = _arg(args, "--output", "")
            log = os.path.join(output, "train_log.jsonl")
            steps, tps, reward = 0, None, None
            try:
                with open(log) as f:
                    lines = f.read().splitlines()
                steps = len(lines)
                last = json.loads(lines[-1]) if lines else {}
                tps, reward = last.get("rollout/generated_tokens_per_second"), last.get("reward")
            except OSError:
                pass
            runs.append({"kind": "training", "pid": int(pid), "age_s": int(age), "reward": _arg(args, "--reward"),
                         "penalty": _arg(args, "--unjustified-penalty"), "seed": _arg(args, "--seed"), "output": output,
                         "done": steps, "total": int(_arg(args, "--max-steps", 0) or 0), "tokens_per_s": tps, "train_reward": reward})
    return runs


def drivers() -> list[dict]:
    """Status files of the driver scripts in /tmp changed in the last 3 days: their last lines."""
    rows = []
    for path in glob.glob("/tmp/*/status.txt"):
        age = time.time() - os.path.getmtime(path)
        if age < 3 * 86400:
            with open(path, errors="replace") as f:
                lines = [l.rstrip() for l in f if l.strip()]
            rows.append({"driver": os.path.basename(os.path.dirname(path)), "age_s": int(age), "last": lines[-6:]})
    return sorted(rows, key=lambda r: r["age_s"])


def reading(name: str) -> dict:
    return {"host": name, "now": time.time(), "gpus": gpus(), "vllm": vllm_metrics(), "runs": processes(), "drivers": drivers()}


def report(out: str | None = None, every: int = 20) -> None:
    name = os.environ.get("LIVE_NAME") or socket.gethostname().split(".")[0]
    path = Path(out) if out else LIVE_DIR / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            tmp = path.with_name("." + path.name + ".tmp")
            tmp.write_text(json.dumps(reading(name)))
            tmp.replace(path)
        except Exception as e:  # EOS away for a moment: try again
            print(time.strftime("%T"), "report:", e, flush=True)
        time.sleep(every)


# ----------------------------------------------------------------------------------------------- the server side
MACHINES = {
    "neuroagent-rtx": {"name": "RTX PRO 6000 96 GB", "where": "ml.cern.ch, Kubeflow job neuroagent-rtx"},
    "rockhopper": {"name": "rockhopper A100 40 GB", "where": "shared VM (also serves this page)"},
    "chinstrap": {"name": "chinstrap A100 40 GB", "where": "shared VM"},
}


def collect() -> dict:
    now = time.time()
    hist = STATE.setdefault("hist", {})
    machines = []
    files = {p.stem: p for p in LIVE_DIR.glob("*.json")} if LIVE_DIR.exists() else {}
    local = socket.gethostname().split(".")[0]
    readings = {}
    for name, path in files.items():
        try:
            readings[name] = json.loads(path.read_text())
        except (OSError, ValueError):
            readings[name] = {"host": name, "error": "unreadable report"}
    if local not in readings:
        readings[local] = reading(local)
    for key in MACHINES:
        if key not in readings:
            readings[key] = {"host": key, "error": "no report from this machine"}
    for name, r in sorted(readings.items(), key=lambda kv: list(MACHINES).index(kv[0]) if kv[0] in MACHINES else 99):
        r = dict(r, **MACHINES.get(name, {"name": name, "where": ""}))
        if r.get("now") and now - r["now"] > 120:
            r["stale_s"] = int(now - r["now"])
        v = r.get("vllm")
        if v:
            prev = hist.get(name, {}).get("last")
            if prev and r["now"] > prev[0]:
                dt = r["now"] - prev[0]
                r["gen_tps"] = max(0.0, (v.get("generation_tokens_total", 0) - prev[1]) / dt)
                r["prompt_tps"] = max(0.0, (v.get("prompt_tokens_total", 0) - prev[2]) / dt)
            elif hist.get(name, {}).get("tps") is not None:
                r["gen_tps"], r["prompt_tps"] = hist[name]["tps"], hist[name].get("ptps")
            if not prev or r["now"] > prev[0]:
                h = hist.setdefault(name, {"spark": []})
                h["last"] = (r["now"], v.get("generation_tokens_total", 0), v.get("prompt_tokens_total", 0))
                if r.get("gen_tps") is not None:
                    h["tps"], h["ptps"] = r["gen_tps"], r.get("prompt_tps")
                    h["spark"] = (h["spark"] + [round(r["gen_tps"])])[-90:]
            r["spark"] = hist.get(name, {}).get("spark", [])
        machines.append(r)
    return {"now": now, "collector": local, "machines": machines, "up": STATE.get("up")}


def tables() -> dict:
    """Rebuild summary.csv from EOS, then fill every cell of tables.json from it."""
    problem = None
    try:
        subprocess.run([sys.executable, str(RESULTS / "collect.py"), "--runs", str(EOS_RUNS)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=600)
    except subprocess.CalledProcessError as e:
        problem = (e.stderr or e.stdout or "").strip().splitlines()[-1:] or ["collect failed"]
        problem = problem[0]
    except Exception as e:
        problem = str(e)
    rows = {}
    with open(RESULTS / "summary.csv") as f:
        for r in csv.DictReader(f):
            rows[(r["campaign"], r["label"])] = r
    spec = json.loads((HERE / "tables.json").read_text())
    out = []
    for t in spec["tables"]:
        filled = []
        for row in t["rows"]:
            cell = {"name": row["name"], "note": row.get("note", "")}
            if "source" in row:
                src = rows.get(tuple(row["source"]))
                if src:
                    cell["values"] = {c: _num(src.get(c + "_mean")) for c in t["columns"]}
                    if "justified_share" in t["columns"]:  # headline (3 Dec): 1 - useless tests / tests ordered
                        u, n = _num(src.get("unjustified_actions_mean")), _num(src.get("mean_tool_calls_mean"))
                        cell["values"]["justified_share"] = 1 - u / n if u is not None and n else None
                    cell["sd"] = {c: _num(src.get(c + "_sd")) for c in t["columns"]}
                    cell["seeds"], cell["episodes"] = src["seeds"], src["episodes"]
                    cell["status"] = "done"
                else:
                    cell["status"] = row.get("status", "missing")
            else:
                cell["status"] = row.get("status", "missing")
            filled.append(cell)
        out.append({**{k: v for k, v in t.items() if k != "rows"}, "rows": filled})
    return {"built": time.time(), "problem": problem, "columns": spec["columns"], "tables": out}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


CERN = [ipaddress.ip_network(n) for n in ("128.141.0.0/16", "128.142.0.0/16", "137.138.0.0/16", "188.184.0.0/15",
                                          "194.12.128.0/18", "192.91.242.0/24", "10.0.0.0/8", "172.16.0.0/12",
                                          "100.64.0.0/10", "127.0.0.0/8")]


def serve(port: int = 8771, public: bool = False) -> None:
    STATE["up"] = time.time()

    def status_loop():
        while True:
            try:
                s = collect()
                with LOCK:
                    STATE["status"], STATE["problem"] = s, None
            except Exception as e:
                STATE["problem"] = f"{time.strftime('%T')} {e}"
            time.sleep(5)

    def tables_loop():
        while True:
            try:
                t = tables()
                with LOCK:
                    STATE["tables"] = t
            except Exception as e:
                STATE["tables_problem"] = f"{time.strftime('%T')} {e}"
            time.sleep(300)

    for loop in (status_loop, tables_loop):
        threading.Thread(target=loop, daemon=True).start()

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *_):
            pass

        def answer(self, body: bytes, kind="text/html; charset=utf-8", code=200):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not any(ipaddress.ip_address(self.client_address[0]) in n for n in CERN):
                return self.answer(b"CERN network or eduVPN only.", "text/plain", 403)
            if self.path.startswith("/status.json"):
                with LOCK:
                    body = json.dumps({**STATE.get("status", {}), "problem": STATE.get("problem")}).encode()
                self.answer(body, "application/json")
            elif self.path.startswith("/tables.json"):
                with LOCK:
                    body = json.dumps({**STATE.get("tables", {}), "loop_problem": STATE.get("tables_problem")}).encode()
                self.answer(body, "application/json")
            elif self.path.startswith("/check"):  # Andrea's hand check of the free-order translations (2 Dec)
                self.answer((ROOT / "analyses" / "free-order" / "check" / "check.html").read_bytes())
            else:
                self.answer((HERE / "live.html").read_bytes())

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True

    Server(("0.0.0.0" if public else "127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if command == "report":
        report(sys.argv[2] if len(sys.argv) > 2 else None)
    elif command == "serve":
        serve(*[int(a) for a in sys.argv[2:] if a.isdigit()], public="--public" in sys.argv)
    elif command == "once":
        print(json.dumps(reading(socket.gethostname().split(".")[0]), indent=1))
    else:
        sys.exit(__doc__)
