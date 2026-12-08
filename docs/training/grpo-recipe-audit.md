# GRPO recipe audit against published recipes (8 Dec 2026)

Every setting of the GRPO recipe used for NeuroAgent-9B (E1, seeds 1-3) and for Qwen3.5-27B (HTCondor job 4826559),
compared with the published recipes. Our values were read from `train_grpo.py` (GRPOConfig at lines 918-970, LoRA at 77-90),
`e1_rtx.sh`, `grpo2_27b_htcondor.sh`, `model_registry.py`, and the installed TRL 1.17.1 / transformers 5.19 defaults in the
E1 venv. The reference values were read from the papers and the released scripts (copies in `/tmp/rlsrc/` on the Mac,
8 Dec 2026). "ns" = not stated.

## Summary

Three settings differ from every reference read; the rest matches at least one primary source.

1. **Rollout sampling at the model card's chat settings** (temperature 0.7, top-p 0.8, top-k 20, presence penalty 1.5).
   No RL recipe read samples rollouts this way: all use temperature 1.0, top-p 1.0, no top-k, no penalty (verl, TRL,
   DAPO, Dr. GRPO, Search-R1 paper, RAGEN, ToolRL, GiGPO, SkyRL, MedAction-RL, DiagAgent code; DeepSeek-R1 uses 1.0, then
   0.7 in its second stage). Qwen's 0.7/0.8/20/1.5 are its *evaluation* settings for non-thinking mode (Qwen3 report §4.6).
   It also biases the importance-sampling correction: our vLLM engines return `processed_logprobs`, normalised over the
   top-p/top-k nucleus and after the presence penalty, while the trainer scores the full vocabulary at temperature 0.7
   with no penalty and no sampling mask (TRL replays the mask only when top_p/top_k are set in GRPOConfig, which we do not
   do because our own `rollout_func` samples; `grpo_trainer.py:1153-1167`). TRL 1.19 forbids `repetition_penalty != 1`
   with the IS correction on for this reason; a presence penalty is the same kind of logit processor. Measured effect:
   the mean per-token sampler/trainer logp gap in training is 0.14-0.21 (27B and 9B logs), against a numerical floor of
   0.009-0.011 measured with no processing (two-GPU equivalence check, 7 Dec). Mean IS ratio 0.94-0.96.
2. **Batch of 2 prompts x 8 generations = 16 episodes per step.** Smallest reference: RAGEN-2 8 x 16 = 128 and GiGPO
   16 x 8 = 128; MedAction-RL 24 x 8 = 192, SkyRL-MemAgent 32 x 8 = 256, SkyRL-SWE 64 x 8 = 512, Dr. GRPO and Lite PPO
   128 x 8, DeepSeek-R1 32 x 16, DAPO 512 x 16, Search-R1 and ToolRL 512 prompts. Ours is 8x below the smallest. Total
   episodes over the run: ours 500 x 16 = 8,000; GiGPO about 19,000, MedAction-RL about 46,000, RAGEN-2 about 51,000.
   Origin: the trainer's default since September 2026 (f406d799), sized for one GPU; the November screen tested only
   4 prompts at equal episodes (half the updates), which lost on validation. No source in the literature.
3. **Learning rate 2e-5 for LoRA.** The rule from "LoRA Without Regret" (Thinking Machines, Sep 2025) is 10x the full
   fine-tuning rate; full fine-tuning GRPO uses 1e-6 everywhere read (DAPO, Dr. GRPO, Lite PPO, TRL, verl, Search-R1,
   ToolRL, ReTool, GiGPO, SkyRL, DiagAgent, MedAction-RL; DeepSeek-R1 3e-6), so 1e-5. LoRA values in use: TRL docs 1e-5,
   PEFT-for-RLVR (2512.23165) 1e-5, Structure Over Scale (2611.27148) 1e-5, Tinker cookbook 1e-5, verl 72B 3e-5,
   SkyRL-MemAgent 4e-5. So 2e-5 is inside the range but has no recorded source: the November screen ran every arm at the
   trainer default 1e-5, and E1 (b9ed6d53, 9 Nov) set 2e-5 with no reason written. With a batch 8x smaller, each update
   is also noisier.

