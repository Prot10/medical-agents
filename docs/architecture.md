# NeuroBench policy architecture

NeuroBench is a physician-reviewed simulated-patient dataset and executable clinical-policy
benchmark. The current implementation has one strict schema, one typed execution contract and one
reward path. It does not depend on a prescribed reasoning transcript.

## System boundary

```mermaid
flowchart LR
  Cases["600 schema-v2 cases"] --> Env["NeuroBenchEnvironment"]
  Profiles["Checked profiles"] --> Kernel["HarnessKernel"]
  Kernel --> Adapter["ModelAdapter"]
  Adapter --> Loop["Policy / Direct / Narrative / ReAct / Free-order / Rules / Panel loop"]
  Loop --> Env
  Env --> Episode["ClinicalEpisode"]
  Episode --> Reward["ClinicalPolicyReward"]
  Episode --> Training["SFT episodes / GRPO rollouts"]
  Reviews["Independent physician reviews"] --> Cases
```

The immutable runtime path is:

`HarnessProfile → ModelAdapter → AgentLoop → NeuroBenchEnvironment → ClinicalEpisode → ClinicalPolicyReward`.

Every agent output is either a typed tool call or a typed final assessment. The environment returns
typed observations. Episodes contain only observable actions, observations, costs and token usage;
hidden chain-of-thought is neither stored nor scored.

## Experimental matrix

The three panel models run five conditions each:

| Model | Policy | Direct | Narrative | ReAct | Free-order |
|---|---:|---:|---:|---:|---:|
| Qwen/Qwen3.5-9B | yes | yes | yes | yes | yes |
| ibm-granite/granite-4.1-8b | yes | yes | yes | yes | yes |
| google/gemma-4-E4B-it | yes | yes | yes | yes | yes |

Policy is the primary condition. Direct access is a diagnostic upper-bound ablation. Narrative gives
the presentation alone with no tools. ReAct changes the prompt policy but uses the same typed action
protocol, environment and scorer. Free-order replaces the catalogue with one free-text
`request_test` tool whose orders a translator maps onto the catalogue. All panel models call tools
natively.

Two more baselines reuse the policy loop: rules in the prompt (`loop.rules`, the case-independent
scoring rules in the system prompt) and a multi-agent panel (`loop.panel`, five roles discuss each
step, then the model takes one typed action; `harness/panel.py`). Larger untrained references
(listed in `agent-platform/docs/models.md`) run the policy loop and, for some, these two
baselines. The profile files in `agent-platform/config/profiles/` are the full matrix.

## Data and scoring

Each case defines set-valued acceptable actions, avoided actions, sequencing constraints, stopping
criteria and assessment requirements. This permits multiple clinically defensible workups without
authoring a single preferred trajectory.

The reward reports diagnosis, action coverage, tool accuracy, safety, waste avoidance, sequence,
stopping, assessment quality, monetary cost, token efficiency and invalid actions. Safety caps and
clinical-adequacy gates prevent cheap early stopping from receiving a strong score.

Synthetic policies start as drafts. Reportable evaluation requires two independent physicians to
approve all seven review dimensions, with a third adjudicator for disagreements.

## Interfaces

- Benchmark and training implementation: `agent-platform/src/neuroagent/`
- Profiles: `agent-platform/config/profiles/`
- Dataset contract: `packages/neuroagent-schemas/`
- Cases and split manifests: `data/neurobench/`
- Case authoring and validation: `dataset-generation/`
- Doctor review application: `web-review/`
- API: `/api/v1/profiles`, `/api/v1/runs`, `/api/v1/episodes`, `/api/v1/models`, `/api/v1/cases`,
  `/api/v1/hospitals` (`agent-platform/docs/web-api.md`)
- Detailed runtime specification: `agent-platform/docs/clinical-policy-harness.md`

Model serving accepts only the models registered in `model_registry.py`, through vLLM. An API
instance stops only the server process it started; it will not kill or replace an externally
managed vLLM process.
