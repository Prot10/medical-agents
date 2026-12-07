"""Does the two-GPU worker sample from the policy the trainer trains? (7 Dec 2026)

The one-GPU GRPO run merged the LoRA adapter into the colocated vLLM engine's weights before each
rollout; the two-GPU worker (remote_rollout) instead applies it as a LoRA inside vLLM. A 2-step smoke
cannot tell the two apart: after one step the adapter is still near zero. This check uses a trained
adapter (or, for a model with none, a random non-zero one) and real episode sequences, and computes the
log-probability of every model-written token four ways:

  peft         the trainer: TRL's model loader + PEFT adapter, bf16 (what train_grpo optimizes)
  peft_base    the same without the adapter
  vllm_lora    the worker: vLLM with the adapter as a LoRA (remote_rollout.engine_kwargs + LoRARequest)
  vllm_merged  the one-GPU run: vLLM on the base weights with the adapter merged in
  vllm_base    vLLM without the adapter

Raw log-probs (prompt_logprobs, no sampling processing) throughout, so the four are comparable. The
question is whether |vllm_lora - peft| is as small as |vllm_merged - peft| (the gap the one-GPU runs
lived with, covered by the IS correction), while the adapter's own effect |peft - peft_base| is much
larger than either; and whether every adapter tensor reached a module on both sides.

Phases run in separate processes (each vLLM engine frees the card when its process ends):
  python grpo2_lora_equivalence.py peft   --model K --adapter DIR --sequences RESULTS... --work W
  python grpo2_lora_equivalence.py lora   --model K --work W
  python grpo2_lora_equivalence.py merged --model K --work W      (needs the merged copy from `peft`)
  python grpo2_lora_equivalence.py report --work W
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path


def load_sequences(paths: list[str], tokenizer, limit: int, max_tokens: int) -> list[dict]:
    """Real turns from rollout results: the prompt as rendered for the sampler plus the action it sampled."""
    rows = []
    for path in paths:
        result = json.loads(gzip.decompress(Path(path).read_bytes()))
        for episode in result.get("episodes", []):
            for record in episode["records"]:
                prompt = tokenizer(record["prompt_text"], add_special_tokens=False)["input_ids"]
                completion = tokenizer(record["raw_text"], add_special_tokens=False)["input_ids"]
                if completion and len(prompt) + len(completion) <= max_tokens:
                    rows.append({"ids": prompt + completion, "n_prompt": len(prompt)})
    # A spread of turns: every k-th, so long late turns and short first turns are both in.
    step = max(1, len(rows) // limit)
    return rows[::step][:limit]


def phase_peft(args) -> None:
    import torch
    from peft import LoraConfig, get_peft_model
    from peft.utils import load_peft_weights, set_peft_model_state_dict
    from transformers import AutoTokenizer
    from trl.trainer.utils import create_model_from_path

    from neuroagent.model_registry import KEY_TO_MODEL
    from neuroagent.training.train_grpo import LORA_RANK, LORA_TARGETS

    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    hf_id = KEY_TO_MODEL[args.model]["hf_model_id"]
    tokenizer = AutoTokenizer.from_pretrained(hf_id)
    sequences = load_sequences(args.sequences, tokenizer, args.limit, args.max_tokens)
    model = create_model_from_path(hf_id, dtype="bfloat16", device_map="cuda").eval()

    def completion_logprobs(m) -> list[list[float]]:
        out = []
        for seq in sequences:
            x = torch.tensor([seq["ids"]], device="cuda")
            keep = len(seq["ids"]) - seq["n_prompt"] + 1  # logits only where the completion is predicted
            with torch.no_grad():
                logits = m(input_ids=x, logits_to_keep=keep).logits[0, :-1].float()
            out.append(torch.log_softmax(logits, -1).gather(1, x[0, seq["n_prompt"]:, None])[:, 0].tolist())
        return out

    base = completion_logprobs(model)
    adapter = Path(args.adapter) if args.adapter else work / "random_adapter"
    if args.adapter:
        config = LoraConfig.from_pretrained(str(adapter))
        peft_model = get_peft_model(model, config)
        weights = load_peft_weights(str(adapter))
        result = set_peft_model_state_dict(peft_model, weights)
        unexpected = list(result.unexpected_keys)
        if unexpected:
            sys.exit(f"adapter tensors that reached no module: {unexpected[:5]} ... ({len(unexpected)})")
        n_tensors = len(weights)
    else:
        # No trained adapter for this model: B ~ N(0, scale) so the adapter moves the logits (B = 0 is a no-op).
        config = LoraConfig(r=LORA_RANK, lora_alpha=32, target_modules=LORA_TARGETS, task_type="CAUSAL_LM")
        peft_model = get_peft_model(model, config)
        torch.manual_seed(0)
        for name, param in peft_model.named_parameters():
            if "lora_B" in name:
                torch.nn.init.normal_(param, std=args.random_scale)
        peft_model.save_pretrained(str(adapter))
        n_tensors = sum(1 for name, _ in peft_model.named_parameters() if "lora_" in name)
    peft = completion_logprobs(peft_model)
    targeted = sorted({name.split(".lora_")[0] for name, _ in peft_model.named_parameters() if "lora_A" in name})
    (work / "peft.json").write_text(json.dumps({
        "model": args.model, "adapter": str(adapter), "adapter_tensors": n_tensors, "modules": len(targeted),
        "sequences": sequences, "peft": peft, "peft_base": base,
    }))
    if not args.skip_merged:
        merged = peft_model.merge_and_unload()
        merged.save_pretrained(str(work / "merged"))
        tokenizer.save_pretrained(str(work / "merged"))
        # The checkpoint's other files (processor, generation config) so vLLM sees the same model type.
        import shutil

        from huggingface_hub import snapshot_download

        snapshot = Path(snapshot_download(hf_id, local_files_only=True))
        for extra in snapshot.glob("*.json"):
            # Never the base's weight index: it names the base's shards, not the files save_pretrained wrote.
            if extra.name.endswith(".index.json"):
                continue
            if not (work / "merged" / extra.name).exists():
                shutil.copy(extra, work / "merged" / extra.name)
    print(f"peft: {len(sequences)} sequences, {sum(len(p) for p in peft)} tokens, {n_tensors} adapter tensors on {len(targeted)} modules")


def vllm_logprobs(llm, sequences, lora_request=None) -> list[list[float]]:
    from vllm import SamplingParams
    from vllm.inputs import TokensPrompt

    params = SamplingParams(max_tokens=1, prompt_logprobs=0, temperature=1.0)
    outputs = llm.generate([TokensPrompt(prompt_token_ids=s["ids"]) for s in sequences], params, lora_request=lora_request)
    result = []
    for seq, output in zip(sequences, outputs):
        entries = output.prompt_logprobs  # one per prompt token, None for the first
        result.append([entries[i][tok].logprob for i, tok in enumerate(seq["ids"]) if i >= seq["n_prompt"]])
    return result


def phase_vllm(args, merged: bool) -> None:
    from transformers import AutoConfig
    from vllm import LLM
    from vllm.lora.request import LoRARequest

    from neuroagent.model_registry import KEY_TO_MODEL
    from neuroagent.training.remote_rollout import engine_kwargs
    from neuroagent.training.train_grpo import LORA_RANK

    work = Path(args.work)
    ref = json.loads((work / "peft.json").read_text())
    entry = KEY_TO_MODEL[args.model]
    multimodal = getattr(AutoConfig.from_pretrained(entry["hf_model_id"]), "vision_config", None) is not None
    spec = {"model_key": args.model, "max_model_len": 32768, "concurrent_episodes": 16, "lora_rank": LORA_RANK}
    kwargs = engine_kwargs(spec, gpu_memory_utilization=args.gpu_memory_utilization, multimodal=multimodal)
    # prompt_logprobs need the whole prompt computed: no prefix cache, as for a fresh request.
    kwargs["enable_prefix_caching"] = False
    if merged:
        kwargs.update(model=str(work / "merged"), enable_lora=False)
        kwargs.pop("max_lora_rank"), kwargs.pop("max_loras")
        llm = LLM(**kwargs, tokenizer=entry["hf_model_id"])
        out = {"vllm_merged": vllm_logprobs(llm, ref["sequences"])}
    else:
        llm = LLM(**kwargs)
        out = {
            "vllm_base": vllm_logprobs(llm, ref["sequences"]),
            "vllm_lora": vllm_logprobs(llm, ref["sequences"], LoRARequest("probe", 1, ref["adapter"])),
        }
    (work / ("merged.json" if merged else "lora.json")).write_text(json.dumps(out))
    print("done", list(out))


def phase_report(args) -> None:
    import numpy as np

    work = Path(args.work)
    data = json.loads((work / "peft.json").read_text())
    for name in ("lora.json", "merged.json"):
        if (work / name).exists():
            data.update(json.loads((work / name).read_text()))
    flat = {k: np.concatenate([np.asarray(x) for x in data[k]]) for k in
            ("peft", "peft_base", "vllm_lora", "vllm_base", "vllm_merged") if k in data}

    def gap(a, b):
        d = np.abs(flat[a] - flat[b])
        return {"mean": float(d.mean()), "p99": float(np.quantile(d, 0.99)), "max": float(d.max())}

    pairs = [("vllm_lora", "peft"), ("vllm_merged", "peft"), ("vllm_lora", "vllm_merged"), ("vllm_base", "peft_base"),
             ("peft", "peft_base"), ("vllm_lora", "vllm_base")]
    report = {"model": data["model"], "adapter": data["adapter"], "adapter_tensors": data["adapter_tensors"],
              "modules": data["modules"], "sequences": len(data["sequences"]), "tokens": int(flat["peft"].size),
              "gaps": {f"{a} vs {b}": gap(a, b) for a, b in pairs if a in flat and b in flat}}
    shift_peft = flat["peft"] - flat["peft_base"]
    shift_vllm = flat["vllm_lora"] - flat["vllm_base"]
    report["adapter_shift_pearson_r"] = float(np.corrcoef(shift_peft, shift_vllm)[0, 1])
    report["adapter_shift_ratio"] = float(np.abs(shift_vllm).mean() / max(np.abs(shift_peft).mean(), 1e-12))
    (work / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=["peft", "lora", "merged", "report"])
    parser.add_argument("--model")
    parser.add_argument("--adapter", help="a trained adapter; without it a random one (peft phase)")
    parser.add_argument("--random-scale", type=float, default=1e-3)
    parser.add_argument("--sequences", nargs="*", default=[], help="rollout results (*.json.gz) from a mailbox")
    parser.add_argument("--limit", type=int, default=48)
    parser.add_argument("--max-tokens", type=int, default=12000)
    parser.add_argument("--skip-merged", action="store_true")
    parser.add_argument("--gpu-memory-utilization", type=float, default=0.5)
    parser.add_argument("--work", required=True)
    args = parser.parse_args()
    {"peft": phase_peft, "lora": lambda a: phase_vllm(a, False), "merged": lambda a: phase_vllm(a, True),
     "report": phase_report}[args.phase](args)


if __name__ == "__main__":
    main()
