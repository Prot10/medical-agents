#!/usr/bin/env bash
# Every baseline on the 100 MIMIC admissions (Andrea, 3 Dec 2026: "all baselines"), RTX pod, after the
# untrained/A/B run of 2 Dec. Same profiles as on the NeuroBench test split, 3 seeds each:
#   Qwen3.5-9B: rules in the prompt, multi-agent panel, no tests (story only), supervised fine-tuning (v3)
#   Gemma 4 E4B, Granite 4.1 8B: untrained
#   Qwen3.8-27B, Gemma 4 31B, Granite 4.1 30B, Llama 3.3 70B FP8: untrained, rules, panel
# One server per model, every (profile, seed) of that model at once so the scheduler batches them.
# Data rules (skill physionet-access): cases read from, episodes and logs written to the EOS home workspace
# only; the pod keeps exit lines only in $L/status.txt. A missing profile or adapter stops the script.
# The pod's own command ends in `exec sleep infinity`; this script stops only the vLLM it started.
# Usage (pod, tmux `work`): bash mimic_baselines_rtx_20261203.sh. Ends with MIMIC_BL_EXIT=done.
set -uo pipefail
SEEDS=${SEEDS:-0 1 2}
R=${R:-/tmp/ma-e1_331ca3fa} V=${V:-/tmp/venv-baselines_bd86d10d}   # the tree of the 2 Dec MIMIC run
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset
OUT=$W/eval_20261202
SFT=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/sft-reference-e4-r64-served/qwen3.5-9b   # v3, chosen on validation
L=${L:-/tmp/mimicbl}
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor VLLM_VENV=$V
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L" "$OUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; }
cd "$R" || { mark "MIMIC_BL_EXIT=no-tree"; exit 1; }
[ "$(ls "$DATA/cases" | wc -l)" = 100 ] || { mark "MIMIC_BL_EXIT=no-cases"; exit 1; }
[ -f "$SFT/adapter_model.safetensors" ] || { mark "MIMIC_BL_EXIT=no-sft-adapter"; exit 1; }
for p in rules-qwen3.5-9b panel-qwen3.5-9b narrative-qwen3.5-9b policy-gemma-4-e4b policy-granite-4.1-8b \
         {policy,rules,panel}-{qwen3.8-27b,gemma-4-31b,granite-4.1-30b,llama-3.3-70b}; do
  grep -rqx "profile_id: $p" agent-platform/config/profiles/ || { mark "MIMIC_BL_EXIT=no-profile $p"; exit 1; }
done
[ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ] || { mark "MIMIC_BL_EXIT=gpu-busy"; exit 1; }
mark "start"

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

# Qwen3.5-9B with the SFT adapter: 4 profiles x 3 seeds x 15 = 180 in flight.
mkdir -p /tmp/served-sft && cp -a "$SFT/." /tmp/served-sft/
if LORA_MODULES="sft=/tmp/served-sft" serve qwen3.5-9b 0.90 192; then
  run qwen3.5-9b-rules 15 --profile rules-qwen3.5-9b
  run qwen3.5-9b-panel 15 --profile panel-qwen3.5-9b
  run qwen3.5-9b-no-test 15 --profile narrative-qwen3.5-9b
  run qwen3.5-9b-sft 15 --profile policy-qwen3.5-9b --served-model sft
  finish
fi
for spec in gemma-4-e4b:0.90:96:30 granite-4.1-8b:0.90:96:30; do
  IFS=: read key util seqs conc <<< "$spec"
  serve "$key" "$util" "$seqs" || continue
  run "$key-untrained" "$conc" --profile "policy-$key"
  finish
done
# Larger models: 3 profiles x 3 seeds at once. Llama 70B FP8 leaves little KV cache (12 sequences on test).
for spec in qwen3.8-27b:0.90:96:10 gemma-4-31b:0.90:96:10 granite-4.1-30b:0.90:96:10 llama-3.3-70b:0.93:24:3; do
  IFS=: read key util seqs conc <<< "$spec"
  serve "$key" "$util" "$seqs" || continue
  for arm in policy:untrained rules:rules panel:panel; do run "$key-${arm#*:}" "$conc" --profile "${arm%%:*}-$key"; done
  finish
done
mark "MIMIC_BL_EXIT=done"
