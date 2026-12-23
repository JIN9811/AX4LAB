# Agent evidence preservation

![Live artifact explorer](assets/screenshots/2026-12-22/live-artifacts.png)

*Live → Artifacts, 22 December 2026. Use the run, cycle and agent filters to narrow the list. **All files** includes unclassified material.*

## Check a specimen

1. Match the experiment ID, run, displayed cycle and specimen recorded in **Live** or [Replay](run_replay.md). A displayed first cycle corresponds to `loop_index=0`. Retain every attempt.
2. Follow the selected Design revision or request, generated STL, sliced artifact and printer job. For a supplied specimen, label its CAD as reference geometry.
3. Match transfer and scale evidence to the QM test number. In **Cycle results**, check the original CSV, units, planned window, baseline and full record. A matching screen alone is insufficient.
4. Read the model response and runtime request counters with [the tool evidence guide](gui.md#live-cards-and-tool-evidence). A tool start requires a corresponding outcome before it proves an effect.
5. In [Virtual Lab](gui.md#virtual-lab), check the source and any missing-data notice before comparing curves. Keep a next-design preview separate from completed tests.

## What is preserved

Every agent invocation owns an immutable run, zero-based loop, attempt, and
execution ID. The common archive retains inputs, outputs, decisions/handoffs,
tool events and referenced evidence. Read-only derived outputs are stored in
that same attempt's `preserved/` directory. Attribution is never inferred from the current UI
cycle or a BO iteration number.

| Owner | Evidence retained |
| --- | --- |
| Orchestrator | Contract, routing plan, decisions, handoffs, input and events |
| Design | All candidate records, constraints, evaluations, CAD/previews, design-space figure |
| Specimen | Mesh checks, STL, sliced artifact, print settings/results, mass and timing evidence |
| Vision | Raw/annotated images, ROI/detection results, decisions and signal evidence |
| Manipulation | Session identity, action log, measured/target values, tracking plots and summaries |
| Equipment | Workflow steps, screen evidence, method values, exported raw CSV and completion evidence |
| Analysis | Archived canonical CSV, FD/SS figures, metrics, normalization, quality and BO handoff |
| Knowledge | Retrieval scope, citations, immutable note revisions, receipts and knowledge report |
| BO | Saved LHS/GP visualization payload, PNG/SVG/CSV, observations, candidates and acquisition |
| Guardian | Gate decisions, incidents, recovery advice and supporting evidence |

Two files describe archive coverage:

- `evidence_index.json`: source hashes, retained components, generated files and known gaps.
- `artifact_coverage.json`: coverage by owner.

Running or interrupted invocations remain incomplete. Missing historical data
is not synthesized: a current `/tmp/latest` image cannot replace an old cycle's
missing image. New captures may snapshot the designated camera evidence
directories through the existing archive.

Plot export uses saved numbers only: no agent invocation, model fitting, metric
recalculation, verification retry or device action. It runs in one separate
background process. Failures cannot change the experiment result. Existing runs
can be inspected for backfill from `runtime/` using `../.venv/bin/python -m utils.artifact_preservation /absolute/path/to/runs/RUN_ID`. This maintenance action writes derived outputs into the specified run. Verify its path first.
Original manifests and results are not overwritten. Repeating backfill is
idempotent; a changed execution manifest triggers a new inspection.

The Live GUI artifact view defaults to all recorded cycles for the selected
agent. Users can still select a particular cycle, or All files for unclassified
legacy evidence. PNG/SVG plots remain ordinary downloadable files.
