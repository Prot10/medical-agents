#!/usr/bin/env bash
# Rollout worker of the two-GPU GRPO run (Andrea, 7 Dec 2026), on the HTCondor H100 (job runner.sh in
# AFS ~/condor_27b): the trainer runs on the RTX, this side plays the episodes with vLLM
# (neuroagent.training.remote_rollout). The environment is the snapshot's locked stack, built exactly as
# for the RTX trainings (ed4_train_rtx_20261203.sh), in the job's scratch directory; weights from HF into it.
#
# Usage: put this line in AFS ~/private/condor_27b/cmd.sh (the runner starts it in the job directory):
#   SNAP=/eos/.../grpo2_<commit>.tar.gz MAILBOX=/eos/.../mailbox bash /afs/.../grpo2_worker_htcondor.sh
# Status lines in $MAILBOX/../worker_status.txt; the worker log in the runner's AFS log of this command.
set -uo pipefail
SNAP=${SNAP:?SNAP=<code snapshot tar.gz on EOS>} MAILBOX=${MAILBOX:?MAILBOX=<the trainer's --rollout-mailbox>}
J=$PWD  # the job's scratch directory
export HF_HOME=$J/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR=$J/uvbin UV_CACHE_DIR=$J/uvcache
export UV_PYTHON_INSTALL_DIR=$J/uvpython XDG_DATA_HOME=$J/xdg XDG_CACHE_HOME=$J/xdgcache
R=$J/ma-$(basename "$SNAP" .tar.gz) V=$J/venv-$(basename "$SNAP" .tar.gz)
export UV_PROJECT_ENVIRONMENT=$V TRITON_CACHE_DIR=$J/triton VLLM_CACHE_ROOT=$J/vllm-cache TORCHINDUCTOR_CACHE_DIR=$J/inductor
S=$(dirname "$MAILBOX")/worker_status.txt
mkdir -p "$MAILBOX"
mark() { echo "$(date -Is) $(hostname) $*" >> "$S"; }
touch "$MAILBOX/.write_test_worker" || { echo "no EOS write to $MAILBOX" >&2; exit 1; }
mark "start in $J"

[ -x "$J/uvbin/uv" ] || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=$J/uvbin:$PATH
if [ ! -d "$R" ]; then mkdir -p "$R" && tar -xzf "$SNAP" -C "$R"; fi
cd "$R" && find . -name '._*' -not -path './.git/*' -delete
uv sync --all-packages --extra training > "$J/sync.log" 2>&1 || { mark "WORKER_EXIT=sync"; tail -20 "$J/sync.log"; exit 1; }
export PATH=$V/bin:$PATH
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
grep -rl 'def find_loaded_library' $V/lib/python3.12/site-packages --include='*.py' \
  | xargs sed -i 's/if lib_name in line:/if lib_name in line and "_stub" not in line:/'
mark "environment ready"

# HTCondor sets CUDA_VISIBLE_DEVICES to a short GPU UUID (GPU-xxxxxxxx); use that GPU's nvidia-smi index, in
# nvidia-smi's PCI order, as the week-long 27B kit does (AFS ~/private/condor_vllm/h100_27b_kit/serve27b.sh).
case ${CUDA_VISIBLE_DEVICES:-} in
  GPU-*) idx=$(nvidia-smi --query-gpu=index,uuid --format=csv,noheader | grep "${CUDA_VISIBLE_DEVICES%%,*}" | cut -d, -f1)
         [ -n "$idx" ] || { mark "WORKER_EXIT=gpu-uuid"; exit 1; }
         export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=$idx ;;
esac
mark "CUDA_VISIBLE_DEVICES=$CUDA_VISIBLE_DEVICES"
for attempt in 1 2 3; do
  python -m neuroagent.training.remote_rollout --mailbox "$MAILBOX" --local-dir "$J/lora"
  rc=$?; mark "worker attempt=$attempt exit=$rc"; sleep 60
done
mark "WORKER_EXIT=$rc"
