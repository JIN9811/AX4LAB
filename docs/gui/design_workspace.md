# Design Workspace

Open **Design** from the workspace launcher, or `/design`, on the server PC.
Select **Metamaterial Unit Cell Designer**, a geometry and its representation.
**Airless Tire Designer** is an independent module below it, with its own enable
state and **2D / Planar** and **3D / Spatial** pattern selectors.
The installed descriptors supply the controls, units, defaults and available modes.
The page separates **Design variables** from editable **Fixed / numerical settings**.
Open **Parameter guide & sources** for definitions, default-value rationale and
research references. Only modules declaring Generate can create new STL jobs.
Agent handoff additionally requires the provider's capability flag; it never
implies manufacturing approval.

## Configure and generate

1. Select **New**, name a profile and edit geometry parameters, specimen dimensions
   and orientation. **Save profile** persists the draft; it does not generate or
   operate equipment. Unsaved edits remain visibly distinct from saved state.
2. **Generate STL** creates one high-resolution geometry, normally at resolution
   128 (allowed 96–160). Its completed STL automatically appears in the viewer.
   **Download STL** downloads that exact file; there is no separate preview mesh.
   Changing inputs does not relabel an existing mesh or regenerate automatically.
3. **Color** changes the viewer color immediately and remembers it in this browser.
   It does not change the STL bytes, geometry hash or agent inputs. Standard STL
   does not provide a portable material-color field. Old preview jobs remain in
   history; loading an old profile upgrades only the editable draft to final quality.
4. Cancel queued/running jobs when necessary. Profile deletion requires confirmation
   and does not delete generated artifacts. Refresh discovers installed modules;
   disabling/removing one makes its profiles unavailable without deleting history.

The API is loopback/same-origin only. One active and one queued job are allowed;
the worker timeout is 300 seconds. A configured existing CPU pool is required.
No pool returns 503, not an inline numerical fallback. Interrupted jobs remain
interrupted after restart; they are not automatically replayed.

## Geometry is not manufacturing approval

All fourteen IDs are implemented: Gyroid, Schwarz P/D, I-WP, Neovius,
Fischer–Koch S, Spinodoid, Simple Cubic, BCC, FCC, Octet, hexagonal/re-entrant
honeycomb and Voronoi. The six TPMS families support sheet and positive/negative
network modes. Other families have explicit GRF, strut or extruded-wall modes.

Dimensions are millimetres; orientation is active XYZ degrees in a fixed centered
specimen box. Legacy Gyroid sheet supports Z rotation only. A strut diameter is
not a sheet wall thickness. TPMS are Fourier nodal approximations, not exact
minimal surfaces. Spinodoid fraction is an ensemble target, not guaranteed finite
density. Spinodoid and Voronoi receive seed 42 when omitted; nonzero random
defects also require a seed. Explicit null is not a reproducible seed.

Schema limits: dimensions 0.001–1000 mm (legacy Gyroid at least 1 mm), resolution
16–160, seed 0–4294967295. These are admission bounds, **not a promise every
combination meshes**. Provider sampling, work budgets, physical-width calibration
and actual serialized-STL topology must also pass. New sheets/struts/walls need
four voxels across the feature; thin or disconnected final geometry fails closed.
No crop adjustment, seed substitution or fragment removal hides that failure.
Defaults are tested for a 30 mm cube, final 96, zero rotation and seed 42 where
needed in the original generator validation. The new default sampling is 128;
raising resolution does not certify every crop/seed combination. NumPy/SciPy/
scikit-image/trimesh versions are included in source identity.

### Choose the right variables

| Family | Design variables | Settings normally held fixed |
| --- | --- | --- |
| TPMS sheet | Cell size, target wall thickness | Orientation; Gyroid caps/defects and anisotropy are separate controls |
| TPMS network | Cell size, dimensionless iso level | Positive/negative representation; iso level is not wall thickness |
| Simple Cubic / BCC / FCC / Octet | Cell size, full strut diameter | Graph topology, orientation |
| Hexagonal / re-entrant honeycomb | Inclined length, vertical length, signed angle, full wall thickness | Specimen crop and orientation |
| Spinodoid | Wavelength, expected solid fraction, three cone half-angles | Wave count, seed |
| Voronoi | Site count, full strut diameter | Seed and implemented boundary construction |

All controls remain editable. Role labels suggest what to vary in a study; they
do not silently configure BO or lock experimental variables. Specimen dimensions
and orientation are common controls. Seeds identify stochastic realizations; keep
one fixed for comparisons, then study multiple seeds separately. The achieved
finite-specimen volume fraction is a result, not a substitute for measured mass.

