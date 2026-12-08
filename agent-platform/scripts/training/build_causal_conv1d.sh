#!/bin/bash
# Install Dao-AILab causal-conv1d 1.7.0 into a training venv, building it once per (torch, CUDA) and caching the
# wheel on EOS (Andrea, 8 Dec 2026: every free speed-up on every GPU). Qwen3.5's short convolutions otherwise run
# transformers' pure-torch fallback. No wheel exists for torch 2.14 (PyPI has the sdist only; GitHub and HF-hub
# builds stop at torch 2.10/2.12), and GPU hosts have no CUDA toolkit, so the toolkit pieces come from NVIDIA's pip
# wheels at the venv's own CUDA version. setup.py builds SASS for sm_75..sm_121 (A100, H100, RTX PRO 6000 included).
#
#   VENV=/path/to/.venv bash build_causal_conv1d.sh
set -euo pipefail
VENV=${VENV:?VENV=<training venv>}
CACHE=${CACHE:-/eos/project-d/diagbox/dvc/aprotani/medical-agents/wheels}
VERSION=1.7.0
PY=$VENV/bin/python
TAG=$($PY -c 'import sys, torch; print("torch" + torch.__version__.split("+")[0] + "-cu" + torch.version.cuda + "-cp%d%d" % sys.version_info[:2])')
CUDA=$($PY -c 'import torch; print(torch.version.cuda)')
DIR=$CACHE/causal_conv1d-$VERSION-$TAG
if ! ls "$DIR"/causal_conv1d-*.whl > /dev/null 2>&1; then
  B=$(mktemp -d)
  trap 'rm -rf "$B"' EXIT
  # Toolkit at the CUDA version torch was built with (13.0 for torch 2.14 cu130): newest 13.0.x of each piece.
  case "$CUDA" in
    13.0) TOOLKIT="nvidia-cuda-nvcc==13.0.88 nvidia-nvvm==13.0.88 nvidia-cuda-crt==13.0.88 nvidia-cuda-cccl==13.0.85 nvidia-cuda-runtime==13.0.96" ;;
    *) echo "no toolkit pins for CUDA $CUDA; add them here" >&2; exit 1 ;;
  esac
  uv pip install --quiet --python "$PY" --target "$B/tool" $TOOLKIT
  export CUDA_HOME=$B/tool/nvidia/cu13
  ln -sf libcudart.so.13 "$CUDA_HOME/lib/libcudart.so"
  [ -e "$CUDA_HOME/lib64" ] || ln -s lib "$CUDA_HOME/lib64"
  export PATH=$CUDA_HOME/bin:$PATH CPATH=$CUDA_HOME/include/cccl:${CPATH:-}
  nvcc --version | tail -2
  uv pip install --quiet --python "$PY" setuptools wheel packaging ninja
  curl -sSL -o "$B/src.tar.gz" "$($PY -c "import json,urllib.request; d=json.load(urllib.request.urlopen('https://pypi.org/pypi/causal-conv1d/$VERSION/json')); print([f['url'] for f in d['urls'] if f['packagetype']=='sdist'][0])")"
  CAUSAL_CONV1D_FORCE_BUILD=TRUE MAX_JOBS=${MAX_JOBS:-$(nproc)} \
    uv build --quiet --wheel --no-build-isolation --python "$PY" --out-dir "$B/dist" "$B/src.tar.gz"
  mkdir -p "$DIR"
  cp "$B"/dist/causal_conv1d-*.whl "$DIR/"
fi
uv pip install --quiet --python "$PY" "$DIR"/causal_conv1d-*.whl
$PY -c 'import causal_conv1d, torch; print("causal_conv1d", causal_conv1d.__version__, "for", torch.__version__)'
