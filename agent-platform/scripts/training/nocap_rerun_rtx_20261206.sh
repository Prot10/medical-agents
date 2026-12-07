#!/usr/bin/env bash
# No cost cap in experiments (Andrea, 6 Dec 2026; paper/decisions.md). Plays again, on the RTX, only the episodes of
# the reported runs that the old USD 15,000 cap ended, or that a client timeout of an overloaded server ended
# (benchmark --resume --rerun-failures cost_cap timeout); every other episode is kept and the summary is rewritten.
# A cap changes only the episodes that reach it, so this equals a full run without the cap.
# Code: one tree from 32d19be7 on. Against the trees of the original runs it differs only in the removed cap, the
# rerun option, the GLM key file and new registry entries (checked file by file on 6 Dec); the scorer default is the
# same. Each model is served as in its original run (serve_model.sh, its venv, the same LoRA adapters under the same
# served names); profile, served model, seed and case set are read from each run's own summary.json.
# Before an episode is played again, the old file is copied to a backup tree next to the runs (MIMIC ones stay in
# the EOS home workspace, skill physionet-access).
# Queued after the gpt-oss-120b diagnosis (GPTOSS_DIAG_EXIT), which follows Extended Data Fig. 4.
# Usage (pod, tmux `work`): R=/tmp/ma-nocap_<sha> bash nocap_rerun_rtx_20261206.sh. Ends with NOCAP_EXIT.
set -uo pipefail
R=${R:?source tree} VB=/tmp/venv-baselines_bd86d10d VQ=/tmp/venv-qwen4-7c3d2cdbb VE=/tmp/venv-ed4_6abf9674
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
M=$W/eval_20261202
CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints
L=/tmp/nocap
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
export PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$RUNS/nocap_rerun_status.txt" 2>/dev/null; }
cd "$R" || { mark "NOCAP_EXIT=no-tree"; exit 1; }
grep -q rerun-failures agent-platform/src/neuroagent/evaluation/benchmark.py || { mark "NOCAP_EXIT=old-tree"; exit 1; }
! grep -l "^max_cost_usd" agent-platform/config/profiles/*.yaml | grep -q . || { mark "NOCAP_EXIT=cap-in-profiles"; exit 1; }

# args.py DIR: the benchmark arguments of a finished run, from its summary.json; exit 3 if no episode needs replaying.
cat > "$L/args.py" <<'EOF'
import json, sys
from pathlib import Path
from neuroagent.model_registry import HF_TO_KEY
d = Path(sys.argv[1]); s = json.loads((d / "summary.json").read_text())
def replay(t):
    m = t.get("message", "")
    return t.get("type") == "run.failed" and (
        (t["reason"] == "budget_exhausted" and m.startswith("cost exceeded")) or (t["reason"] == "model_error" and "Timeout" in m))
eps = [p for p in d.rglob("episodes/*.json") if replay(json.loads(p.read_text())["events"][-1])]
if not eps:
    sys.exit(3)
(d / ".nocap_episodes").write_text("".join(f"{p}\n" for p in eps))
args = ["--profile", s["profile"]["profile_id"], "--seed", str(s["seed"])]
if s["model_id"] not in HF_TO_KEY:
    args += ["--served-model", s["model_id"]]
ds = s["dataset"]
if ds.startswith("external:"):
    args += ["--dataset-dir", ds.split(":", 1)[1], "--all"]
elif s["episodes"] == 119:
    args += ["--split", "test"]
elif s["episodes"] == 60:
    args += ["--cases", *Path("data/neurobench/splits/validation_cases.txt").read_text().split()]
else:
    sys.exit(f"unknown case set: {ds} {s['episodes']}")
print(" ".join(args))
EOF
python -c "from neuroagent.model_registry import HF_TO_KEY" 2>/dev/null || { mark "NOCAP_EXIT=registry-name"; exit 1; }

# ONLY_ED4=1: only the Extended Data Fig. 4 models (7 Dec 2026, resuming after the hang on Granite ED4).
if [ -z "$ONLY_ED4" ]; then
mark "waiting for the gpt-oss-120b diagnosis"
until grep -q GPTOSS_DIAG_EXIT= /tmp/gptossdiag/status.txt 2>/dev/null; do sleep 120; done
fi
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ]; do sleep 30; done

S=
serve() {  # serve KEY VENV UTIL SEQS [NAME=ADAPTER ...]
  local key=$1 venv=$2 util=$3 seqs=$4; shift 4
  local mods=()
  for spec in "$@"; do
    local n=${spec%%=*} src=${spec#*=}
    mkdir -p "$L/ad/$n"; cp "$src/adapter_config.json" "$src/adapter_model.safetensors" "$L/ad/$n/" || return 1
    mods+=("$n=$L/ad/$n")
  done
  local so; so=$(ls $venv/lib/python3.*/site-packages/nvidia/cu*/lib/libcudart.so.* 2>/dev/null | head -1)
  VLLM_VENV=$venv VLLM_CUDART_SO_PATH=$so GPU_MEMORY_UTILIZATION=$util MAX_NUM_SEQS=$seqs LORA_MODULES="${mods[*]}" \
    nohup bash agent-platform/scripts/runtime/serve_model.sh "$key" > "$L/serve_$key.log" 2>&1 &
  S=$!
  for _ in $(seq 1 160); do
    curl -sf -m 10 localhost:8000/v1/models > /dev/null && { mark "server up: $key ${mods[*]}"; return 0; }
    kill -0 $S 2>/dev/null || break; sleep 15
  done
  mark "server FAILED: $key"; stop; return 1
}
stop() {  # SIGTERM, then -9 after 60 s (the vllm_serve.py parent can hang, 2 Dec 2026)
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null
  pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 15; S=
}
replay() {  # replay VENV RUNDIR...: every seed directory with episodes to play again, 4 cases at a time
  local venv=$1; shift
  for d in "$@"; do
    [ -f "$d/summary.json" ] || { mark "no summary: $d"; continue; }
    a=$("$venv/bin/python" "$L/args.py" "$d"); rc=$?
    [ $rc = 3 ] && continue
    [ $rc = 0 ] || { mark "args FAILED: $d"; continue; }
    case $d in $W/*) b=$W/_nocap_backup_20261206/${d#$W/} ;; *) b=$RUNS/_nocap_backup_20261206/${d#$RUNS/} ;; esac
    mkdir -p "$b"; xargs -a "$d/.nocap_episodes" cp -t "$b/"; cp "$d/summary.json" "$b/"
    ( nice -n 10 "$venv/bin/python" -m neuroagent.evaluation.benchmark $a --concurrency 4 --allow-draft-policies \
        --resume --rerun-failures cost_cap timeout --output "$d" >> "$d.nocap.log" 2>&1
      rc=$?; mark "replayed $(wc -l < "$d/.nocap_episodes" | tr -d ' ') episodes of ${d#/eos/} exit=$rc" ) &
  done
  # An empty list would make `wait` wait for the server too, forever (7 Dec 2026: Granite ED4 had nothing to replay).
  local p; p=$(jobs -p | grep -vx "$S")
  [ -z "$p" ] || wait $p 2>/dev/null
}
seeds() { for x in "$@"; do ls -d "$x"/seed-* "$x"-s[0-9] 2>/dev/null | grep -v '\.log$'; done; }

B=$RUNS/baselines_test_20261125 E1=$CK/paper-e1
if [ -z "$ONLY_ED4" ]; then
# Qwen3.5-9B with the adapters of the affected rows (served names as in the original runs).
serve qwen3.5-9b $VB 0.90 64 outcome-s2=$E1/qwen3.5-9b/outcome/seed-2/adapters/checkpoint-50 \
    checkpoint-200=$E1/qwen3.5-9b-policy-p06/policy/seed-1/adapters/checkpoint-200 \
    checkpoint-50=$E1/qwen3.5-9b-policy-v3/policy/seed-1/adapters/checkpoint-50 \
    checkpoint-100=$E1/qwen3.5-9b-policy-v3/policy/seed-1/adapters/checkpoint-100 && {
  replay $VB $(seeds $B/qwen3.5-9b/untrained $B/qwen3.5-9b/rules $RUNS/inference_20261202/test/untrained \
    $RUNS/inference_20261202/test/policy-p06 $RUNS/inference_20261202/thinking/off $M/untrained $M/policy-p06 \
    $M/qwen3.5-9b-rules $M/outcome-s2) \
    $(seeds $RUNS/e1_qwen3.5-9b-policy-p06/seed-1/val/policy/checkpoint-200 $RUNS/e1_seed1_rescored_20261130/val/policy/checkpoint-50 \
      $RUNS/e1_seed1_rescored_20261130/val/policy/checkpoint-100)
  stop; }
for spec in granite-4.1-8b:0.90:64:"$B/granite-4.1-8b/untrained $M/granite-4.1-8b-untrained" \
            gemma-4-31b:0.90:64:"$B/gemma-4-31b/untrained $B/gemma-4-31b/rules $B/gemma-4-31b/panel $M/gemma-4-31b-untrained" \
            qwen3.5-27b:0.90:64:"$B/qwen3.5-27b/untrained $B/qwen3.5-27b/rules $M/qwen3.5-27b-untrained $M/qwen3.5-27b-rules" \
            qwen3.8-27b:0.90:64:"$B/qwen3.8-27b/untrained $M/qwen3.8-27b-untrained $M/qwen3.8-27b-rules $M/qwen3.8-27b-panel" \
            llama-3.3-70b:0.93:24:"$RUNS/llama_rerun_20261129/llama-3.3-70b/untrained $RUNS/llama_rerun_20261129/llama-3.3-70b/rules $RUNS/llama_rerun_20261129/llama-3.3-70b/panel $M/llama-3.3-70b-untrained"; do
  IFS=: read -r key util seqs dirs <<< "$spec"
  serve "$key" $VB "$util" "$seqs" || continue
  replay $VB $(seeds $dirs); stop
done
serve qwen4-35b $VQ 0.90 64 && { replay $VQ $(seeds $B/qwen4-35b/untrained $M/qwen4-35b-untrained); stop; }
fi
# Extended Data Fig. 4: the untrained model and its chosen checkpoint (served name = checkpoint, as in the runs).
for m in gemma-4-e4b granite-4.1-8b qwen3.5-4b; do
  best=$(python -c "import json;print(json.load(open('$RUNS/ed4_$m-policy-p06/seed-1/val/selection.json'))['selected'])" 2>/dev/null)
  [ -n "$best" ] && [ "$best" != base ] || { mark "ed4 $m: no selection"; continue; }
  serve "$m" $VE 0.85 32 "$best=$CK/paper-ed4/$m-policy-p06/policy/seed-1/adapters/$best" || continue
  replay $VE $(seeds $RUNS/ed4_$m-policy-p06/seed-1/test/untrained $RUNS/ed4_$m-policy-p06/seed-1/test/policy-p06 \
    $M/ed4-$m-untrained $M/ed4-$m-policy-p06)
  stop
done
mark "NOCAP_EXIT=done"
