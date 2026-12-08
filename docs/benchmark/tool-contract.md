# The tool contract

Every NeuroBench case describes an ideal workup as a list of tool calls. The agent executes
tool calls. `CostTracker` prices them and `evaluation/policy_reward.py` scores them. Those four
things only agree if they share one definition of what a tool is and what arguments it takes.

They did not, for a long time. This page is that definition, and how it is enforced.

## The single source of truth

`agent-platform/config/tools/costs.yaml` is the source of truth for the **closed vocabulary**
of the two catchall tools. A term cannot exist without a price:

```
costs.yaml  ──►  tools/vocabulary.py  ──►  tool schemas (enum)
                                      └─►  review_api/services/tool_io.py (review-app mirror)
                                      └─►  dataset-generation/TOOL_PARAMETER_VOCABULARY.md
```

`agent-platform/tests/test_tool_io_schemas.py` (each enum against the priced vocabulary, and
the review-app mirror against the tool schemas) fails if these ever disagree again.

## The 16 tools

The registry is `agent-platform/src/neuroagent/tools/tool_registry.py`. There are exactly 16
(`test_v4_tools.py::test_sixteen_tools_registered`).
`consult_medical_specialist` was removed in `64d4091` — a specialist referral is a real
clinical step, but no tool performs it, so it appears in a case as an action with
`tool_name: null`.

Six tools stand in for many studies each, selected by one discriminating parameter. Every
value is a priced row in `costs.yaml`, and `BaseTool.execute` checks each parameter against
**its own** vocabulary — the removed `validate_cases.py` once checked four of the six against
the specialized-test list, which reported legal values as illegal:

| Tool | Parameter | Values |
| --- | --- | --- |
| `order_advanced_imaging` | `modality` | 22 (`amyloid_PET`, `tau_PET`, `FDG_PET`, `perfusion_SPECT`, `amino_acid_PET`, `cardiac_FDG_PET`, `DaTscan`, `MIBG_scan`, `perfusion_MRI`, `CT_perfusion`, `cardiac_MRI`, `coronary_CTA`, `coronary_angiography`, `cerebral_angiography`, `MR_spectroscopy`, `MR_angiography`, `MR_venography`, `carotid_duplex`, `transcranial_doppler`, `functional_MRI`, `DTI_tractography`, `whole_body_FDG_PET`) |
| `order_specialized_test` | `test_type` | 25, plus `genetic_panel:<panel>` for 19 panels |
| `order_body_imaging` | `study` | 16 (`<region>_<modality>` over pelvis/abdomen, testis, chest, chest-abdomen-pelvis, mediastinum, spine, peripheral nerve, leg veins, temporal arteries) |
| `order_microbiology` | `specimen` | 10 |
| `obtain_tissue_diagnosis` | `procedure` | 5 (`resection`, `stereotactic_biopsy`, `open_biopsy`, `lymph_node_biopsy`, `temporal_artery_biopsy`), plus 21 molecular assays |
| `perform_clinical_assessment` | `assessment_type` | 7, and `timing` (`baseline`, `post_intervention`) |

`order_ct_scan` images the **head and neck only** and has no region parameter, so its
discriminators (`contrast`, `angiography`) cannot distinguish a head-and-neck CTA from a
thoracic one. Thoracic, abdominal and spinal CT belongs to `order_body_imaging`.

## What a case may write in `tool_parameters`

This section describes the v1 case shape. Schema-v2 cases state each criterion's arguments as
`ground_truth.action_criteria[].alternatives[].required_arguments`, validated against the tool
schemas by the perfect-agent check below.

`ground_truth.optimal_actions[].tool_parameters` (and the same field on `useless_tools` /
`harmful_tools`) is an **annotation of intent, not a complete tool call**. 87% of steps carry
no `clinical_context`, and that is fine — the field records *which* study the clinician
intends, not a payload to replay.

What it may contain:

1. **Schema parameters** of that tool. Enum-typed ones must carry a legal value.
2. **Descriptive annotations** — clinical intent the tool does not accept as an argument
   (`sequences`, `region`, `indication`, …). One canonical spelling each. `CostTracker` ignores
   them. (The per-tool allowlist, `ANNOTATION_KEYS`, went with `validate_cases.py`; see below.)

Anything else is an error.

### Fallback tiers

