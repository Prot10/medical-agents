#!/usr/bin/env bash
# Extended Data Fig. 4: the policy reward on other models (Andrea, 3 Dec 2026): Gemma 4 E4B, Granite 4.1 8B and
# Qwen3.5-4B, policy reward with 0.06 per useless test (the penalty chosen on 2 Dec), one seed (1), the recipe
# of model A unchanged: the 419 training cases, 500 steps, lr 2e-5, 8 generations x 2 cases per step,
# checkpoints every 50 steps (chosen later on validation by their own reward, D7). Granite's card asks for
# greedy decoding; its training tries use temperature 1.0 (Andrea, 3 Dec), its evaluation stays greedy.
# Two trainings share the card as A and B did in E1 (about 75 GB together): Gemma and Granite first, Qwen as soon as one ends.
# Waits for the MIMIC baselines (MIMIC_BL_EXIT), the no-list test (FO_EXIT in /tmp/fotest/status.txt) and gpt-oss-120b
# (GPTOSS_EXIT in /tmp/gptoss/status.txt) and Qwen3.5-27B (Q27_EXIT in /tmp/q27/status.txt), both queued before the
# trainings by Andrea on 3 Dec, so the card is free.
#
# Usage (pod, tmux `work`): SNAP=/eos/.../ed4_<commit>.tar.gz bash ed4_train_rtx_20261203.sh
# Logs in /tmp/ed4/<model>, synced to $RUNS/ed4_<model>-policy-p06/seed-1 every 15 min; adapters and checkpoints
# go to $CK/<model>-policy-p06 on EOS only. Each training resumes from its last checkpoint (3 attempts).
# Ends with ED4_EXIT=done in /tmp/ed4/status.txt.
set -uo pipefail
SNAP=${SNAP:?SNAP=<code snapshot tar.gz on EOS>}
SEED=1 STEPS=${STEPS:-500} LR=2e-5 SAVE=50 PENALTY=0.06
RUNS=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs
CK=/eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/paper-ed4
export HF_HOME=/tmp/hf TOKENIZERS_PARALLELISM=false FLA_TILELANG=0
export UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR=/tmp/uvbin UV_CACHE_DIR=/tmp/uvcache
export UV_PYTHON_INSTALL_DIR=/tmp/uvpython XDG_DATA_HOME=/tmp/xdg XDG_CACHE_HOME=/tmp/xdgcache
NAME=$(basename "$SNAP" .tar.gz) R=/tmp/ma-$(basename "$SNAP" .tar.gz) V=/tmp/venv-$(basename "$SNAP" .tar.gz)
export UV_PROJECT_ENVIRONMENT=$V TRITON_CACHE_DIR=/tmp/triton TRITON_CACHE_AUTOTUNING=1
export VLLM_CACHE_ROOT=/tmp/vllm-cache TORCHINDUCTOR_CACHE_DIR=/tmp/inductor
L=/tmp/ed4; mkdir -p "$L" "$CK"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; }
touch "$CK/.write_test" || { mark "ED4_EXIT=eos-write"; exit 1; }

# Environment while the MIMIC baselines run (CPU only): the snapshot's locked stack, as in e1_rtx.sh.
[ -x /tmp/uvbin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=/tmp/uvbin:$PATH
if [ ! -d "$R" ]; then mkdir -p "$R" && tar -xzf "$SNAP" -C "$R"; fi
cd "$R" && find . -name '._*' -not -path './.git/*' -delete
uv sync --all-packages --extra training > "$L/sync.log" 2>&1 || { mark "ED4_EXIT=sync"; exit 1; }
export PATH=$V/bin:$PATH
export VLLM_CUDART_SO_PATH=$V/lib/python3.12/site-packages/nvidia/cu13/lib/libcudart.so.13
grep -rl 'def find_loaded_library' $V/lib/python3.12/site-packages --include='*.py' \
  | xargs sed -i 's/if lib_name in line:/if lib_name in line and "_stub" not in line:/'
for hf in google/gemma-4-E4B-it ibm-granite/granite-4.1-8b Qwen/Qwen3.5-4B; do
  python -c "from huggingface_hub import snapshot_download as s; print(s('$hf'))" >> "$L/env.txt" 2>&1 \
    || { mark "ED4_EXIT=download $hf"; exit 1; }
done
mark "env ready: $NAME commit $(cat "$R/COMMIT" 2>/dev/null)"

mark "waiting for the MIMIC baselines, the no-list test, gpt-oss-120b and Qwen3.5-27B"
until grep -q MIMIC_BL_EXIT= /tmp/mimicbl/status.txt 2>/dev/null && grep -q FO_EXIT= /tmp/fotest/status.txt 2>/dev/null \
      && grep -q GPTOSS_EXIT= /tmp/gptoss/status.txt 2>/dev/null && grep -q Q27_EXIT= /tmp/q27/status.txt 2>/dev/null; do sleep 120; done
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ]; do sleep 60; done
mark "card free, training starts"
nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,noheader -l 60 > "$L/gpu.csv" & SMI=$!
( while sleep 900; do for m in gemma-4-e4b granite-4.1-8b qwen3.5-4b; do
    [ -d "$L/$m" ] && rsync -a --exclude 'rollouts*' "$L/$m/" "$RUNS/ed4_$m-policy-p06/seed-$SEED/" 2>/dev/null; done; done ) & SYNC=$!

train() {  # train MODEL [extra args]
  local m=$1; shift
  local out=$L/$m; mkdir -p "$out" "$RUNS/ed4_$m-policy-p06/seed-$SEED"
  cp "$R/COMMIT" "$out/" 2>/dev/null
  for attempt in 1 2 3; do
    until [ "$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits)" -ge 45000 ]; do sleep 60; done
    python -m neuroagent.training.train_grpo --model "$m" --split train --seed "$SEED" \
      --max-steps "$STEPS" --learning-rate "$LR" --num-generations 8 --cases-per-step 2 --save-steps "$SAVE" \
      --reward policy --unjustified-penalty "$PENALTY" "$@" --vllm-gpu-memory-utilization 0.35 \
      --allow-draft-policies --resume --output "$out/policy" --weights-dir "$CK/$m-policy-p06/policy/seed-$SEED" >> "$out/policy.log" 2>&1
    rc=$?; mark "$m attempt=$attempt exit=$rc"; [ $rc = 0 ] && break; sleep 120
  done
  rsync -a "$out/" "$RUNS/ed4_$m-policy-p06/seed-$SEED/"
  mark "$m exit=$rc"
}
train gemma-4-e4b & G=$!
sleep 180
train granite-4.1-8b --rollout-temperature 1.0 & H=$!
wait -n $G $H   # Qwen starts as soon as one of the two frees its half of the card
train qwen3.5-4b & Q=$!
wait $G $H $Q 2>/dev/null
kill $SYNC $SMI 2>/dev/null
mark "ED4_EXIT=done"
