#!/usr/bin/env bash
# Rest of the MIMIC baselines (mimic_baselines_rtx_20261203.sh) after Andrea's change of 3 Dec 2026: rules in the
# prompt and the multi-agent panel are an ablation of the Qwen models only (Qwen3.5-9B, Qwen3.8-27B); every other
# model runs the standard set-up only (untrained, the policy prompt): Gemma 4 31B, Granite 4.1 30B, Llama 3.3 70B. The first script's parent was stopped while Qwen3.8-27B's panel ran; its benchmark runs and
# vLLM server were left running. This script waits for those runs, stops that server, then serves the rest.
# Same tree, venv, data rules and outputs as the first script. Ends with MIMIC_BL_EXIT=done in /tmp/mimicbl/status.txt.
# Usage (pod, tmux `work`): bash mimic_baselines_rest_rtx_20261203.sh
set -uo pipefail
SEEDS=${SEEDS:-0 1 2}
R=${R:-/tmp/ma-e1_331ca3fa} V=${V:-/tmp/venv-baselines_bd86d10d}
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset
OUT=$W/eval_20261202
L=${L:-/tmp/mimicbl}
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor VLLM_VENV=$V
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; }
cd "$R" || { mark "MIMIC_BL_EXIT=no-tree"; exit 1; }
mark "rest: waiting for the Qwen3.8-27B panel runs (others: standard set-up only, Andrea 3 Dec)"
while pgrep -f "eval_20261202/qwen3.8-27b-panel" > /dev/null; do sleep 60; done
pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 30; pkill -9 -f 'scripts/runtime/[v]llm_serve.py'; sleep 15
for _ in $(seq 1 20); do
  [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ] && break; sleep 30
done
[ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ] || { mark "MIMIC_BL_EXIT=gpu-busy"; exit 1; }

S=
stop() {  # SIGTERM, then -9 after 60 s (the vllm_serve.py parent can hang, 2 Dec 2026)
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null
  pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 15; S=
}
serve() {  # serve KEY UTIL MAX_SEQS: serve_model.sh, wait until it answers
  GPU_MEMORY_UTILIZATION=$2 MAX_NUM_SEQS=$3 nohup bash agent-platform/scripts/runtime/serve_model.sh "$1" > "$L/serve_$1.log" 2>&1 &
  S=$!
  for _ in $(seq 1 160); do
    curl -sf -m 10 localhost:8000/v1/models > /dev/null && { mark "server up: $1"; return 0; }
    kill -0 $S 2>/dev/null || break; sleep 15
  done
  mark "server failed: $1"; stop; return 1
}
run() {  # run NAME CONC [benchmark args], in the background
  local name=$1 conc=$2; shift 2
  for seed in $SEEDS; do
    local dir=$OUT/$name/seed-$seed
    [ -f "$dir/summary.json" ] && continue
    mkdir -p "$dir"
    ( nice -n 10 python -m neuroagent.evaluation.benchmark --dataset-dir "$DATA" --all --seed "$seed" --concurrency "$conc" \
        --allow-draft-policies --resume --output "$dir" "$@" > "$dir.log" 2>&1; mark "$name/seed-$seed exit=$?" ) &
  done
}
finish() { wait $(jobs -p | grep -vx "$S") 2>/dev/null; stop; }

for spec in gemma-4-31b:0.90:96:30:policy granite-4.1-30b:0.90:96:30:policy llama-3.3-70b:0.93:24:8:policy; do
  IFS=: read key util seqs conc arms <<< "$spec"
  serve "$key" "$util" "$seqs" || continue
  for arm in ${arms//,/ }; do
    case $arm in policy) name=untrained ;; *) name=$arm ;; esac
    run "$key-$name" "$conc" --profile "$arm-$key"
  done
  finish
done
mark "MIMIC_BL_EXIT=done"
