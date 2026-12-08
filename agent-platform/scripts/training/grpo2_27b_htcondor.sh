#!/usr/bin/env bash
# Qwen3.5-27B with the policy reward on the two H100 NVL of one HTCondor job (Andrea, 8 Dec 2026, docs/decisions.md
# "Qwen3.5-27B trained with the policy reward") with the standard RL recipe of 8 Dec 2026 (docs/training/grpo-recipe-audit.md;
# Andrea: 24 cases x 8 generations per step as MedAction-RL, 5 epochs = 88 steps, lr 1e-5 for LoRA by the 10x rule,
# rollouts at temperature 1 with no top-p/top-k/penalty), checkpoints every 5 steps, 0.06 per unjustified action,
# no cost cap, seed 1. The 500-step run on the old recipe (2 x 8, lr 2e-5, model-card sampling) was stopped. The trainer runs
# on the first GPU, the vLLM-LoRA rollout worker (neuroagent.training.remote_rollout) on the second; they talk only
# through the EOS mailbox. Environment built as for the RTX trainings, in the job's scratch directory.
#
# Usage: put this line in AFS ~/private/condor_27b/cmd.sh (the runner starts it in the job directory):
#   SNAP=/eos/.../code/grpo2_<commit>.tar.gz MODE=smoke|full bash /afs/.../grpo2_27b_htcondor.sh
# MODE=smoke: 2 steps in their own folders (checks memory and the loop). MODE=full: 88 steps, resumable.
# Status in $OUT/status.txt; logs copied to $OUT on EOS every 10 min.
set -uo pipefail
SNAP=${SNAP:?SNAP=<code snapshot tar.gz on EOS>} MODE=${MODE:?MODE=smoke|full} SEED=${SEED:-1}
J=$PWD  # the job's scratch directory
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints
if [ "$MODE" = smoke ]; then
  STEPS=2 TAG=grpo27b-smoke-$(basename "$SNAP" .tar.gz)  # one folder per code snapshot: a smoke never resumes another
else
  STEPS=88 TAG=grpo27b-std-p06
fi
OUT=$RUNS/$TAG/seed-$SEED W=$CK/$TAG/seed-$SEED MAILBOX=$CK/$TAG/seed-$SEED/mailbox
L=$J/$TAG-seed-$SEED
export HF_HOME=$J/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR=$J/uvbin UV_CACHE_DIR=$J/uvcache
export UV_PYTHON_INSTALL_DIR=$J/uvpython XDG_DATA_HOME=$J/xdg XDG_CACHE_HOME=$J/xdgcache
R=$J/ma-$(basename "$SNAP" .tar.gz) V=$J/venv-$(basename "$SNAP" .tar.gz)
export UV_PROJECT_ENVIRONMENT=$V TRITON_CACHE_DIR=$J/triton VLLM_CACHE_ROOT=$J/vllm-cache TORCHINDUCTOR_CACHE_DIR=$J/inductor
mkdir -p "$L" "$OUT" "$W" "$MAILBOX"
mark() { echo "$(date -Is) $(hostname) $*" | tee -a "$L/status.txt"; cp "$L/status.txt" "$OUT/" 2>/dev/null; }
touch "$W/.write_test" "$OUT/.write_test" || { echo "no EOS write" >&2; exit 1; }
mark "start $MODE seed=$SEED in $J"

[ -x "$J/uvbin/uv" ] || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=$J/uvbin:$PATH
if [ ! -d "$R" ]; then mkdir -p "$R" && tar -xzf "$SNAP" -C "$R"; fi
cd "$R" && find . -name '._*' -not -path './.git/*' -delete
uv sync --all-packages --extra training > "$L/sync.log" 2>&1 || { mark "EXIT=sync"; cp "$L/sync.log" "$OUT/"; exit 1; }
export PATH=$V/bin:$PATH
# Dao-AILab causal_conv1d for Qwen3.5's short convolutions (wheel built once per torch/CUDA, cached on EOS).
VENV=$V bash "$R/agent-platform/scripts/training/build_causal_conv1d.sh" > "$L/causal_conv1d.log" 2>&1 \
  || { mark "EXIT=causal_conv1d"; cp "$L/causal_conv1d.log" "$OUT/"; exit 1; }
