#!/usr/bin/env bash
# GLM-5.3-Flash (320B total, 18B active, INT4 on CERN machines) through the CERN AI gateway, as a much larger untrained
# reference (Andrea, 6 Dec 2026). Standard set-up (policy prompt with the 16-test list), thinking off, 3 seeds, on the
# NeuroBench test split and on the 100 MIMIC admissions; two profiles (Andrea, 6 Dec): policy-glm-5.3-flash as every
# model, policy-glm-5.3-flash-single with parallel_tool_calls=false (variant row).
# Runs on rockhopper (CPU only; the gateway key is there by Andrea's permission of 3 Nov 2026). Records go to CERN-hosted
# models only, under CERN's zero-retention agreement (skill physionet-access). MIMIC cases read from, episodes and logs
# written to the EOS home workspace only. Concurrency: 3 seeds at once, 3 cases each (skill cern-ai-gateway: 8 parallel
# workers are fine on the gateway).
# Usage (rockhopper, tmux): R=~/projects/ma-glm_<sha> bash glm_gateway_20261206.sh. Ends with GLM_EXIT in $L/status.txt.
# RERUN=1 (6 Dec 2026, no cost cap): resume the finished runs and play again only the episodes ended by the old
# USD cost cap or by a client timeout (benchmark --rerun-failures); needs a tree from 32d19be7 on.
set -uo pipefail
SEEDS=${SEEDS:-0 1 2} KEY=glm-5.3-flash RERUN=${RERUN:-}
X=(); [ -n "$RERUN" ] && X=(--rerun-failures cost_cap timeout)
R=${R:?source tree}
W=/eos/user/a/aprotani/physionet/work/mimic-neuro/out
DATA=$W/eval_20261109/dataset
MOUT=$W/eval_20261202
TOUT=/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/baselines_test_20261125
L=${L:-$HOME/glm-gateway} T=$HOME/glm-gateway/test
export TOKENIZERS_PARALLELISM=false PYTHONPATH=$R/agent-platform/src:$R/packages/neuroagent-schemas/src
PY=$R/.venv/bin/python
mkdir -p "$L" "$T" "$MOUT"
mark() { echo "$(date -Is) $*" >> "$L/status.txt"; cp "$L/status.txt" "$TOUT/glm_status.txt" 2>/dev/null; }
cd "$R" || { mark "GLM_EXIT=no-tree"; exit 1; }
[ "$(ls "$DATA/cases" | wc -l)" = 100 ] || { mark "GLM_EXIT=no-mimic-cases"; exit 1; }
for arm in policy-$KEY:untrained policy-$KEY-single:single; do
  p=${arm%%:*} name=${arm#*:}
  for s in $SEEDS; do
    d=$T/$name/seed-$s; [ -z "$RERUN" ] && [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 $PY -m neuroagent.evaluation.benchmark --profile "$p" --split test --seed "$s" \
        --concurrency 3 --allow-draft-policies --resume "${X[@]}" --output "$d" >> "$d.log" 2>&1
      mark "test $KEY/$name seed=$s exit=$?" ) &
  done
  wait
  for s in $SEEDS; do
    d=$MOUT/$KEY-$name/seed-$s; [ -z "$RERUN" ] && [ -f "$d/summary.json" ] && continue; mkdir -p "$d"
    ( nice -n 10 $PY -m neuroagent.evaluation.benchmark --dataset-dir "$DATA" --all --profile "$p" \
        --seed "$s" --concurrency 3 --allow-draft-policies --resume "${X[@]}" --output "$d" >> "$d.log" 2>&1
      mark "mimic $KEY-$name seed=$s exit=$?" ) &
  done
  wait
done
mkdir -p "$TOUT/$KEY" && rsync -a "$T/" "$TOUT/$KEY/" || mark "test results not copied to $TOUT (left in $T)"
mark "GLM_EXIT=done"
