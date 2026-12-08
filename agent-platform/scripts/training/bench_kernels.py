"""Time one GRPO training row (forward + backward, LoRA, gradient checkpointing) under each kernel configuration.

Andrea, 8 Dec 2026: every free speed-up on every GPU. This measures, on the GPU it runs on, what each optional kernel
buys for a row of the length our episodes have, and how far its log-probs move from the plain path, so a kernel is
switched on only when it is faster and numerically equivalent (bf16 noise).

    python agent-platform/scripts/training/bench_kernels.py --model qwen3.5-9b --config torch --out /tmp/bench
    python agent-platform/scripts/training/bench_kernels.py --model qwen3.5-9b --config liger --out /tmp/bench

Each configuration runs in its own process (Liger patches module classes at import). `torch` saves the reference
log-probs; the others report their max and mean absolute difference from it. Configurations:
  torch   the reference: fla delta-rule kernels, transformers' pure-torch short convolution, SDPA attention
  conv    + Dao-AILab causal_conv1d (must be installed)
  liger   conv + Liger RMSNorm, SwiGLU and RoPE (apply_liger_kernel_to_qwen3_5, fused cross-entropy off)
  fa3     conv + FlashAttention 3 from the kernels hub for the full-attention layers (Hopper only)
  all     conv + liger + fa3
Set FLA_TILELANG=1 (with nvcc on PATH) to measure fla's TileLang backend instead of its Triton kernels.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen3.5-9b")
    parser.add_argument("--config", choices=("torch", "conv", "liger", "fa3", "all"), default="torch")
    parser.add_argument("--prompt-tokens", type=int, default=10000)  # 27B smoke: prompts ~9-11k, episodes ~2.8k more
    parser.add_argument("--completion-tokens", type=int, default=2800)
    parser.add_argument("--supervised", type=int, default=1200)  # action tokens per episode (smoke: ~1.1-1.2k)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    import sys

    if args.config == "torch":
        sys.modules["causal_conv1d"] = None  # transformers then takes its pure-torch path
    import torch
    import transformers
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM

    from neuroagent.model_registry import KEY_TO_MODEL
    from neuroagent.training.prefix_packing import row_logps
    from neuroagent.training.train_grpo import LORA_RANK, LORA_TARGETS

    hf_id = KEY_TO_MODEL[args.model]["hf_model_id"]
    if args.config in ("liger", "all"):
        from liger_kernel.transformers import apply_liger_kernel_to_qwen3_5

        apply_liger_kernel_to_qwen3_5(rope=True, rms_norm=True, swiglu=True, cross_entropy=False, fused_linear_cross_entropy=False)
    attention = "kernels-community/flash-attn3" if args.config in ("fa3", "all") else "sdpa"
    model = AutoModelForCausalLM.from_pretrained(hf_id, dtype=torch.bfloat16, device_map="cuda", attn_implementation=attention)
    # The trainer's LoRA (train_grpo: r=16, alpha 32, dropout 0.05); dropout off here so repeats are comparable.
    model = get_peft_model(model, LoraConfig(r=LORA_RANK, lora_alpha=32, lora_dropout=0.0, target_modules=LORA_TARGETS, task_type="CAUSAL_LM"))
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})  # as TRL 1.19 GRPO
    model.enable_input_require_grads()
    model.train()

    generator = torch.Generator().manual_seed(0)
    vocab = model.get_base_model().config.get_text_config().vocab_size
    total = args.prompt_tokens + args.completion_tokens
    ids = torch.randint(1000, vocab - 1000, (total,), generator=generator).cuda()
    positions = torch.randperm(args.completion_tokens, generator=generator)[: args.supervised].sort().values
    keep = (args.prompt_tokens + positions - 1).cuda()
    targets = ids[args.prompt_tokens + positions.cuda()]
    att = torch.ones_like(ids)

    def step():
        logps, _ = row_logps(model, ids, att, keep, targets)
        (-logps.mean()).backward()
        return logps.detach()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    step()  # warm-up: kernel compilation and autotuning
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    seconds = []
    for _ in range(args.repeats):
        model.zero_grad(set_to_none=True)
        torch.cuda.synchronize()
        started = time.perf_counter()
        logps = step()
        torch.cuda.synchronize()
        seconds.append(time.perf_counter() - started)
    peak = torch.cuda.max_memory_allocated() / 2**30
    result = {
        "model": args.model, "config": args.config, "gpu": torch.cuda.get_device_name(0), "tokens": total,
        "seconds": seconds, "best_seconds": min(seconds), "peak_gib": round(peak, 2),
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__},
        "causal_conv1d": _importable("causal_conv1d"), "fla": _importable("fla"),
        "fla_tilelang": os.environ.get("FLA_TILELANG"),
    }
    reference = out / f"{args.model}-reference.pt"
    if args.config != "torch" and not _importable("causal_conv1d"):
        raise SystemExit("causal_conv1d is not installed; build it first (build_causal_conv1d.sh)")
    if args.config == "torch" and os.environ.get("FLA_TILELANG", "0") == "0":
        torch.save(logps.cpu(), reference)
    elif reference.exists():
        gap = (logps.cpu() - torch.load(reference)).abs()
        result.update(max_abs_logp_gap=gap.max().item(), mean_abs_logp_gap=gap.mean().item())
    if args.profile:
        from torch.profiler import ProfilerActivity, profile

        model.zero_grad(set_to_none=True)
        with profile(activities=[ProfilerActivity.CUDA]) as prof:
            step()
            torch.cuda.synchronize()
        table = prof.key_averages().table(sort_by="cuda_time_total", row_limit=25)
        (out / f"{args.model}-{args.config}-profile.txt").write_text(table)
    print(json.dumps(result))
    with open(out / "results.jsonl", "a") as handle:
        handle.write(json.dumps(result) + "\n")


def _importable(name: str) -> bool:
    import importlib.util
    import sys

    if name in sys.modules and sys.modules[name] is None:
        return False
    return importlib.util.find_spec(name) is not None


if __name__ == "__main__":
    main()
