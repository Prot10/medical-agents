#!/usr/bin/env bash
# Rerun of the two invalid baselines (29 Nov 2026): the SFT adapters, whose layer names did not match the
# served model, and Llama 3.3 70B, whose lists and booleans written as text were rejected. Andrea, 29 Nov.
#   sft    v1-v3 renamed (no retraining); gate: reference-action loss under half the base's; validation x 3
#          seeds, all 419 training cases seed 0, best validation score on the test split x 3 seeds.
#   llama  gate: 5 training cases, at least 3 completed; then untrained, rules, panel on test x 3 seeds.
# Each gate stops its own part before the long run. RTX pod, tmux `work`:
#   CODE=/eos/.../code bash $CODE/rerun_rtx.sh
# $CODE/rerun_files_20261129.tar holds the files changed on 29 Nov. Ends with RERUN_EXIT=done.
set -uo pipefail
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs
CODE=${CODE:-/eos/project-d/diagbox/dvc/aprotani/medical-agents/code}
R=${R:-/tmp/ma-baselines_bd86d10d} V=${V:-/tmp/venv-baselines_bd86d10d}
W=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints
L=/tmp/rerun; mkdir -p "$L/sft" "$L/llama" "$RUNS/sft_served_20261129" "$RUNS/llama_rerun_20261129"
mark() { echo "$(date -Is) $*" | tee -a "$L/status.txt"; cp "$L/status.txt" "$RUNS/sft_served_20261129/" 2>/dev/null; }
save() { rsync -a "$L/sft/" "$RUNS/sft_served_20261129/"; rsync -a "$L/llama/" "$RUNS/llama_rerun_20261129/"; }

if [ ! -x "$V/bin/python" ] || [ ! -d "$R" ]; then  # a new pod: build the environment only
  mark "building the environment"
  PHASES=none L=/tmp/rerun/env OUT=$RUNS/sft_served_20261129/env SNAP=$CODE/baselines_bd86d10d.tar.gz bash "$CODE/baselines_rtx_v2.sh"
fi
export HF_HOME=/tmp/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0 TRITON_CACHE_DIR=/tmp/triton
export VLLM_CACHE_ROOT=/tmp/vllm-cache TORCHINDUCTOR_CACHE_DIR=/tmp/inductor VLLM_VENV=$V
export PATH=$V/bin:$PATH VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
cd "$R" || { mark "RERUN_EXIT=no-source-tree"; exit 1; }
tar -xf "$CODE/rerun_files_20261129.tar" -C "$R" || { mark "RERUN_EXIT=files"; exit 1; }
[ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ] || { mark "RERUN_EXIT=gpu-busy"; exit 1; }
mark "start"

SERVER=
stop() { [ -n "$SERVER" ] && kill "$SERVER" 2>/dev/null; pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 15; SERVER=; }
serve() {  # serve MODEL LOG
  nohup bash agent-platform/scripts/runtime/serve_model.sh "$1" > "$2" 2>&1 & SERVER=$!
  for _ in $(seq 1 120); do curl -sf -m 10 localhost:8000/v1/models > /dev/null && { mark "server up: $1"; return 0; }; sleep 15; done
  mark "server failed: $1"; return 1
}
bench() {  # bench DIR PROFILE SEED CONC ARGS...
  local dir=$1 profile=$2 seed=$3 conc=$4; shift 4
  [ -f "$dir/summary.json" ] && return 0; mkdir -p "$dir"
  python -m neuroagent.evaluation.benchmark --profile "$profile" --seed "$seed" --concurrency "$conc" \
    --allow-draft-policies --resume --output "$dir" "$@" > "$dir.log" 2>&1
  mark "${dir#"$L"/} exit=$?"; save
}