A legal order is answered from the first tier that has it: the case's pathway outputs (initial
and follow-up), the case's own off-pathway fallback (`fallback_tool_outputs`, authored per case),
and last the benchmark-level library `agent-platform/config/tools/fallback_library.yaml`: one
normal, non-contributory report per tool and parameter value, the same in every case, resolved
by the tool's discriminating parameter and assembled per requested analyte, CSF test or molecular
assay (`tools/fallback_library.py`). The library exists so that an off-pathway order never reveals
that it was off-pathway (the MockServer used to answer "no data available, consider whether this
test is appropriate" whenever a case lacked a fallback, in 104 of 105 tool × value combinations for
some cases). Library answers carry `from_fallback` and `library` on the observation. The library is
`status: draft` until physicians have reviewed it; `tests/test_fallback_library.py` proves every
legal order is answered in every case.

### Which stored report answers an order

The MockServer (`tools/mock_server.py`, with `tools/followup_matcher.py`) never answers one study
with another study's report. Where a stored report names its study with a vocabulary term (the
discriminator field: `specimen`, `modality`, `echo_type`, `eeg_type`, `test_type`, `procedure`,
`assessment_type`, `monitor_type`; region and modality for `order_body_imaging`), it answers only
an order for that study. This holds for initial outputs, follow-ups and, since the October 2026
review, the case's own `fallback_tool_outputs`: a case fallback written as an `amino_acid_PET`
report is not served for an `FDG_PET` order, which gets the library normal. A report that names
its study in prose, or not at all, is not adjudicated and answers any variant, so case authors
should write the term.

- Follow-ups that do not describe the study ordered are dropped *before* the trigger matcher
  chooses among siblings (SE-M05: the MRI follow-up won a tie against the ultrasound one and was
  then refused, leaving the ultrasound order to the library).
- The tool's own enum terms (`continuous_icu`, `lumbar_puncture`, `pelvis_abdomen_MRI`) route as
  study identities. A trigger token belonging to a term the call does not name never counts, so
  free text recalling another study of the same tool does not route to it; a term the call
  implies through the schema default counts only when the trigger names it whole; a term named
  explicitly counts unless the initial output already is that study.
- `analyze_eeg` is routed by `eeg_type` (24 Oct 2026), read with its schema default: an order
  without it is a routine EEG, so a routine order is not answered with a stored video-EEG or ICU
  recording. `video` and `continuous_icu` are one study for routing (`MockServer._SAME_STUDY`,
  prolonged video-EEG monitoring per the ACNS 2015 consensus). When the initial output is the
  study named, the first order gets it and a repeat order the follow-up of that study, so a
  trigger repeating the index term (`request_continuous_eeg_monitoring` behind a `continuous_icu`
  index) no longer captures the index order. Every stored EEG report and EEG case fallback names
  its `eeg_type` (`test_case_guards.py`); a fallback that cannot name one recording is null.
- `analyze_brain_mri.contrast` defaults to false: gadolinium is given on an indication. A report
  stating `contrast_used` answers only an order with that value (`MockServer._FLAG_DISCRIMINATOR`);
  `None`, the default, is not adjudicated. Only ALZ-EARLY-RS06 states it, because it is the one
  case storing both a non-contrast and a contrast MRI; elsewhere there is one stored MRI and no
  other study to route a mismatched order to. Library MRI reports set it from the order and drop
  their post-gadolinium sentences for a plain order.
- `order_cardiac_monitoring` routes by tier: hours to a week (telemetry, Holter), weeks (event
  monitors), months (loop recorder). A stored recording answers an order of its own tier or a
  longer one, never a shorter one: a Holter order is not answered by a 30-day monitor or a loop
  recorder, whose paroxysmal AF the short recording might miss. The tier is read from
  `duration_hours`, else from `monitor_type`. `device_interrogation` answers, and is answered by,
  only its own type.
- Two tools have a second routed parameter, read with its schema default
  (`MockServer._SECONDARY_DISCRIMINATOR`, 24 Oct 2026): `perform_clinical_assessment.timing`
  (`baseline` unless stated) and `analyze_csf.source` (`lumbar_puncture` unless stated). A stored
  report whose field names a term answers only an order of that term, and an order that leaves the
  parameter out names the default: the NPH baseline gait order is not answered by the stored
  post-tap reassessment, and a tap test is not answered by NPH-P08's lumbar drainage. An empty
  field is not adjudicated.
- A plain re-order follow-up escalates past the initial output only on a repeat order of the same
  study (same routed parameters, defaults resolved). A first order of one study after another
  study of the same tool is not a repeat (NPH R5).
