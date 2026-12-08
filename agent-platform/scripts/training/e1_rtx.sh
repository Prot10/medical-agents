#!/usr/bin/env bash
# E1 on the RTX PRO 6000 (ml.cern.ch pod, tmux `work`): the policy arm and the outcome arm of one training
# seed, side by side, everything equal but the reward. Decisions of 9 Nov 2026 (tracker D2-D7, D11, D13):
#   Qwen3.5-9B from base (D3); the 419 cases of the 14 training conditions (`--split train`, D11);
#   draft policies in training (D2); outcome reward 0.85*D + 0.15*(1 - cost/B), B = 5913 USD (D6);
#   500 steps, lr 2e-5, 8 generations x 2 cases per step, checkpoints every 50 steps (D7: chosen later on
#   the validation cases by eval_checkpoints.sh + select_checkpoint.py, on another GPU). Same seed = same
#   cases per step in both arms. Nothing here touches validation or test cases.
#
# Usage (inside the pod): SNAP=/eos/.../e1_<commit>.tar.gz SEED=1 bash e1_rtx.sh
# In an HTCondor job: BASE=$PWD SNAP=... bash e1_rtx.sh (any single GPU with ~90 GB: RTX PRO 6000, H100 NVL).
# One arm only, in its own folders (13 Nov 2026, policy reward v3):
#   ARMS=policy L=/tmp/e1-v3/seed-1 OUT=<runs>/e1_qwen3.5-9b-policy-v3/seed-1 WEIGHTS=<ckpts>/qwen3.5-9b-policy-v3 ...
# L and WEIGHTS must be new for a new reward: --resume would otherwise continue the old run's checkpoints.
# PENALTY=0.06 trains the policy arm with another cost per unjustified action (default: the scorer's 0.03).
# Writes /tmp/e1 (logs, rollouts), synced to $OUT every 15 min; adapters and checkpoints go to $WEIGHTS on EOS.
# A crashed arm resumes from its last checkpoint (3 attempts). Ends with E1_EXIT=done in $OUT/status.txt.
# Any host: BASE is where venvs, caches and logs live (default /tmp in the RTX pod; an HTCondor job passes its own
# scratch directory, BASE=$PWD).
set -uo pipefail
BASE=${BASE:-/tmp}
SEED=${SEED:-1}
SNAP=${SNAP:?SNAP=<code snapshot tar.gz on EOS>}
STEPS=${STEPS:-500} LR=${LR:-2e-5} SAVE=${SAVE:-50} B=${B:-5913} ARMS=${ARMS:-policy outcome}
# Standard RL recipe of 8 Dec 2026 (docs/training/grpo-recipe-audit.md): CASES=24 SAMPLING=standard LR=1e-5 STEPS=88 SAVE=5.
# The defaults below keep E1 seed 1's recipe (2 cases, model-card sampling). VLLM_UTIL: 0.35 with two arms side by side.
CASES=${CASES:-2} SAMPLING=${SAMPLING:-model-card} VLLM_UTIL=${VLLM_UTIL:-0.35}
OUT=${OUT:-/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/e1_qwen3.5-9b/seed-$SEED}
WEIGHTS=${WEIGHTS:-/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/paper-e1/qwen3.5-9b}
export HF_HOME=$BASE/hf TOKENIZERS_PARALLELISM=false
export UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR=$BASE/uvbin UV_CACHE_DIR=$BASE/uvcache
export UV_PYTHON_INSTALL_DIR=$BASE/uvpython XDG_DATA_HOME=$BASE/xdg XDG_CACHE_HOME=$BASE/xdgcache
# Each snapshot gets its own source tree and venv (the venv installs the source editable).
NAME=$(basename "$SNAP" .tar.gz) R=$BASE/ma-$(basename "$SNAP" .tar.gz) V=$BASE/venv-$(basename "$SNAP" .tar.gz)
export UV_PROJECT_ENVIRONMENT=$V TRITON_CACHE_DIR=$BASE/triton TRITON_CACHE_AUTOTUNING=1
export VLLM_CACHE_ROOT=$BASE/vllm-cache TORCHINDUCTOR_CACHE_DIR=$BASE/inductor
L=${L:-$BASE/e1/seed-$SEED}; mkdir -p "$L" "$OUT" "$WEIGHTS"
mark() { echo "$(date -Is) $*" | tee -a "$L/status.txt"; cp "$L/status.txt" "$OUT/" 2>/dev/null; }
touch "$WEIGHTS/.write_test" "$OUT/.write_test" || { echo "E1_EXIT=eos-write"; exit 1; }

