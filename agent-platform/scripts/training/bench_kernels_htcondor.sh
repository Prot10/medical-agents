#!/bin/bash
# Kernel benchmark in an HTCondor GPU job (Andrea, 8 Dec 2026: every free speed-up on every GPU). The i-th model
# of MODELS runs on the job's i-th GPU (all on the first, in turn, when there are fewer GPUs) through every configuration of bench_kernels.py: first the old stack
# (OLD_SNAP's venv, pure-torch short convolution) as the time baseline, then the new stack.
#   MODELS="qwen3.5-27b" OLD_SNAP=/eos/.../code/<old>.tar.gz SNAP=/eos/.../code/<new>.tar.gz bash bench_kernels_htcondor.sh
set -uo pipefail
SNAP=${SNAP:?} OLD_SNAP=${OLD_SNAP:?} MODELS=${MODELS:?}
J=$PWD
OUT=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/bench-kernels-$(basename "$SNAP" .tar.gz)
export HF_HOME=$J/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR=$J/uvbin UV_CACHE_DIR=$J/uvcache
export UV_PYTHON_INSTALL_DIR=$J/uvpython XDG_DATA_HOME=$J/xdg XDG_CACHE_HOME=$J/xdgcache
export TRITON_CACHE_DIR=$J/triton TORCHINDUCTOR_CACHE_DIR=$J/inductor
mkdir -p "$OUT"
mark() { echo "$(date -Is) $(hostname) $*" | tee -a "$OUT/status.txt"; }
[ -x "$J/uvbin/uv" ] || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=$J/uvbin:$PATH
setup() {  # snapshot -> source tree and venv in the job directory
  local name R V
  name=$(basename "$1" .tar.gz) R=$J/ma-$name V=$J/venv-$name
  if [ ! -d "$R" ]; then mkdir -p "$R" && tar -xzf "$1" -C "$R" 2>/dev/null; fi
  (cd "$R" && find . -name '._*' -not -path './.git/*' -delete && UV_PROJECT_ENVIRONMENT=$V uv sync -q --all-packages --extra training) \
    > "$OUT/sync-$name.log" 2>&1 || { mark "EXIT=sync $name"; exit 1; }
  echo "$R $V"
}
read -r R NEW < <(setup "$SNAP")
read -r _ OLD < <(setup "$OLD_SNAP")
[ -x "$NEW/bin/python" ] && [ -x "$OLD/bin/python" ] || { mark "EXIT=setup"; exit 1; }
VENV=$NEW bash "$R/agent-platform/scripts/training/build_causal_conv1d.sh" > "$OUT/causal_conv1d.log" 2>&1 \
  || { mark "EXIT=causal_conv1d"; exit 1; }
for m in $MODELS; do
  "$NEW/bin/python" -c "from neuroagent.model_registry import KEY_TO_MODEL as K; from huggingface_hub import snapshot_download as s; s(K['$m']['hf_model_id'])" > /dev/null 2>&1
done
mark "ready: new $("$NEW/bin/python" -c 'import torch,transformers,trl;print(torch.__version__,transformers.__version__,trl.__version__)') old $("$OLD/bin/python" -c 'import torch,transformers;print(torch.__version__,transformers.__version__)')"

export CUDA_DEVICE_ORDER=PCI_BUS_ID
idx=()
for u in ${CUDA_VISIBLE_DEVICES//,/ }; do
  idx+=("$(nvidia-smi --query-gpu=index,uuid --format=csv,noheader | awk -F', ' -v u="$u" 'index($2,u)==1{print $1}')")
done
B=$R/agent-platform/scripts/training/bench_kernels.py
run() {  # gpu model
  local gpu=$1 model=$2
  for spec in old:torch new:torch new:conv new:liger new:fa3 new:all; do
    py=$NEW/bin/python; [ "${spec%%:*}" = old ] && py=$OLD/bin/python
    out=$OUT/${spec%%:*}
    CUDA_VISIBLE_DEVICES=${idx[$gpu]} "$py" "$B" --model "$model" --config "${spec#*:}" --out "$out" --profile \
      >> "$OUT/$model.log" 2>&1 || echo "FAILED $spec" >> "$OUT/$model.log"
    mark "$model $spec done"
  done
}
if [ ${#idx[@]} -ge "$(echo $MODELS | wc -w)" ]; then
  i=0
  for m in $MODELS; do run $i "$m" & i=$((i + 1)); done
  wait
else  # fewer GPUs than models: one after the other on the first
  for m in $MODELS; do run 0 "$m"; done
fi
mark "EXIT=done"
