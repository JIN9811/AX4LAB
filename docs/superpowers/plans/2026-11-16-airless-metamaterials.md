# Expanded airless metamaterial generation

> **For agentic workers:** Use superpowers:executing-plans for native implementation and a final independent review.

**Goal:** Make honeycomb cell angle/length ratio independently editable and add re-entrant, cylindrical Primitive and Gyroid tire structures through the existing workspace/API.

**Architecture:** Descriptor-driven controls remain divided into tire and unit-cell sections. Reuse annular capsule meshing and Fourier nodal functions; use a separate bounded cylindrical TPMS provider. Keep existing experiment orchestration unchanged.

**Tech Stack:** Python, NumPy, trimesh, JSON/YAML descriptors, existing JavaScript GUI.

**Spec:** User explicitly requested the expanded generator, paper-based metamaterial tires, separate tire/cell inputs, existing GUI and agent API. No new design-mode toggle. No hardware operations.

## Global constraints

- Work in the existing `feat/airless-tire-designer` worktree; preserve prior uncommitted parameter-section changes.
- Annular dimensions in mm; no silently rescaled wall or tire dimensions.
- Honeycomb angle and h/l are defined in the unwrapped reference-radius plane. Circumferential repeats determine l; radial rows derive from the resulting pitch and are clipped at the rings.
- Old honeycomb `radial_rows` requests migrate to equivalent angle and h/l; reject conflicting old/new controls. New contracts do not advertise the obsolete field.
- Primitive/Gyroid sheet band is dimensionless, not a claimed physical wall thickness. Use conservative gradient bounds for sampling and retain the existing grid budget and connected/watertight checks.
- Papers motivate geometry, not verified mechanical performance or an exact reproduction. Keep printability/support decisions in the existing print-check path.
- Apply verified changes to the idle operating server; do not push or start hardware.

## Review focus

1. Honeycomb inputs must change geometry independently, not cancel after fitting.
2. Legacy rows must not silently change old geometry or ignore conflicting inputs.
3. Angle seam must close for TPMS and honeycomb; negative-angle cells must not self-cross.
4. Thin walls/dense patterns must reject before excessive allocations, not publish disconnected meshes.
5. New contracts, UI discovery, real STL generation and print handoff must use the same route.

### Task 1: Expand honeycomb and add re-entrant geometry

Files: `providers/airless.py`, new `providers/airless_cells.py`, honeycomb/reentrant descriptors and wrappers, `engine.py`, `tests/unit/test_airless_metamaterials.py`.

Interfaces: `migrate_parameters(supplied, fields, defaults)` optional provider hook; `cell_layout(parameters, a, b)` returns derived l/h/pitch/rows; existing `generate_field(grid, request)` remains unchanged.

- [x] Add tests for contract controls, independent shape response, legacy-row equivalence/conflicts, and invalid reentrant cells; run to see failures.
- [x] Implement periodic generalized hexagons, migration, resource guards and descriptors.
- [x] Run new unit tests plus existing airless contract/geometry tests; expected all pass.

### Task 2: Cylindrical TPMS tire families

Files: new `providers/airless_tpms.py`, Primitive/Gyroid descriptors and wrappers, same new tests.

Interfaces: Existing `preflight`, `sampling_shape`, `generate_field`; physical radial/axial phase and integer angular repetitions; reuse `tpms.nodal`.

- [x] Test discovery, independent counts/band, periodic seam, bounds, bounded admission and real watertight connected STL for both families; observe RED.
- [x] Implement annular sheet field and ring union, truthful dimensionless metadata, and contract sources.
- [x] Run focused generation/integration tests, including support handoff; expected valid geometry without bypassing print checks.

### Task 3: Documentation, review, operating application

Files: `docs/gui/design_workspace.md`, `runtime/workspaces/design/README.md`, `system/references/airless_metamaterial_geometry.md`.

- [x] Document formulas, parameter meaning, primary paper references and limits; update old family counts/claims.
- [x] Run scoped Python/JS tests and one bounded full-suite attempt; report unrelated failures by name.
- [x] Obtain independent code review and fix important findings.
- [x] Confirm main changes match the starting worktree state and server idle; apply only the task delta.
- [x] Verify live contracts, UI grouping and real generated artifacts. No printing or experiment execution.
