# Installed Design providers

## Common domain packages

`GET /api/design/domains` lists installed packages, geometry provider versions,
axis labels, manufacturing inputs, registered objectives and units. Each package
belongs to one Design module. For a single package use
`GET /api/design/modules/{module_id}/domain`. The geometry contract and
`POST /api/design/validate` include a `domain_package` projection for the
selected representation. Its ordered `variables` follow the same parameter
roles and visibility rules as Design. The package also carries the provider's
design notes and research references.

| Package | Design module | Reference direction |
| --- | --- | --- |
| `metamaterial_unit_cell` | `metamaterial_unit_cell_designer` | Z, through the specimen height |
| `airless_tire` | `airless_tire_designer` | Y, across the outer diameter. Z is axial width. |

The directions describe the design frame. An experiment still uses its reviewed
loading protocol. The executable solver list is empty. Both voxel elasticity
and the uncalibrated full-range compression surrogate are marked as planned.

To add a domain, include a declarative `domain.yaml` next to the module's
`module.yaml`. Start with the [unit-cell example](modules/metamaterial_unit_cell_designer/domain.yaml).
Choose a unique ID and version, list metric IDs from the Analysis registry and
set `planned_solvers: []` when none apply. Discovery joins the module's own
geometry providers automatically. Include the new file in both distribution
selections and refresh the Design catalog. A missing or invalid package leaves
the existing geometry provider available. Discovery errors appear in the
domain index. The package digest tracks display metadata and provider
references separately from saved request hashes and confirmed Setup receipts.

Python consumers can reuse `DomainRegistry(catalog).for_spec(spec)` from
`workspaces.design.domains` for a request or experiment specification. Ambiguous
legacy names and unknown provider versions return an empty mapping.

## Compare synthetic observations on one design coordinate

In the BO workspace select `multi_fidelity_bo` and enter the following study
in the multi-fidelity field. The API accepts the same object as
`multi_fidelity_study` in `POST /api/bo/benchmark` with `strategy` set to
`multi_fidelity_bo`, `bo_backend` set to `botorch` and `mode` set to `test`.

```json
{
  "schema": "ax4lab.catalog_study.v1",
  "condition_id": "example",
  "geometry_request": {
    "module_id": "metamaterial_unit_cell_designer",
    "geometry_id": "simple_cubic",
    "provider_version": "1.0.0"
  },
  "parameter": "strut_diameter_mm",
  "candidate_values": [1.2, 1.4, 1.6],
  "metric_id": "peak_force_n",
  "direction": "minimize",
  "costs": {"fem": 0.1, "fabrication": 0.2, "utm": 0.1},
  "remaining_budget": 0.3,
  "noise_sd": {"utm": 0.2, "fem": 1},
  "prior_scale": 10,
  "observations": [
    {"coordinate": 1.2, "value": 5, "source": "utm", "provenance": "synthetic_utm", "condition_id": "example"},
    {"coordinate": 1.6, "value": 8, "source": "utm", "provenance": "synthetic_utm", "condition_id": "example"},
    {"coordinate": 1.2, "value": 7, "source": "fem", "provenance": "synthetic_fem", "condition_id": "example"},
    {"coordinate": 1.6, "value": 10, "source": "fem", "provenance": "synthetic_fem", "condition_id": "example"}
  ]
}
```

The example uses invented forces in N. Supply 2–64 unique values of one active
numeric variable, a listed objective, and `minimize` or `maximize`. Express
`noise_sd`, `prior_scale` and observed values in the metric's unit. Keep
material, loading and design family fixed within a condition. At least one
synthetic UTM observation anchors the target. The cost of another UTM observation
includes fabrication. BoTorch ranks affordable unobserved pairs by expected
information gain per cost and returns a proposal or a stop reason.
`recommended_value` is the current predicted optimum. `next` identifies the
observation to request. This action consumes no budget and runs no physical
equipment or numerical solver. Earlier `widths_mm` studies and recorded SEA
reviews retain their separate inputs.

