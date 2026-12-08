# Training

The maintained training surface is intentionally small:

- `python -m neuroagent.training.data.export_episodes` turns completed benchmark episodes into `candidate_not_gold` records;
- `python -m neuroagent.training.train_sft` runs LoRA SFT over typed episodes, one prompt/completion example per model turn, rendered by the same transcript codec the harness uses at inference and with loss on the action only;
- `python -m neuroagent.training.train_grpo` runs GRPO with verifiable policy rewards on one GPU: the benchmark loop as the rollout, a colocated vLLM engine, one masked sequence per episode, DAPO loss with token-level importance-sampling correction; every rollout is persisted for audit. Checkpoints and adapters go only to `--weights-dir` on EOS; `--output` holds logs and rollouts.

`agent-platform/scripts/training/eval_checkpoints.sh WEIGHTS_DIR CASES_FILE OUTPUT` scores every `checkpoint-*` of a GRPO run (and the base model) on held-out cases, on a second GPU while the run trains; started again, it scores only the checkpoints that landed since. Checkpoint selection reads validation cases, never the test split, which `train_grpo`, `train_sft` and `export_episodes` refuse. Every benchmark and GRPO run writes `manifest.json` with content hashes of its cases, policies, scorer and tool configuration (`evaluation/manifest.py`).

Bootstrap episodes are candidates, not gold. The loader rejects `candidate_not_gold` unless `--allow-candidates` is explicit, and only completed episodes are accepted. Serve a trained adapter with `LORA_ADAPTER=<dir> LORA_NAME=<alias> serve_model.sh <model>` and evaluate it through a profile whose model plugin sets `served_model: <alias>`.

E1 (policy reward against outcome reward, decisions of 9 Nov 2026): `scripts/training/e1_rtx.sh` trains both arms of one seed side by side in the RTX pod (`SNAP=<code tarball on EOS> SEED=1`), on the condition split's 419 training cases. `eval_checkpoints.sh` scores each arm's checkpoints on `data/neurobench/splits/validation_cases.txt` on another GPU, and `scripts/training/select_checkpoint.py EVAL_DIR --reward policy|outcome` picks each arm's checkpoint by its own reward (outcome budget B = 5913 USD, frozen).

## Scripts in this folder

Most launchers are dated: each one ran a campaign on a given day, and its header comment gives the decision, the host and the exit marker it writes. Read the header before reusing one.

### Launchers

Training:

- `e1_rtx.sh`: E1, the policy arm and the outcome arm of one seed side by side on the RTX PRO 6000 (decisions of 9 Nov 2026).
- `e1_steps_20261130.sh`: E1 on the current cases: validation of seed 1, then the outcome arm seed 2 and the policy arm with 0.06 per unjustified action.
- `ed4_train_rtx_20261203.sh`: Extended Data Fig. 4, the policy reward on Gemma 4 E4B, Granite 4.1 8B and Qwen3.5-4B.
- `ed4_gemma_retry_rtx_20261205.sh`: the Gemma 4 E4B training of Extended Data Fig. 4 again, after the FlexAttention shared-memory fix.
- `grpo2_27b_htcondor.sh`: Qwen3.5-27B with the policy reward on the two H100 NVL of one HTCondor job, standard RL recipe of 8 Dec 2026.
- `grpo2_worker_htcondor.sh`: the vLLM rollout worker of the two-GPU GRPO run, on the HTCondor H100.
- `sft_tune_rtx.sh`: stronger SFT baseline, three adapters on the scripted perfect agent's episodes, evaluated on validation.

Evaluation:

- `e1_val_rtx.sh`: E1 validation on the RTX beside the policy arm; scores every adapter and picks each arm's checkpoint.
- `e1_val_20261201.sh`: validation of the step 2 models of `e1_steps_20261130.sh`.
- `ed4_val_rtx_20261206.sh`: Extended Data Fig. 4 after training: adapter gate, every checkpoint on validation, checkpoint choice.
- `baselines_rtx.sh`: Fig. 2 and Fig. 6 baselines on the test split (119 cases × 3 seeds).
- `big_models_rtx.sh`: Gemma 4 31B, Granite 4.1 30B and Llama 3.3 70B FP8 as untrained references (policy, rules, panel).
- `rerun_rtx.sh`: rerun of the two invalid baselines of 29 Nov 2026 (SFT adapters, Llama 3.3 70B).
- `inference_rtx_20261202.sh`: inference-only runs of 2 Dec 2026 on the test split, one Qwen3.5-9B server with four LoRA adapters.
- `inference_rtx_mimic_20261202.sh`: the same four models on the 100 MIMIC admissions.
- `mimic_baselines_rtx_20261203.sh`: every baseline on the 100 MIMIC admissions.
- `mimic_baselines_rest_rtx_20261203.sh`: the rest of those MIMIC baselines after the change of 3 Dec 2026.
- `free_order_test_rtx_20261203.sh`: the free-order ("no list") test on the test split for the untrained and the two trained Qwen3.5-9B.
- `gptoss_baselines_rtx_20261203.sh`: gpt-oss-120b as an untrained reference, standard set-up, test split and MIMIC.
- `qwen35_27b_rtx_20261203.sh`: Qwen3.5-27B, the main larger reference: untrained, rules, panel; test split and MIMIC.
- `new_refs_rtx_20261205.sh`: MedGemma 2 26B and Qwen4-35B-A3B as untrained references, standard set-up.
- `glm_gateway_20261206.sh`: GLM-5.3-Flash through the CERN AI gateway, from rockhopper (CPU only).
- `nocap_rerun_rtx_20261206.sh`: replays only the episodes the old USD 15,000 cost cap or a client timeout ended.
- `eval_thinking.sh`: thinking off against on for the untrained Qwen3.5-9B on validation cases (17 Nov 2026).

### Checks

- `lora_applied_check.py`: checks that a vLLM server applies a GRPO LoRA adapter as PEFT does.
- `sft_gate.py`: checks that a served SFT adapter lowers the loss of the reference actions below half the base's.
- `grpo2_lora_equivalence.py`: checks that the two-GPU rollout worker samples from the policy the trainer trains.
- `gptoss_diag.py`: diagnoses why gpt-oss-120b completes no episode, over three documented ways of serving it (diagnostic only).
- `gptoss_diag_rtx_20261206.sh`: runs `gptoss_diag.py` on the RTX on 20 validation cases.
- `bench_kernels.py`: times one GRPO training row under each optional kernel and measures its log-prob drift.
- `bench_kernels_htcondor.sh`: runs `bench_kernels.py` in an HTCondor GPU job, old stack against new.

### Helpers

- `eval_checkpoints.sh`: scores the LoRA checkpoints of a GRPO run on held-out cases, beside the training; validation cases only.
- `select_checkpoint.py`: picks a run's checkpoint on the validation cases by the arm's own reward (decision D7).
- `build_causal_conv1d.sh`: builds and caches the causal-conv1d wheel for a training venv, so Qwen3.5's short convolutions use the CUDA kernel.
- `qwen4_env_rtx_20261205.sh`: builds the separate vLLM (pinned nightly) that serves Qwen4-35B-A3B.
