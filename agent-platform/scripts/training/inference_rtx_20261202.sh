#!/usr/bin/env bash
# Inference-only runs of 2 Dec 2026 (Andrea: fill the paper's numbers, RTX at full use), RTX pod, tmux `work`.
# Nothing is trained. The pod's own command ends in `exec sleep infinity`, so the GPU stays ours while
# servers start and stop here; this script stops only the vLLM it started.
#
#   phase 1  NeuroBench test, 119 cases x 3 seeds, one Qwen3.5-9B server with four LoRA adapters, every run
#            at once (the scheduler batches across them): untrained, policy reward 0.06 (seed 1, ckpt 350,
#            chosen on validation by the rule of 2 Dec), policy reward 0.03 (seed 1, ckpt 300), outcome reward
#            seeds 1 and 2 (ckpt 50 each), and the free-order baseline (translator on the CERN gateway, run
#            only if the key is in the pod). The test set is opened once, for these models together.
#   phase 2  Validation, 60 cases x 3 seeds, thinking off and on at 8k/16k/32k per turn (Supp. Table 11, rerun
#            on the current cases), one server with the qwen3 reasoning parser, every run at once.
# Sequence lengths stay those of every earlier run: 32,768 tokens per request (65,536 with thinking), the
# profiles' per-turn completion limits and turn budgets. Engineering only: draft policies.
# Usage: bash inference_rtx_20261202.sh   (PHASES="1 2" by default). Ends with INF_EXIT=done in status.txt.
set -uo pipefail
PHASES=${PHASES:-1 2} SEEDS=${SEEDS:-0 1 2}
R=${R:-/tmp/ma-e1_331ca3fa} V=${V:-/tmp/venv-baselines_bd86d10d}
CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/paper-e1
OUT=${OUT:-/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/inference_20261202}
L=${L:-/tmp/inf20261202}
# In flight at once: phase 1 has 18 runs x 10 = 180 episodes, phase 2 12 runs x 12 = 144; the server takes
# up to 192 sequences, and the KV cache (about 1.9M tokens at 0.90) holds that many at the observed lengths.
CONC1=${CONC1:-10} CONC2=${CONC2:-12} MAX_SEQS=${MAX_SEQS:-192} UTIL=${UTIL:-0.90}
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L" "$OUT"
mark() { echo "$(date -Is) $*" | tee -a "$L/status.txt"; cp "$L/status.txt" "$OUT/" 2>/dev/null; }
touch "$OUT/.write_test" || { echo "INF_EXIT=eos-write"; exit 1; }
cd "$R"; git -C "$R" rev-parse HEAD > "$L/COMMIT" 2>/dev/null || cp "$R/COMMIT" "$L/" 2>/dev/null

( while sleep 900; do rsync -a --exclude adapters "$L/" "$OUT/" 2>/dev/null; done ) & SYNC=$!
nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,noheader -l 60 > "$L/gpu.csv" & SMI=$!

S=
serve() {  # serve LOG [vllm args]: start vLLM, wait until it answers
  python agent-platform/scripts/runtime/vllm_serve.py --model Qwen/Qwen3.5-9B --port 8000 \
    --gpu-memory-utilization "$UTIL" --dtype auto --max-num-seqs "$MAX_SEQS" --enable-prefix-caching \
    --language-model-only --enable-auto-tool-choice --tool-call-parser qwen3_coder "${@:2}" > "$L/$1" 2>&1 &
  S=$!
  for _ in $(seq 1 240); do
    curl -sf -m 3 localhost:8000/v1/models > /dev/null && { mark "server up ($1)"; return 0; }
    kill -0 $S 2>/dev/null || break; sleep 5
  done
  mark "server failed ($1)"; stop; return 1
}
stop() {  # the vllm_serve.py parent can hang after SIGTERM once its engine is gone (2 Dec 2026): -9 after 60 s
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null; S=; sleep 10
}

run() {  # run DIR CONC [benchmark args]: one (arm, seed), resumable, in the background
  local dir=$1 conc=$2; shift 2
  [ -f "$dir/summary.json" ] && return 0
  mkdir -p "$dir"
  ( nice -n 10 python -m neuroagent.evaluation.benchmark --concurrency "$conc" --allow-draft-policies --resume \
      --output "$dir" "$@" > "$dir.log" 2>&1; mark "${dir#$L/} exit=$?" ) &
}

for phase in $PHASES; do
  case $phase in
    1)
      ad=$L/adapters; mkdir -p "$ad"; mods=()
      for spec in policy-p06=qwen3.5-9b-policy-p06/policy/seed-1/adapters/checkpoint-350 \
                  policy-v3=qwen3.5-9b-policy-v3/policy/seed-1/adapters/checkpoint-300 \
                  outcome-s1=qwen3.5-9b/outcome/seed-1/adapters/checkpoint-50 \
                  outcome-s2=qwen3.5-9b/outcome/seed-2/adapters/checkpoint-50; do
        name=${spec%%=*} src=$CK/${spec#*=}
        [ -f "$src/adapter_model.safetensors" ] || { mark "missing adapter $src"; continue 2; }
        mkdir -p "$ad/$name"; cp "$src/adapter_config.json" "$src/adapter_model.safetensors" "$ad/$name/"
        mods+=("$name=$ad/$name")
      done
      mark "adapters: ${mods[*]}"
      serve vllm_test.log --max-model-len 32768 --enable-lora --max-lora-rank 64 --max-loras 4 \
        --max-cpu-loras 4 --lora-modules "${mods[@]}" || continue
      for seed in $SEEDS; do
        run "$L/test/untrained/seed-$seed" "$CONC1" --profile policy-qwen3.5-9b --split test --seed "$seed"
        for m in policy-p06 policy-v3 outcome-s1 outcome-s2; do
          run "$L/test/$m/seed-$seed" "$CONC1" --profile policy-qwen3.5-9b --split test --seed "$seed" --served-model "$m"
        done
        if [ -s "$HOME/.config/cern-ml/aigw.key" ]; then
          run "$L/test/free-order/seed-$seed" "$CONC1" --profile free-order-qwen3.5-9b --split test --seed "$seed"
        fi
      done
      [ -s "$HOME/.config/cern-ml/aigw.key" ] || mark "no gateway key in the pod: free-order skipped"
      wait $(jobs -p | grep -vx -e "$S" -e "$SYNC" -e "$SMI") 2>/dev/null
      mark "phase 1 done"; stop
      ;;
    2)
      cases=$(cat data/neurobench/splits/validation_cases.txt)
      python -c 'import sys; from neuroagent.datasets import refuse_test_cases; refuse_test_cases(sys.argv[1:])' $cases \
        || { mark "phase 2: test case in the validation list"; continue; }
      serve vllm_thinking.log --max-model-len 65536 --reasoning-parser qwen3 || continue
      for seed in $SEEDS; do
        run "$L/thinking/off/seed-$seed" "$CONC2" --profile policy-qwen3.5-9b --cases $cases --seed "$seed"
        for t in 8192 16384 32768; do
          run "$L/thinking/$t/seed-$seed" "$CONC2" --profile policy-qwen3.5-9b --cases $cases --seed "$seed" --thinking-tokens "$t"
        done
      done
      wait $(jobs -p | grep -vx -e "$S" -e "$SYNC" -e "$SMI") 2>/dev/null
      mark "phase 2 done"; stop
      ;;
  esac
done
kill $SYNC $SMI 2>/dev/null
rsync -a --exclude adapters "$L/" "$OUT/"
mark "INF_EXIT=done"
