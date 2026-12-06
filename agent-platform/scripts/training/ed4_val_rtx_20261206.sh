#!/usr/bin/env bash
# Extended Data Fig. 4 after the trainings (6 Dec 2026): Gemma 4 E4B, Granite 4.1 8B and Qwen3.5-4B, each trained with
# the policy reward (penalty 0.06, seed 1, 500 steps, checkpoints every 50). For each model, in order:
#   1. Adapter gate (lora_applied_check.py): checkpoint-500 must be applied by vLLM as by PEFT (the SFT adapters of
#      25 Nov were never applied). PEFT reference on the free card, then the server; a model that fails is skipped.
#   2. Every checkpoint and the base on the 60 validation cases, seeds 0-2 (eval_checkpoints.sh, as E1).
#   3. Checkpoint choice by the model's own training reward (select_checkpoint.py --reward policy
#      --unjustified-penalty 0.06), decision D7, as for NeuroAgent-9B.
#   4. The chosen checkpoint and the untrained base, served together, on the NeuroBench test split and on the 100 MIMIC
#      admissions, seeds 0-2, policy profile (the same set-up as every other row).
# Same snapshot tree and venv as the trainings (vLLM 0.32.0, as the baselines). Draft policies: engineering numbers,
# as every row of the paper until the physician review closes.
# Data rules (skill physionet-access): MIMIC cases read from, episodes and logs written to the EOS home workspace only.
# Usage (pod, tmux `work`): bash ed4_val_rtx_20261206.sh. Ends with ED4VAL_EXIT in /tmp/ed4val/status.txt.
set -uo pipefail
MODELS=${MODELS:-gemma-4-e4b granite-4.1-8b qwen3.5-4b} SEEDS=${SEEDS:-0 1 2} PENALTY=0.06
R=${R:-/tmp/ma-ed4_6abf9674} V=${V:-/tmp/venv-ed4_6abf9674}
CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/paper-ed4
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset
MOUT=$W/eval_20261202
L=/tmp/ed4val
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false FLA_TILELANG=0 DRAFT=1
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
export VLLM_VENV=$V PYTHON=$V/bin/python GPU_MEMORY_UTILIZATION=0.85
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$RUNS/ed4val_status.txt" 2>/dev/null; }
cd "$R" || { mark "ED4VAL_EXIT=no-tree"; exit 1; }
[ -f agent-platform/scripts/training/lora_applied_check.py ] || { mark "ED4VAL_EXIT=no-gate-script"; exit 1; }
[ "$(ls "$DATA/cases" | wc -l)" = 100 ] || { mark "ED4VAL_EXIT=no-mimic-cases"; exit 1; }
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ]; do sleep 60; done

S=
serve() {  # serve KEY [TAG=DIR ...]: serve_model.sh with the adapters as LoRA modules, wait until it answers
  local key=$1; shift
  LORA_MODULES="$*" MAX_NUM_SEQS=32 nohup bash agent-platform/scripts/runtime/serve_model.sh "$key" >> "$L/$key/serve.log" 2>&1 &
  S=$!
  for _ in $(seq 1 160); do
    curl -sf -m 10 localhost:8000/v1/models > /dev/null && return 0
    kill -0 $S 2>/dev/null || break; sleep 15
  done
  stop; return 1
}
stop() {  # SIGTERM, then -9 after 60 s (the vllm_serve.py parent can hang, 2 Dec 2026)
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null
  pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 15; S=
}

