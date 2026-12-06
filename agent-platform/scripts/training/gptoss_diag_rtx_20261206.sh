#!/usr/bin/env bash
# gpt-oss-120b format diagnosis on the RTX (Andrea, 5 Dec 2026: keep the 120b as the larger-scale reference, understand
# what fails and why). The smoke run of 3 Dec completed 0 of 2 episodes. gptoss_diag.py runs the unchanged harness with
# three documented ways of serving the model (Chat Completions as every model; with the chain of thought passed back
# after tool calls, OpenAI's harmony guidance; vLLM's Responses API) on 20 validation cases (every third line of
# validation_cases.txt), seed 0, raw requests and answers saved. Diagnostic only: no paper row comes from it; a variant
# that works is proposed to Andrea before any rerun.
# Same tree, venv and server settings as gptoss_baselines_rtx_20261203.sh. Queued after the Extended Data Fig. 4
# validation (ED4VAL_EXIT). Results: $RUNS/gptoss_diag_20261206/{none,reasoning,responses}, summary.json.
# Usage (pod, tmux `work`): bash gptoss_diag_rtx_20261206.sh. Ends with GPTOSS_DIAG_EXIT in /tmp/gptossdiag/status.txt.
set -uo pipefail
KEY=gpt-oss-120b
R=${R:-/tmp/ma-gptoss_5b385cab} V=${V:-/tmp/venv-baselines_bd86d10d}
OUT=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/gptoss_diag_20261206
L=/tmp/gptossdiag
export HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export VLLM_CACHE_ROOT=/tmp/vllm-cache TRITON_CACHE_DIR=/tmp/triton TORCHINDUCTOR_CACHE_DIR=/tmp/inductor VLLM_VENV=$V
so=$(ls $V/lib/python3.*/site-packages/nvidia/cu*/lib/libcudart.so.* 2>/dev/null | head -1)
[ -n "$so" ] && export VLLM_CUDART_SO_PATH=$so
export PATH=$V/bin:$PATH PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
mkdir -p "$L" "$OUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$OUT/status.txt" 2>/dev/null; }
cd "$R" || { mark "GPTOSS_DIAG_EXIT=no-tree"; exit 1; }
D=agent-platform/scripts/training/gptoss_diag.py
[ -f $D ] || { mark "GPTOSS_DIAG_EXIT=no-script"; exit 1; }
CASES=$(awk 'NR % 3 == 1' RS='[[:space:]]+' data/neurobench/splits/validation_cases.txt | tr '\n' ' ')
[ "$(echo $CASES | wc -w)" = 20 ] || { mark "GPTOSS_DIAG_EXIT=cases"; exit 1; }
python -c 'import sys; from neuroagent.datasets import refuse_test_cases; refuse_test_cases(sys.argv[1:])' $CASES || { mark "GPTOSS_DIAG_EXIT=test-case"; exit 1; }
mark "waiting for the Extended Data Fig. 4 validation"
until grep -q ED4VAL_EXIT= /tmp/ed4val/status.txt 2>/dev/null; do sleep 120; done
until [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)" -lt 2000 ]; do sleep 30; done

S=
stop() {  # SIGTERM, then -9 after 60 s (the vllm_serve.py parent can hang, 2 Dec 2026)
  [ -n "$S" ] || return 0
  kill $S 2>/dev/null
  for _ in $(seq 1 12); do kill -0 $S 2>/dev/null || break; sleep 5; done
  kill -9 $S 2>/dev/null; wait $S 2>/dev/null
  pkill -f 'scripts/runtime/[v]llm_serve.py'; sleep 15; S=
}
GPU_MEMORY_UTILIZATION=0.92 MAX_NUM_SEQS=64 nohup bash agent-platform/scripts/runtime/serve_model.sh "$KEY" > "$L/serve.log" 2>&1 &
S=$!
up=; for _ in $(seq 1 160); do
  curl -sf -m 10 localhost:8000/v1/models > /dev/null && { up=1; break; }
  kill -0 $S 2>/dev/null || break; sleep 15
done
[ -n "$up" ] || { mark "GPTOSS_DIAG_EXIT=server-failed"; stop; exit 1; }
mark "server up; cases: $CASES"
for v in none reasoning responses; do
  rm -rf "$L/$v"
  nice -n 10 python $D $v "$L/$v" --cases $CASES --seed 0 --concurrency 10 > "$L/$v.log" 2>&1
  mark "$v exit=$?"
done
stop
python $D summary "$L/none" "$L/reasoning" "$L/responses" > "$L/summary.json" 2>> "$L/summary.log"
rsync -a "$L/" "$OUT/"
mark "GPTOSS_DIAG_EXIT=done"
