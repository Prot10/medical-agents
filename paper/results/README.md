# Results

One place for every number the paper uses. Raw runs (episodes, rewards, logs) stay on EOS,
`/eos/project-d/diagbox/dvc/aprotani/medical-agents/runs/`, one folder per campaign.

| File | Content |
|---|---|
| `campaigns.yaml` | the campaigns, and the runs whose numbers must not be quoted, with the reason |
| `collect.py` | reads the `summary.json` files on EOS and writes the two tables |
| `runs.csv` | one row per campaign, label and seed; invalid runs included and marked |
| `summary.csv` | mean and s.d. over seeds, valid runs only |

After a run ends: add its campaign to `campaigns.yaml`, run `uv run python paper/results/collect.py`,
commit. Figures and tables read only these files; each still needs Andrea's approval. All policies are
drafts, so no number is reportable yet.
