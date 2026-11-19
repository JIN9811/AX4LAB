# Planar Wall Floor Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for native implementation. Keep the existing airless worktree and preserve unrelated edits.

**Goal:** A requested 0.4 mm planar spoke must not become thinner through sampled contour extraction or float32 STL export.

**Architecture:** Retain the existing field and extrusion path. Measure exact distances from centerline segments to final float32 section edges, then compensate only the spoke field by the observed deficit and a small export guard. Bounded retries must either establish the floor or reject the artifact; never label a sample-only check as a global thickness certificate.

**Tech Stack:** NumPy, SciPy spatial tree, existing trimesh and earcut.

**Spec:** User request dated 2026-11-18 in this task: generated thickness must be at least the entered 0.4 mm.

## Global Constraints

- No changes to input wall values, ring midpoint attachment, outer diameter, bore, printing commands, or experimental loop.
- Scope: planar capsule-based spokes. TPMS and spatial meshes retain their existing checks without a false minimum-thickness claim.
- Intentional taper/width ratios define the requested minimum; no new dependency.

## Review Focus

- Float32 export and curved polyline vertices: reload STL and assert an exact lower bound.
- Thin ring junctions: all internal section edges participate, not only remote wall samples. Prescribed bore/outer envelope cuts are not transverse spoke walls.
- Nonzero phase/Z rotation: constraints must be in world coordinates.
- Non-default wall widths and taper: preserve request and use its derived minimum.
- Disabled rings or clipped paths: either validate the floor or explicitly reject, never silently accept.

## Task 1: Enforce and record the planar floor

Files: `runtime/workspaces/design/planar_meshing.py`, new `runtime/workspaces/design/planar_wall_guard.py`, `runtime/workspaces/design/providers/airless.py`, `runtime/tests/unit/test_airless_wall_floor.py`, distribution inventory and design documentation.

- [x] Add a failing regression which generates and reloads the user's 142/82/15 mm, 0.4 mm honeycomb and verifies transverse widths including the previously thin bends and ring junctions.
- [x] Add exact segment-clearance tests, rotation/width/taper and fail-closed coverage.
- [x] Return optional private centerline/floor constraints from the planar provider; exclude them from public receipts.
- [x] Implement exact finite-segment clearance, bounded spoke-only correction and final receipt evidence.
- [x] Run targeted geometry suites; attempt project tests, reporting pre-existing or environment failures separately.
- [x] Apply only verified changes to idle main server, regenerate through the existing API, inspect the downloaded STL. No hardware operation.

## Result

117 scoped tests passed. Full-project collection is blocked by missing cv2/selenium in the environment. Main's existing auto-reloader was allowed to finish after terminating its idle, draining child; no experiment or hardware was started.

Existing API job `143bd6942561490380a8c28115b5b3b4` regenerated the user's exact request successfully. The final planar-spoke clearance lower bound is 0.4001372631 mm; an independent 7,872-point normal-width diagnostic found minimum 0.4017306921 mm, with no sampled widths below 0.4 mm. Ring-transition clearance minimum is 0.4006806914 mm. Input remains 0.4 mm, correction is 0.0013151360 mm per side, rings and envelope unchanged. Final STL SHA-256: `da48c1b194751f53bb08b80adbc379fb95183d9e1af55321617059b34014b13b`.

This verifies the generated planar geometry, not Bambu toolpaths or printed material. Old immutable artifacts are unchanged.

No commit/push requested for this change.
