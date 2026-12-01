#!/usr/bin/env bash
# Validation of the step 2 models of e1_steps_20261130.sh (RTX pod, tmux `work`), after both trainings have ended:
# every saved checkpoint and the untrained model on the current 60 validation cases x 3 seeds, first the policy
# arm with 0.06 (selected by its own reward, 0.06), then the outcome arm seed 2. Reads no test case, trains nothing.
# Ends with VAL_EXIT=done in runs/e1_steps_20261130/val_status.txt.
set -uo pipefail
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs
CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/paper-e1
R=/tmp/ma-e1_331ca3fa V=/tmp/venv-baselines_bd86d10d
S=$RUNS/e1_steps_20261130; L=/tmp/e1val-20261201; mkdir -p "$L"
mark() { echo "$(date -Is) $*" | tee -a "$L/status.txt"; cp "$L/status.txt" "$S/val_status.txt" 2>/dev/null; }
mark "waiting for the trainings"
until grep -q "STEPS_EXIT=done" /tmp/e1steps/status.txt; do sleep 120; done
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" -lt 2000 ]; do sleep 30; done
mark "validation starts"
common=(R="$R" V="$V" WAIT_FOR= GPU_MEMORY_UTILIZATION=0.85)
env "${common[@]}" ARMS=policy PENALTY=0.06 SEED=1 L="$L/policy-p06" RUN="$RUNS/e1_qwen3.5-9b-policy-p06/seed-1" \
  W="$CK/qwen3.5-9b-policy-p06" timeout 4h bash "$R/agent-platform/scripts/training/e1_val_rtx.sh"; mark "policy 0.06 exit=$?"
env -u PENALTY "${common[@]}" ARMS=outcome SEED=2 L="$L/outcome-s2" RUN="$RUNS/e1_qwen3.5-9b/seed-2" \
  W="$CK/qwen3.5-9b" timeout 4h bash "$R/agent-platform/scripts/training/e1_val_rtx.sh"; mark "outcome seed 2 exit=$?"
mark "VAL_EXIT=done"