## Review a catalog domain for an offline SEA proposal

Save a final Design Workspace profile for the straight-spoke family. In Live, use the
existing Setup parameter-space edit and name the profile ID, revision, coordinate and
interval. For example, request `spoke_thickness_mm` from 2.4 to 3.1 mm. The next-run
review shows the registered unit, immutable profile reference, and the other parameter
values held fixed. Confirm the expanded values and enter the new test run.

In the BO workspace, verify the displayed revision and interval. The existing study input
carries the displayed Setup reference. API clients supply that same `setup_proposal_id`
from `GET /api/bo/config`. The study requires the run's active SEA objective, two
compatible recorded FEM/UTM anchor references, and a candidate grid inside the reviewed
interval. Include the two anchor coordinates in the grid. Run Benchmark proposes a
candidate. Opening it for Design review creates a draft that requires its own review.
A changed reference revision requires fresh Setup approval.

To continue, save the selected draft and select its exact revision in an idle Live
conversation. Review and approve the new Design publication and its disconnected
source route. In BO, submit the existing SEA follow-up for the proposal and the
approved route digest. Admission checks the original Setup ledger, current profile,
published STL and loading conditions. A FEM result uses its own modeled mass. A QM
result requires the corresponding specimen's CAS measurement. Recovery can read the
saved decision without charging again. Each new candidate needs separate review.
An older draft without a ledger location can be verified only when the original
planning session still resolves its confirmed receipt.

The installed package is metadata-discovered, never code-uploaded. Common
`workspaces.catalog` and `workspaces.fields` also support Serial Communication.
`install_design_workspace(app, paths, templates)` binds `/design` and
`/api/design/*` lazily; the host supplies private roots and the existing CPU pool.

## Plan with a saved design

1. In **Design**, save a final profile from a module that supports agent handoff.
2. Select **Plan with saved revision** and send the prepared message in **Live**. The orchestrator records the profile ID and revision in the experiment setup. Specify the goal, material and fixture limits, then review the proposed run.
3. After normal run admission, Design generates a final STL from the saved request. Its geometry receipt records the profile revision, request digest and STL digest. Specimen checks that receipt before preparing fabrication.

The generated mesh belongs to the run. A later profile edit requires a new selection for future runs. A changed or missing file for a pinned revision requires review. Standalone Workspace job exports remain independent.

## Add another module/provider

Optional provider hook `describe_parameters(normalized_request) -> dict` reports
derived layout without modifying the request or creating artifacts. Validation
and the public contract expose it as `effective_layout`, alongside descriptor-
derived `active_parameter_keys` (conditional design fields only). Tire providers
use this hook for counts/pitches fitted from requested cell sizes. The GUI reads
the validated response; it does not duplicate placement equations.

Optional code-owned `layout_mesh(normalized_request)` returns flat VTK-compatible
`points`, `lines`, `bounds_mm` and `kind` (`placement_only` or `envelope_only`).
`POST /api/design/layout` uses the same normalization and provider preflight as
the final path, but deliberately skips final sampling-grid admission. It returns
`geometry_validated: false`, creates no jobs/files and cannot operate hardware.
The tire UI debounces this call; only Generate creates a high-resolution STL.
Unsupported providers reject layout requests rather than inventing a mesh.

Primitive/Gyroid example for layout, validate and jobs:

```json
{"request":{"module_id":"airless_tire_designer","geometry_id":"airless_tpms_primitive",
"provider_version":"1.0.0","parameters":{"placement_mode":"cylindrical_cells",
"cell_height_mm":20,"cell_radius_mm":14,"arc_count":8,
"density_mode":"volume_fraction","target_volume_fraction":0.30}}}
```

