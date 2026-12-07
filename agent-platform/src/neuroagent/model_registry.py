"""The fixed model panel used by benchmark and training profiles.

The three under-10B models are the panel the paper trains and compares; Qwen3.8-27B is the larger
untrained reference of Fig. 6 (25 Nov 2026), evaluated only, never trained. Gemma 4 31B, Granite 4.1
30B and Llama 3.3 70B (FP8) are larger untrained references from other families (Andrea, 26 Nov
2026): the two larger siblings of the panel models, and an older, much larger model.

``request_defaults`` are sent with every chat request for that model: the sampling settings each
model card recommends, plus the thinking switch. Qwen3.5 and Gemma 4 think by default; with
thinking on, Qwen3.5-9B spent its whole 4096-token budget without emitting a tool call under
``tool_choice=required`` and emitted several calls at once under ``auto`` (measured 2026-09-02 on
vLLM 0.23), so both run with thinking disabled and the ReAct profile is the only rationale
condition. Granite 4.1 has no thinking switch and its card no sampling advice; it runs greedy
(checked against every card on 2 Dec 2026, see each entry).
Qwen3.5-4B is a smaller sibling trained for Extended Data Fig. 4 (Andrea, 3 Dec 2026).
Qwen3.5-27B is the main larger reference since 3 Dec 2026 (Andrea): the same generation, architecture, template
and tool-call syntax as Qwen3.5-9B, so only the size changes. Qwen3.8-27B stays as a same-size, newer-generation row.
MedGemma 2 26B (A4B MoE, Google, 3 Dec 2026) and Qwen4-35B-A3B (FP8, Qwen, 4 Dec 2026) are two more untrained
references (Andrea, 5 Dec 2026): standard set-up only, thinking off.
gpt-oss-120b (OpenAI, Aug 2025, still the latest gpt-oss on 3 Dec 2026) is one more larger untrained
reference (Andrea, 3 Dec 2026). Its reasoning cannot be switched off; it runs at the lowest effort,
"low", the closest to the thinking-off panel (Andrea, 3 Dec 2026).
Runs are replicated over seeds (`benchmark --seed`).
"""

from __future__ import annotations

VLLM_BASE_URL = "http://localhost:8000/v1"

