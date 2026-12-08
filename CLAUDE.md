# CLAUDE.md

## What is this project

NeuroAgent / NeuroBench: an executable clinical-policy benchmark for small open medical agents in
neurology. A typed action-observation harness (one tool call or one final assessment per turn),
16 diagnostic tools served from pre-generated case outputs, physician-reviewable per-case policies,
and a policy reward with safety caps. Targeting Nature Machine Intelligence.

See README.md for setup, `docs/README.md` for the documentation index,
`agent-platform/docs/clinical-policy-harness.md` for the harness contract and
`docs/A100_VALIDATION_HANDOFF.md` for the GPU validation procedure.

## PhD context

This is one project of Andrea's PhD. The PhD hub lives in `~/Documents/PhD`: read
`MEMORIA_PHD.md` there (and `DIREZIONE_PHD.md` for the research direction) when a task touches
the PhD narrative, supervisors, paper positioning or other projects; its `AGENTS.md` maps every
project repository. Read them on demand, not for routine code work here. The memory is a dated
snapshot: verify statuses before stating them as current. Facts that matter beyond NeuroAgent
belong in `MEMORIA_PHD.md` (with date and source); NeuroAgent-specific details stay here.

## CERN compute and inference

Besides the A100 VM, CERN offers GPUs on ml.cern.ch and an LLM gateway. The tested guide (21 Oct
2026) is `~/Documents/PhD/CERN/CERN_ML_ACCESS.md`, the single source: read it before using either,
and re-check anything time-sensitive (availability, model list). On Andrea's Mac the `cern`
command wraps both (`cern help`). In short, to choose:

- **ml.cern.ch (Kubeflow)**: H100 NVL 94 GB (46 CPU, 127 GB RAM), H100 47 GB MIG slice, A100 40 GB,
  RTX PRO 6000 96 GB, T4, V100S. One GPU unit per user at a time, a queued request included; at
  the test the full H100s were all taken (request pending) while the 47 GB slice started in
  seconds. Sessions (`cern up NAME h100`, then `ssh NAME@ml.cern.ch`) are for development and stop
  after 8 h idle per the docs; long SFT/GRPO runs go in a batch Job (`cern job`, no deadline
  imposed). Storage: `/scratch` node NVMe (lost at the end), `/shared` 10 GiB, EOS/AFS/CVMFS
  mounted, home on EOS. Internet and sudo work; install with uv into `/scratch` with
  `UV_NO_MODIFY_PATH=1`. Not yet checked from a session: write access to
  `/eos/project-d/diagbox` and a vLLM serve of the panel models.
- **AI gateway aigw.cern.ch** (OpenAI and Anthropic APIs, key in `~/.config/cern-ml/aigw.key`):
  all CERN-hosted (list of 6 Dec 2026): chat gpt-oss-20b, glm-5.3-flash-int4,
  gemma-4-12b-it-qat-w4a16-ct, hf-qwen3-32b-awq, qwen3.8-27b-fp16, qwen3.8-flash-next-int4 and d3
  (decision model); embeddings e5-large-v2, embeddinggemma-300m, embeddinggemma-2; speech-to-text
  qwen3-asr-1.7b. The Vertex AI models (`GLM-5.3-FP8-VERTEX`, `MIMO-V2.6-FLASH-MOPD-VERTEX`) are no
  longer listed. None of the panel models (Qwen3.5-9B, Granite 4.1 8B, Gemma 4 E4B) is served there,
  and CERN IT changes the list over time (6 months notice, 2 weeks for previews); check
  `GET /v1/models` before relying on it. Logprobs (top-5) and tool calling were verified on 21 Oct
  on the chat models then listed; not yet on qwen3.8-flash-next-int4.
- **Network**: on site or on eduVPN everything is direct from the Mac. Off site without VPN the
  gateway, ml.cern.ch SSH and kubectl are firewalled; `~/.ssh/config` and `cern` then go through
  lxtunnel (2FA once per 12 h).

## Key paths

- `agent-platform/src/neuroagent/harness/` — the harness: `context.py` (prompts and the single
  transcript codec shared by inference and SFT), `adapters.py` (native tool calling → one typed
  action), `loops.py` (policy / direct / narrative / ReAct), `environment.py`, `plugins.py`, `profile.py`
