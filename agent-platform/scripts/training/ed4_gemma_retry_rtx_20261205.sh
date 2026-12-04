#!/usr/bin/env bash
# Extended Data Fig. 4, Gemma 4 E4B again (5 Dec 2026). On 4 Dec its three attempts in ed4_train_rtx_20261203.sh failed
# at the first step: the FlexAttention backward kernel needed 112 KB of shared memory, the RTX PRO 6000 has 99 KB.
# prefix_packing.py now sets backward tiles (gradients match SDPA to bf16 rounding); nothing else changes: the same
# snapshot tree (with that one file replaced), the same command and settings as ed4_train_rtx_20261203.sh.
# Starts when Granite 4.1 8B ends, so two trainings share the card as planned (Qwen3.5-4B keeps running).
# Usage (pod, tmux `work`): bash ed4_gemma_retry_rtx_20261205.sh. Ends with ED4_GEMMA_EXIT in /tmp/ed4/status.txt.
set -uo pipefail
SNAP=/eos/project-d/diagbox/dvc/aprotani/medical-agents/code/ed4_6abf9674.tar.gz
SEED=1 STEPS=${STEPS:-500} LR=2e-5 SAVE=50 PENALTY=0.06 m=gemma-4-e4b
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs
CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/paper-ed4
export HF_HOME=/tmp/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
R=/tmp/ma-$(basename "$SNAP" .tar.gz) V=/tmp/venv-$(basename "$SNAP" .tar.gz)
export TRITON_CACHE_DIR=/tmp/triton TRITON_CACHE_AUTOTUNING=1 VLLM_CACHE_ROOT=/tmp/vllm-cache TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
export PATH=$V/bin:/tmp/uvbin:$PATH
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
L=/tmp/ed4
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; }
cd "$R" || { mark "ED4_GEMMA_EXIT=no-tree"; exit 1; }
grep -q '_BACKWARD_16' agent-platform/src/neuroagent/training/prefix_packing.py || { mark "ED4_GEMMA_EXIT=no-fix"; exit 1; }
mark "gemma retry: waiting for granite-4.1-8b to end"
until grep -q "granite-4.1-8b exit=" "$L/status.txt"; do sleep 120; done
out=$L/$m; mkdir -p "$out" "$RUNS/ed4_$m-policy-p06/seed-$SEED"
echo "6abf9674 + prefix_packing backward tiles (5 Dec)" > "$out/COMMIT"
for attempt in 1 2 3; do
  until [ "$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits)" -ge 45000 ]; do sleep 60; done
  python -m neuroagent.training.train_grpo --model "$m" --split train --seed "$SEED" \
    --max-steps "$STEPS" --learning-rate "$LR" --num-generations 8 --cases-per-step 2 --save-steps "$SAVE" \
    --reward policy --unjustified-penalty "$PENALTY" --vllm-gpu-memory-utilization 0.35 \
    --allow-draft-policies --resume --output "$out/policy" --weights-dir "$CK/$m-policy-p06/policy/seed-$SEED" >> "$out/policy.log" 2>&1
  rc=$?; mark "$m retry attempt=$attempt exit=$rc"; [ $rc = 0 ] && break; sleep 120
done
rsync -a "$out/" "$RUNS/ed4_$m-policy-p06/seed-$SEED/"
mark "ED4_GEMMA_EXIT=$rc"