`final_geometry_valid=true` means numerical geometry validation, never mechanical
validation or print approval. `manufacturing_ready` remains false. New-family
Specimen preparation reuses the verified receipt, still runs mesh and actual-STL
wall/process checks, then advances to local slicing when preflight passes. There
is no blanket non-Gyroid rejection. Every new Design-loop preparation, including
legacy Gyroid, carries `printing_requirements` to the existing printer adapters.
Gyroid parameter/fixture rules and active-print resume are unchanged. Generation
alone never authorizes a physical print. Unmeasured strength/SEA, mass, cost and
duration stay unassessed/null until the appropriate evidence exists.

## Airless tire spokes

Planar patterns have a constant XY section through their width. Spatial patterns
change along Z: this changes geometry, not just the camera view.

| Type | Patterns | Family-specific controls |
| --- | --- | --- |
| 2D / Planar | Straight, curved, sinusoidal, honeycomb | Endpoint offset, bow, waves, or radial/circumferential repeats |
| 3D / Spatial | Twisted webs, crossed struts | Twist/bow or axial bays, connection offset and strut diameter |

Common controls include outer/bore diameter, width, phase and independent inner
and outer rings. Defaults are 60 mm outer diameter, 30 mm bore, 20 mm width.
Size is derived as `[outer diameter, outer diameter, width]`; conflicting crop
boxes are rejected. Planar results include an actual mid-width STL section SVG.
Color changes the viewer only. These geometries do not predict tire mechanics.

**Check printability** uses the selected server-owned profile and local slicer.
It cannot upload, print or eject. Checks are immutable receipts, separate from
geometry; changing geometry or resolved profiles marks earlier checks stale.
`support_required` is true, false or null (unassessed). Required supports reach
per-job Bambu JSON or Prusa CLI options without changing saved defaults.
The conservative surface check does not exempt unverified bridges. Unknown
support removal is not a pass. Physical preparation requires a passed real slice.
An operator-verified `support_removal_verified: true` in the experiment specification
records a removal assessment; it cannot replace missing support toolpaths.

Isolated Bambu Studio 02.07.01.57, X2D 0.4 mm, PLA, 0.2 mm layer validation:

- All six defaults generated valid STLs and G-code; the four planar defaults passed.
- Crossed struts produced support; removal remains unassessed.
- Twisted webs conservatively request support, but automatic slicing emitted none:
  that default is **not print-checked**.
- No physical output, support-removal or tire load test was performed. Prusa option
  mapping is tested; the six-family real CLI check used Bambu only.

To generate a larger tire, use module `airless_tire_designer`, geometry
`airless_straight`, provider version `1.0.0`, and for example
`parameters: {"outer_diameter_mm": 70, "width_mm": 15}`. Omit the derived
`specimen_size_mm`; do not attach Gyroid wall/cell parameters. Existing fixture
limits still apply, so a 60 mm tire cannot enter a 30 mm experiment contract.

For tire spokes, resolution is a base setting: larger diameters or thinner walls
automatically refine the sampling grid without changing the dimensions or
thickness. The result shows the actual grid. For example, a 120 mm outer diameter,
80 mm bore, 20 mm width and 1.8 mm honeycomb spokes use a 201×201×35 grid at base
resolution 128. Requests beyond the existing memory budget are rejected before
generation; use thicker features or smaller dimensions in that case.

`GET /api/design/printer-profiles` lists choices. Submit `profile_id` and a unique
`idempotency_key` to `POST /api/design/jobs/{id}/print-checks`; GET lists retained
checks with their `current` status. Paths and device commands are not accepted.

See the [mathematical/source catalog](../../system/references/metamaterial_geometry_catalog.md)
for formulas, conventions, physical-width tolerances, tested defaults, known
rejected crops/seeds and source/license notices. Implementations are independent;
no external generator source was copied. In particular GIBBON, LatticeQuery and
PyAuxetic are research references, not bundled dependencies or adopted licenses.

## API and existing agents

`GET /api/design/modules` and
`GET /api/design/modules/{module_id}/geometries` discover capabilities.
`GET /api/design/modules/{module_id}/geometries/{geometry_id}/contract` returns the
active parameter schema, roles, defaults, sources and a complete `request_template`.
Use `?representation=network_positive` to discover a different representation.
`POST /api/design/validate` accepts `{"request": ...}`. Profiles use
`/api/design/profiles`; updates/deletions require the current revision, and delete
requires `confirmed: true`. Module state updates also require its revision.

Example `POST /api/design/jobs` body:

```json
{
  "idempotency_key": "my-cubic-001",
  "request": {
    "module_id": "metamaterial_unit_cell_designer",
    "geometry_id": "simple_cubic",
    "provider_version": "1.0.0",
    "quality": "final",
    "resolution": 128,
    "parameters": {"cell_size_mm": 10, "strut_diameter_mm": 2}
  }
}
```

An agent can read the contract, copy `request_template`, override only the intended
`parameters`, validate, and submit with a unique idempotency key. Omitted values
use catalog defaults; explicit zero is preserved and unknown keys are rejected.
Omitted stochastic seed defaults to 42; explicit null is rejected when required.
New public jobs require final quality and resolution ≥96. Legacy preview requests
are retained only for internal compatibility, not as a second workspace action.
The API stays local-only; remote agents must use the application's existing trusted
server-side tool bridge, not expose this unauthenticated endpoint on a network.