- `agent-platform/src/neuroagent/evaluation/policy_reward.py` — the reward; `evaluation/benchmark.py`
  is the batch runner CLI
- `agent-platform/src/neuroagent/api/` — run API (port 8888): profiles, runs (+ SSE stream), episodes, models, cases
- `agent-platform/src/neuroagent/review_api/` — physician review API (port 8889, separate startup)
- `agent-platform/src/neuroagent/training/` — `train_sft.py` (LoRA SFT, one sequence per episode,
  sparse-logits loss), `train_grpo.py` (RLVR: benchmark loop as rollout on a colocated vLLM engine,
  DAPO loss, token-level IS correction, rollouts persisted; weights only on EOS via `--weights-dir`),
  `data/episodes.py` (episode records)
- `agent-platform/config/profiles/*.yaml` — the forty checked experiment profiles (model × loop:
  policy, direct, narrative, react, free-order; and the Fig. 6 baselines rules-in-prompt and
  multi-agent panel, `harness/panel.py`); arbitrary model ids are rejected. Models live in
  `model_registry.py` with their per-request defaults
- `agent-platform/config/tools/costs.yaml` — per-tool cost registry (Medicare reference rates); the
  vocabulary in `tools/vocabulary.py` derives every enum from it
- `agent-platform/config/policies/diagnosis_synonyms.yaml` — accepted diagnosis labels/codes per
  ICD-10 code, expanded into each case by `scripts/validation/apply_diagnosis_synonyms.py`
  (idempotent; `--check` in CI). Scorer v2 matches label tokens of the asserted text only (negated
  clauses dropped, `rejected` labels veto, `required_components` for mixed diagnoses); the
  submitted `icd10_code` is a separate weight-0 component and never decides the diagnosis
- `agent-platform/config/hospital_rules/{hospital}/*.yaml` — clinical pathways (served by the API,
  not injected into the harness prompt)
- `agent-platform/config/tools/fallback_library.yaml` — benchmark-level normal results per tool × parameter
  value, the MockServer's last tier (draft until physician review); `tools/fallback_library.py` resolves it
- `agent-platform/config/review/reviewer_codes.yaml` — review-app reviewer registry (hot-reloads)
- `agent-platform/config/review/condition_tool_guidance.yaml` — per-condition tool guidance from the
  July 2026 clinical review, served by the review app only (`test_condition_tool_guidance.py` fails if
  anything agent-side reads it)
- `packages/neuroagent-schemas/` — shared Pydantic models: cases, actions, episodes, policies
- `data/neurobench/cases/` — 600 cases across 20 conditions; `data/neurobench/splits/` whole
  conditions held out: train 419, validation 60, test 119 (2 excluded; `split_manifest.json`)
- `data/review/annotations/{version}/{reviewer_code}/{case_id}.json` — annotation runtime data (gitignored)
- `results/` — the numbers of the paper: `collect.py` reads the run summaries on EOS into `runs.csv`
  and `summary.csv`; `campaigns.yaml` marks the runs that must not be quoted
- `paper/` — the paper only: `manuscript/` (LaTeX) and `figures/` (SVG/HTML sources and PDFs)
- `analyses/` — one folder per study (script + README with method and findings), and the to-do list
- `docs/decisions.md` — the dated decision log (paper, experiments, method); `docs/training/` for
  training audits
- `deployment/rockhopper-status/` — the live status page served on rockhopper from cron (port 8771)
- `web/` — dashboard (port 5173 in dev, or `web/dist` served by the run API at `/`): profile picker,
  live runs over `POST /runs/stream`, episode replay, case policy and reward panels
- `web-review/` — review UI (port 5174); `outputs/`, `data/episodes/`, `training_data/` are gitignored

## Common commands

