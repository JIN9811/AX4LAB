# Airless Tire Designer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an independent six-family parametric spoke designer with distinct
planar/spatial designs, plus shared profile-based printability and support-aware
preparation for the existing Design loop and new module alike.

**Architecture:** Extend installed Design metadata and its existing generation
pipeline. Annular dimensions replace the editable crop box only for declared
annular providers. Separate immutable geometry and print-check receipts; use
the existing printer adapters without new device execution paths.

**Tech Stack:** Python, NumPy, trimesh, scikit-image, FastAPI, YAML descriptors,
existing JavaScript/VTK GUI, Bambu Studio and PrusaSlicer adapters.

**Spec:** `docs/superpowers/specs/2026-11-16-airless-tire-designer-design.md`

## Global Constraints

- Independent module ID `airless_tire_designer`; unit-cell enable state is irrelevant.
- Initial families: straight, curved, sinusoidal, honeycomb, twisted, crossed spatial.
- 2D means a planar network extruded through positive width; 3D changes across width.
- Defaults: outer diameter 60 mm, inner diameter 30 mm, width 20 mm, 16 spokes,
  planar thickness 1.8 mm, ring thicknesses 2.4 mm, spatial strut diameter 2.4 mm.
  Adjust a family default only with documented geometry-test evidence.
- Final quality only in the public GUI/API, resolution 96–160, default 128.
- Preserve current queue/memory/source-identity and single-component mesh checks.
- Both rings are independently selectable; disconnected results fail rather than
  publishing partial SVG/STL or silently adding connections.
- `printing_requirements.support_required` and `printable` are boolean or null;
  absent/unknown evidence is never interpreted as false or as a pass.
- Every new Design-loop preparation uses the shared contract, including Gyroid;
  geometry parameters and BO objectives stay unchanged. Do not re-slice an
  already-printing job or change its resume state.
- Test only with isolated mutable roots; no print upload/start/ejection, robot,
  UTM, operating-server restart, production-state migration or auto-merge.
- Maintain existing GUI style, concise English labels, dynamic module discovery.

## Review Focus

1. Imported profiles with stale crop boxes must fail explicitly, not clip tires (Task 1).
2. Switching modules/types while a job completes must retain drafts and result identity (Task 3).
3. Thin features, zero twist and near-boundary ring inputs must not silently change geometry (Task 2).
4. Stale or conflicting support evidence must not reach print start or mutate saved profiles (Task 4).
5. Missing installed assets or slicer dependencies must report unavailable, not mock success (Tasks 4–5).

## File boundaries and shared interfaces

- `runtime/workspaces/design/catalog.py`, `contracts.py`, `engine.py`: validated
  metadata, normalization and source fingerprints; no frontend-only dimensions.
- New `runtime/workspaces/design/dimensions.py`: declarative dimension modes,
  `normalize_size(descriptor: dict, parameters: dict, supplied: object) -> list[float]`.
  Omitted size uses the mode; explicit null/invalid/conflicting size is rejected.
- New `runtime/workspaces/design/providers/airless.py`: preflight and deterministic
  fields; no profile IO, other module imports or printing calls.
- New `runtime/workspaces/design/sections.py`: closed section SVG from the final STL.
- New `runtime/workspaces/design/print_checks.py`: immutable evidence and slice-only
  coordination on a verified existing job, no device transport capabilities.
- New `runtime/utils/printing_requirements.py`: strict shared contract validation
  and profile-aware support mapping; no default behavior change for absent contracts.
- New `runtime/mcp_tools/printability.py`: family-independent actual-mesh/process
  preflight behind the existing `geometry.check_manufacturability` tool.
- Existing Design Agent, Specimen Agent and printer adapters consume those shared
  contracts; they must not reproduce tire geometry or support inference logic.

### Task 1: Independent catalog and annular input contracts

**Files:** Modify `runtime/workspaces/design/{catalog,contracts,engine,agent_inputs}.py`;
create `dimensions.py`, `modules/airless_tire_designer/{module.yaml,provider.py,icon.svg}`
and the six `geometries/airless_{straight,curved,sinusoidal,honeycomb,twisted,crossed}/`
descriptor/provider/icon triplets. Add `runtime/tests/unit/test_airless_contract.py`.

