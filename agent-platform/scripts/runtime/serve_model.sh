#!/usr/bin/env bash
# Serve one preregistered benchmark model with vLLM.
# Usage: ./serve_model.sh [qwen3.5-9b|qwen3.5-4b|qwen3.5-27b|qwen3.8-27b|granite-4.1-8b|gemma-4-e4b|gemma-4-31b|granite-4.1-30b|llama-3.3-70b|gpt-oss-120b|medgemma-2-26b|qwen4-35b] [port]
# qwen3.5-27b, qwen3.8-27b, gemma-4-31b, granite-4.1-30b, llama-3.3-70b (FP8), gpt-oss-120b (MXFP4),
# medgemma-2-26b and qwen4-35b (FP8) need the RTX PRO 6000; they do not fit an A100-40GB.
#
# Environment:
#   HF_HOME                  model cache (default: the EOS cache; stage it in /dev/shm for fast loads)
#   VLLM_VENV                isolated vLLM virtualenv (default: <repo>/.venv-vllm)
#   GPU_MEMORY_UTILIZATION   default 0.90
#   MAX_NUM_SEQS             default 16 (the KV cache on an A100-40GB fits ~15 full-length requests;
#                            output throughput on Qwen3.5-9B: 60 tok/s at 1, 365 at 8, 450 at 16)
#   LORA_ADAPTER             PEFT adapter directory to expose next to the base model
#   LORA_MODULES             more adapters, space-separated name=dir pairs, served side by side
#   LORA_NAME                served name of that adapter (default: sft); a profile selects it with
#                            `served_model: <name>` on its model plugin, and episodes record it as
#                            the model identifier
#
# Thinking is left to the request: every request from the harness sends
# chat_template_kwargs.enable_thinking=false (see model_registry.request_defaults).

set -euo pipefail

export CUDA_MODULE_LOADING=LAZY
export HF_HOME="${HF_HOME:-/eos/project-d/diagbox/dvc/aprotani/models/hf}"
# Tool-call syntax is sampled freely, not grammar-constrained (the default flipped to strict in
# vLLM 0.26). GRPO rollouts pin the same value so training and serving sample the same way.
export VLLM_ENFORCE_STRICT_TOOL_CALLING=0

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
VLLM_VENV="${VLLM_VENV:-$REPO_ROOT/.venv-vllm}"
MODEL="${1:-qwen3.5-9b}"
PORT="${2:-8000}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VLLM=("$VLLM_VENV/bin/python" "$SCRIPT_DIR/vllm_serve.py")

export PATH="$VLLM_VENV/bin:$PATH"

COMMON_FLAGS=(
  --port "$PORT"
  --gpu-memory-utilization "${GPU_MEMORY_UTILIZATION:-0.90}"
  --dtype auto
  --max-num-seqs "${MAX_NUM_SEQS:-16}"
  --max-model-len 32768
  --enable-prefix-caching
)

LORA_SPECS=()
[ -n "${LORA_ADAPTER:-}" ] && LORA_SPECS+=("${LORA_NAME:-sft}=$LORA_ADAPTER")
for spec in ${LORA_MODULES:-}; do LORA_SPECS+=("$spec"); done
if [ "${#LORA_SPECS[@]}" -gt 0 ]; then
  for spec in "${LORA_SPECS[@]}"; do
    [ -f "${spec#*=}/adapter_config.json" ] || {
      echo "not a PEFT adapter directory: ${spec#*=}" >&2
      exit 1
    }
  done
  COMMON_FLAGS+=(
    --enable-lora
    --max-loras "${#LORA_SPECS[@]}"
    --lora-modules "${LORA_SPECS[@]}"
    --max-lora-rank "${MAX_LORA_RANK:-64}"
  )
fi