# The venv's Python minor version is uv's choice: find site-packages instead of assuming python3.12 (the 8 Dec run
# logged "No such file or directory" here, so the libcudart patch below never applied on this node).
SP=$(python -c 'import site; print(site.getsitepackages()[0])')
[ -d "$SP/vllm" ] || { mark "EXIT=site-packages $SP"; exit 1; }
export VLLM_CUDART_SO_PATH=$SP/nvidia/cu13/lib/libcudart.so.13
grep -rl 'def find_loaded_library' "$SP" --include='*.py' \
  | xargs sed -i 's/if lib_name in line:/if lib_name in line and "_stub" not in line:/'
# vLLM 0.32 already skips the stub itself (vllm/utils/system_utils.py); the copy patched here is flashinfer's.
# Stop if any unpatched copy is left.
! grep -rlq --include='*.py' 'if lib_name in line:$' "$SP" || { mark "EXIT=cudart-patch"; exit 1; }
python -c "import torch,vllm,trl,peft;print(torch.__version__,torch.version.cuda,vllm.__version__,trl.__version__,peft.__version__)" > "$L/env.txt" 2>&1
python -c "from huggingface_hub import snapshot_download as s; print(s('Qwen/Qwen3.5-27B'))" >> "$L/env.txt" 2>&1 \
  || { mark "EXIT=model-download"; cp "$L/env.txt" "$OUT/"; exit 1; }
cp "$L/env.txt" "$R/COMMIT" "$OUT/" 2>/dev/null
mark "environment ready: $(head -1 "$L/env.txt") commit $(cat "$R/COMMIT" 2>/dev/null)"

# HTCondor gives the two GPUs as short UUIDs (GPU-xxxxxxxx,GPU-yyyyyyyy): map each to nvidia-smi's index in PCI
# order, as the week-long 27B kit does; the trainer takes the first, the worker the second.
export CUDA_DEVICE_ORDER=PCI_BUS_ID
idx=()
for u in ${CUDA_VISIBLE_DEVICES//,/ }; do
  i=$(nvidia-smi --query-gpu=index,uuid --format=csv,noheader | grep "$u" | cut -d, -f1)
  [ -n "$i" ] || { mark "EXIT=gpu-uuid $u"; exit 1; }
  idx+=("$i")
done
[ ${#idx[@]} = 2 ] || { mark "EXIT=need-two-gpus ($CUDA_VISIBLE_DEVICES)"; exit 1; }
mark "trainer GPU ${idx[0]}, worker GPU ${idx[1]}"

( while sleep 600; do rsync -a --exclude 'rollouts*' "$L/" "$OUT/" 2>/dev/null; done ) & SYNC=$!
nvidia-smi --query-gpu=timestamp,index,utilization.gpu,memory.used --format=csv,noheader -l 60 > "$L/gpu.csv" & SMI=$!
# The worker first: its engine is up before the trainer asks for the first rollout. A crashed worker restarts.
( for attempt in 1 2 3 4 5; do
    CUDA_VISIBLE_DEVICES=${idx[1]} python -m neuroagent.training.remote_rollout --mailbox "$MAILBOX" \
      --local-dir "$J/lora-$TAG" >> "$L/worker.log" 2>&1
    mark "worker attempt=$attempt exit=$?"; sleep 60
  done ) & WORKER=$!
for attempt in 1 2 3; do
  # Smoke of 8 Dec: the trainer peaked at 82 of 94 GB with 2.4-2.9k-token sequences, and they grow in training;
  # expandable segments only cut allocator fragmentation (no change to what is computed).
  CUDA_VISIBLE_DEVICES=${idx[0]} PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True python -m neuroagent.training.train_grpo --model qwen3.5-27b --split train \
    --seed "$SEED" --max-steps "$STEPS" --learning-rate 1e-5 --num-generations 8 --cases-per-step 24 --save-steps 5 \
    --rollout-sampling standard --reward policy --unjustified-penalty 0.06 --allow-draft-policies --resume --rollout-mailbox "$MAILBOX" \
    --output "$L/policy" --weights-dir "$W" >> "$L/policy.log" 2>&1
  rc=$?; mark "trainer attempt=$attempt exit=$rc"; [ $rc = 0 ] && break; sleep 120
done
# The restart loop first, then the worker itself (SIGTERM: it exits and takes vLLM's EngineCore with it).
kill $WORKER 2>/dev/null; pkill -TERM -f "remote_rollout --mailbox $MAILBOX" 2>/dev/null; sleep 30
kill $SYNC $SMI 2>/dev/null
rsync -a "$L/" "$OUT/"
mark "EXIT=$rc"
