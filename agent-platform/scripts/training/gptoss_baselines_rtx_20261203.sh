#!/usr/bin/env bash
# gpt-oss-120b as one more larger untrained reference (Andrea, 3 Dec 2026): the standard set-up only (untrained, the
# policy prompt; Andrea dropped rules and panel for gpt-oss and Llama the same day), 3 seeds, on the NeuroBench test
# split and on the 100 MIMIC admissions, reasoning effort "low" (model_registry). Queued on the RTX pod after the no-list test (FO_EXIT) and before the Extended Data Fig. 4
# trainings, which wait for GPTOSS_EXIT.
# A two-case smoke run gates everything: if fewer than 90% of its episodes complete, the script stops and
# reports (GPTOSS_EXIT=smoke-failed) instead of running 657 episodes of format failures; the trainings then start.
# Data rules (skill physionet-access): MIMIC cases read from, episodes and logs written to the EOS home workspace
# only. Test results in /tmp/bl/gpt-oss-120b/untrained, synced next to the other baselines.
# Usage (pod, tmux `work`): R=/tmp/ma-gptoss_<sha> bash gptoss_baselines_rtx_20261203.sh. Ends with GPTOSS_EXIT.
set -uo pipefail
SEEDS=${SEEDS:-0 1 2} KEY=gpt-oss-120b HF=openai/gpt-oss-120b
R=${R:?source tree} V=${V:-/tmp/venv-baselines_bd86d10d}
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset
MOUT=$W/eval_20261202
TOUT=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/baselines_test_20261125
L=${L:-/tmp/gptoss} T=/tmp/bl/$KEY  # L: a fresh status folder for a second attempt (7 Dec 2026)
export HF_HOME=/tmp/hf TOKENIZERS_PARALLELISM=false
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor VLLM_VENV=$V
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L" "$T" "$MOUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$TOUT/gptoss_status.txt" 2>/dev/null; }
cd "$R" || { mark "GPTOSS_EXIT=no-tree"; exit 1; }
for arm in policy; do
  grep -rqx "profile_id: $arm-$KEY" agent-platform/config/profiles/ || { mark "GPTOSS_EXIT=no-profile $arm"; exit 1; }
done
[ "$(ls "$DATA/cases" | wc -l)" = 100 ] || { mark "GPTOSS_EXIT=no-mimic-cases"; exit 1; }

# Weights now, while the card is busy: the repository also holds original/ and metal/ copies (~130 GB) we do not serve.
# Without an HF token the Xet CDN answered 429 Too Many Requests (3 Dec 2026): plain HTTP, one file at a time, retries.
got=
for attempt in $(seq 1 12); do
  HF_HUB_DISABLE_XET=1 python -c "from huggingface_hub import snapshot_download as s; s('$HF', max_workers=1, allow_patterns=['*.json','*.safetensors','*.txt','*.jinja','*.model'], ignore_patterns=['original/*','metal/*'])" \
    >> "$L/download.log" 2>&1 && { got=1; break; }
  mark "download attempt $attempt failed"; sleep 600
done
[ -n "$got" ] || { mark "GPTOSS_EXIT=download"; exit 1; }
mark "weights ready; waiting for the MIMIC baselines and the no-list test"
until grep -q MIMIC_BL_EXIT= /tmp/mimicbl/status.txt 2>/dev/null && grep -q FO_EXIT= /tmp/fotest/status.txt 2>/dev/null; do sleep 60; done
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
GPU_MEMORY_UTILIZATION=0.92 MAX_NUM_SEQS=64 nohup bash agent-platform/scripts/runtime/serve_model.sh "$KEY" > "$L/serve.log" 2>&1 &
S=$!
up=; for _ in $(seq 1 160); do
  curl -sf -m 10 localhost:8000/v1/models > /dev/null && { up=1; break; }
  kill -0 $S 2>/dev/null || break; sleep 15
done
[ -n "$up" ] || { mark "GPTOSS_EXIT=server-failed"; stop; exit 1; }
mark "server up"

# Smoke: two test cases, seed 0.
smoke_ok=1
for arm in policy; do
  d=$L/smoke/$arm; mkdir -p "$d"
  python -m neuroagent.evaluation.benchmark --profile "$arm-$KEY" --cases FEPI-TEMP-M01 SAH-M01 --seed 0 \
    --allow-draft-policies --output "$d" > "$d.log" 2>&1
  rate=$(python -c "import json,glob;print(json.load(open(glob.glob('$d/**/summary.json',recursive=True)[0]))['completion_rate'])" 2>/dev/null || echo 0)
  mark "smoke $arm completion_rate=$rate"
  python -c "import sys; sys.exit(float('$rate') < 0.9)" || smoke_ok=
done
[ -n "$smoke_ok" ] || { mark "GPTOSS_EXIT=smoke-failed"; stop; exit 1; }

# Test split, then MIMIC: the 3 seeds at once so the scheduler batches them (MoE, 5.1B active: cheap).
for arm in policy:untrained; do
  for s in $SEEDS; do
    d=$T/${arm#*:}/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 python -m neuroagent.evaluation.benchmark --profile "${arm%%:*}-$KEY" --split test --seed "$s" \
        --concurrency 20 --allow-draft-policies --resume --output "$d" > "$d.log" 2>&1
      mark "test $KEY/${arm#*:} seed=$s exit=$?" ) &
  done
done
wait $(jobs -p | grep -vx "$S") 2>/dev/null
rsync -a "$T" "$TOUT/"
for arm in policy:untrained; do
  for s in $SEEDS; do
    d=$MOUT/$KEY-${arm#*:}/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 python -m neuroagent.evaluation.benchmark --dataset-dir "$DATA" --all --profile "${arm%%:*}-$KEY" \
        --seed "$s" --concurrency 20 --allow-draft-policies --resume --output "$d" > "$d.log" 2>&1
      mark "mimic $KEY-${arm#*:}/seed-$s exit=$?" ) &
  done
done
wait $(jobs -p | grep -vx "$S") 2>/dev/null
stop
mark "GPTOSS_EXIT=done"
