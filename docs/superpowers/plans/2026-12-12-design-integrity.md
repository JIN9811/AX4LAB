# Design workspace integrity implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Keep the design, evidence and measured coordinates bound to the same inputs throughout a design session.

**Architecture:** Keep existing routes and renderers. Bind editor actions to loaded profiles and completed jobs, use family-aware validation, and report achieved geometry separately from targets.

**Tech Stack:** Python, FastAPI, NumPy, trimesh, browser JS, pytest, node:test.

**Spec:** [Design workspace](../specs/2026-11-02-design-workspace-design.md), amended by the 12 December design audit and approved remediation order.

## Global constraints

Preserve the existing three independent airless views, safety checks, stored records and existing callers; no equipment or deployment actions. Paths below are relative to runtime.

## Review focus

- Failed profile fetch: never combine one ID with another draft.
- Printer change during slicing: never show a different profile's evidence.
- Changed fixed BO coordinates: no transfer of scores to untested designs.
- A valid strut must not need a fictitious sheet thickness; invalid inputs must still fail.
- A blend may add material to the core; distinguish it from pre-join calibration.

## Steps

- [x] Reproduce profile/selection races and lost size in tests/js/design_workspace.test.cjs and isolated browser; fix web/static/design_workspace.js and recheck with node --test tests/js/design_workspace.test.cjs. Restore 50 mm on return and show Not checked on B.
- [x] Pin BCC handoff and 6 vs 8 mm priors in agent regression tests. Validate nested geometry in agents/core/guardian/agent.py, exclude incompatible observations in agents/bo/agent.py. Run isolated pytest with no device access.
- [x] Verify sheet cap semantics, explicit boundary policy and original STL retention in tests/unit/test_design_geometry_legacy.py. Adjust mcp_tools/tpms_geometry.py and the workspaces/design adapter; test the 50 mm case.
- [x] Check the 30% Gyroid free core with 0 and 5 mm blends. Update workspaces/design/providers/airless_density.py and airless_tpms.py and test independent quadrature. Expose final core and envelope separately.
- [x] Test a bounded summaries query in tests/integration/test_design_workspace_api.py. Add optional list parameters to workspaces/design/api.py and service.py with backward-compatible defaults. Fetch details only for selected jobs.
- [x] Restore catalog, preflight and connected-body regression coverage. Inspect responsive layout, active module, output labels and stale actions using the isolated browser fixture. Update docs/gui/design_workspace.md and reference docs to match observed behavior. Run the affected design suites and review the diff.
