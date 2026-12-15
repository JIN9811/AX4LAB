# Measured-mass workcell pipeline implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run a reviewed series across eligible printers with a single shared physical test path and asynchronous, measured-mass feedback.

**Architecture:** Extend the existing ORC handoff, LangGraph stage receipts and SQLite claim store. Interleave design and print submission, observe jobs independently, then restore one specimen at a time for the shared tail. Never spawn a second hardware executor.

**Tech Stack:** Python, SQLite, FastAPI, vanilla JS, pytest and Node.

**Spec:** [Approved workcell pipeline](../specs/2026-12-15-workcell-pipeline-design.md)

## Global Constraints

- Work in main. Paths below are relative to runtime. Use the existing 3DP adapter, serial owner, RS saved tasks, QM100T trial, Guardian, module and approval contracts.
- No hardware, service restart, remote push, permission or configuration changes in verification. Use temporary roots and fake transports.
- Do not convert the existing offline replay into a dispatcher. Do not use display state for admission.
- Never let Test/Replay authorize Live. Legacy packages keep serial dispatch. Physical scale routes require actual net mass in serial and concurrent operation.

## Review Focus

- A scale reconnect or expired tare cannot validate a later specimen.
- Two different camera/station pairs must not be filtered by the active editor's selection.
- A lost acknowledgement or restart cannot authorize a second physical start.
- Completion order B, A must not relabel A, mix their results or exhaust the budget early.
- A successful test cannot release an occupied fixture; a stopped experiment cannot refill.

### Task 1: Capture and consume net mass

- [x] Add tests/unit/test_transfer_mass.py: for the same task and specimen, 14.5 g loaded minus 2 g tare → 12.5 g and 25 J → 2 J/g even if the slicer reports 20 g. Reject wrong session, expired or reused frames, wrong job, ambiguous measurements, unavailable, unstable, synthetic and zero mass. Run `pytest -q tests/unit/test_transfer_mass.py` (red).
- [x] Implement experiments/transfer_mass.py: capture the empty-pan window under the reviewed CAS lease, correlate RS gross sequences with the serial owner at acquisition, seal the immutable receipt and verify scope on retrieval. Extend device_bridges/serial_communication/mass.py for separate fresh windows without relaxing existing mass_window checks.
- [x] Wire agents/manipulation/saved_task.py and orchestrator/step_receipt.py to require the receipt before physical compression on weighing routes. In agents/analysis/agent.py resolve the specimen's net grams and matching UTM source before metrics and propagate provenance. Retain experiments/source_mass.py verification for reviewed SEA.
- [x] Run `pytest -q tests/unit/test_{transfer_mass,analysis_cas_handoff,cas_mass_api,planning_workcell_handoffs}.py` (green); review and checkpoint only task changes.

### Task 2: Approve complete routes and protect shared resources

- [x] Add tests/unit/test_pipeline_routes.py: two approved beds, different cameras and RS revisions, one occupied, wrong revision, read-only, unavailable disposal, foreign empty-platen proof. Run `pytest -q tests/unit/test_pipeline_routes.py` (red).
- [x] Extend app/device_capabilities.py and app/workcell_review.py to return and validate a bounded reviewed route set and physical scale binding. Bind the route before slicing via app/controller.py and device_bridges/printer_fleet/dispatch.py. Retain exact Fixed and recheck Auto at dispatch.
- [x] Extend experiments/workcell.py and experiments/resource_claims.py: reserve the scale, robot and fixture atomically, protect pickup through transfer and release only with matching proof. Distinguish missing clearance support from a temporary reservation.
- [x] Run `pytest -q tests/unit/test_{pipeline_routes,device_assignment,workcell,planning_workcell_handoffs,utm_clear_cycle}.py` (green); checkpoint scoped changes.

### Task 3: Schedule overlapping prints on the existing run path

- [x] Add tests/unit/test_specimen_pipeline.py: issue A and B before either finishes; B ready first, A waits through clearance, resume never republishes. Include cancellation, held dispatch, stale job and one-slot cases. Run `pytest -q tests/unit/test_specimen_pipeline.py` (red).
- [x] Add experiments/specimen_queue.py using ClaimStore.transaction for durable run-scoped transitions, budget, ordinal, pinned bindings and per-specimen checkpoints. Add app/specimen_pipeline.py to select eligible work, observe submitted jobs without mutating foreground state and restore the matching context for the shared tail.
- [x] In app/controller.py split SPC publication from its blocking wait. Integrate before the first SPC wait and at resume, not just the second iteration. Use the confirmed Live count, preserving existing test limits, stop checks, handoffs and LangGraph authority. Separate Guardian completion counts in orchestrator/cycle_progress.py from immutable cycle identity.
- [x] Run `pytest -q tests/unit/test_{specimen_pipeline,printer_wait_recovery,printer_wait_timing,reviewed_experiment_dispatch}.py` (green); checkpoint scoped changes.

### Task 4: Asynchronous BO, operator feedback and regression

- [x] Add tests/unit/test_pending_bo.py and tests/js/workcell_pipeline.test.cjs. Assert B's accepted result triggers one new candidate while A is pending, no duplicates, no imaginary training data, no refill on stop/final budget and accurate route/hold display. Run both (red).
- [x] Extend agents/bo/agent.py to diversify initial designs and rank the candidate pool against outstanding designs in normalized coordinates. Persist pending and accepted identities separately. Refill on each authorized result, not a batch barrier.
- [x] Project queue status via app/experiment_library.py, web/static/planning.js and web/static/workcell_route.js. Include CAS in the route and distinguish waiting from blocked. Update ../docs/concepts/workcell.md and distribution-files.json.
- [x] Exercise ORC, Design, SPC, Vision, Manipulation, Equipment, Analysis, Knowledge, BO and Guardian on the selected graph. Preserve optional module dispatch, error branches and individual artifact context.
- [ ] Run `pytest -q tests/unit/test_{pending_bo,bo_agent,specimen_pipeline,pipeline_routes,transfer_mass,distribution_layout}.py`, `node --test tests/js/workcell_pipeline.test.cjs` and the disconnected suites above. Check a three-specimen trace, diff scope, installation parity and document outstanding physical qualification. Checkpoint only reviewed paths.

### Verification notes

- Focused offline run: 317 passed, one skipped. After adding the stop and review cases, the focused queue, routing, proposal and handoff recheck passed 30 tests. The separate experiment-library and QM identity check passed nine.
- Live / planning JS: 162 passed. Checked proposal, explicit confirmation and reopening at 1920×1080 and 390×844 with intercepted transports.
- The native-wire test uses simulated model and device I/O but builds actual geometry,
  archives all ten owners and continues to the next design. After removing redundant
  catalog work and unused event snapshots it took 105.28 s under the original
  120 s limit and 105.72 s after the limit change. Allow 300 s for a full cycle,
  120 s for a partial cycle. The registered-model suite retains its explicit budget.
  These limits are test watchdogs, not device deadlines or required delays.
- The two-printer simulation is separate. It covers out-of-order completion,
  no-send waits, changed job IDs, monitor interruption during another specimen's
  design and report handoff, and explicit re-review after restart.
- Physical qualification is still separate: no devices were started or reconfigured,
  no removal task was authored, and source checks do not establish deployment parity.
