#!/usr/bin/env bash
# Two more untrained references (Andrea, 5 Dec 2026): MedGemma 2 26B (A4B MoE, google/medgemma-2-26B-A4B-it) and
# Qwen4-35B-A3B (official FP8). Standard set-up only (policy prompt with the 16-test list), thinking off, 3 seeds, on
# the NeuroBench test split and on the 100 MIMIC admissions. Queued on the RTX pod after the Extended Data Fig. 4
# trainings (ED4_EXIT and ED4_GEMMA_EXIT). Qwen4 is served by its own vLLM (/tmp/venv-qwen4-7c3d2cdbb, a nightly built
# after the Qwen4 merge); MedGemma by the baselines vLLM (Gemma 4 architecture). MedGemma is gated: the weights are
# downloaded with Andrea's token, which Andrea puts in $HF_HOME/token himself.
# Each model is gated by a two-case smoke run (90% of episodes completed), as for gpt-oss-120b and Qwen3.5-27B; a model
# that fails it is reported and skipped, the other still runs.
# Data rules (skill physionet-access): MIMIC cases read from, episodes and logs written to the EOS home workspace only.
# Usage (pod, tmux `work`): R=/tmp/ma-<tree> bash new_refs_rtx_20261205.sh. Ends with NEWREF_EXIT in /tmp/newref/status.txt.
set -uo pipefail
SEEDS=${SEEDS:-0 1 2}
R=${R:?source tree} VB=/tmp/venv-baselines_bd86d10d VQ=/tmp/venv-qwen4-7c3d2cdbb
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset
MOUT=$W/eval_20261202
TOUT=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/baselines_test_20261125
L=/tmp/newref
export HF_HOME=/tmp/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
export PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
export PATH=$VB/bin:$PATH   # the harness always runs in the baselines venv; only the server changes venv
mkdir -p "$L" "$MOUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$TOUT/newref_status.txt" 2>/dev/null; }
cd "$R" || { mark "NEWREF_EXIT=no-tree"; exit 1; }
for p in policy-medgemma-2-26b policy-qwen4-35b; do
  grep -rqx "profile_id: $p" agent-platform/config/profiles/ || { mark "NEWREF_EXIT=no-profile $p"; exit 1; }
done
[ "$(ls "$DATA/cases" | wc -l)" = 100 ] || { mark "NEWREF_EXIT=no-mimic-cases"; exit 1; }

# MedGemma weights: wait for Andrea's token, then download (plain HTTP, retries; the Xet CDN answered 429 on 3 Dec).
mark "MedGemma: waiting for the HF token in $HF_HOME/token"
until [ -s "$HF_HOME/token" ]; do sleep 120; done
got=
for attempt in $(seq 1 12); do
  HF_HUB_DISABLE_XET=1 $VB/bin/python -c "from huggingface_hub import snapshot_download as s; s('google/medgemma-2-26B-A4B-it', max_workers=1)" \
    >> "$L/download.log" 2>&1 && { got=1; break; }
  mark "MedGemma download attempt $attempt failed"; sleep 600
done
[ -n "$got" ] && mark "MedGemma weights ready" || mark "MedGemma weights FAILED (see download.log)"
until grep -q QWEN4ENV_EXIT=done /tmp/qwen4env/status.txt 2>/dev/null; do
  grep -q QWEN4ENV_EXIT= /tmp/qwen4env/status.txt 2>/dev/null && { mark "Qwen4 environment FAILED"; break; }; sleep 120
done
mark "waiting for the Extended Data Fig. 4 trainings"
until grep -q ED4_EXIT= /tmp/ed4/status.txt 2>/dev/null && grep -q ED4_GEMMA_EXIT= /tmp/ed4/status.txt 2>/dev/null; do sleep 120; done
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
one() {  # one KEY VENV
  local key=$1 v=$2 d rate
  export VLLM_VENV=$v
  local so=$(ls $v/lib/python3.12/site-packages/nvidia/cu*/lib/libcudart.so.* 2>/dev/null | head -1)
  if [ -n "$so" ]; then export VLLM_CUDART_SO_PATH=$so; else unset VLLM_CUDART_SO_PATH; fi
  GPU_MEMORY_UTILIZATION=0.90 MAX_NUM_SEQS=96 nohup bash agent-platform/scripts/runtime/serve_model.sh "$key" > "$L/serve_$key.log" 2>&1 &
  S=$!
  local up=; for _ in $(seq 1 160); do
    curl -sf -m 10 localhost:8000/v1/models > /dev/null && { up=1; break; }
    kill -0 $S 2>/dev/null || break; sleep 15
  done
  [ -n "$up" ] || { mark "$key: server failed"; stop; return 1; }
  mark "$key: server up"
  d=$L/smoke/$key; mkdir -p "$d"
  python -m neuroagent.evaluation.benchmark --profile "policy-$key" --cases FEPI-TEMP-M01 SAH-M01 --seed 0 \
    --allow-draft-policies --output "$d" > "$d.log" 2>&1
  rate=$(python -c "import json;print(json.load(open('$d/summary.json'))['completion_rate'])" 2>/dev/null || echo 0)
  mark "$key: smoke completion_rate=$rate"
  python -c "import sys; sys.exit(float('$rate') < 0.9)" || { mark "$key: smoke FAILED, skipped"; stop; return 1; }
  for s in $SEEDS; do
    d=/tmp/bl/$key/untrained/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 python -m neuroagent.evaluation.benchmark --profile "policy-$key" --split test --seed "$s" \
        --concurrency 20 --allow-draft-policies --resume --output "$d" > "$d.log" 2>&1
      mark "test $key seed=$s exit=$?" ) &
  done
  wait $(jobs -p | grep -vx "$S") 2>/dev/null
  rsync -a "/tmp/bl/$key" "$TOUT/"
  for s in $SEEDS; do
    d=$MOUT/$key-untrained/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 python -m neuroagent.evaluation.benchmark --dataset-dir "$DATA" --all --profile "policy-$key" \
        --seed "$s" --concurrency 20 --allow-draft-policies --resume --output "$d" > "$d.log" 2>&1
      mark "mimic $key seed=$s exit=$?" ) &
  done
  wait $(jobs -p | grep -vx "$S") 2>/dev/null
  stop
}
[ -n "$got" ] && one medgemma-2-26b "$VB"
grep -q QWEN4ENV_EXIT=done /tmp/qwen4env/status.txt && one qwen4-35b "$VQ"
mark "NEWREF_EXIT=done"