Jobs additionally require the normal idempotency key. Agents use this same
`geometry_request` with the existing Design adapter; there is no alternate mesh
generator. Omitted placement/density modes preserve legacy counts/band defaults.
CH/CR are exact periods, AC is integer angular repetition. VF is calibrated with
bounded equal-volume sampling of the free annular spoke core, excluding rings
but counting their blend inside the core. Compare `target` to `sampled_final_core`
in `provider_metadata.density`. The record also distinguishes `sampled_pre_join_core`,
`sampled_junction_added_volume_mm3` and `ring_volume_mm3`. Older records with only
`sampled_achieved` describe the pre-join field.
The sampled fraction is not a measured STL or printed-material fraction.

A third module needs no new hard-coded browser card. For example, install a
reviewed `modules/lattice_study/` containing `module.yaml`, `provider.py`,
`icon.svg`, and `geometries/study_cubic/` with the same three filenames.

```yaml
# modules/lattice_study/module.yaml
schema: ax4lab.design_module.v1
id: lattice_study
version: 1.0.0
label: Lattice Study
actions: [preview, generate]
output_kinds: [stl]
```

The module `provider.py` may follow the existing module's metadata marker.
The geometry descriptor uses `ax4lab.geometry_provider.v1`, ID `study_cubic`,
version `1.0.0`, `representations: [strut]`, `default_representation: strut`,
and typed `fields`/`defaults` (copy the reviewed Simple Cubic descriptor shape).
Set `agent_handoff: false` for manual-only providers (also the conservative default
if omitted). Only a literal boolean is accepted. The shipped providers
explicitly set it true; Design and Specimen reject manual-only providers, and
the GUI discloses the boundary. This flag is not manufacturing approval.

Module `actions` must be a nonempty unique subset of `[preview, generate]`, and
`output_kinds` must be `[stl]`. Missing/malformed/unknown actions and outputs are
excluded during discovery. Generate maps to `quality: final`; the old Preview
action remains an internal compatibility capability only. New public jobs use
final quality, base resolution 128, minimum 96 and maximum 160. Annular providers
may refine individual axis counts within the same total grid-memory budget.
Gyroid sheet uses the existing writer's adaptive grid, bounded at 256 samples
per axis independently of the base-resolution input. A 50 mm cube with a
0.8 mm target wall uses 189³ samples. Receipts and the result label show the
actual grid; requests needing more than 256³ are rejected before generation,
without reducing wall sampling quality.
Custom executable actions are not supported. Generate-only modules support both
the workspace and agent handoff when `agent_handoff: true`. Agent PNGs render the
same final geometry; they do not require a second Preview action or STL.

Geometry metadata may declare `design_family`, `representation_labels` (supported
representation ID to concise structure name), `parameter_roles` (field key to
`design`, `fixed` or `numerical`), field `description`, `design_notes`,
`default_basis`, `research_sources` (`title` and HTTPS `url`), and `default_seed`.
Role keys can cover the union of all representation fields; the contract and UI
only present the active fields. Missing role means `design`. URLs are reference
metadata only and never executable provider or asset locations.

`GET /api/design/modules/{module}/geometries/{geometry}/contract?representation=...`
returns `ax4lab.geometry_input_contract.v1`, with active `parameters` including
roles/defaults, representation labels, mode-specific sections and a normalized
`request_template`. Other local agents can copy
that template, override inputs, call `/api/design/validate`, then `/api/design/jobs`
and poll the returned job ID. Unknown parameters and unsupported representations
are errors. Omitted stochastic seed uses its declared default; explicit zero stays
zero and required explicit null remains invalid. Color belongs to the viewer and
must not be added to geometry inputs.

Its fixed local wrapper implements `generate_field(grid, request)`:

```python
from workspaces.design.providers import strut
from workspaces.design.providers.preflight import strut as check_strut

def preflight(request):
    check_strut({**request, 'geometry_id': 'simple_cubic'})

def generate_field(grid, request):
    return strut.generate_field(grid, {**request, 'geometry_id': 'simple_cubic'})
```

