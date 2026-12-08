# Model panel

The paper trains and compares three open models below 10B parameters, all with native tool
calling:

| Key | Hugging Face id | Notes |
|---|---|---|
| `qwen3.5-9b` | `Qwen/Qwen3.5-9B` | hybrid gated-delta-net/attention; thinking disabled per request; vLLM `qwen3_coder` parser |
| `granite-4.1-8b` | `ibm-granite/granite-4.1-8b` | dense; Apache-2.0; no thinking switch, greedy; vLLM `granite4` parser |
| `gemma-4-e4b` | `google/gemma-4-E4B-it` | gated on Hugging Face; thinking disabled per request; vLLM `gemma4` parser |

The registry holds more models. All are untrained references, evaluated only, except Qwen3.5-4B,
which is trained for Extended Data Fig. 4:

| Key | Hugging Face id | Role | vLLM tool parser |
|---|---|---|---|
| `qwen3.5-4b` | `Qwen/Qwen3.5-4B` | smaller sibling of Qwen3.5-9B | `qwen3_coder` |
| `qwen3.5-27b` | `Qwen/Qwen3.5-27B` | main larger reference (same generation, only the size changes) | `qwen3_coder` |
| `qwen3.8-27b` | `Qwen/Qwen3.8-27B` | newer-generation reference of the same size | `qwen3_coder` |
| `gemma-4-31b` | `google/gemma-4-31B-it` | larger Gemma 4 | `gemma4` |
| `granite-4.1-30b` | `ibm-granite/granite-4.1-30b` | larger Granite 4.1 | `granite4` |
| `llama-3.3-70b` | `RedHatAI/Llama-3.3-70B-Instruct-FP8-dynamic` | older, much larger model of another family (FP8) | `llama3_json` |
| `gpt-oss-120b` | `openai/gpt-oss-120b` | reasoning effort "low" (it cannot be switched off) | `openai` |
| `medgemma-2-26b` | `google/medgemma-2-26B-A4B-it` | medical Gemma 4 mixture of experts; gated | `gemma4` |
| `qwen4-35b` | `Qwen/Qwen4-35B-A3B-FP8` | Qwen4 mixture of experts (FP8); needs a vLLM built after the Qwen4 merge | `qwen4` |
| `glm-5.3-flash` | `zai-org/GLM-5.3-Flash` | served by the CERN AI gateway (`glm-5.3-flash-int4`), not by `serve_model.sh` | gateway |

The models above 10B need the RTX PRO 6000; they do not fit an A100-40GB (`serve_model.sh`
header).

`model_registry.py` is the single source for model ids and per-request defaults
(sampling and the thinking switch, from each model card). Profiles do not override them;
replication is by `--seed`. `serve_model.sh` serves every registry key except `glm-5.3-flash`.

The profiles in `agent-platform/config/profiles` pair a model with a loop. The three panel models
run the policy, direct, narrative, ReAct-prompt and free-order loops. Every reference runs the
policy loop. Qwen3.5-9B and some references also run the rules-in-prompt and multi-agent panel
baselines (`loop.rules`, `loop.panel`). List the directory for the current set.

Panel serving on one A100-40GB (vLLM 0.23, bf16, 32k context, prefix caching; measured 2026-09-02 on the
real prompt shape of ~8k input tokens, 128 output tokens):

| Model | load (RAM-staged) | weights | KV cache | 1 stream | 8 concurrent | 16 concurrent |
|---|---:|---:|---:|---:|---:|---:|
| Qwen3.5-9B | 137 s | 16.8 GiB | 489k tokens | 60 tok/s, TPOT 14 ms | 365 tok/s | 448 tok/s |
| Qwen3.5-9B + MTP spec. decoding | 137 s | 17.3 GiB | 425k tokens | 80 tok/s, TPOT 8.5 ms | 417 tok/s | 502 tok/s |
| Gemma 4 E4B | 3 s | 14.3 GiB | 854k tokens | 73 tok/s, TPOT 12 ms | 427 tok/s | 786 tok/s |
| Granite 4.1 8B | 3 s | 15.7 GiB | 124k tokens | 56 tok/s, TPOT 16 ms | 317 tok/s | 574 tok/s |

SGLang 0.5.9 was measured on the same Qwen3.5-9B workload and was slower at every concurrency
(44 vs 60 tok/s single-stream, 277 vs 448 tok/s at 16), so vLLM is the engine.

Since 2 Nov 2026 the stack is vLLM 0.32 and Qwen3.5-9B runs with prefix cache on and MTP off. On
0.23 the pair moved its log-probabilities past the batching noise floor (|Δlogp| max 6.86 vs 0.21,
top-1 agreement 299/320 vs 312/320 on teacher-forced prefixes), and that was the serving default
until then, so earlier Qwen benchmark numbers are not reportable. On 0.32 the pair is inside the
floor, but MTP adds no throughput with the cache on and vllm#53912 is still open. Throughput for
this workload is the transcript's prefill: 320 requests take 123 s with no cache on 0.23, 15 s
then 10 s on 0.32. The table above predates this.

```bash
HF_HOME=/dev/shm/hf agent-platform/scripts/runtime/serve_model.sh qwen3.5-9b
```

Model weights live on EOS (`/eos/project-d/diagbox/dvc/aprotani/models/hf`), a cache shared by
Andrea's projects (local-cloud-agents uses it too); the old path
`dvc/NeuroAgent/models/base/huggingface` is a symlink to it since 22 Oct 2026. Stage a copy in
`/dev/shm/hf` before serving or training.