**Interfaces:** Geometry descriptors declare `design_dimension: 2d|3d`,
`dimension_mode: annular`, and optional `auxiliary_outputs: [section_svg]`.
Their representations are `planar_extruded` or `spatial`. Absent metadata retains
legacy semantics. Module `display_order` is a bounded integer, unit-cell 10,
tire 20; default 100 preserves lexical tie order. Validate metadata before use.

- [ ] Write `test_annular_request_derives_size`: defaults normalize to
  `[60.0,60.0,20.0]`; changed outer diameter/width derive matching dimensions.
  `test_explicit_conflicting_or_null_size_rejected` rejects `[30,30,30]` and null.
- [ ] Add discovery/order, disabled-unit-cell independence, malformed metadata,
  unknown parameter and active-field-only contract tests; run and confirm RED.
- [ ] Implement metadata and dimensions without importing numerical providers
  during discovery; fingerprint new numerical sources. Use descriptors for units,
  family defaults, phase and shape fields; annular X/Y orientation is rejected.
- [ ] Confirm old 14-family contracts and Gyroid request hashes remain unchanged.
  Run `PYTHONPATH=. <python> -m pytest tests/unit/test_airless_contract.py
  tests/unit/test_design_geometry_contract.py tests/unit/test_design_agent_inputs.py -q`
  from `runtime` in the isolated worktree; require PASS, then commit this task.

### Task 2: Six mathematical families and immutable section artifacts

**Files:** Create `runtime/workspaces/design/providers/airless.py`, `sections.py`,
`runtime/tests/unit/test_airless_geometry.py`,
`runtime/tests/integration/test_airless_artifacts.py`; modify `engine.py`,
`jobs.py`, `service.py`, `api.py`, and the six provider wrappers.

**Interfaces:** `preflight(request: dict) -> None`,
`generate_field(grid: dict, request: dict) -> dict` retain the existing signatures.
`write_planar_section(stl_path: Path, output_path: Path) -> dict` writes only
closed contours from a verified final STL and returns hash/size/basename metadata.
The artifact key is `section_svg`, basename `section.svg`, MIME `image/svg+xml`.

- [ ] Write parameterized default-generation tests for all six IDs: reload STL,
  positive volume, watertight, one body, annular bounds and central bore.
  Add non-default size, single-ring, ring-free disconnect and thin-feature cases.
- [ ] Run those tests to confirm RED, then implement bounded numerical providers.
  Use sampled centerline segment-distance bands for planar spokes; straight
  endpoint offset, quadratic tangential bow and sine displacement respectively.
  Roll a periodic hexagonal edge graph into the annulus for honeycomb; retain
  seam adjacency. Rings are analytic annuli united with finite-overlap endpoints.
- [ ] Twisted webs rotate the planar section continuously with axial Z; thickness
  means in-section thickness, not a claim of constant 3D normal thickness.
  Crossed spokes use an explicit periodic graph of 3D segments joining radial
  levels and axial bays, unioned with capsules. Bound segments/voxel work and
  reject unresolved features rather than scaling them. Document formulas in
  provider docstrings and parameter guides.
- [ ] Test planar field invariance across interior Z and spatial variation for
  nonzero twist/bays; zero twist is valid but not evidence of spatial variation.
  Test deterministic repeat generation and phase-period equivalence.
- [ ] Generate planar SVG from `trimesh`'s actual Z=0 mesh section; write numeric
  paths, mm dimensions and even-odd filling. No remote links, script or user HTML.
  Publish only after all mesh checks pass.
- [ ] Extend artifact allowlists/receipt checks using expected outputs pinned at
  job admission; old persisted jobs default to STL only. Verify every hash,
  basename and containment. Keep `verify_receipt`'s existing STL return contract;
  `service.artifact` selects a verified additional artifact by allowlisted ID.