sft() {
  declare -A SRC=([v1]=sft-reference [v2]=sft-reference-e4-r16 [v3]=sft-reference-e4-r64)
  local v s served mods=""
  for v in v1 v2 v3; do
    rm -rf "/tmp/served/$v"; mkdir -p "/tmp/served/$v"; cp -a "$W/${SRC[$v]}/qwen3.5-9b/." "/tmp/served/$v/"
    [ $v = v3 ] && { rm -rf /tmp/served/v3old; cp -a /tmp/served/v3 /tmp/served/v3old; }
    python -m neuroagent.training.adapter_keys "/tmp/served/$v" || { mark "sft: rename failed $v"; return 1; }
    mkdir -p "$W/${SRC[$v]}-served"; rsync -a "/tmp/served/$v/" "$W/${SRC[$v]}-served/qwen3.5-9b/"
    mods="$mods $v=/tmp/served/$v"
  done
  LORA_MODULES="$mods v3old=/tmp/served/v3old" MAX_NUM_SEQS=32 serve qwen3.5-9b "$L/sft/serve.log" || return 1
  python "$CODE/sft_gate.py" --base Qwen/Qwen3.5-9B --models v1 v2 v3 v3old --require v1 v2 v3 > "$L/sft/gate.txt" 2> "$L/sft/gate.err"
  local ok=$?; mark "sft gate exit=$ok $(tail -1 "$L/sft/gate.txt") $(tail -1 "$L/sft/gate.err" | cut -c1-200)"; save
  [ $ok = 0 ] || return 1
  local val train; val=$(cat data/neurobench/splits/validation_cases.txt); train=$(cat data/neurobench/splits/train_cases.txt)
  for v in base v1 v2 v3; do
    served=$v; [ $v = base ] && served=
    for s in 0 1 2; do bench "$L/sft/validation/$v/seed-$s" policy-qwen3.5-9b $s 24 ${served:+--served-model $served} --cases $val; done
    bench "$L/sft/train/$v/seed-0" policy-qwen3.5-9b 0 24 ${served:+--served-model $served} --cases $train
  done
  best=$(python - "$L/sft" <<'PY'
import glob, json, statistics, sys
def mean(v):
    rows = [json.load(open(f))["mean_reward"]["scalar"] for f in glob.glob(f"{sys.argv[1]}/validation/{v}/seed-*/summary.json")]
    return statistics.fmean(rows) if len(rows) == 3 else float("-inf")
scores = {v: mean(v) for v in ("v1", "v2", "v3")}
print(max(scores, key=scores.get) if min(scores.values()) > float("-inf") else "")
PY
)
  mark "sft chosen=$best"; [ -n "$best" ] || return 1
  for s in 0 1 2; do bench "$L/sft/test/$best/seed-$s" policy-qwen3.5-9b $s 24 --split test --served-model "$best"; done
}

llama() {
  python -c "from huggingface_hub import snapshot_download as s; s('RedHatAI/Llama-3.3-70B-Instruct-FP8-dynamic')" > "$L/llama/download.log" 2>&1 || return 1
  GPU_MEMORY_UTILIZATION=0.93 MAX_NUM_SEQS=12 serve llama-3.3-70b "$L/llama/serve.log" || return 1
  local five; five=$(python -c "import random;print(' '.join(sorted(random.Random(0).sample(open('data/neurobench/splits/train_cases.txt').read().split(),5))))")
  bench "$L/llama/gate/seed-0" policy-llama-3.3-70b 0 5 --cases $five
  local done5; done5=$(python -c "import json;print(json.load(open('$L/llama/gate/seed-0/summary.json'))['completed'])")
  mark "llama gate: $done5 of 5 completed"; [ "${done5:-0}" -ge 3 ] || return 1
  local arm s
  for arm in policy:untrained rules:rules panel:panel; do
    for s in 0 1 2; do bench "$L/llama/llama-3.3-70b/${arm#*:}/seed-$s" "${arm%%:*}-llama-3.3-70b" $s 12 --split test; done
  done
}

sft; mark "sft part exit=$?"; stop
llama; mark "llama part exit=$?"; stop
save; mark "RERUN_EXIT=done"
