# Airless live mapping implementation plan

> **For agentic workers:** Use superpowers:executing-plans. Approved execution follows the chat design.

**Goal:** Live tire/cell layout followed by CH/CR/AC/VF-driven final STL through the existing GUI and agent API.

**Architecture:** Add cylindrical physical-pitch placement and a bounded density solver to existing providers. Return lightweight line geometry through a read-only layout endpoint; render it with the existing vtk viewer, independently of immutable accepted STL jobs.

**Tech Stack:** Python/NumPy, existing FastAPI and descriptor catalog, JavaScript/vtk.js, pytest/node:test.

**Spec:** ../specs/2026-11-16-airless-live-mapping-design.md

## Global constraints

- No equipment actions, no experiment-loop changes, no new renderer/dependencies.
- Preserve old count/band requests and profiles; no automatic full-mesh jobs.
- CH/CR exact, AC integer; VF denominator excludes rings and bore.

## Review focus

- Invalid/partial inputs must hide stale layout and never create jobs.
- Out-of-order responses and late job completion must not replace newer layout.
- Saved profiles and agent normalization must preserve physical pitch and density inputs.
- Exact pitch may end in fractional boundary cells; display and generation must agree.
- Large layouts and thin bands remain bounded without silent coarsening of output.

### Task 1: Placement and density

Files: providers/airless_parameters.py, airless_tpms.py, new airless_density.py, two TPMS descriptors; tests/unit/test_airless_live_mapping.py.

Interfaces: resolved_parameters(request), effective_layout(request); solve_density(request) -> band and numerical VF evidence.

- [x] Add failing tests for exact CH/CR/AC, unchanged legacy placement, and target VF on independent samples.
- [x] Run tests, implement physical-pitch mode and bounded cached VF solver, rerun tests.

### Task 2: Layout API and viewer

Files: providers/airless_layout.py, engine.py, service.py, api.py; design_workspace.js, design.html; JS and API tests.

Interfaces: POST /api/design/layout {request} -> normalized request, effective_layout, layout_mesh (points/lines, no artifacts).

- [x] Add failing tests for layout extents/seams and absence of jobs/artifacts; stale-response tests.
- [x] Implement lightweight validation and placement lines, wire debounced input to vtk layout mode and preserve STL history.
- [x] Run API/JS regression tests and browser interaction checks.

### Task 3: End-to-end

- [x] Generate actual watertight connected STL with physical pitch and target VF; verify API/profile/agent round trip.
- [x] Update user/API docs and record verification, review change with a fresh reviewer.
- [x] Apply only this feature's verified changes to the existing operating checkout; no device actions or unrelated edits.

## Ledger

- Existing isolated branch feat/airless-tire-designer reused, with prior uncommitted design work preserved. No commit/push requested in this turn.
- Focused mapping/SDL/API test run: 69 passed. Expanded regression run: 138 passed,
  two old section-group tests failed because they assumed only two sections;
  updated to assert disjoint coverage across tire/placement/unit-cell, then all
  four grouping cases passed in both checkouts. Node tests: 29 passed.
- Installed-wheel validation discovers all 23 geometries, including nine tires,
  and serves the new layout endpoint. Added omitted airless sources/assets to
  wheel/sdist positive inventories. No installed dependencies changed.
- Reviewer found non-TPMS grids did not reproduce each family's mapping.
  Resolution: explicitly display envelope-only lines for those families; only
  Primitive/Gyroid claim mapped cell boundaries. Fresh targeted review accepted.
- Browser found VTK retained STL facet-normal shader state when switching to
  lines. A fresh mapper (same actor/camera/color) fixes STL→layout transitions.
  Invalid CH hides the old mesh; input edits create no STL jobs. Pending submit
  responses cannot select a result over a newer draft.
- CH20/CR14/AC8/VF0.30 at 60/30/20 mm and 2.4 mm rings generated a watertight,
  connected STL. An independent volume check subtracts ring volume. CH20/CR12/
  AC8/VF0.40 still fails the existing strict component check due to tiny closed
  shells at ring junctions; this rejection is tested, not bypassed.
- Applied to the idle operating checkout using only this turn's delta. Server
  auto-reload exposed the new endpoint. Operating job
  f8181d4086c84ef39b717d887a58c5a5 succeeded through the existing CPU worker;
  receipt retains target VF 0.30 and calibrated sampled VF 0.3000009174.
- No print, robot, equipment action, experiment resume, commit or push performed.
- Final operating-checkout mapping/API/installed-wheel run: 26 passed in 11.34 s.
  Broader agent/legacy regression evidence above is targeted, not a claim that
  the entire repository or physical manufacturing was retested.