- An `interpret_labs` order receives only the stored panels that answer the assays it names
  (24 Oct 2026, `tools/lab_matching.py`): a panel answers an assay when its name is the assay or
  one of its rows is a component the library reports for it (`CBC` is WBC, haemoglobin,
  platelets...); urinalysis, blood gas, BAL and protein electrophoresis answer by name only.
  Interpretation sentences and summary lines that name only dropped tests are dropped with them.
  An ordered assay no stored panel answers gets the case fallback's panel, else the library
  normal, or a "not available" sentence in a recorded case; it never gets the first-line labs
  again. A criterion therefore sees only the panels its own order names: its
  `expected_evidence` should not cite a result of a panel the order does not name.
- One `interpret_labs` order naming assays stored in different payloads receives each of them:
  the served payload, plus the panels of the initial output or of the follow-up whose trigger
  names that assay alone, for every ordered assay the served payload does not name in its panel
  names and row tests (`MockServer._merge_lab_order`; MG-P04, SE-P05, SE-M08, FTD-M05). A repeat
  measurement of an assay the served payload already carries is not merged.

A library normal answers a study the case does not store, and for an alternative study on the
case's own pathway it can contradict the case (a normal FDG-PET where the case stores an abnormal
amyloid PET). A criterion alternative should therefore be a study the case stores; the monitoring
tiers above are the one place where the MockServer bridges the gap itself.

### Recorded cases: "not available"

A case with `provenance: record` (a real admission, e.g. MIMIC-IV) holds the results of what
the clinicians ordered and nothing else. It may not carry `fallback_tool_outputs` (the schema
refuses it), and the library tier is skipped: an order with no recorded result fails with
`Not available: <tool> (<parameter>=<value>) was not performed during this recorded encounter`,
flagged `unavailable` on the observation. A normal library report would invent the patient's
data. The price is that the agent learns the study was not done, which a synthetic case hides on
purpose; that is a property of real records, and analyses of recorded cases should say so. The
order is still placed and billed. `search_medical_literature` and `check_drug_interactions` read
no patient data and are answered by the library as in any case.

### Vocabulary packs

`costs.yaml` has a `packs:` block below `tools:`. A pack adds rows to the vocabularies above and
may not re-price a term under any spelling (`vocabulary.merge_packs` raises). The case's
`domain` picks the packs its catalogue advertises (`vocabulary.DOMAIN_PACKS`): a `neurology`
case (every NeuroBench case) sees `tools:` alone, so its catalogue is unchanged by any pack; a
`general_medicine` case also sees the `general_medicine` pack (abdominal and limb X-ray,
endoscopy, pleural, synovial and bronchoalveolar microbiology, percutaneous and endoscopic biopsy,
lipase, ...). A tool declares which schema properties are vocabularies (`BaseTool.vocabulary`)
and what to tell the agent about each pack's terms (`BaseTool.pack_notes`). The cost registry
prices every pack. The review app's mirror covers the NeuroBench catalogue only. The pack's
rates are provisional (see the comment in `costs.yaml`): verify them before a cost result on
general-medicine cases is reported. `tests/test_general_medicine_harness.py` pins all of this.

### Execution-time validation

The catalogue the agent sees is the contract. `BaseTool.execute` validates every call against
the tool's advertised JSON schema before the MockServer or the cost registry sees it: a value
outside a closed enum, a missing required field or a wrong type is answered with a failed
observation naming the problem (`order_body_imaging: study='carotid_duplex' is not in the tool's
vocabulary`), flagged `rejected`, costs nothing (the order was never placed), and is never served a
substitute result. A legal order the case has no output for is a placed order: it fails with the
MockServer's message and is billed. Assay lists (lab panels,
CSF special tests, molecular assays) accept any spelling that normalises to an advertised member,
because the score and the bill already read them that way. Genetic panels are ordinary enum
members (`genetic_panel:<panel>`, one per priced panel). The cost registry therefore has no
fallback rates: an unpriced value that reaches it is a configuration error.

### `analyze_csf` is a trap worth knowing

`costs.yaml` prices the LP procedure together with cell count, protein and glucose inside
`analyze_csf.base`, and bills each entry of `special_tests` separately. Put the always-done
panel in the `basic` annotation and only billable assays in `special_tests`. Merging them
charges the basics a second time.

