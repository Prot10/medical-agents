# NeuroBench documentation

Start with the repository `README.md` and the executable contract in
`agent-platform/docs/clinical-policy-harness.md`.

## Current references

| Page | Purpose |
|---|---|
| `architecture.md` | Repository-level typed policy architecture |
| `decisions.md` | Decision log of the paper: one dated line per decision |
| `A100_VALIDATION_HANDOFF.md` | Step-by-step validation of the harness, serving and training on one A100 |
| `agent-platform/docs/clinical-policy-harness.md` | Runtime, profiles, reward, review and experiments |
| `agent-platform/docs/models.md` | Model panel, larger references and vLLM serving |
| `agent-platform/docs/web-api.md` | Run API endpoints: profiles, runs, models, cases, hospitals, episodes |
| `agent-platform/docs/review-agent-mode.md` | Review app, agent mode: physicians work a case as the agent does (codes, sections, storage, MIMIC) |
| `agent-platform/docs/tools.md` | Clinical tool contracts |
| `agent-platform/docs/hospital-rules.md` | Hospital policy configuration |
| `agent-platform/docs/patient-data.md` | Patient and case data handling |
| `benchmark/tool-contract.md` | Tool vocabulary and cost invariants |
| `benchmark/tool-review-2026-07.md` | Historical record of the July 2026 clinical review of the tool catalogue |
| `benchmark/mimic-neuro-methods.md` | How 100 MIMIC-IV admissions became executable neurology cases (Nov 2026) |
| `research/external-datasets-2026-10.md` | MIMIC-IV, MedLoCoMo, MedMemoryBench and CPRD as case sources (Oct 2026) |
| `research/clinician-involvement.md` | How many clinicians comparable papers used, of what kind and in which role (Nov 2026) |
| `research/literature-review-extended.md` | Literature review of tool-augmented LLM agents for clinical decision support (May 2026) |
| `training/grpo-recipe-audit.md` | Every setting of our GRPO recipe compared with published recipes (Dec 2026) |
| `agent-platform/scripts/training/README.md` | Training entry points and the index of the training and run scripts |

## Authoritative sources

- Case schema: `packages/neuroagent-schemas/`
- Dataset key and loader: `agent-platform/src/neuroagent/datasets.py`
- Profiles: `agent-platform/config/profiles/`
- Harness: `agent-platform/src/neuroagent/harness/`
- Reward: `agent-platform/src/neuroagent/evaluation/policy_reward.py`
- Costs and closed vocabularies: `agent-platform/config/tools/costs.yaml`
- Case validator: `dataset-generation/src/neurobench_gen/validate_case.py`
- Policy authoring: `dataset-generation/POLICY_AUTHORING_GUIDE.md`
- Model registry: `agent-platform/src/neuroagent/model_registry.py`
- Paper numbers: `results/` (see `results/README.md`); studies: `analyses/`

