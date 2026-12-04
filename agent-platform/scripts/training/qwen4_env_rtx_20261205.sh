#!/usr/bin/env bash
# Separate vLLM for Qwen4-35B-A3B (5 Dec 2026): Qwen4 support merged into vLLM main on 4 Dec (#71659, 937ab3837e);
# no release yet. Pinned nightly wheel 0.35.0rc1.dev279+g7c3d2cdbb (main 7c3d2cdbb, 12 commits after the merge).
# CPU and network only. Weights: Qwen/Qwen4-35B-A3B-FP8 (vLLM recipe default variant; Andrea chose FP8, 5 Dec).
set -uo pipefail
L=/tmp/qwen4env; mkdir -p $L; V=/tmp/venv-qwen4-7c3d2cdbb
mark() { echo "$(date -Is) $*" >> $L/status.txt; }
export UV_CACHE_DIR=/tmp/uvcache UV_PYTHON_INSTALL_DIR=/tmp/uvpython PATH=/tmp/uvbin:$PATH HF_HOME=/tmp/hf
W="https://wheels.vllm.ai/7c3d2cdbb90b08a8541ca62e2d66bb0f4c40d542/vllm-0.35.0rc1.dev279%2Bg7c3d2cdbb-cp38-abi3-manylinux_2_28_x86_64.whl"
uv venv -p 3.12 $V > $L/venv.log 2>&1 || { mark "QWEN4ENV_EXIT=venv"; exit 1; }
uv pip install -p $V/bin/python "vllm @ $W" tiktoken >> $L/venv.log 2>&1 || { mark "QWEN4ENV_EXIT=install"; exit 1; }
$V/bin/python -c "import vllm, torch; print(vllm.__version__, torch.__version__)" >> $L/status.txt 2>&1
mark "venv ready"
for attempt in $(seq 1 12); do
  HF_HUB_DISABLE_XET=1 $V/bin/python -c "from huggingface_hub import snapshot_download as s; print(s('Qwen/Qwen4-35B-A3B-FP8', max_workers=1))" >> $L/download.log 2>&1 && { mark "QWEN4ENV_EXIT=done"; exit 0; }
  mark "download attempt $attempt failed"; sleep 600
done
mark "QWEN4ENV_EXIT=download"