`source` says where the fluid was drawn: `lumbar_puncture` (the default), `shunt_tap`,
`external_ventricular_drain` or `lumbar_drain` (extended lumbar drainage, NPH-P08). It is an enum
from the `analyze_csf.sources` block, priced at 0 like the MRI protocols except `lumbar_drain`,
which adds the catheter procedure (CPT 62272) to `base`. A criterion names it only when the sample
is not a lumbar puncture (shunt tap, EVD, lumbar drain). A stored CSF report carries `source` only
when it is not a lumbar puncture, and the MockServer then serves it only for that source.

## Useless and harmful tools are parameter-scoped

A case may require `order_advanced_imaging{modality: FDG_PET}` and, in the same breath, mark
`{modality: MR_spectroscopy}` wasteful. One tool name, two different studies.

So `useless_tools` / `harmful_tools` match on `(tool_name, tool_parameters)`:

- an entry **with** parameters matches only calls that carry them
- an entry **without** parameters is a wildcard over the whole tool

Matching on the name alone charged a *perfect* agent with a useless call in 103 of 600 cases.

## The invariants, and how they are checked

`validate_cases.py`, `check_perfect_agent.py` and `test_case_tool_contract.py` were removed with
the clinical-policy harness (`d1246ff3`, 1 Sep 2026). Their checks live on in (4 Nov 2026):

```bash
# 1. the ground truth is attainable             -> 600/600 cases pass
uv run python agent-platform/scripts/validation/perfect_agent.py --all

# 2. the gates that keep it that way (schemas, vocabulary, mirror, serving, catalogue prose)
uv run pytest agent-platform/tests packages/neuroagent-schemas/tests -q
```

The perfect-agent check is the one that matters. For each case it performs every required and
recommended criterion with the criterion's own arguments, in an order that satisfies the
sequence constraints, submits the accepted diagnosis, and fails when a call is rejected by the
schema, is answered by a fallback instead of the case's own data, or the score falls short of
1.0 on any process component.

If that fails, the case is **unreachable**: no model can attain its ceiling, and every score
reported against it is measured against an impossible target. Before the migration this held
for only 355 of 600 cases.

## Catalogue prose: what a study measures, never what it is for

The policy loop advertises the same catalogue in every case, so a description is read in all 600
episodes before the first call. A description says what a study measures — method, specimen,
what the report contains — and the operational differences between neighbouring studies (the
cerebral and the whole-body FDG PET are different acquisitions; `order_ct_scan` images the head
and neck only). It never says which disease a study is for, and it gives no clinical advice on
when to order it: that knowledge is what the benchmark measures.

Until 4 Nov 2026 the prose had been written against the 20 conditions (the tap test of NPH, the
teratoma of anti-NMDAR encephalitis, the glioma molecular algorithm, the functional disorder,
syncope). With the model forced to answer on its first turn, removing the prose changed the
diagnosis rate of the NPH, glioma and FND cases (`analyses/catalogue-cue/catalogue_cue.py`,
`analyses/catalogue-cue/README.md`). The descriptions were rewritten to the rule above, in the tool
classes and identically in the review-app mirror (`review_api/services/tool_io.py`).
`tests/test_catalogue_prose.py` fails if a description names a benchmark condition or one of its
defining associations; enum members quoted in the prose are not prose and are skipped.
`dataset-generation/TOOL_PARAMETER_VOCABULARY.md` is for policy authors, not the agent, and keeps
its "typical use" column.

The vocabulary is a separate question. A term is a member of the differential, not a hint, only
if the differentials around it are orderable as well: the antibody-mediated encephalitides other
than anti-NMDAR, inclusion body myositis, neurosyphilis, Lyme neuroborreliosis, Susac syndrome, thyroid eye disease and
pituitary apoplexy got their terms on 4 Nov 2026 (`costs.yaml`, with the fallback library).

## Repairing cases

The v1 repair scripts (`migrate_cases.py`, which applied deterministic repairs, and
`check_sweep_guard.py`, which verified no case regressed) are no longer in the repository. A case
repair is now checked by the perfect-agent check and the pytest gates above, and by the corpus
guards in `agent-platform/tests/test_case_guards.py`.

## History

- `64d4091` removed `consult_medical_specialist` but not its 263 references in the cases.
- `c44993b` deleted the three validators that would have caught the drift.
- The tool schemas exposed 6 of 11 modalities and 9 of 19 test types, so ground-truth values
  that were legal in `costs.yaml` were unorderable by the agent.
- `CostTracker` read `imaging_type` while every case wrote `modality`, so it silently fell
  back to a default rate and mispriced the optimal workup in **293 of 600 cases** (mean
  |Δ| $2,046, max $5,750).

Any evaluation result produced before that migration is not comparable with one produced
after it.