```bash
uv sync --all-packages --extra dev --extra training
uv run pytest agent-platform/tests packages/neuroagent-schemas/tests -q

# Serve one panel model (isolated vLLM venv; stage the HF cache in /dev/shm for fast loads)
HF_HOME=/dev/shm/hf agent-platform/scripts/runtime/serve_model.sh qwen3.5-9b
# Run a profile over cases against the loaded server; draft policies need the explicit flag
uv run python -m neuroagent.evaluation.benchmark --profile policy-qwen3.5-9b \
  --cases FEPI-TEMP-M01 SAH-M01 --output outputs/smoke/policy-qwen --allow-draft-policies
uv run uvicorn neuroagent.api.app:app --host 127.0.0.1 --port 8888          # run API
uv run uvicorn neuroagent.review_api.app:app --host 0.0.0.0 --port 8889     # review API
cd web && npm ci && npm run dev                                              # dashboard
cd web-review && npm ci && npm run dev:remote                                # review UI

# SFT (needs --extra training); --output must be on EOS (weights never go on the local disk);
# serve an adapter from a /dev/shm copy with LORA_ADAPTER=<dir> LORA_NAME=<alias>
uv run python -m neuroagent.training.train_sft --model qwen3.5-9b \
  --episodes training_data/approved_episodes.jsonl --output /eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/sft-qwen/qwen3.5-9b
# GRPO / RLVR on one GPU (colocated vLLM; nothing else may be on the GPU)
# Weights (checkpoints, adapters) go to EOS only: --weights-dir must be under /eos/
HF_HOME=/dev/shm/hf uv run python -m neuroagent.training.train_grpo --model qwen3.5-9b \
  --split train --output outputs/grpo/qwen \
  --weights-dir /eos/project-d/diagbox/dvc/NeuroAgent/checkpoints/grpo-qwen/qwen3.5-9b --max-steps 50
```

## Conventions

- Python: Pydantic v2 models, dataclasses for config, `from __future__ import annotations`
- Frontend (web, web-review): `@/` alias, named exports only, Zustand for UI state, TanStack Query for data
- Commit style: conventional commits (`feat:`, `fix:`, `docs:`, `chore:`)
- Case IDs: `{CONDITION}-{S|M|P}{NUMBER}` (v1) or `{CONDITION}-R{S|M|P}{NUMBER}` (v2)
- Every policy is `draft` until two independent physicians approve all dimensions; the reward
  refuses draft policies unless `require_approved=False` (engineering only, never reportable)
- The harness never persists free-form reasoning. ReAct is a prompt-only ablation whose rationale is
  a namespaced plugin event; SFT rows are rendered by `harness/context.py::transcript`, the same
  function that builds inference requests
- Panel: Qwen3.5-9B, IBM Granite 4.1 8B, Gemma 4 E4B, all native tool calling. Sampling and the
  thinking switch are frozen per model at the model card's recommendation in
  `model_registry.request_defaults`; profiles do not override them, replication is by `--seed`.
  Qwen3.5-27B is the larger untrained reference of Fig. 6 (same generation, only the size changes; 3 Dec), with Qwen3.8-27B as a newer-generation row and
  three larger references of other families: Gemma 4 31B, Granite 4.1 30B, Llama 3.3 70B FP8 (26 Nov), gpt-oss-120b at reasoning effort "low" (3 Dec), MedGemma 2 26B and Qwen4-35B-A3B FP8 (5 Dec, standard set-up only)
- 16 tools: analyze_brain_mri, analyze_eeg, analyze_ecg, interpret_labs, analyze_csf, order_ct_scan,
  order_echocardiogram, order_cardiac_monitoring, order_advanced_imaging, order_specialized_test,
  search_medical_literature, check_drug_interactions, order_body_imaging, order_microbiology,
  obtain_tissue_diagnosis, perform_clinical_assessment. `consult_medical_specialist` does not exist
- Tool vocabulary: `costs.yaml` is the single source; `BaseTool.execute` validates every call
  against the advertised schema (an out-of-vocabulary value is an error observation, not a
  fallback result, and the cost registry has no fallback rates); the review app mirrors the
  schemas in `review_api/services/tool_io.py` and `tests/test_tool_io_schemas.py` fails if the
  mirror drifts
- Read `docs/benchmark/tool-contract.md` before editing a case or a tool schema; a change to the
  policies must keep the perfect-agent check clean (every required action served by the MockServer)
