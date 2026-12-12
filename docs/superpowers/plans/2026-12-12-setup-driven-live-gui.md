<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [runtime, live_gui, module_contracts, replay]
summary: Pin a read-only, setup-driven module presentation at admission and replay its archived form.
execution_status: completed
governing_design: docs/superpowers/specs/2026-12-12-setup-driven-live-gui-design.md
related_docs: [system/modularity.md]
supersedes: []
-->

# Setup-driven Live GUI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Use one applied experiment definition to compose the Live GUI and replay it read-only.

**Architecture:** Extend the existing owner UI descriptor and agent manifest. Freeze an immutable, detached presentation at admission. The host binds evolving evidence to those slots without changing the execution graph.

**Tech Stack:** Python, FastAPI, YAML, plain JavaScript, pytest, node:test.

**Spec:** [Approved design](../specs/2026-12-12-setup-driven-live-gui-design.md)

## Global Constraints

- Optional `ui.live` version 1; `live.presentation.v1`; integer spans 1–12.
- No additional inference, execution rights, control POSTs, physical device tests, or live server restart.
- Legacy owners and runs remain readable. Keep all guarded controls accessible. No executable URLs in recorded layouts.
- Paths below relative to runtime. Preserve mixed local changes; review diffs by file, no bulk staging or push.

## Review Focus

1. A future proposal or graph edit must not rebind an existing run.
2. Mixed and catalog variables must survive grouping without acquiring Gyroid units.
3. A missing fact must never initiate telemetry.
4. Multiple Vision bindings must not borrow verification evidence.
5. A corrupt archive or stale manifest must not use another run's layout.

---

### Task 1: Presentation contract and admission

**Files:** create app/live_presentation.py, tests/unit/test_live_presentation.py; modify app/main.py, app/controller.py and graphs/modules/*/ui.yaml.
**Interfaces:** `validate_live(owner, raw) -> dict`; `pin_presentation(controller) -> None`; `manifest["presentation"]` and compact state identity.

- [x] Test invalid contracts: `with pytest.raises(ValueError): validate_live("design", {"version":1,"slots":[{"span":13}]})`. Check missing, duplicate or executable fields, binding membership and malformed-owner isolation.
- [x] Test both starts and resume: `assert before["layout_digest"] == after["layout_digest"]` after next-run edits and `assert current["source"] == "run"`.
- [x] Run `pytest tests/unit/test_live_presentation.py -q` red.
- [x] Validate on module read/write and pin normalized slots from bound owners, applied receipts and resolved facts. Expose additive manifest and compact identity. Keep display failures out of execution.
- [x] Rerun the same suite green and inspect the diff.

### Task 2: Setup, DSN and BO

**Files:** web/static/{experimental_setup,live_presentation,planning}.js, web/templates/planning.html, agents/{design,bo}/frontend/live_report.js, tests/js/live_presentation.test.cjs.
**Interfaces:** presentation.fields and presentation.coordinates from Task 1; `AX4LABLivePresentation` pure helpers shared with the host.

- [x] Test current/draft separation, unknown keys and catalog units: `assert.deepEqual(axes.map(x=>x.key), ["spoke_count"])`. Cover mixed fields, fixed values, two axes, missing evidence and >2 variables.
- [x] Run `node --test tests/js/live_presentation.test.cjs` red.
- [x] Preserve native plots for matching axes; use ordered observations or table otherwise. Keep LHS and GP history. Scope manifest refresh by run, cycle, specimen and digest.
- [x] Rerun the same tests green and review the field paths.

### Task 3: Runtime views and subscriptions

**Files:** web/static/{planning,live_presentation,agent_module_host}.js, affected agents/*/frontend/live_report.js, module ui.yaml files, tests/js/live_presentation.test.cjs.
**Interfaces:** normalized Task 1 slots and attention pairs; `project`/visibility helpers used by host and owners.

- [x] Test false/true/unknown monitoring: `assert.equal(subscriptions,0)` in virtual or unknown states. Test scoped Vision contexts: `assert.notEqual(entryKey,verifyKey)`. Test alerts, pinned history, legacy modules and cleanup.
- [x] Run Task 2 node tests and observe the new failures.
- [x] Reconcile binder, owner slots and display subscriptions; keep safety controls, separate MTC and policy data, FD and stress, scope attention and discard obsolete replies.
- [x] Run `node --test tests/js/live_presentation.test.cjs tests/js/live_state_integrity.test.cjs tests/js/printer_monitoring.test.cjs` green; check changes.

### Task 4: Replay and verification

**Files:** utils/run_review.py, app/run_review_routes.py, web/static/run_review.js, tests/unit/test_live_presentation.py and tests/js/live_presentation.test.cjs.
**Interfaces:** immutable layout by digest plus point facts; run-scoped GET under /api/review.

- [x] Test archived run isolation: `assert layout["run_id"] == selected_run`. Test corrupt layouts, legacy fallback, retired renderer and no Live reads in Replay.
- [x] Run new tests red, then save a single public layout per digest in the bounded recorder, not on the execution thread. Select only matching recorded layouts and installed renderer identities.
- [x] Run Tasks 1–3 tests plus relevant manifest/Replay suites. Inspect isolated 1920×1080 Live, reload and archive switching. Report pass and baseline failures separately.
- [x] Validate documentation links and run `git diff --check` on changed paths. Keep unrelated work and runtime devices untouched.
