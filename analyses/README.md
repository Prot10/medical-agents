# Analyses

One folder per study: the code, and a `README.md` with the method and the findings. Raw outputs go to
`outputs/paper/<study>/` (gitignored). The numbers of the training and evaluation runs are collected in
`results/`; the paper's figures and text are in `paper/`.

| Folder | Study |
|---|---|
| `case-diversity/` | how different the 20 conditions are (3 Nov 2026) |
| `catalogue-cue/` | whether the tool catalogue tells the model the diagnosis (4 Nov 2026) |
| `leakage-audit/` | train→test leakage (26 Oct 2026) |
| `free-order/` | free-order baseline: the agent names tests in its own words, a judge maps them to the catalogue |
| `mimic/` | evaluation on the MIMIC-IV neurology cases (reports of 2 and 5 Dec 2026) |
| `arm-comparison/` | per-arm comparison of runs (`arm_compare.py`) and diagnosis label counts |

## To do

- Test the base agent vs the fine-tuned agent on MIMIC neurology cases
- Test the base agent vs the fine-tuned agent on MIMIC cases with general conditions
- Test scaling: where does our fine-tuned model stand in skill compared with larger models that are not fine-tuned?
- Analyse each condition for significant differences and write a more clinical discussion, for example trying to understand whether a condition is less represented and also harder for physicians to diagnose
- Analyse how groups of conditions behave, acute vs chronic (on the synthetic cases; we also have them in MIMIC)
- Analyse a real deployment scenario (?)
- Show that the training works across model families, so not only Qwen but also Granite and Gemma, and smaller Qwen versions too, to see whether the effect holds at different scales