- [ ] Test corrupt SVG/hash, traversal, missing artifact, old STL-only jobs,
  job failure/no partial outputs, and HTTP MIME/CSP/download names. Run new tests
  plus existing workspace API/service tests, require PASS, then commit.

### Task 3: Dynamic GUI and agent interoperability

**Files:** Modify `runtime/web/templates/design.html`,
`runtime/web/static/design_workspace.{js,css}`,
`runtime/workspaces/design/agent_inputs.py`, and only needed normalization points
in `runtime/agents/design/geometry_adapter.py` / `runtime/app/design_geometry_bridge.py`.
Extend `runtime/tests/js/design_workspace.test.cjs`; create
`runtime/tests/integration/test_airless_agent.py`.

**Interfaces:** Export `designTypes(geometries)`, `geometriesForType(geometries,type)`
and `derivedSize(geometry,parameters)` for focused JS tests. Type comes from
descriptor metadata; do not add type as an unvalidated extra geometry-request key.
Remember drafts using module/provider-version/geometry/representation identity.

- [ ] Write RED tests for 2D/3D filtering, hidden derived size, per-family draft
  restoration, profile revision roundtrip and stale async result rejection.
- [ ] Add type selector only for modules that declare types; filter Pattern by
  type. Keep legacy Geometry/Representation controls unchanged for old modules.
  Stack ordered module cards and retain their independent enable buttons.
- [ ] Add planar section display/download using a generated SVG in an image
  element (not `innerHTML`). Keep the existing STL viewer and color controls.
  Preserve result identity when the active draft changes during generation.
- [ ] Test ordinary Design inputs and explicit API requests normalize identically.
  Run the real registered Design graph with geometry-only tool allowlists for
  representative planar/spatial requests and correctly declared fixture bounds.
  Do not relax existing 30 mm experiment envelopes or select a new objective.
- [ ] Run `node --test tests/js/design_workspace.test.cjs` plus the new agent test
  and existing `test_design_ordinary_path.py`; require PASS and commit.

### Task 4: Shared Design-loop printability and support-aware printing route

**Files:** Create `runtime/workspaces/design/print_checks.py`,
`runtime/utils/printing_requirements.py`,
`runtime/mcp_tools/printability.py`,
`runtime/tests/unit/test_airless_printability.py`,
`runtime/tests/integration/test_airless_print_handoff.py`.
Modify Design `service.py`/`api.py`/GUI, `runtime/agents/design/{agent,geometry_adapter}.py`,
`runtime/agents/specimen/agent.py`, `runtime/mcp_tools/{mock_tools,printer_tools}.py`,
`runtime/device_bridges/printer_fleet/{bridge,slicer_profiles}.py`,
`runtime/device_bridges/printer_fleet/providers/prusa.py` and related targeted tests.

**Interfaces:** `normalize_printing_requirements(value: dict) -> dict` validates
`ax4lab.printing_requirements.v1`, rejecting invalid types/incomplete evidence
while preserving boolean-or-null semantics. `assess_mesh_printability(stl_path:
Path, process: dict) -> dict` returns bounded mesh/process evidence and conservative
support assessment for any supported family, not a physical certificate.
`check_job_printability(job_id: str, profile_id: str) -> dict` runs
the same local slicer runners in slice-only mode with server-resolved settings.
Use POST/GET `/api/design/jobs/{job_id}/print-checks` with bounded bodies and
an idempotency key on POST; no user-supplied filesystem paths or device actions.

- [ ] Write RED tests for `support_required` true/false/null, minimum features,
  build-envelope and profile mismatch, support-removal uncertainty, and stale
  geometry/profile/orientation evidence. No material profile is silently guessed.
- [ ] Pin three states in tests: mesh/process preflight, slice verification,
  final acceptance. Preflight success with pending slicing advances to slicing;
  it neither reports final printability nor adds an arbitrary stop. Include
  ordinary Gyroid, explicit non-Gyroid and tire requests in these tests.