This explicitly demonstrates a named study of the existing topology, not a new
scientific family. A genuinely new family needs its own independently tested
math, physical semantics and validation. Shared numerical imports belong in
`providers/` so the code-owned source inventory fingerprints them. Do not add
untracked dynamic imports. Include all new files in the positive
`distribution-files.json` wheel/sdist lists, bump provider version as appropriate,
restart workers at a safe operational point, and refresh the catalog. Use unique
descriptor IDs; invalid metadata is isolated, not silently substituted.
Installed descriptors never choose import paths or execute expressions.
The optional code-owned `preflight(request)` hook is invoked on normalized
requests by both manual and agent paths before job admission. It must be bounded,
read-only and raise `ValueError` for known invalid cross-field, sampling or work
limits; it may not change inputs. No field/mesh generation belongs in preflight.
Missing hooks imply only common schema/resource checks, never geometric validity.
Data-dependent work, topology and calibration remain pending until the actual
final mesh is verified. Relevant enabled descriptors/schemas are supplied to the
bounded decision context for the explicit candidate pool, not as search authority.

## Job history and inspection

- `GET /api/design/jobs?limit=20&offset=0` returns newest-first summaries and
  `total`. Limit: 1–100. Omit `limit` for the existing full-list response.
  `GET /api/design/jobs/{job_id}` returns details including the receipt on success.
  The GUI polls visible pages every 1.5 s while busy and 15 s when idle.
- `POST /api/design/jobs/{job_id}/thickness` accepts only
  `{"minimum_mm":0.4}` (finite number in (0,5]). The server resolves the verified
  final STL; callers cannot supply a path. This read-only CPU job shares the
  inspection slot with print checks, and runs separately from generation.
  The size limit is the equivalent of four million binary STL triangles.
- Compare `stl_sha256` with the receipt. Inspect `status` (pass/fail/unverified),
  `sample_count`, `minimum_sampled_mm` and `search_limit_mm` when available.
  `thin_samples` lists up to 128 `[x,y,z,chord]` points in mm from the first
  failing batch. At most 4,096 normal rays are attempted. If the crop exclusion
  leaves no faces, the check retries including crop faces. No global minimum,
  printable verdict or manufacturing authorization follows from this diagnostic.
- `GET /api/design/jobs/{job_id}/print-checks` returns historical evidence.
  Match the selected printer and the artifact; never reuse one printer's
  assessment after switching profiles. Checks do not rewrite geometry receipts.

## Boundary-fragment cleanup

Set `boundary_cleanup: true` on a geometry request to remove tiny detached crop
pieces (combined volume ≤0.1% of material volume). The GUI exposes the same
checkbox and saves it with the profile. Old profiles/API requests remain strict.
The original STL is retained as `original_stl`; the receipt records the removed
volume/count/bounds. Internal shells, large separated bodies and other mesh
errors remain rejected. The accepted STL is validated again with unchanged
checks; design parameters, phase and seed are never rewritten.

## Scientific and license scope

All supplied geometries are independent mathematical implementations.
The preserved Gyroid sheet writer is `mcp_tools/tpms_geometry.py`. New TPMS use
audited Fourier nodal approximations and locally calibrated physical sheets;
struts use unions of segment capsules; honeycombs use extruded segment bands;
Voronoi uses the bounded cell-edge one-skeleton. These are not mechanics or
manufacturing certificates. See `system/references/metamaterial_geometry_catalog.md`
in the source repository for full formulas, conventions and limitations.