- External cases are opt-in through two case fields, both defaulting to NeuroBench:
  `domain: general_medicine` adds the `general_medicine` vocabulary pack of `costs.yaml` to the
  catalogue (provisional prices), `provenance: record` answers an order with no recorded result
  "not available" instead of a library normal report. A pack never changes NeuroBench's
  catalogue or prompts (`tests/test_general_medicine_harness.py`); a term NeuroBench itself needs
  (e.g. the October 2026 review's fMRI, DTI, lymphoma and melanoma markers) goes in the core
  `tools:` block, with its library report and the `tool_io.py` mirror

## Architecture notes

- Execution path: `HarnessProfile → ModelAdapter → AgentLoop → NeuroBenchEnvironment →
  ClinicalEpisode → ClinicalPolicyReward`
- The final turn of a policy run must submit the assessment; invalid model output is retried with a
  one-off correction inside the profile's `max_invalid_actions` budget and counted, never discarded
- Reward components: diagnosis, required/recommended coverage (partial credit per required argument
  element; the all-or-nothing count is reported as `required_action_coverage_exact`), tool accuracy (first match of a
  criterion only; re-ordering a resulted study is unjustified), safety, waste avoidance, sequence
  (orders two actions the agent actually took), stopping (unjustified actions after the required
  set), assessment, cost efficiency (relative to the policy's own required work-up) and completion
  token efficiency, both gated by diagnosis × required coverage. In the scalar, tool accuracy, safety,
  waste and sequence are weighted by required coverage (they are 1.0 when nothing is done), so a
  correct answer with no test earns 0.26. Since `clinical-policy-v3` (13 Nov 2026) every action that
  claims no criterion costs 0.03 (`UNJUSTIFIED_PENALTY`, reported as `unjustified_actions`): under v2
  GRPO learned to order everything (E1 seed 1: 5.8 useless tests per case, cost doubled).
  Contraindicated 0.10, harmful 0.35, hard-sequence 0.50 caps
- API `POST /api/v1/runs` executes one case synchronously through a checked profile and persists
  the episode under `data/episodes/`; the models route can spawn `serve_model.sh`
- vLLM serves one model at a time on the A100-40GB via `scripts/runtime/serve_model.sh`
  (Qwen: `qwen3_coder` tool parser; Gemma 4: `gemma4`; all with `--language-model-only`)

## Dataset review app

Separate FastAPI + Vite app for blind triple-review of the dataset. Gated by `X-Reviewer-Code`;
admin role unlocks aggregate endpoints under `/api/v1/admin/...`. Annotation storage is one file
per (reviewer, version, case). `review_api/services/policy_eligibility.py` implements the
approval rule (two independent all-dimension approvals, no unresolved errors, third reviewer on
disagreement); no route or script calls it yet (tested only, 8 Dec 2026). Tabs: Overview / Cases / Methodology / Admin.

Agent mode (`agent-platform/docs/review-agent-mode.md`): a second study in the same app, in which
a physician works a case as the agent does. A code with `sections: [agent_synthetic]` (and/or
`agent_mimic`) opens only that; `review_api/services/agent_mode/engine.py` replays the policy
loop with the physician's actions, so nothing agent-facing is re-implemented. Sets are in
`config/review/agent_mode_sets.yaml` (20 cases per section: synthetic one per condition, frozen in
`data/review/sets/agent-synthetic-2026-11-v2`, refreshed after case corrections with
`scripts/review/draw_agent_mode_set.py --refresh`; MIMIC 20 of the final 100, stratified by
condition), records in `data/review/agent-mode/` (gitignored). The
MIMIC section exists only when `REVIEW_AGENT_MIMIC_CASES_DIR` and `REVIEW_AGENT_MIMIC_LOG_DIR`
are set; both must be outside the repo tree. On the review VPS (decided 25 Nov 2026) they are
under `/home/neuroreview/mimic-agent-mode/`, filled by `deployment/hostinger/push-mimic-cases.sh`
(draws the 20 and copies only those; run from rockhopper or lxplus), and its records stay apart from the
synthetic ones.
