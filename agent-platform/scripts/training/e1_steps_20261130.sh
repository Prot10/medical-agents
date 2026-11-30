#!/usr/bin/env bash
# E1 on the current cases (Andrea, 30 Nov 2026), RTX pod, tmux `work`. Nothing here reads a test case.
#   step 1  seed 1 of both models (kept, not retrained): every saved checkpoint and the untrained model on the
#           current 60 validation cases x 3 seeds; each checkpoint is picked by its own reward as before (D7).
#   step 2  side by side: the outcome arm seed 2, and the policy arm seed 1 with 0.06 per unjustified action.
#   SNAP=/eos/.../code/e1_<commit>.tar.gz bash e1_steps_20261130.sh
# Ends with STEPS_EXIT=done in runs/e1_steps_20261130/status.txt.
set -uo pipefail
SNAP=${SNAP:?}
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs
CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/paper-e1
NAME=$(basename "$SNAP" .tar.gz) B=/tmp/ma-baselines_bd86d10d BV=/tmp/venv-baselines_bd86d10d
S=$RUNS/e1_steps_20261130; mkdir -p "$S" "$RUNS/e1_seed1_rescored_20261130/val"; L=/tmp/e1steps; mkdir -p "$L"
mark() { echo "$(date -Is) $*" | tee -a "$L/status.txt"; cp "$L/status.txt" "$S/" 2>/dev/null; }
R=/tmp/ma-$NAME; [ -d "$R" ] || { mkdir -p "$R"; tar -xzf "$SNAP" -C "$R"; }
find "$R" -name '._*' -not -path '*/.git/*' -delete
TR=$R/agent-platform/scripts/training
mark "start $NAME"

# Step 1 uses the existing environment ($BV) with the new source, and all the GPU.
common=(R="$R" V="$BV" RUN="$RUNS/e1_seed1_rescored_20261130" L="$L/val" SEED=1 WAIT_FOR= GPU_MEMORY_UTILIZATION=0.85)
env "${common[@]}" ARMS=policy W="$CK/qwen3.5-9b-policy-v3" timeout 4h bash "$TR/e1_val_rtx.sh"; mark "step1 policy exit=$?"
env "${common[@]}" ARMS=outcome W="$CK/qwen3.5-9b" timeout 4h bash "$TR/e1_val_rtx.sh"; mark "step1 outcome exit=$?"
pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 15
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" -lt 2000 ]; do sleep 30; done

# Step 2: the outcome arm first (it builds the environment), the policy arm 5 minutes after it is ready.
env -u L -u R SNAP="$SNAP" SEED=2 ARMS=outcome L=/tmp/e1/seed-2 bash "$TR/e1_rtx.sh" & P1=$!
until grep -q "env ready\|E1_EXIT" /tmp/e1/seed-2/status.txt 2>/dev/null; do sleep 10; done
sleep 300
env -u L -u R SNAP="$SNAP" SEED=1 ARMS=policy PENALTY=0.06 L=/tmp/e1-p06/seed-1 \
  OUT="$RUNS/e1_qwen3.5-9b-policy-p06/seed-1" WEIGHTS="$CK/qwen3.5-9b-policy-p06" bash "$TR/e1_rtx.sh" & P2=$!
mark "step2 started"
wait $P1; mark "step2 outcome seed 2 exit=$?"
wait $P2; mark "step2 policy 0.06 exit=$?"
mark "STEPS_EXIT=done"