Primary references include [Kumar et al. (2020)](https://doi.org/10.1038/s41524-020-0341-6)
for Spinodoid GRF (paper CC BY 4.0),
[Deshpande et al. (2001)](https://doi.org/10.1016/S0022-5096(01)00010-2)
for Octet, and [Gibson et al. (1982)](https://doi.org/10.1098/rspa.1982.0087)
for honeycombs. Publisher works supply mathematical facts only. GIBBON and
LatticeQuery were cross-checks with conflicting/restrictive license notices;
PyAuxetic is AGPL research context. None of their implementation code is bundled.
The package's own LICENSE applies to this independent implementation (currently
no open-source redistribution grant); existing vendored viewer resources retain
their bundled notices.

## Independent annular modules

`airless_tire_designer` uses `display_order: 20`; the unit-cell module uses 10.
Descriptors declare `design_dimension: 2d|3d`, `dimension_mode: annular`, and
planar providers declare `auxiliary_outputs: [section_svg]`. Missing metadata
retains existing box/representation behavior. Annular dimensions derive from
outer diameter and width. Explicit inconsistent boxes and XY rotations fail.

Planar fields are unions of distance-to-centerline bands and analytic annuli.
Curves use quadratic tangential bow `4*b*t*(1-t)`; sinusoidal centerlines use
`A*sin(2*pi*k*t)`. Hexagonal graphs are rolled around the annulus with a periodic
seam. Twisted webs rotate the planar section continuously by `twist*z/width`;
their thickness is in-section, not a constant 3D normal thickness. Crossed struts
are capsules on an explicit radial/axial graph. Providers bound sampling and work
and reject disconnected or unresolved geometry. Rings overlap spoke endpoints.

Honeycomb/re-entrant cells now use independent unwrapped angle and h/l. Repeats
fix the inclined length; radial pitch and clipped row count are derived rather
than independently refitting the cell. The optional code-owned
`migrate_parameters(supplied, fields, defaults)` hook converts old honeycomb
`radial_rows` inputs before typed normalization and rejects mixed old/new controls.
The descriptor's `legacy_parameters` allowlist forwards retired flat agent inputs
to that hook without advertising them as current GUI fields. Profile reads return
normalized controls; the stored revision changes only on an explicit save.
Other providers have no migration hook; existing unit-cell behavior is unchanged.

Six annular TPMS providers reuse the shared Fourier nodal functions in
cylindrical coordinates with integer angular periods. They expose sheet and
positive/negative network representations with separate schemas. Their
`iso_half_band` is dimensionless, not a constant mm offset. Primitive/Gyroid
also expose an explicitly checked, local physical-wall mode. BCC/FCC/Octet use
the shared graph definitions and mapped physical capsules. Conservative
physical-gradient/feature bounds set rectangular sampling; rings and envelope
are combined in mm-scaled fields.
Topology and manufacturing checks remain the same. Formula/source details:
`system/references/airless_metamaterial_geometry.md`.

The optional code-owned `sampling_shape(request)` hook returns three axis counts.
The host checks integer counts and the 4,251,528-point budget (including closure
padding) before admission and allocation. Airless providers keep already-resolved
grids unchanged and refine undersampled inputs to three samples across the
smallest enabled feature (four for crossed struts). Refined grids use physical
spacing per axis, avoiding unnecessary cubic allocation for a thin tire.
Twisted webs also bound axial sampling by their outer-radius tangential travel,
so a thin, strongly twisted section cannot alias into straight spokes.
Receipts store `provider_metadata.grid_shape` and `spacing_mm`; the GUI shows the
actual grid when it differs from the base setting. Unit-cell sampling is unchanged.

`section_svg` is generated from the accepted STL's closed Z=0 contours. Receipts
pin both artifacts; serving either checks every expected hash and containment.
No SVG scripts, external links or user HTML are embedded.

Printability uses the shared `utils.printing_requirements` contract, not geometry
receipt mutation. New preparations preserve the exported STL axes; local slicers
resolve actual profiles and apply supports only to job-local settings. Missing
evidence stays null. `LocalPrintChecker` constructs local runners only, never a
printer manager or workflow. Existing direct printer calls that omit the optional
contract remain compatible. New opted-in preparations cannot reuse unverified
pre-sliced URLs/files. Active-print resume is outside this preparation boundary.
