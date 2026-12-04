# MIMIC: NeuroAgent-9B against every baseline (aggregates only, 5 Dec 2026)

100 MIMIC-IV admissions (final set frozen 9 Nov, `eval_20261109/dataset`), RTX pod, 3 seeds per row, draft policies
(not reportable). Runs of 2 Dec (`inference_rtx_mimic_20261202.sh`: untrained, NeuroAgent-9B, outcome reward) and of
3-4 Dec (`mimic_baselines_rtx_20261203.sh`, `mimic_baselines_rest_rtx_20261203.sh`, `qwen35_27b_rtx_20261203.sh`).
Episodes stay in the EOS home workspace; only these means left it. Mean ± s.d. over the 3 seeds. Justified orders =
1 − useless tests / tests ordered, per seed. Rules and panel are a Qwen-only ablation (Andrea, 3 Dec); gpt-oss-120b
is missing (smoke test failed, 3 Dec). No significance tests yet.

| Model | Correct diagnoses | Justified orders | Required tests ordered | Useless tests per case | Tests per case | Cost per case ($) | Completed | Tokens per case | Policy score |
|---|---|---|---|---|---|---|---|---|---|
| NeuroAgent-9B (Qwen3.5-9B, policy reward 0.06) | 72.7% ±1.2 | 32.7% ±0.4 | 52.4% ±0.8 | 4.44 ±0.13 | 6.59 ±0.16 | 2,225 ±64 | 99.0% ±1.0 | 89k | 0.367 ±0.005 |
| Qwen3.5-9B untrained | 55.7% ±1.5 | 18.3% ±0.9 | 38.2% ±2.7 | 5.01 ±0.11 | 6.13 ±0.09 | 2,436 ±261 | 92.3% ±1.5 | 81k | 0.228 ±0.005 |
| Qwen3.5-9B, rules in the prompt | 61.3% ±4.2 | 17.5% ±1.7 | 42.1% ±2.7 | 6.06 ±0.29 | 7.34 ±0.29 | 2,925 ±68 | 96.3% ±1.5 | 99k | 0.234 ±0.021 |
| Qwen3.5-9B, multi-agent panel | 54.3% ±1.5 | 28.9% ±1.2 | 46.5% ±2.9 | 4.09 ±0.21 | 5.76 ±0.37 | 1,471 ±137 | 99.7% ±0.6 | 243k | 0.282 ±0.003 |
| Qwen3.5-9B, supervised fine-tuning (v3) | 67.3% ±2.5 | 50.9% ±0.8 | 76.3% ±1.2 | 3.30 ±0.07 | 6.71 ±0.08 | 1,534 ±49 | 99.3% ±0.6 | 97k | 0.541 ±0.004 |
| Qwen3.5-9B, no tests (story only) | 51.0% ±1.0 | 0.0% ±0.0 | 0.0% ±0.0 | 0.00 ±0.00 | 0.00 ±0.00 | 0 ±0 | 100.0% ±0.0 | 2k | 0.133 ±0.003 |
| Outcome reward, run 1 | 56.0% ±0.0 | 25.8% ±5.5 | 27.8% ±1.4 | 2.57 ±0.57 | 3.44 ±0.52 | 1,075 ±161 | 100.0% ±0.0 | 50k | 0.248 ±0.022 |
| Outcome reward, run 2 | 52.7% ±3.8 | 22.2% ±6.3 | 19.3% ±0.6 | 1.97 ±0.49 | 2.51 ±0.42 | 779 ±205 | 99.7% ±0.6 | 38k | 0.208 ±0.022 |
| Qwen3.5-27B untrained | 71.3% ±2.3 | 45.0% ±3.3 | 53.2% ±2.3 | 2.57 ±0.21 | 4.67 ±0.19 | 1,578 ±128 | 96.7% ±2.5 | 66k | 0.399 ±0.017 |
| Qwen3.5-27B, rules in the prompt | 72.0% ±6.1 | 43.6% ±1.2 | 59.6% ±0.2 | 3.17 ±0.16 | 5.61 ±0.17 | 1,787 ±98 | 89.0% ±3.0 | 79k | 0.402 ±0.024 |
| Qwen3.5-27B, multi-agent panel | 65.3% ±3.8 | 33.9% ±0.7 | 53.7% ±0.5 | 3.96 ±0.19 | 5.99 ±0.22 | 1,765 ±215 | 100.0% ±0.0 | 255k | 0.360 ±0.007 |
| Qwen3.8-27B untrained | 67.0% ±1.0 | 45.0% ±0.6 | 59.0% ±2.2 | 3.15 ±0.18 | 5.73 ±0.28 | 1,514 ±96 | 86.0% ±1.7 | 79k | 0.423 ±0.008 |
| Qwen3.8-27B, rules in the prompt | 68.7% ±6.8 | 41.5% ±2.3 | 62.5% ±0.8 | 3.87 ±0.29 | 6.61 ±0.24 | 1,661 ±107 | 88.0% ±1.7 | 93k | 0.428 ±0.020 |
| Qwen3.8-27B, multi-agent panel | 73.7% ±2.1 | 36.1% ±1.0 | 65.3% ±0.9 | 4.85 ±0.11 | 7.58 ±0.09 | 2,380 ±64 | 99.0% ±1.0 | 338k | 0.413 ±0.012 |
| Gemma 4 E4B untrained | 43.7% ±2.1 | 25.5% ±1.6 | 48.1% ±2.8 | 4.54 ±0.14 | 6.09 ±0.20 | 1,472 ±54 | 95.0% ±2.0 | 82k | 0.234 ±0.007 |
| Granite 4.1 8B untrained | 33.7% ±2.5 | 22.3% ±0.6 | 24.1% ±0.6 | 3.11 ±0.11 | 4.01 ±0.12 | 627 ±8 | 67.3% ±3.1 | 49k | 0.133 ±0.008 |
| Gemma 4 31B untrained | 65.0% ±1.0 | 27.4% ±0.5 | 62.8% ±1.6 | 5.59 ±0.08 | 7.70 ±0.07 | 2,707 ±68 | 100.0% ±0.0 | 104k | 0.351 ±0.009 |
| Granite 4.1 30B untrained | 51.0% ±2.6 | 40.5% ±0.6 | 29.0% ±0.2 | 0.83 ±0.03 | 1.39 ±0.03 | 394 ±8 | 100.0% ±0.0 | 25k | 0.268 ±0.008 |
| Llama 3.3 70B FP8 untrained | 33.7% ±4.2 | 38.1% ±1.4 | 37.8% ±1.1 | 2.01 ±0.08 | 3.24 ±0.09 | 1,126 ±202 | 99.7% ±0.6 | 49k | 0.223 ±0.015 |
