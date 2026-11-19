# Airless tire SDL parameter expansion

## Scope / binding requirements

Expand the existing independent tire module without changing experiment orchestration or hardware. Separate tire placement (count, pitch, placement angle) from intrinsic cell shape. Every exposed active variable must change geometry. Preserve old defaults, saved profiles and agent requests. GUI and API share the descriptor and validator.

## Decisions

- Count mode retains existing integer repeats. Cell-size mode rounds target circumferential pitch at the mid-annulus reference radius to an integer; TPMS radial/axial periods and crossed axial bays are also derived. Report effective counts/pitches; do not silently clamp invalid counts.
- Honeycomb/reentrant: thickness ratio, radial stretch, radial cell phase, radial size grading, wall taper, and periodic tangential cell tilt. Existing angle and length ratio remain intrinsic controls.
- TPMS: radial/axial phase, cell tilt/twist, level offset, radial/axial band grading and radial cell-size grading. Retain honest dimensionless nodal-band thickness; no claim of constant-mm walls or certified mechanics.
- Other spokes: wall taper, curved-spoke asymmetry, sinusoid phase/envelope and twist distribution. Do not add irrelevant controls to a straight beam.
- Preserve source pinning, mesh/resource checks and printability handoff. No experiment, printer or robot operations. No automatic commit/push of the dirty baseline.

## Task 1: Placement, shape and public contract

Files: providers/airless_parameters.py, airless.py, airless_cells.py, airless_tpms.py; airless geometry module.yaml/provider.py; engine.py, contracts.py, service.py; tests/unit/test_airless_sdl_parameters.py.

1. Add failing tests for target pitch -> integer counts, active SDL inputs, default compatibility, independent parameter perturbations, periodic seam, invalid pitch, and representative watertight STL.
2. Run `PYTHONPATH=. ../../.venv/bin/python -m pytest tests/unit/test_airless_sdl_parameters.py -q` with actual venv absolute path if needed. Expected: new interfaces/fields fail.
3. Implement one placement resolver, pure layout description and provider hooks. Normalize requested inputs unchanged; resolve effective inputs for numerical generation. Conditional UI fields remain stored but inactive keys are excluded from SDL active-input list. Numerical sampling covers minimum tapered feature and warped TPMS gradients.
4. Run new tests and existing airless regressions. Expected: pass, unchanged default surfaces and legacy compatibility.

## Task 2: GUI, documentation and operating application

Files: web/static/design_workspace.js, web/templates/design.html, tests/js/design_workspace.test.cjs, docs/gui/design_workspace.md, system/references/airless_metamaterial_geometry.md.

1. Add failing GUI test for effective-layout formatting and complete section partition. Implement a concise debounced validated layout summary with stale-response protection, not duplicated geometry maths.
2. Update API/formula docs, constraints and references. Run JS tests and related Python integration suite. Expected: pass.
3. Review whole change with fresh reviewer. Apply tested changes to idle operating checkout only after matching baseline; verify live descriptors, conditional controls, a generated STL and persisted/agent input roundtrip. No equipment actions.

## Review Focus

- Rounding near half-period thresholds, excessive derived counts and target/count mode mismatch.
- Cell distortion at angular seam, clip boundaries and enabled/disabled rings.
- Minimum-width sampling under combined gradients and physical dimension changes.
- Old profiles and numerical source identity; stale GUI responses after switching family/profile.
- SDL values must be independent active inputs, with derived dimensions clearly marked.

## Verification boundary

Geometry/API/software verification only; printing, structural strength and tire suitability require physical/FEM validation. Broad suite currently has an unrelated missing cv2 collection dependency.