- [ ] Implement an immutable print-check store beside job artifacts, keyed to
  mesh hash and fully resolved process configuration. Reuse the CPU pool for
  geometry work and the bounded job coordination for slicing. Record real
  slicer executable/version, settings, result hash, warnings, time and mass.
  Virtual/mock slicing cannot produce `printable: true`.
- [ ] Assess layer support/overhang and contact against the actual chosen build
  orientation and process rules; uncertain bridge/support accessibility stays
  unassessed. Detect support generation in the resolved settings/output rather
  than concluding that CLI exit code alone proves printability.
- [ ] Map support requirements into per-job Bambu process JSON and Prusa support
  CLI settings. Read installed slicer help/settings for exact supported keys.
  Bind requirements in `printer.prepare` before transport dispatch; require
  matching final evidence for opted-in physical requests. Reject incompatible explicit
  overrides instead of silently disabling needed supports. Save no global defaults.
- [ ] Route the current Design/Specimen manufacturing checks through the shared
  mesh/process checker; preserve Gyroid's actual parameter interpretation and
  fixture requirements, and remove only the blanket family-name rejection when
  the replacement evidence is available. Carry `printing_requirements` through
  handoff package, printer payload and fabrication report for all new loop
  preparations without inventing Gyroid wall/cell inputs for other geometries.
  Perform slice-only checks before final manufacturing acceptance; never start
  hardware to obtain evidence or reimplement the normal preparation pipeline.
- [ ] Test simulated jobs remain explicitly simulated, cannot supply live
  acceptance, and can follow the existing virtual loop. Test active-print resume
  does not reprepare/re-slice, legacy direct API omission remains compatible,
  and fresh Design-loop requests never omit the new shared evidence object.
- [ ] Test both adapter mappings and all modes with upload/start/ejection mocked
  to raise. Missing slicer/provider support returns unavailable, never success.
  Run real slice-only checks for six defaults under an explicitly recorded
  available profile, adjusting inadequate family defaults transparently if needed.
  A successful dry slice does not grant device authority or alter auto-ejection.
- [ ] Run targeted new tests plus `test_printer_tools.py`,
  `test_bambu_slicer_profiles.py`, `test_printer_workflow_modes.py` and legacy
  Design/Specimen geometry tests. Require PASS and commit.

### Task 5: Packaging, documentation and bounded end-to-end verification

**Files:** Modify `runtime/distribution-files.json`,
`runtime/tests/unit/test_design_workspace_distribution.py`,
`runtime/workspaces/design/README.md`, `docs/gui/design_workspace.md`;
create `runtime/scripts/verify_airless_tire_designer.py` and
`runtime/tests/integration/test_airless_verifier.py`.

**Interfaces:** Verifier creates isolated stores, records exact parameter/profile
hashes and artifact paths, and refuses device tools. It distinguishes geometry
success, real slice checks, missing dependencies and tests not performed.

- [ ] Test the installed-wheel catalog contains the old 14 geometries plus the
  six tire families, independent modules, icons, providers and SVG resources.
  Update exact global-count assertions without weakening old module-count tests.
- [ ] Add all new distribution files; verify source inventory covers numerical
  and artifact-generation dependencies. Add API examples including changed
  diameter without a stale explicit crop box and printing requirements.
- [ ] Document formulas, parameter meanings, 2D/3D distinction, demonstrated
  profile/defaults, support evidence and limitations concisely. Do not claim
  physical output or tire performance validation.
- [ ] Run all directly affected Python/JS tests in isolated roots, then one
  bounded browser check against the isolated Design-only app for save/reload,
  both types, actual mesh/section, print-check status and downloads.
- [ ] Use an independent final review, fix relevant findings, rerun affected
  checks, commit and report worktree/commit/evidence. Do not deploy or merge
  automatically; preserve the running main server and current equipment state.

## Self-review

All spec sections are assigned: independence/dimensions (1), six geometries and
artifacts (2), GUI/agent parity (3), the user's added printing requirement (4),
distribution/docs/no-device verification (5). The five Review Focus classes each
have explicit tests above. Interface names and parameter semantics are shared,
not duplicated per agent. No broad unrelated-suite repair is included.