Poll the exact returned ID at `/api/design/jobs/{id}`; use its returned
`artifact_urls` after success. Reusing a key with changed inputs is a conflict.
Requests cannot select output paths, Python modules, equations or shell commands.
Changed/removed sources after acceptance invalidate execution; reload workers
after installing new source code. Receipts remain tied to their original source.

### Use the same designs through DesignAgent

The normal research dialogue and DesignAgent inputs now discover the installed
catalog, including fourteen unit-cell and six tire IDs. Specify the geometry, **actual XYZ
specimen dimensions**, material and that family's parameters. For example:

```json
{
  "geometry_type": "voronoi",
  "specimen_size_mm": [20, 25, 30],
  "geometry_parameters": {},
  "seed": 42,
  "material": "PLA"
}
```

An empty parameter object uses the selected provider's documented defaults;
put overrides in `geometry_parameters`, using names returned by its contract.
Do not supply Gyroid wall/cell variables for Spinodoid or Voronoi. You can also
select `design_profile_id` and `design_profile_revision`, or supply a complete
`geometry_request`. Dialogue pins the selected profile revision; changing that
profile before execution requires a fresh selection. A profile/request cannot
be combined with conflicting geometry inputs.

`specimen_size_mm` is the requested size, not the maximum permitted size.
`max_specimen_size_mm` and fixture limits remain independent constraints. Oversized,
undersampled or disconnected geometry is rejected, never silently resized or
replaced. Catalog candidates show their own parameters, representation and XYZ
dimensions in Design Space and Candidate Comparison. The planning image and STL
are the verified final artifacts, not a second approximate geometry.

These are fixed catalog requests, **not automatic multi-family BO**. Existing
flat Gyroid wall-thickness/cell-size studies retain their established BO path.
Using `geometry_parameters` or `representation` explicitly selects the catalog
path for Gyroid too. Geometry generation still does not authorize manufacturing.

The controller translates these inputs to the existing registered Design graph's
`state.run_metadata['orchestrator_design_contract']['geometry_request']` contract.
Optional `geometry_candidates` admits at most eight distinct normalized requests.
Shared request preflight rejects known cross-field, sampling and resource failures.
Invalid alternatives remain in the rejection evidence, not the selection pool;
an invalid primary request fails without substitution. Preflight-admitted candidates
are explicitly **pending** final geometry checks (not hard-valid). Model selection
is conditional; only a verified final serialized receipt authorizes handoff.
Failures in other candidates' generation or images are reported without invalidating
a verified selection.
It uses the same engine/tool/CPU job, preserves seed and representation through
selection, and renders PNG images from the same final STL, without generating a
second low-quality mesh. The selected final receipt is reused for its image. Specimen
reuses only verified final receipts; corrupted artifacts regenerate the same
locked request. No graph stage or device admission identity is added.

## Installation, extension and verification

The normal runtime install (`python -m pip install ./runtime`, or its built wheel)
already declares NumPy, SciPy, scikit-image, trimesh, rtree and Pillow; there is
no separate Design scientific extra. The wheel includes the shared catalog,
all provider wrappers/implementations/descriptors/icons and browser resources.
The main host binding is lazy: installation registers routes without opening
devices, loading numerical engines, creating state or submitting jobs.

For a third installed module/provider, see the
[packaged extension reference](../../runtime/workspaces/design/README.md).
Install reviewed files on disk and refresh; the UI does not upload executable
code. Adding a form does not establish scientific validity or manufacturing policy.

From `runtime/`, with test dependencies installed:

```sh
PYTHONPATH=. python scripts/verify_design_workspace.py --output-root /tmp/design-check-unique
```

The root must not already exist. All mutable roots and worker bindings are
explicit and isolated. The verifier denies non-geometry tools before dispatch,
compares actual API/registered-agent request and STL hashes for TPMS/Spinodoid/
strut examples, verifies Specimen reuse, and retains receipts, previews, logs,
per-test XML and numerical/Serial regression evidence. It makes no LLM call.

Isolated validation on 2026-11-02 also completed a separate real configured
`endpoint:api-main` / `gpt-5.5` Design run through `AgentContext`, with no mock
fallback. This is bounded model/geometry evidence, not equipment execution.
The earlier 77 dependency collection errors were resolved by installing missing
dependencies only in the isolated validation environment. A guarded full-project
`pytest --collect-only` completed with exit 0: **7,633 tests collected, no collection
errors, in 3.03 seconds**. It used a read-only root, disabled network, empty `/dev`,
private `/tmp` and isolated `ATR_PATH_BINDINGS`. The full suite was **not executed**;
collection success is not a test-pass claim. The previously documented baseline
specimen golden mismatch remains unresolved. Production was not restarted,
configured, upgraded or activated by this worktree validation.