case "$MODEL" in
  qwen3.5-9b)
    # No MTP: with the prefix cache it adds no throughput, and on vLLM 0.23 the pair moved
    # logprobs well past the batching noise floor (2 Nov 2026; vllm#53912 is still open).
    "${VLLM[@]}" \
      --model Qwen/Qwen3.5-9B \
      "${COMMON_FLAGS[@]}" \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser qwen3_coder
    ;;
  qwen3.5-4b)
    # Smaller sibling of Qwen3.5-9B (Extended Data Fig. 4): same template and tool-call syntax.
    "${VLLM[@]}" \
      --model Qwen/Qwen3.5-4B \
      "${COMMON_FLAGS[@]}" \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser qwen3_coder
    ;;
  qwen3.5-27b)
    # Same generation, template and tool-call syntax as Qwen3.5-9B; only the size changes.
    "${VLLM[@]}" \
      --model Qwen/Qwen3.5-27B \
      "${COMMON_FLAGS[@]}" \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser qwen3_coder
    ;;
  qwen3.8-27b)
    # Same family, template and tool-call syntax as Qwen3.5-9B.
    "${VLLM[@]}" \
      --model Qwen/Qwen3.8-27B \
      "${COMMON_FLAGS[@]}" \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser qwen3_coder
    ;;
  gemma-4-e4b)
    "${VLLM[@]}" \
      --model google/gemma-4-E4B-it \
      "${COMMON_FLAGS[@]}" \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser gemma4
    ;;
  granite-4.1-8b)
    "${VLLM[@]}" \
      --model ibm-granite/granite-4.1-8b \
      "${COMMON_FLAGS[@]}" \
      --enable-auto-tool-choice \
      --tool-call-parser granite4
    ;;
  gemma-4-31b)
    "${VLLM[@]}" \
      --model google/gemma-4-31B-it \
      "${COMMON_FLAGS[@]}" \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser gemma4
    ;;
  granite-4.1-30b)
    "${VLLM[@]}" \
      --model ibm-granite/granite-4.1-30b \
      "${COMMON_FLAGS[@]}" \
      --enable-auto-tool-choice \
      --tool-call-parser granite4
    ;;
  llama-3.3-70b)
    # FP8 weights (~71 GB): the KV cache gets the rest of the card, so few long requests fit at once.
    "${VLLM[@]}" \
      --model RedHatAI/Llama-3.3-70B-Instruct-FP8-dynamic \
      "${COMMON_FLAGS[@]}" \
      --enable-auto-tool-choice \
      --tool-call-parser llama3_json
    ;;
  gpt-oss-120b)
    # MXFP4 weights (~65 GB). Harmony format: the reasoning goes to reasoning_content, the tool
    # call to tool_calls; the effort comes with each request (model_registry).
    "${VLLM[@]}" \
      --model openai/gpt-oss-120b \
      "${COMMON_FLAGS[@]}" \
      --enable-auto-tool-choice \
      --tool-call-parser openai \
      --reasoning-parser openai_gptoss
    ;;
  medgemma-2-26b)
    # Gemma 4 architecture unchanged (model card): same template and tool-call syntax as Gemma 4. Gated: the
    # HF cache must hold the weights or HF_TOKEN must be set.
    "${VLLM[@]}" \
      --model google/medgemma-2-26B-A4B-it \
      "${COMMON_FLAGS[@]}" \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser gemma4
    ;;
  qwen4-35b)
    # Not in a vLLM release yet: needs VLLM_VENV with a vLLM built after the Qwen4 merge (#71659, 4 Dec 2026).
    # Flags from vLLM's recipe (recipes/models/Qwen/Qwen4-35B-A3B.yaml): trust-remote-code, qwen4 parsers,
    # text-only. Its MTP and NVFP4 K/V cache are speed options; we keep the engine defaults, as for every model.
    "${VLLM[@]}" \
      --model Qwen/Qwen4-35B-A3B-FP8 \
      "${COMMON_FLAGS[@]}" \
      --trust-remote-code \
      --language-model-only \
      --enable-auto-tool-choice \
      --tool-call-parser qwen4 \
      --reasoning-parser qwen4
    ;;
  *)
    echo "Unknown model: $MODEL" >&2
    echo "Supported: qwen3.5-9b, qwen3.5-4b, qwen3.5-27b, qwen3.8-27b, granite-4.1-8b, gemma-4-e4b, gemma-4-31b, granite-4.1-30b, llama-3.3-70b, gpt-oss-120b, medgemma-2-26b, qwen4-35b" >&2
    exit 1
    ;;
esac