## Full table

| Setting | Ours | Reference | Verdict |
|---|---|---|---|
| Prompts per step | 2 | 8-512 (see summary) | **Drift** |
| Generations per prompt | 8 | 4-16; 64 in DeepSeekMath | OK (Dr. GRPO, Lite PPO, GiGPO, SkyRL, MedAction-RL) |
| Updates per rollout batch | 1 (num_iterations 1, one optimizer step) | 1 in DeepSeekMath, TRL, SkyRL-SWE; 4-16 elsewhere | OK (on-policy) |
| Learning rate (LoRA) | 2e-5 | 1e-5 by the 10x rule; 1e-5 to 4e-5 in use | **Unsourced** (screen used 1e-5) |
| Schedule, warmup | constant, 5 steps | constant; warmup 0-20 steps | OK (DAPO, verl, Dr. GRPO) |
| Optimizer | AdamW fused, (0.9, 0.999), wd 0 | same in TRL; wd 0.01-0.1 in verl/DAPO | OK (TRL default) |
| Gradient clipping | 1.0 | 1.0 | OK |
| KL coefficient | 0 | 0 in DAPO, Dr. GRPO, Lite PPO, TRL, ReTool, SkyRL; 0.001 in several agent papers | OK |
| Clip epsilon | 0.2 / 0.28, inert with one update | 0.2 / 0.28 (DAPO) | OK; clipping never acts |
| Loss aggregation | token-level (TRL "dapo") | token-mean in almost all | OK |
| Advantage | group mean, batch std (`scale_rewards="batch"`) | Lite PPO's recommendation; group std in most | OK (Lite PPO) |
| Rollout temperature / top-p / top-k / penalty | 0.7 / 0.8 / 20 / presence 1.5 | 1.0 / 1.0 / none / none | **Drift** |
| IS correction | token-level truncated, cap 3 | TRL default sequence-level mask, cap 3; truncated IS (Yao et al. 2025) | OK as a method, but its ratios are biased by the sampling row |
| Logit precision of the sampler | vLLM bf16 | MiniMax-M1 moves the LM head to FP32; Qi et al. 2025 FP16 | Not changed; floor measured at 0.01 |
| Max turns / tokens per turn / context | 12 / 4096 / 32,768 | DiagAgent 12 turns, 8192; MedAction-RL 8 turns | OK (task-specific) |
| Environment tokens in the loss | masked (env_mask) | masked in all agent papers | OK |
| Steps | 500 (about 2.4 passes over 419 cases) | 150-500 steps, with 8-60x more episodes per step | Follows from the batch |
| Dynamic sampling / overlong filter | none | DAPO only | OK (TRL lacks dynamic sampling) |
| Entropy bonus | 0 | 0 | OK |
| LoRA rank / alpha / dropout / targets | 16 / 32 / 0.05 / all decoder linears | ranks 1-64 equal to full FT for RL (LoRA Without Regret; collapse only at r >= 128 in 2611.27148); alpha 32 standard; dropout 0 (TRL, verl, Thinking Machines) or 0.05 (Tina, 2512.23165); all linear layers | OK. verl advises rank >= 32 (128 for 32B) from its own runs: a minority view to note for the 27B |
| Thinking | off | off by our own test (17 Nov) | OK (project decision) |

## Closest published set-up

MedAction-RL (arXiv 2605.07305v2, App. D, Table 9): Qwen3.5-27B, clinical test ordering, multi-turn, full fine-tuning on
8 H200: 24 prompts x 8, mini-batch 12, lr 1e-6, KL 0.001 low-variance, clip 0.2 with dual-clip 3, token-mean, group std,
temperature 1.0, 8 turns, tool output cut to 256 tokens, 3 epochs with early stop. No code released. To be read in full for
the paper's related work.

## Not decided

What to change, and whether to restart the running jobs, is Andrea's decision. Until then the running jobs keep the recipe
above.