# Environment: the locked stack of the snapshot (vLLM 0.32, TRL 1.17), as in the November sweep.
[ -x $BASE/uvbin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=$BASE/uvbin:$PATH
if [ ! -d "$R" ]; then mkdir -p "$R" && tar -xzf "$SNAP" -C "$R"; fi
cd "$R" && find . -name '._*' -not -path './.git/*' -delete
uv sync --all-packages --extra training > "$L/sync.log" 2>&1 || { mark "E1_EXIT=sync"; cp "$L/sync.log" "$OUT/"; exit 1; }
export PATH=$V/bin:$PATH
# Dao-AILab causal_conv1d for Qwen3.5's short convolutions (wheel built once per torch/CUDA, cached on EOS).
VENV=$V bash "$R/agent-platform/scripts/training/build_causal_conv1d.sh" > "$L/causal_conv1d.log" 2>&1 \
  || { mark "E1_EXIT=causal_conv1d"; cp "$L/causal_conv1d.log" "$OUT/"; exit 1; }
# vLLM takes the first mapped library named libcudart, and tilelang ships libcudart_stub.so without cudaDeviceReset
SP=$(python -c 'import site; print(site.getsitepackages()[0])')
export VLLM_CUDART_SO_PATH=$SP/nvidia/cu13/lib/libcudart.so.13
grep -rl 'def find_loaded_library' "$SP" --include='*.py' \
  | xargs sed -i 's/if lib_name in line:/if lib_name in line and "_stub" not in line:/'
! grep -rlq --include='*.py' 'if lib_name in line:$' "$SP" || { mark "E1_EXIT=cudart-patch"; exit 1; }
# HTCondor names its GPU by UUID; map it to nvidia-smi's index (as the 27B launcher does).
if [[ "${CUDA_VISIBLE_DEVICES:-}" == GPU-* ]]; then
  export CUDA_DEVICE_ORDER=PCI_BUS_ID
  export CUDA_VISIBLE_DEVICES=$(nvidia-smi --query-gpu=index,uuid --format=csv,noheader | awk -F', ' -v u="$CUDA_VISIBLE_DEVICES" 'index($2,u)==1{print $1}')
fi
python -c "import torch,vllm,trl;print(torch.__version__,torch.version.cuda,torch.cuda.get_device_name(0),vllm.__version__,trl.__version__);torch.ones(1).cuda()" > "$L/env.txt" 2>&1
python -c "from huggingface_hub import snapshot_download as s; print(s('Qwen/Qwen3.5-9B'))" >> "$L/env.txt" 2>&1 \
  || { mark "E1_EXIT=model-download"; cp "$L/env.txt" "$OUT/"; exit 1; }
cat "$L/env.txt" > "$OUT/env.txt"
cp "$R/COMMIT" "$OUT/" 2>/dev/null
mark "env ready: $NAME arms=[$ARMS] commit $(cat "$R/COMMIT" 2>/dev/null) $(head -1 "$L/env.txt")"

# Logs to EOS every 15 min, from /tmp so an EOS outage cannot break the runs.
( while sleep 900; do rsync -a --exclude 'rollouts*' "$L/" "$OUT/" 2>/dev/null; done ) & SYNC=$!
nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,noheader -l 60 > "$L/gpu.csv" & SMI=$!

arm() {  # arm REWARD [extra args]
  local r=$1; shift
  for attempt in 1 2 3; do
    # Two colocated runs need about 75 GB: wait for free memory rather than collide.
    until [ "$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits)" -ge 45000 ]; do sleep 60; done
    python -m neuroagent.training.train_grpo --model qwen3.5-9b --split train --seed "$SEED" \
      --max-steps "$STEPS" --learning-rate "$LR" --num-generations 8 --cases-per-step "$CASES" --save-steps "$SAVE" \
      --rollout-sampling "$SAMPLING" --reward "$r" "$@" --vllm-gpu-memory-utilization "$VLLM_UTIL" --allow-draft-policies --resume \
      --output "$L/$r" --weights-dir "$WEIGHTS/$r/seed-$SEED" >> "$L/$r.log" 2>&1
    rc=$?; mark "$r attempt=$attempt exit=$rc"; [ $rc = 0 ] && break; sleep 120
  done
  mark "$r exit=$rc"
}
pids=()
for r in $ARMS; do
  [ ${#pids[@]} -gt 0 ] && sleep 180
  if [ "$r" = outcome ]; then arm outcome --outcome-budget-usd "$B" --outcome-cost-weight 0.15 & else arm "$r" ${PENALTY:+--unjustified-penalty "$PENALTY"} & fi
  pids+=($!)
done
wait "${pids[@]}"
kill $SYNC $SMI 2>/dev/null
rsync -a "$L/" "$OUT/"
mark "E1_EXIT=done"
