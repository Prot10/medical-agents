#!/usr/bin/env bash
# Qwen3.5-27B, the main larger reference since 3 Dec 2026 (Andrea): the same generation, architecture, template and
# tool-call syntax as Qwen3.5-9B, so only the size changes (Qwen3.8-27B stays as a newer-generation row). As a Qwen
# model it runs the three set-ups of the Qwen ablation: untrained (policy prompt), rules in the prompt, multi-agent
# panel; 3 seeds, on the NeuroBench test split and on the 100 MIMIC admissions. Thinking off (model_registry).
# Queued on the RTX pod after gpt-oss-120b (GPTOSS_EXIT) and before the Extended Data Fig. 4 trainings, which wait
# for Q27_EXIT. A two-case smoke run gates everything (90% of episodes completed, else Q27_EXIT=smoke-failed).
# Data rules (skill physionet-access): MIMIC cases read from, episodes and logs written to the EOS home workspace
# only. Test results in /tmp/bl/qwen3.5-27b/{untrained,rules,panel}, synced next to the other baselines.
# Usage (pod, tmux `work`): R=/tmp/ma-<tree> bash qwen35_27b_rtx_20261203.sh. Ends with Q27_EXIT in /tmp/q27/status.txt.
set -uo pipefail
SEEDS=${SEEDS:-0 1 2} KEY=qwen3.5-27b HF=Qwen/Qwen3.5-27B
R=${R:?source tree} V=${V:-/tmp/venv-baselines_bd86d10d}
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset
MOUT=$W/eval_20261202
TOUT=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/baselines_test_20261125
L=/tmp/q27 T=/tmp/bl/$KEY
export HF_HOME=/tmp/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor VLLM_VENV=$V
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L" "$T" "$MOUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$TOUT/q27_status.txt" 2>/dev/null; }
cd "$R" || { mark "Q27_EXIT=no-tree"; exit 1; }
for arm in policy rules panel; do
  grep -rqx "profile_id: $arm-$KEY" agent-platform/config/profiles/ || { mark "Q27_EXIT=no-profile $arm"; exit 1; }
done
[ "$(ls "$DATA/cases" | wc -l)" = 100 ] || { mark "Q27_EXIT=no-mimic-cases"; exit 1; }

# Weights now, while the card is busy. Without an HF token the Xet CDN answered 429 (3 Dec): plain HTTP, retries.
got=
for attempt in $(seq 1 12); do
  HF_HUB_DISABLE_XET=1 python -c "from huggingface_hub import snapshot_download as s; s('$HF', max_workers=1)" \
    >> "$L/download.log" 2>&1 && { got=1; break; }
  mark "download attempt $attempt failed"; sleep 600
done
[ -n "$got" ] || { mark "Q27_EXIT=download"; exit 1; }
mark "weights ready; waiting for gpt-oss-120b"
until grep -q GPTOSS_EXIT= /tmp/gptoss/status.txt 2>/dev/null; do sleep 60; done
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ]; do sleep 30; done
export HF_HUB_OFFLINE=1

S=
stop() {  # SIGTERM, then -9 after 60 s (the vllm_serve.py parent can hang, 2 Dec 2026)
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null
  pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 15; S=
}
GPU_MEMORY_UTILIZATION=0.90 MAX_NUM_SEQS=96 nohup bash agent-platform/scripts/runtime/serve_model.sh "$KEY" > "$L/serve.log" 2>&1 &
S=$!
up=; for _ in $(seq 1 160); do
  curl -sf -m 10 localhost:8000/v1/models > /dev/null && { up=1; break; }
  kill -0 $S 2>/dev/null || break; sleep 15
done
[ -n "$up" ] || { mark "Q27_EXIT=server-failed"; stop; exit 1; }
mark "server up"

# Smoke: two test cases, untrained and panel, seed 0.
smoke_ok=1
for arm in policy panel; do
  d=$L/smoke/$arm; mkdir -p "$d"
  python -m neuroagent.evaluation.benchmark --profile "$arm-$KEY" --cases FEPI-TEMP-M01 SAH-M01 --seed 0 \
    --allow-draft-policies --output "$d" > "$d.log" 2>&1
  rate=$(python -c "import json,glob;print(json.load(open(glob.glob('$d/**/summary.json',recursive=True)[0]))['completion_rate'])" 2>/dev/null || echo 0)
  mark "smoke $arm completion_rate=$rate"
  python -c "import sys; sys.exit(float('$rate') < 0.9)" || smoke_ok=
done
[ -n "$smoke_ok" ] || { mark "Q27_EXIT=smoke-failed"; stop; exit 1; }

# Test split, then MIMIC: 3 profiles x 3 seeds at once so the scheduler batches them (as Qwen3.8-27B on 3 Dec).
for arm in policy:untrained rules:rules panel:panel; do
  for s in $SEEDS; do
    d=$T/${arm#*:}/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 python -m neuroagent.evaluation.benchmark --profile "${arm%%:*}-$KEY" --split test --seed "$s" \
        --concurrency 10 --allow-draft-policies --resume --output "$d" > "$d.log" 2>&1
      mark "test $KEY/${arm#*:} seed=$s exit=$?" ) &
  done
done
wait $(jobs -p | grep -vx "$S") 2>/dev/null
rsync -a "$T" "$TOUT/"
for arm in policy:untrained rules:rules panel:panel; do
  for s in $SEEDS; do
    d=$MOUT/$KEY-${arm#*:}/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 python -m neuroagent.evaluation.benchmark --dataset-dir "$DATA" --all --profile "${arm%%:*}-$KEY" \
        --seed "$s" --concurrency 10 --allow-draft-policies --resume --output "$d" > "$d.log" 2>&1
      mark "mimic $KEY-${arm#*:}/seed-$s exit=$?" ) &
  done
done
wait $(jobs -p | grep -vx "$S") 2>/dev/null
stop
mark "Q27_EXIT=done"
