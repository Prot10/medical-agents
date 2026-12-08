# The NeuroAgent paper

An Article for Nature Machine Intelligence. Its argument: a correct diagnosis can hide a bad work-up, so we score the work-up against a per-case policy reviewed by physicians, and we use the same policy as the reward to train a small open model. NeuroAgent-9B orders the tests physicians ask for, and few others, without losing diagnoses. A model trained only on the right diagnosis and a low cost keeps its diagnoses but leaves required tests out.

## Claims and the figure that carries each

| | Claim | Figure |
|---|---|---|
| C1 | A correct diagnosis can hide an incomplete work-up, in small and large untrained models | Fig. 2 |
| C2 | The policy reward teaches the required tests without losing diagnoses; the outcome reward keeps diagnoses and drops required tests | Fig. 3 |
| C3 | Neurologists, blind to the model, rate NeuroAgent-9B's work-ups highest and agree with the policy score | Fig. 4 |
| C4 | The gain carries over to 100 real MIMIC-IV admissions | Fig. 5 |
| C5 | The gain comes from the reward, not from rules in the prompt, imitation or a multi-agent panel | Fig. 6 |

Fig. 1 presents NeuroBench and one NeuroAgent-9B episode. Not claimed: clinical readiness, safety, superiority over physicians or frontier models, anything beyond neurology. Each claim also states what would refute it, in the abstract plan of the manuscript.

## Status

- Fig. 1 is approved (3 Dec 2026). Figs. 2–6 are drafts awaiting approval; several of their numbers are still placeholders ("xx").
- The manuscript is a plan: each section says what goes there and why, and prose replaces it section by section.
- No number is reportable yet: the policies are drafts until two physicians approve them, NeuroAgent-9B seeds 2 and 3 are training, and the two physician studies of Fig. 4 have not been done.

## What is here

| Path | Content |
|---|---|
| `manuscript/` | the LaTeX source, one file per section in `sections/` |
| `figures/` | Figs. 1–6 (`figN.pdf`, drawn by `figN_svg.py`), the headline draft, Extended Data drafts (`fig_ed_*`, `tab_ed_*`) |
| `nmi-notes.md` | what NMI and its reviewers ask, with sources (17 Nov 2026) |

Elsewhere: the numbers in `results/`, the studies behind them in `analyses/`, every decision with its date in `docs/decisions.md`.
