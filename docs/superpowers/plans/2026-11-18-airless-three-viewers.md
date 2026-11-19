# Airless Three Viewers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans task-by-task.

**Goal:** Deliver the approved Unit cell / Tire / Final result workspace, not only disable rotation.

**Architecture:** Extend the existing read-only layout response with a bounded unit-cell mesh. Render descriptor-based inputs in separate columns using independent reusable VTK viewers; keep accepted final artifacts separate from draft previews.

**Tech Stack:** Python/FastAPI, NumPy/scikit-image, vanilla JS, VTK.js, Node tests, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-18-airless-three-viewers.md`

## Global Constraints

- No hardware actions; no commit/push in this task.
- Preserve existing dirty work and use the existing airless worktree.
- No automatic rotation. Independent fit, drag/zoom, expand/restore.
- One normalized request remains authoritative for profiles, agents and STL.
- No new dependencies or new final-meshing algorithm.

## Review Focus

1. Switching modules must hide the airless-only column and not lose field values.
2. Late preview responses must not show an old cell for a newer draft.
3. Editing draft inputs must not erase or misattribute an accepted STL/download.
4. Expanding/restoring one viewer must not alter the others' cameras.
5. Invalid/extreme preview inputs must remain bounded and visibly fail rather than freezing the server.

### Task 1: Bounded unit-cell preview

**Files:** Create `runtime/workspaces/design/providers/airless_preview.py` and `runtime/tests/unit/test_airless_preview.py`. Modify `engine.py`, geometry provider hooks, `catalog.py` and `runtime/distribution-files.json` only as required for registration/inventory.

**Interfaces:** Existing POST `/api/design/layout` additionally returns `unit_cell_mesh` with flat `points`, VTK `polys` and/or `lines`, `kind`, `label`, `units: mm`, `geometry_validated: false`. Existing `layout_mesh` remains unchanged. Optional code-owned provider hook `unit_cell_mesh(request)` supplies it. Preview errors are separate `unit_cell_error` strings so tire layout survives a unit-preview failure.

- [ ] RED: test all nine families return nonempty bounded finite meshes; relevant unit dimensions/shape parameters change preview geometry; layout creates no jobs/files; non-airless providers stay unchanged.
- [ ] Implement shared-family, bounded reference-cell previews (not downloaded STLs), without changing generation equations or physical claims.
- [ ] GREEN: `python -m pytest -q tests/unit/test_airless_preview.py tests/unit/test_airless_live_mapping.py tests/unit/test_design_workspace_distribution.py`.
- [ ] Self-review and report exact changes/test evidence; do not commit unrelated dirty work.

### Task 2: Three-column editor and independent viewers

**Files:** Modify `runtime/web/templates/design.html`, `runtime/web/static/design_workspace.js`, `runtime/web/static/design_workspace.css`, `runtime/tests/js/design_workspace.test.cjs`.

**Interfaces:** Consume Task 1 response; missing/failed unit previews display a compact message. Retain existing final job IDs and request association. One reusable viewer factory accepts a container and per-view camera storage key.

- [ ] RED: tests partition unit-cell vs tire/placement fields, preserve the complete submitted request and retain accepted results when draft layout updates.
- [ ] Implement three columns for annular module; dedicated unit and tire preview containers; keep final column exclusive to accepted STL.
- [ ] Implement per-view reset, drag/zoom, keyboard and expand/restore; same camera survives expand and input updates. No animation loop.
- [ ] GREEN: `node --test tests/js/design_workspace.test.cjs`.

### Task 3: Browser verification and deployment

**Files:** Update `docs/gui/design_workspace.md`; test scripts/screenshots live under `/tmp`.

- [ ] Start isolated design-only server if backend reload is needed for QA; do not connect hardware.
- [ ] Verify 1920x1080 three columns, all previews, independent rotation/zoom/expand, input update, final STL generation and retained old result, module switching and mobile stack. Check browser errors.
- [ ] Fresh scoped code review; fix material findings, rerun focused tests.
- [ ] Apply only inspected task delta to deployed checkout. Check idle before any backend reload; never start equipment. Verify deployed page and report limitations.
