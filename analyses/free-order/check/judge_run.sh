#!/bin/bash
# Fable 5.2 (CERN Claude account) judges 100 free-order translations of the validation dry run (2 Dec 2026, Andrea).
# Synthetic NeuroBench validation cases only; no MIMIC. No tools: the whole input is in the prompt.
cd "$(dirname "$0")" || exit 1
export DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1
nice -n 10 "$HOME/.local/bin/claude" -p "$(cat prompt.txt)" --model claude-fable-5-2 \
  --disallowedTools Bash Edit Write Read Glob Grep WebFetch WebSearch Task NotebookEdit \
  --output-format json > judge.json 2> judge.err
echo "exit=$? $(date '+%F %T')" > judge.done