for m in $MODELS; do
  a=$CK/$m-policy-p06/policy/seed-1/adapters out=$RUNS/ed4_$m-policy-p06/seed-1
  mkdir -p "$L/$m" "$out"
  # 1. Adapter gate.
  if ! grep -q "^$m gate pass" "$L/status.txt" 2>/dev/null; then
    python agent-platform/scripts/training/lora_applied_check.py --model "$m" --adapter "$a/checkpoint-500" \
      --reference-only --json "$L/$m/gate_ref.json" > "$L/$m/gate.log" 2>&1 || { mark "$m gate FAILED (PEFT reference)"; continue; }
    mkdir -p "$L/$m/gate_adapter"; cp "$a/checkpoint-500/adapter_config.json" "$a/checkpoint-500/adapter_model.safetensors" "$L/$m/gate_adapter/"
    serve "$m" "checkpoint-500=$L/$m/gate_adapter" || { mark "$m gate FAILED (server)"; continue; }
    python agent-platform/scripts/training/lora_applied_check.py --model "$m" --adapter "$a/checkpoint-500" \
      --served-name checkpoint-500 --reference "$L/$m/gate_ref.json" --json "$L/$m/gate.json" >> "$L/$m/gate.log" 2>&1
    rc=$?; stop
    [ $rc = 0 ] || { mark "$m gate FAILED: $(cat "$L/$m/gate.json" 2>/dev/null)"; continue; }
    mark "$m gate pass $(cat "$L/$m/gate.json")"
  fi
  # 2. Validation of the base and every checkpoint.
  MODEL=$m PROFILE=policy-$m bash agent-platform/scripts/training/eval_checkpoints.sh "$a" \
    data/neurobench/splits/validation_cases.txt "$L/$m/val" $SEEDS >> "$L/$m/val.log" 2>&1
  mark "$m validation exit=$? ($(grep -c 'exit=0' "$L/$m/val/status.txt") of 33 runs scored)"
  # 3. D7 choice.
  python agent-platform/scripts/training/select_checkpoint.py "$L/$m/val" --reward policy --unjustified-penalty "$PENALTY" \
    --allow-draft-policies --json "$L/$m/val/selection.json" > "$L/$m/val/selection.txt" 2>&1
  best=$(python -c "import json;print(json.load(open('$L/$m/val/selection.json'))['selected'])" 2>/dev/null)
  rsync -a --exclude adapters "$L/$m/val/" "$out/val/"
  [ -n "$best" ] || { mark "$m selection FAILED"; continue; }
  mark "$m selected $best"
  # 4. Test and MIMIC: base and the chosen checkpoint on one server.
  mods=(); arms=(base:untrained)
  if [ "$best" != base ]; then
    mkdir -p "$L/$m/best"; cp "$a/$best/adapter_config.json" "$a/$best/adapter_model.safetensors" "$L/$m/best/"
    mods=("$best=$L/$m/best"); arms+=("$best:policy-p06")
  fi
  serve "$m" "${mods[@]}" || { mark "$m test server FAILED"; continue; }
  for arm in "${arms[@]}"; do
    tag=${arm%%:*} name=${arm#*:}; extra=(); [ "$tag" = base ] || extra=(--served-model "$tag")
    for s in $SEEDS; do
      d=$L/$m/test/$name/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
      ( nice -n 10 python -m neuroagent.evaluation.benchmark --profile "policy-$m" --split test --seed "$s" \
          --concurrency 16 --allow-draft-policies --resume "${extra[@]}" --output "$d" > "$d.log" 2>&1
        mark "test $m/$name seed=$s exit=$?" ) &
    done
  done
  wait $(jobs -p | grep -vx "$S") 2>/dev/null
  rsync -a "$L/$m/test/" "$out/test/"
  for arm in "${arms[@]}"; do
    tag=${arm%%:*} name=${arm#*:}; extra=(); [ "$tag" = base ] || extra=(--served-model "$tag")
    for s in $SEEDS; do
      d=$MOUT/ed4-$m-$name/seed-$s; [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
      ( nice -n 10 python -m neuroagent.evaluation.benchmark --dataset-dir "$DATA" --all --profile "policy-$m" \
          --seed "$s" --concurrency 16 --allow-draft-policies --resume "${extra[@]}" --output "$d" > "$d.log" 2>&1
        mark "mimic $m/$name seed=$s exit=$?" ) &
    done
  done
  wait $(jobs -p | grep -vx "$S") 2>/dev/null
  stop
  mark "$m done"
done
mark "ED4VAL_EXIT=done"
