# NeuroAgent / NeuroBench

A correct diagnosis can hide a bad work-up: a model may name the right disease without the tests a neurologist would order, or after ordering many useless ones. This project measures the work-up, not only the answer, and trains a small open model to do it well.

- **NeuroBench** is the benchmark: neurology cases in which an agent orders tests one at a time and then gives its assessment. Each case has a policy written for that case: the tests it requires, the tests that are reasonable, and the ones that are useless or harmful. The policies are reviewed by physicians.
- **NeuroAgent** is the method: the same policy is the reward of reinforcement learning (GRPO). **NeuroAgent-9B** is Qwen3.5-9B trained this way. It is small enough for a hospital to run on its own hardware.

## What we want to show

1. **A correct diagnosis can hide an incomplete work-up.** Untrained models, small and large, often reach the right diagnosis without the tests the case requires.
2. **Rewarding the work-up teaches it without losing diagnoses.** NeuroAgent-9B orders more of the required tests, and more of its tests are ones the policy asks for. A model trained only on the right diagnosis and a low cost (the "outcome reward") keeps its diagnoses but saves money by leaving required tests out.
3. **Physicians agree with the policy score.** Neurologists who do not know which model they are reading rate the work-ups, and they also solve cases themselves.
4. **The gain carries over to real records.** 100 MIMIC-IV hospital admissions turned into cases, never used in training.
5. **The gain comes from the reward.** The same 9B model with the rules in its prompt, trained to imitate reference episodes, or run as a multi-agent panel does not match it.

Not claimed: clinical readiness, safety, superiority over physicians or frontier models, anything beyond neurology. The target journal is Nature Machine Intelligence.

## What is in the benchmark

- 600 synthetic cases across 20 neurological conditions. The split holds out whole conditions: 419 train, 60 validation, 119 test (four conditions never seen in training).
- 100 MIMIC-IV admissions as external validation on real records (credentialed data, not in this repository).
- 16 diagnostic tools (imaging, EEG, labs, CSF, cardiac tests, biopsy and others) answered from results prepared for each case. Every test has a price from Medicare reference rates.
- A score for each episode: correct diagnosis, required and recommended tests, useless and harmful orders, order of the tests, cost and tokens.
- Compared against NeuroAgent-9B: the untrained model, the outcome reward, rules in the prompt, imitation training, a multi-agent panel, two other small models (Granite 4.1 8B, Gemma 4 E4B) and larger untrained models up to 120B parameters.

## Results so far (provisional)

On the test split (119 cases × 3 seeds, 3 Dec 2026), the share of ordered tests that the policy justifies:

| Model | Justified orders | Correct diagnoses |
|---|---|---|
| NeuroAgent-9B | 38% | 96%, the highest of all models |
| Qwen3.5-9B untrained | 19% | |
| Outcome reward (two runs) | 14%, 13% | |
| Rules in the prompt / imitation / multi-agent panel | 20% / 32% / 32% | |
| Qwen3.8-27B / Gemma 4 31B / Granite 4.1 30B / Llama 3.3 70B, untrained | 44% / 34% / 27% / 27% | |

On the 100 MIMIC-IV admissions, NeuroAgent-9B gets 72.7% of the diagnoses right against 57.0% for the untrained model.

None of these numbers is reportable yet. The policies are still drafts until two physicians approve each one, NeuroAgent-9B seeds 2 and 3 are still training, and the physician studies have not been done. The numbers come from `results/` and are tracked in `docs/decisions.md`.

## Data and weights

To be decided.

## Repository layout

| Path | Content |
|---|---|
| `agent-platform/` | the harness, the reward, the run and review APIs, training code, model profiles and the tool catalogue |
| `packages/neuroagent-schemas/` | shared data models: cases, actions, episodes, policies |
| `data/neurobench/` | the 600 cases and the split |
| `data/review/` | physician review rounds |
| `dataset-generation/` | how the cases were written and checked; `mimic/` builds the MIMIC-IV cases |
| `results/` | the collected numbers of every run |
| `analyses/` | one folder per study, each with its code and findings |
| `paper/` | the manuscript and its figures |
| `docs/` | documentation; `docs/decisions.md` is the dated decision log |
| `web/`, `web-review/` | run dashboard and physician review app |
| `deployment/` | review app hosting and the live status page |

How to run the harness, the benchmark and the training: [agent-platform/docs/clinical-policy-harness.md](agent-platform/docs/clinical-policy-harness.md) and the [documentation index](docs/README.md).