AVAILABLE_MODELS: list[dict] = [
    {
        "key": "qwen3.5-9b",
        "name": "Qwen3.5-9B",
        "hf_model_id": "Qwen/Qwen3.5-9B",
        "description": "General open model; native structured tool calling.",
        "size_gb": 19.0,
        "expected_load_seconds": 300,
        # Model card, instruct (non-thinking) mode for general tasks.
        "request_defaults": {
            "temperature": 0.7,
            "top_p": 0.8,
            "top_k": 20,
            "presence_penalty": 1.5,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        # Model card, thinking mode for general tasks. Used only by `benchmark --thinking-tokens`
        # (17 Nov 2026: re-testing thinking now that longer traces are affordable); the server
        # then needs REASONING_PARSER=qwen3 so the trace stays out of the parsed tool call.
        "thinking_request_defaults": {
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 20,
            "presence_penalty": 1.5,
            "chat_template_kwargs": {"enable_thinking": True},
        },
        # Prefix cache on, MTP off: re-prefilling the transcript every turn is what costs, and MTP
        # adds no throughput with the cache on. On vLLM 0.23 the two together moved logprobs well
        # past the batching noise floor (2 Nov 2026); 0.32 does not, vllm#53912 is still open.
        "engine_kwargs": {"enable_prefix_caching": True},
    },
    {
        "key": "qwen3.5-4b",
        "name": "Qwen3.5-4B",
        "hf_model_id": "Qwen/Qwen3.5-4B",
        "description": "Smaller Qwen3.5 (Extended Data Fig. 4: training on other models, 3 Dec 2026).",
        "size_gb": 9.0,
        "expected_load_seconds": 240,
        # Model card (checked 3 Dec 2026), instruct (non-thinking) mode for general tasks: the same
        # settings as Qwen3.5-9B.
        "request_defaults": {
            "temperature": 0.7,
            "top_p": 0.8,
            "top_k": 20,
            "presence_penalty": 1.5,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        "engine_kwargs": {"enable_prefix_caching": True},
    },
    {
        "key": "qwen3.5-27b",
        "name": "Qwen3.5-27B",
        "hf_model_id": "Qwen/Qwen3.5-27B",
        "description": "Larger Qwen3.5 (dense), the main larger reference (3 Dec 2026); evaluated untrained only.",
        "size_gb": 54.0,
        "expected_load_seconds": 600,
        # Model card, instruct (non-thinking) mode: the same settings as Qwen3.5-9B.
        "request_defaults": {
            "temperature": 0.7,
            "top_p": 0.8,
            "top_k": 20,
            "presence_penalty": 1.5,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        "engine_kwargs": {"enable_prefix_caching": True},
    },
    {
        "key": "qwen3.8-27b",
        "name": "Qwen3.8-27B",
        "hf_model_id": "Qwen/Qwen3.8-27B",
        "description": "Larger Qwen of the same family (Fig. 6 reference); evaluated untrained only.",
        "size_gb": 54.0,
        "expected_load_seconds": 600,
        # Model card, instruct (non-thinking) mode: the same settings as Qwen3.5-9B.
        "request_defaults": {
            "temperature": 0.7,
            "top_p": 0.8,
            "top_k": 20,
            "presence_penalty": 1.5,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        "engine_kwargs": {"enable_prefix_caching": True},
    },
    {
        "key": "granite-4.1-8b",
        "name": "Granite 4.1 8B",
        "hf_model_id": "ibm-granite/granite-4.1-8b",
        "description": "IBM dense 8B instruct model; native tool calling, Apache-2.0.",
        "size_gb": 17.0,
        "expected_load_seconds": 300,
        # Model card (2 Dec 2026): no sampling advice; its example calls generate() with no sampling
        # arguments and generation_config.json sets none, which is greedy decoding in transformers.
        # Unsloth's Granite 4.1 guide gives temperature 0.0, top_p 1.0, top_k 0.
        "request_defaults": {"temperature": 0.0},
    },
    {
        "key": "gemma-4-e4b",
        "name": "Gemma 4 E4B",
        "hf_model_id": "google/gemma-4-E4B-it",
        "description": "General open model; native structured tool calling.",
        "size_gb": 15.0,
        "expected_load_seconds": 300,
        # Model card: standardized sampling for all use cases.
        "request_defaults": {
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 64,
            "chat_template_kwargs": {"enable_thinking": False},
        },
    },
    {
        "key": "gemma-4-31b",
        "name": "Gemma 4 31B",
        "hf_model_id": "google/gemma-4-31B-it",
        "description": "Larger Gemma 4 (dense); untrained reference, evaluated only.",
        "size_gb": 63.0,
        "expected_load_seconds": 600,
        # Model card: the same standardized sampling as Gemma 4 E4B.
        "request_defaults": {
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 64,
            "chat_template_kwargs": {"enable_thinking": False},
        },
    },
    {
        "key": "granite-4.1-30b",
        "name": "Granite 4.1 30B",
        "hf_model_id": "ibm-granite/granite-4.1-30b",
        "description": "Larger Granite 4.1 (dense, bf16); untrained reference, evaluated only.",
        "size_gb": 58.0,
        "expected_load_seconds": 600,
        # Same evidence as Granite 4.1 8B (model card, generation_config.json, Unsloth): greedy.
        "request_defaults": {"temperature": 0.0},
    },
    {
        "key": "llama-3.3-70b",
        "name": "Llama 3.3 70B (FP8)",
        "hf_model_id": "RedHatAI/Llama-3.3-70B-Instruct-FP8-dynamic",
        "description": "Older (Dec 2024), much larger model of another family; FP8 so it fits the RTX "
        "PRO 6000. Untrained reference, evaluated only.",
        "size_gb": 71.0,
        "expected_load_seconds": 900,
        # generation_config.json (0.6 / 0.9), the same defaults as Meta's reference generate() in
        # meta-llama/llama-models; the Llama 3.3 model card itself gives no sampling advice.
        "request_defaults": {"temperature": 0.6, "top_p": 0.9},
    },
    {
        "key": "gpt-oss-120b",
        "name": "gpt-oss-120b",
        "hf_model_id": "openai/gpt-oss-120b",
        "description": "OpenAI open-weight mixture of experts (117B total, 5.1B active, MXFP4); "
        "untrained reference, evaluated only.",
        "size_gb": 65.0,
        "expected_load_seconds": 900,
        # Model card / openai/gpt-oss README: temperature 1.0, top_p 1.0. Reasoning effort is a
        # request field (low / medium / high, card default medium); "low" by Andrea's choice.
        "request_defaults": {"temperature": 1.0, "top_p": 1.0, "reasoning_effort": "low"},
        # It writes the final assessment as JSON text instead of calling submit_assessment (diagnosis of 6 Dec:
        # 0 of 60 episodes completed); that text is taken as its assessment (Andrea, 7 Dec 2026).
        "text_assessment": True,
        # It often gives a differential's confidence as a word ("low"); that value is dropped and the hypothesis kept
        # (Andrea, 7 Dec 2026; the field is optional and unscored). Smoke of 7 Dec: 1 of 2 episodes failed on it.
        "drop_word_confidence": True,
    },
    {
        "key": "medgemma-2-26b",
        "name": "MedGemma 2 26B",
        "hf_model_id": "google/medgemma-2-26B-A4B-it",
        "description": "Medical Gemma 4 mixture of experts (25.2B total, 3.8B active, bf16; gated, HAI-DEF terms); "
        "untrained reference, evaluated only.",
        "size_gb": 52.0,
        "expected_load_seconds": 600,
        # Model card: Gemma 4 default sampling; thinking off by default in the chat template.
        "request_defaults": {
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 64,
            "chat_template_kwargs": {"enable_thinking": False},
        },
    },
    {
        "key": "qwen4-35b",
        "name": "Qwen4-35B-A3B (FP8)",
        "hf_model_id": "Qwen/Qwen4-35B-A3B-FP8",
        "description": "Qwen4 mixture of experts (35B total, 3B active, plus n-gram embeddings); official FP8, the "
        "default variant of vLLM's recipe (BF16 needs 88 GB of the RTX's 96). Untrained reference, evaluated only.",
        "size_gb": 60.0,
        "expected_load_seconds": 900,
        # Model card, non-thinking mode; thinking is on by default (reasoning_effort "high") and "off" turns it off.
        "request_defaults": {
            "temperature": 0.7,
            "top_p": 0.8,
            "top_k": 20,
            "min_p": 0.0,
            "presence_penalty": 1.5,
            "chat_template_kwargs": {"reasoning_effort": "off"},
        },
    },
    {
        "key": "glm-5.3-flash",
        "name": "GLM-5.3-Flash (INT4, CERN AI gateway)",
        "hf_model_id": "zai-org/GLM-5.3-Flash",
        "description": "Z.ai mixture of experts (320B total, 18B active), served INT4 on CERN machines by the CERN AI "
        "gateway as glm-5.3-flash-int4 (profiles set served_model, base_url, key_file). Untrained reference, "
        "evaluated only; not served by serve_model.sh.",
        "size_gb": 0.0,
        "expected_load_seconds": 0,
        # docs.z.ai GLM-5.3-Flash guide: temperature 1, top_p 0.95 (no top_k stated). The card allows no thinking-off
        # mode; on the gateway enable_thinking=false turns it off (probe 6 Dec 2026). Off by Andrea's choice (6 Dec
        # 2026), as for every other reference; the difference from the card is reported in the methods.
        "request_defaults": {
            "temperature": 1.0,
            "top_p": 0.95,
            "chat_template_kwargs": {"enable_thinking": False},
        },
    },
]

HF_TO_KEY = {model["hf_model_id"]: model["key"] for model in AVAILABLE_MODELS}
KEY_TO_MODEL = {model["key"]: model for model in AVAILABLE_MODELS}
KEY_TO_HF = {model["key"]: model["hf_model_id"] for model in AVAILABLE_MODELS}
