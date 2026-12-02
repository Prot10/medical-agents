#!/usr/bin/env bash
# The 100 MIMIC admissions on the RTX pod (2 Dec 2026, Andrea: "use the rtx, it is available only to me and it's here at
# CERN"). Same four models and server as the test-set runs of inference_rtx_20261202.sh phase 1: untrained Qwen3.5-9B,
# policy reward 0.06 (seed 1, ckpt 350), outcome reward seeds 1 and 2 (ckpt 50); 3 seeds each.
# Data rules (skill physionet-access): cases are read from, and episodes and logs written to, the EOS home workspace
# only (mode 700, never /eos/project-d, never the Mac). The pod keeps only exit lines in $L/status.txt.
# The pod's own command ends in `exec sleep infinity`; this script stops only the vLLM it started.
# Usage (pod, tmux `work`): bash inference_rtx_mimic_20261202.sh. Ends with MIMIC_EXIT=done in status.txt.
set -uo pipefail
SEEDS=${SEEDS:-0 1 2}
R=${R:-/tmp/ma-e1_331ca3fa} V=${V:-/tmp/venv-baselines_bd86d10d}
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset           # the final 100, frozen 9 Nov (same files as 07_cases)
OUT=$W/eval_20261202
AD=${AD:-/tmp/inf20261202/adapters}     # copies of the four adapters made by the test-set runs
L=${L:-/tmp/infmimic}
CONC=${CONC:-15} MAX_SEQS=${MAX_SEQS:-192} UTIL=${UTIL:-0.90}   # 12 runs x 15 = 180 in flight
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L" "$OUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; }
[ "$(ls "$DATA/cases" | wc -l)" = 100 ] || { mark "MIMIC_EXIT=no-cases"; exit 1; }
for m in policy-p06 outcome-s1 outcome-s2; do
  [ -f "$AD/$m/adapter_model.safetensors" ] || { mark "MIMIC_EXIT=missing-adapter $m"; exit 1; }
done
cd "$R"; git rev-parse HEAD > "$OUT/COMMIT" 2>/dev/null

S=
stop() {
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null; S=
}
python agent-platform/scripts/runtime/vllm_serve.py --model Qwen/Qwen3.5-9B --port 8000 \
  --gpu-memory-utilization "$UTIL" --dtype auto --max-num-seqs "$MAX_SEQS" --enable-prefix-caching \
  --language-model-only --enable-auto-tool-choice --tool-call-parser qwen3_coder --max-model-len 32768 \
  --enable-lora --max-lora-rank 64 --max-loras 4 --max-cpu-loras 4 \
  --lora-modules policy-p06=$AD/policy-p06 outcome-s1=$AD/outcome-s1 outcome-s2=$AD/outcome-s2 > "$L/vllm.log" 2>&1 &
S=$!
up=
for _ in $(seq 1 240); do
  curl -sf -m 3 localhost:8000/v1/models > /dev/null && { up=1; break; }
  kill -0 $S 2>/dev/null || break; sleep 5
done
[ -n "$up" ] || { mark "MIMIC_EXIT=server-failed"; stop; exit 1; }
mark "server up"

run() {  # run NAME SEED [benchmark args]
  local dir=$OUT/$1/seed-$2; shift 2
  [ -f "$dir/summary.json" ] && return 0
  mkdir -p "$dir"
  ( nice -n 10 python -m neuroagent.evaluation.benchmark --dataset-dir "$DATA" --all --concurrency "$CONC" \
      --allow-draft-policies --resume --output "$dir" "$@" > "$dir.log" 2>&1; mark "${dir#$OUT/} exit=$?" ) &
}
for seed in $SEEDS; do
  run untrained "$seed" --profile policy-qwen3.5-9b --seed "$seed"
  for m in policy-p06 outcome-s1 outcome-s2; do
    run "$m" "$seed" --profile policy-qwen3.5-9b --seed "$seed" --served-model "$m"
  done
done
wait $(jobs -p | grep -vx "$S") 2>/dev/null
stop
mark "MIMIC_EXIT=done"
