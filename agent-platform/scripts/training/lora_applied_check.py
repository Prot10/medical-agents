"""Check that a vLLM server really applies a GRPO LoRA adapter (Extended Data Fig. 4, 6 Dec 2026).

The SFT runs of 25 Nov were scored with an adapter vLLM never applied (layer-name mismatch), so every
served adapter is now checked before it is scored. The reference is the training stack itself: the base
model loaded by TRL's ``create_model_from_path`` (what ``train_grpo`` loads), the adapter put in with
PEFT; every adapter tensor must land on a module. On one fixed chat (a validation case's first prompt and
a fixed reply) the per-token log-prob shift checkpoint - base is computed by PEFT and by the server
(``prompt_logprobs`` on the same token ids, base and adapter by served name). Passes when the server's
shift is as large as PEFT's (ratio of mean absolute shifts >= 0.5) and follows it token by token
(Pearson r >= 0.8). bf16 kernels differ, so the two shifts are not expected to be equal.

Usage: python lora_applied_check.py --model KEY --adapter DIR --served-name NAME [--port 8000] [--json OUT]
Run on a free GPU before the server starts (``--reference-only`` writes PEFT's shift to --json), then
with the server up (``--reference`` that file). Exit 0 pass, 1 fail.
"""

from __future__ import annotations

import argparse
import json
import sys

import requests


def chat_ids(tokenizer, case_id: str) -> list[int]:
    from neuroagent.datasets import DATASETS, DEFAULT_DATASET_VERSION, load_dataset  # noqa: PLC0415
    from neuroagent.harness.context import transcript  # noqa: PLC0415
    from neuroagent_schemas import ClinicalEpisode  # noqa: PLC0415

    _, cases = load_dataset(DATASETS[DEFAULT_DATASET_VERSION].path)
    messages = transcript(cases[case_id], ClinicalEpisode())
    reply = "The presentation needs a focused work-up before a diagnosis; I will start with brain imaging."
    messages = [*messages, {"role": "assistant", "content": reply}]
    ids = tokenizer.apply_chat_template(messages, tokenize=True)
    return list(ids["input_ids"] if hasattr(ids, "keys") else ids)


def reference(model_key: str, adapter: str, case_id: str) -> dict:
    import torch  # noqa: PLC0415
    from peft import LoraConfig, get_peft_model  # noqa: PLC0415
    from peft.utils import load_peft_weights, set_peft_model_state_dict  # noqa: PLC0415
    from transformers import AutoTokenizer  # noqa: PLC0415
    from trl.trainer.utils import create_model_from_path  # noqa: PLC0415

    from neuroagent.model_registry import KEY_TO_MODEL  # noqa: PLC0415

    hf_id = KEY_TO_MODEL[model_key]["hf_model_id"]
    tokenizer = AutoTokenizer.from_pretrained(hf_id)
    ids = chat_ids(tokenizer, case_id)
    model = create_model_from_path(hf_id, dtype="bfloat16", device_map="cuda").eval()
    x = torch.tensor([ids], device="cuda")

    def logprobs(m) -> list[float]:
        with torch.no_grad():
            logits = m(input_ids=x).logits[0, :-1].float()
        return torch.log_softmax(logits, -1).gather(1, x[0, 1:, None])[:, 0].tolist()

    base = logprobs(model)
    config = LoraConfig.from_pretrained(adapter)
    peft_model = get_peft_model(model, config)
    weights = load_peft_weights(adapter)
    result = set_peft_model_state_dict(peft_model, weights)
    unexpected = [k for k in result.unexpected_keys if "lora_" in k]
    missing = [k for k in result.missing_keys if "lora_" in k]
    tuned = logprobs(peft_model.eval())
    return {"ids": ids, "base": base, "tuned": tuned, "adapter_tensors": len(weights),
            "unexpected": unexpected[:5], "n_unexpected": len(unexpected), "n_missing": len(missing)}


def served(port: int, name: str, ids: list[int]) -> list[float]:
    r = requests.post(f"http://127.0.0.1:{port}/v1/completions", timeout=300, json={
        "model": name, "prompt": ids, "max_tokens": 1, "temperature": 0, "prompt_logprobs": 0})
    r.raise_for_status()
    rows = r.json()["choices"][0]["prompt_logprobs"]
    return [rows[i][str(ids[i])]["logprob"] for i in range(1, len(ids))]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True)
    p.add_argument("--adapter", required=True)
    p.add_argument("--served-name", default="")
    p.add_argument("--case", default="")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--reference-only", action="store_true")
    p.add_argument("--reference", default="")
    p.add_argument("--json", default="")
    a = p.parse_args()
    if a.reference:
        ref = json.load(open(a.reference))
    else:
        case = a.case
        if not case:
            from neuroagent.datasets import DATASETS, DEFAULT_DATASET_VERSION, split_case_ids  # noqa: PLC0415
            case = split_case_ids(DATASETS[DEFAULT_DATASET_VERSION].path, "validation")[0]
        ref = reference(a.model, a.adapter, case)
        print(f"adapter tensors {ref['adapter_tensors']}, not placed {ref['n_unexpected']}, missing {ref['n_missing']}")
    if a.reference_only:
        json.dump(ref, open(a.json, "w"))
        return 1 if ref["n_unexpected"] or ref["n_missing"] else 0
    import numpy as np  # noqa: PLC0415

    d_ref = np.array(ref["tuned"]) - np.array(ref["base"])
    d_srv = np.array(served(a.port, a.served_name, ref["ids"])) - np.array(served(a.port, base_name(a.port), ref["ids"]))
    ratio = float(np.abs(d_srv).mean() / max(np.abs(d_ref).mean(), 1e-9))
    r = float(np.corrcoef(d_ref, d_srv)[0, 1]) if d_srv.std() > 0 else 0.0
    ok = not ref["n_unexpected"] and not ref["n_missing"] and ratio >= 0.5 and r >= 0.8
    out = {"tokens": len(d_ref), "peft_mean_abs_shift": float(np.abs(d_ref).mean()),
           "served_mean_abs_shift": float(np.abs(d_srv).mean()), "ratio": ratio, "pearson_r": r, "pass": ok}
    print(json.dumps(out))
    if a.json:
        json.dump(out, open(a.json, "w"))
    return 0 if ok else 1


def base_name(port: int) -> str:
    """The base model's served name: the one model entry without a parent (LoRA modules list theirs)."""
    data = requests.get(f"http://127.0.0.1:{port}/v1/models", timeout=30).json()["data"]
    return next(m["id"] for m in data if not m.get("parent"))


if __name__ == "__main__":
    sys.exit(main())
