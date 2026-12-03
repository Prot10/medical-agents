#!/usr/bin/env bash
# "No list" (free-order) test on the NeuroBench test split, 119 cases x 3 seeds (Andrea, 3 Dec 2026: all three models):
# untrained Qwen3.5-9B, the version trained on the physicians' required tests (0.06 per useless test, seed 1,
# checkpoint 350) and the version trained on diagnosis and cost (both trainings, checkpoint 50). The model does not
# see the 16 tests; GLM-5.3 Flash on the CERN AI gateway translates its free-text orders (prompt free-order-v7,
# judged fair on 136 of 137 orders by Fable 5.2, 3 Dec). Same server and adapters as the 2 Dec test-set runs.
# Runs on the RTX pod after the MIMIC baselines; the Extended Data Fig. 4 trainings wait for FO_EXIT.
# Usage (pod, tmux `work`): bash free_order_test_rtx_20261203.sh. Ends with FO_EXIT=done in /tmp/fotest/status.txt.
set -uo pipefail
SEEDS=${SEEDS:-0 1 2} CONC=${CONC:-3}   # 12 runs x 3 = 36 episodes; the gateway takes ~8 parallel calls comfortably
R=${R:-/tmp/ma-ed4_6abf9674} V=${V:-/tmp/venv-ed4_6abf9674}   # the tree with translator prompt v7
AD=/tmp/inf20261202/adapters
OUT=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/free_order_test_20261203
L=/tmp/fotest
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH
mkdir -p "$L" "$OUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$OUT/" 2>/dev/null; }
cd "$R" || { mark "FO_EXIT=no-tree"; exit 1; }
grep -q 'free-order-v7' agent-platform/src/neuroagent/harness/free_order.py || { mark "FO_EXIT=not-v7"; exit 1; }
[ -s "$HOME/.config/cern-ml/aigw.key" ] || { mark "FO_EXIT=no-gateway-key"; exit 1; }
for m in policy-p06 outcome-s1 outcome-s2; do
  [ -f "$AD/$m/adapter_model.safetensors" ] || { mark "FO_EXIT=missing-adapter $m"; exit 1; }
done
cp COMMIT "$OUT/" 2>/dev/null
mark "waiting for the MIMIC baselines"
until grep -q MIMIC_BL_EXIT= /tmp/mimicbl/status.txt 2>/dev/null; do sleep 60; done
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ]; do sleep 30; done

S=
stop() {
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null; S=
}
python agent-platform/scripts/runtime/vllm_serve.py --model Qwen/Qwen3.5-9B --port 8000 \
  --gpu-memory-utilization 0.90 --dtype auto --max-num-seqs 192 --enable-prefix-caching \
  --language-model-only --enable-auto-tool-choice --tool-call-parser qwen3_coder --max-model-len 32768 \
  --enable-lora --max-lora-rank 64 --max-loras 4 --max-cpu-loras 4 \
  --lora-modules policy-p06=$AD/policy-p06 outcome-s1=$AD/outcome-s1 outcome-s2=$AD/outcome-s2 > "$L/vllm.log" 2>&1 &
S=$!
up=
for _ in $(seq 1 240); do
  curl -sf -m 3 localhost:8000/v1/models > /dev/null && { up=1; break; }
  kill -0 $S 2>/dev/null || break; sleep 5
done
[ -n "$up" ] || { mark "FO_EXIT=server-failed"; stop; exit 1; }
mark "server up"
( while sleep 900; do rsync -a "$L/" "$OUT/" 2>/dev/null; done ) & SYNC=$!

run() {  # run NAME SEED [benchmark args]
  local dir=$L/$1/seed-$2; shift 2
  [ -f "$dir/summary.json" ] && return 0
  mkdir -p "$dir"
  ( nice -n 10 python -m neuroagent.evaluation.benchmark --profile free-order-qwen3.5-9b --split test --concurrency "$CONC" \
      --allow-draft-policies --resume --output "$dir" "$@" > "$dir.log" 2>&1; mark "${dir#$L/} exit=$?" ) &
}
for seed in $SEEDS; do
  run untrained "$seed" --seed "$seed"
  for m in policy-p06 outcome-s1 outcome-s2; do run "$m" "$seed" --seed "$seed" --served-model "$m"; done
done
wait $(jobs -p | grep -vx -e "$S" -e "$SYNC") 2>/dev/null
stop; kill $SYNC 2>/dev/null
rsync -a "$L/" "$OUT/"
mark "FO_EXIT=done"
