"""Is an SFT adapter really applied by the server? Loss of the reference actions, per served model.

Scores the supervised tokens of reference episodes (training cases) with the server's prompt
log-probabilities. An applied adapter lowers the loss far below the untrained model's; an ignored one
gives the same loss. Exits 1 when any of the adapters in --require is not below half the base loss.

    python sft_gate.py --base Qwen/Qwen3.5-9B --models v1 v2 v3 v3old --require v1 v2 v3
"""

from __future__ import annotations

import argparse
import json
import urllib.request

from transformers import AutoTokenizer

from neuroagent.model_registry import KEY_TO_MODEL
from neuroagent.training.train_sft import build_examples


def loss(model: str, examples: list[dict], url: str) -> float:
    total = count = 0.0
    for example in examples:
        ids = example["input_ids"]
        body = {"model": model, "prompt": ids, "max_tokens": 1, "temperature": 0, "prompt_logprobs": 0}
        request = urllib.request.Request(
            url + "/completions", json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=600) as response:
            logprobs = json.load(response)["choices"][0]["prompt_logprobs"]
        for token, supervised, entry in zip(ids, example["completion_mask"], logprobs, strict=True):
            if supervised and entry:
                total -= entry[str(token)]["logprob"]
                count += 1
    return total / count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True)
    parser.add_argument("--models", nargs="+", required=True)
    parser.add_argument("--require", nargs="+", required=True)
    parser.add_argument("--episodes", default="training_data/sft_reference_episodes.jsonl")
    parser.add_argument("--n", type=int, default=8)
    parser.add_argument("--url", default="http://localhost:8000/v1")
    args = parser.parse_args()
    tokenizer = AutoTokenizer.from_pretrained(KEY_TO_MODEL["qwen3.5-9b"]["hf_model_id"])
    examples = build_examples(
        "qwen3.5-9b", args.episodes, "data/neurobench/cases", tokenizer, allow_candidates=True
    )
    examples = examples[:: max(1, len(examples) // args.n)][: args.n]
    losses = {model: round(loss(model, examples, args.url), 4) for model in [args.base, *args.models]}
    print(json.dumps(losses))
    failed = [model for model in args.require if losses[model] > 0.5 * losses[args.base]]
    if failed:
        raise SystemExit(f"adapter not applied: {failed}")


if __name__ == "__main__":
    main()
