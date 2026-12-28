# Design Workspace

<img src="../../runtime/web/static/workspace_icons/design.svg" width="72" alt="Design">

Open **Design** from the workspace launcher, or `/design`, on the server PC.
Select **Metamaterial Unit Cell Designer**, a geometry and its representation.
**Airless Tire Designer** is an independent module with its own enable
state and **2D / Planar** and **3D / Spatial** pattern selectors.
The installed descriptors supply the controls, units, defaults and available modes.
The page separates **Design variables** from editable **Fixed / numerical settings**.
Open **Parameter guide & sources** for definitions, default-value rationale and
research references. Only modules declaring Generate can create new STL jobs.
Agent handoff additionally requires the provider's capability flag; it never
implies manufacturing approval.

## Inspect a design domain

Use `GET /api/design/domains` on the live server
or request `GET /api/design/modules/{module_id}/domain` for one module.
The selected representation's `domain_package` in the validation response
lists the active variables, reference axes and objective units. Virtual Lab
uses these definitions to label each specimen and its results. A planned
solver has no executable entry. See the [provider guide](../../runtime/workspaces/design/README.md)
for the package format and extension steps.

In **Live → Knowledge → Recorded Knowledge Outcomes**, compare the source counts
with the number of distinct raw files before interpreting a series of results.
The [experiment history guide](../../system/agents/knowledge_agent.md#comparable-experiment-history)
explains how Design and BO reuse comparable measurements and how to query
`GET /api/knowledge/experiments/summary` for a single run.

## Choose how Design will be used

| Research task | Start with | Review before proceeding |
|---|---|---|
| Inspect one shape | A workspace profile and **Generate STL** | The exact job, final mesh, thickness results and current printer check |
| Reuse the same geometry | **Save profile → Plan with saved revision** | The profile ID and revision in the prepared ORC message |
| Compare known shapes | A fixed [specimen series](#fixed-geometry-series) | One design per specimen, common outer dimensions and fabrication order |
| Optimize one catalog variable | A [reviewed search space](#search-one-parameter-of-a-saved-profile) | One numeric coordinate, lower and upper bounds, fixed family and budget |
| Search Gyroid cell size and wall thickness | [ORC study](gui.md#plan-an-initial-search) | Both ranges, LHS count, total count, printer assignment and measurement objective |

The **Design Workspace** owns profiles and geometry jobs. **DesignAgent** evaluates the candidate for the current run. **Specimen Making** checks the resulting artifact and fabrication route. A printer registration, accepted experiment and matching job are separate from all three design records.

For a reviewed **existing specimen**, Live records the specimen ID and external
dimensions in `experiment_spec.json`. Design still selects the catalog reference.
The run skips STL generation and preview rendering for that supplied part.
Specimen shows **Reviewed dimensions**. Archived runs with real CAD artifacts
keep their existing preview and download links. Generating a new design still
produces a checked STL and an image rendered from the final triangles.

## Configure and generate

**Structure** selects the material geometry written into the STL:

| Structure | Material region | Main size control |
| --- | --- | --- |
| Sheet / wall | A layer around a TPMS surface | Nodal band, core VF, or supported physical wall target |
| Solid network (+ / −) | One of the two regions separated by the TPMS surface | Surface level or core VF |
| Strut / beam | Tubes along a lattice graph | Full strut diameter in mm |
| Extruded wall | A planar cell-wall section extended through the tire width | Full wall width in mm |

Only modes supported by the selected pattern appear. A solid network is not a
fully solid tire: its complementary region remains void. This selector is **not
slicer infill**. Switch the structure before choosing its density/thickness
controls; each mode keeps its own draft values. Existing profiles retain their
explicit structure, and editing the draft never relabels an older STL.

Airless spoke attachment follows each ring's thickness: the centerline reaches
the ring midpoint (0.5 mm into a 1 mm ring). Ring thickness is not changed.
TPMS retains its free-core cell mapping and VF definition. This connection rule
is not a strength guarantee; existing STL files need regeneration to use it.

1. Select **New**, name a profile and edit geometry parameters, specimen dimensions
   and orientation. **Save profile** persists the draft; it does not generate or
   operate equipment. Unsaved edits remain visibly distinct from saved state.
2. **Generate STL** creates one high-resolution geometry, normally at resolution
   128 (allowed 96–160). Its completed STL automatically appears in the viewer.
   The status above the viewer shows queueing, generation, STL loading and the
   final result, with elapsed time from your submission. Its moving bar indicates
   activity, not a percentage estimate. Failures appear in the same place. The
   Generate button stays disabled until that operation finishes; after reloading,
   active jobs are detected without inventing an unknown start time.
   **Download STL** downloads that exact file; there is no separate preview mesh.
   Downloads are named by geometry, representation, dimensions and a short settings
   ID. Tire dimensions are outer diameter (`od`), bore diameter (`id`) and width
   (`w`), in mm. The 2D section uses the same name with `_section.svg`. Names come
   from the generated job, not unsaved edits; existing archive paths stay unchanged.
   Changing geometry inputs clears the previous result and its checks, even if
   generation is still in progress. Open **Jobs → View STL** to inspect that
   output without changing your inputs. A warning identifies a different draft.
   History shows 20 jobs per page. Use **Older** and **Newer** to move between pages.
3. **Color** changes the viewer color immediately and remembers it in this browser.
   It does not change the STL bytes, geometry hash or agent inputs. Standard STL
   does not provide a portable material-color field. Old preview jobs remain in
   history; loading an old profile upgrades only the editable draft to final quality.
4. Cancel queued/running jobs when necessary. Profile deletion requires confirmation
   and does not delete generated artifacts. Refresh discovers installed modules;
   disabling/removing one makes its profiles unavailable without deleting history.
5. **Plan with saved revision** uses the saved profile, not the current editor.
   Save again after edits to restore the link. If another profile fails to load,
   the previous selection and its draft stay together. Live opens with a prepared ORC message naming the profile ID and revision. Send that message, then give the research goal. Opening the link alone does not select the profile for an experiment.

### Review a generated STL

**Remove tiny boundary fragments (≤0.1%)** is on for new GUI drafts. Only
detached pieces touching the crop boundary qualify, and the limit applies to
their combined share of material volume. The result shows the count and volume
removed. **Original STL (before cleanup)** downloads the input to that cleanup;
**Download STL** is the rechecked final file. Turn cleanup off for strict
rejection. Existing requests without the option remain strict.

**Check thickness** samples the actual STL against **Minimum wall (mm)**
(default 0.4). Red markers show the first batch of thin points. Rotate the
model to see points on other faces. Changing the threshold clears the markers.
The test uses up to 4,096 inward normal rays, normally away from crop faces.
It stops on the first failing batch. A ≥ sign indicates a search bound.
This is a spot check, not proof of minimum thickness or printability.

**Check printability** is separate. It uses the selected printer profile.
After switching printers, **Not checked** means there is no matching evidence;
it does not mean the STL failed. Neither check starts a print.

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

Schema limits: dimensions 0.001–1000 mm (legacy Gyroid at least 1 mm), final resolution
96–160, seed 0–4294967295. These are admission bounds, **not a promise every
combination meshes**. Provider sampling, work budgets, physical-width calibration
and actual serialized-STL topology must also pass. New sheets/struts/walls need
four voxels across the feature; thin or disconnected final geometry fails closed.
The only optional cleanup is the bounded boundary-fragment rule above.
For example, a 50 mm Gyroid sheet cube with a 10 mm cell, 0.8 mm wall
and base resolution 128 uses a 189³ grid. A finer grid can be necessary for
thin walls. If a sheet requires more than 256 samples per axis, increase
wall thickness or reduce the specimen size. Lowering the base resolution
alone cannot override the sampling requirement.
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
| 2D / Planar | Straight, curved, sinusoidal | Web width, offset, bow or wave shape |
| 2D / Planar | Honeycomb, re-entrant, rhombus, anti-tetrachiral | Cell angles/pitches and wall widths; anti-tetrachiral node and ligament dimensions |
| 3D / Spatial | Twisted webs, crossed struts, BCC, FCC, Octet | Web twist/bow or physical beam diameter and graph placement |
| 3D / Spatial | Primitive, Gyroid, Diamond, I-WP, Neovius, Fischer–Koch S | Sheet or signed solid network, nodal periods, density/level and supported wall controls |
| 3D / Spatial | Layered hybrid | Two cell families, radial/axial stacking, split, phase and connecting band |

Common controls include outer/bore diameter, width, phase and independent inner
and outer rings. Tire families start with a 142 mm outer diameter,
82 mm bore, 28 mm width and 2 mm inner/outer rings. Explicit saved profiles retain
their values; these defaults apply to new designs.
Size is derived as `[outer diameter, outer diameter, width]`; conflicting crop
boxes are rejected. Planar results include an actual mid-width STL section SVG.
Color changes the viewer only. These geometries do not predict tire mechanics.

### Tire parameters and unit-cell parameters

The editor uses three columns: **Unit cell**, **Tire**, and **Final result**.
The first two pair their parameters with separate previews; the third contains
STL generation, progress, validation and downloads. Use **Show all parameters**
to expand both input lists on desktop. Drag to rotate, scroll to zoom and
choose **Fit** or **Expand** for each view independently. On narrow screens
the columns stack. This grouping is also returned as `parameter_sections` in
the agent input contract. Existing row-fitted honeycomb requests are converted
to equivalent angle/length-ratio values when validated; new drafts use the
expanded controls directly.

![Airless Tire Designer with the Primitive TPMS controls and geometry views](assets/screenshots/2026-12-22/design-airless-primitive.png)

The example illustrates the difference between a reference cell and the tire layout. Read the generated receipt for the sampled core and envelope volume fractions. The screenshot is an isolated interface example.

| Section | Controls |
| --- | --- |
| Tire parameters | Envelope and rings; non-TPMS families also group placement here |
| Cell placement (TPMS) | Pattern rotation, placement basis, CH/CR/AC or counts/pitches, cell tilt/twist |
| Assembly parameters (hybrid) | Radial/axial stacking, two cell families, split fraction, connecting band and second-zone phase |
| Unit-cell parameters | Wall thickness/taper, angle and h/l, wall-thickness ratio, stretch/phase/size grading, bow/wave shape, or TPMS level/phase/band grading |

Choose **Placement basis** before tuning a tire. **counts** uses explicit repeat
counts. **cell_size** fits your target pitch to whole repeats and shows the actual
counts and pitches in **Effective layout**. Hidden inputs remain saved for mode
switching but do not control the current geometry. Honeycomb repeats contain two
staggered columns; radial rows may be fractional because cells are clipped at
the rings. Invalid combinations report a layout or sampling-budget error.

- **Honeycomb / Re-entrant:** base wall thickness, angle, h/l, tangential wall
  thickness ratio, radial stretch/phase, wall taper and radial cell-size grading.
  Cell tangential tilt is a placement shear, not whole-tire rotation.
- **TPMS:** circumferential/radial/axial counts or target sizes; cell tilt/twist;
  radial/axial phase, surface-level offset, half-band, radial/axial band grading
  and radial cell-size grading. Half-band is dimensionless, **not** constant
  wall thickness in millimetres. Solid networks expose level/VF instead of sheet
  controls. Primitive/Gyroid sheets also offer a physical wall target; its local
  numerical check excludes ring joints and face crops, so it is not a global
  minimum-wall or printed-wall guarantee. Unsupported combinations are rejected.
- **BCC / FCC / Octet:** full strut diameter, circumferential/radial/axial cell
  counts or target pitches, tilt and twist. Beams follow the mapped graph.
- **Rhombus:** included angle, radial stretch and wall width. Effective angle
  changes with radial stretch and is reported separately.
- **Anti-tetrachiral:** node radius, node-wall width, ligament width and radial
  pitch. Each circumferential repeat is a two-node period for seam closure.
- **Hybrid:** two independently specified wall zones joined by actual geometry;
  changing the stack direction changes the STL. Honeycomb/re-entrant zone angles
  are fixed at their declared defaults; rhombus shape controls are shared.
- **Other spokes:** wall taper for all; bow asymmetry for curved/twisted spokes;
  wave phase/amplitude grading for sinusoidal spokes; axial twist-distribution
  control for twisted spokes.

For TPMS tires, choose **cylindrical_cells** to enter **CH** (axial
cell height, mm), **CR** (radial cell pitch, mm) and **AC** (cells around 360°).
CH and CR remain exact; boundary cells are clipped rather than fitted to whole
counts. AC sets angular pitch to `360 / AC`. Choose **volume_fraction** under
Density control to set **VF**, e.g. `0.30` for 30% of the free spoke core.
Rings and the bore are excluded from this target. **Core VF · sampled**
includes material added *inside the core* by the ring blend. Compare it with
**Core VF · target**. Older results marked **pre-join** do not include this
correction. **Envelope VF** divides the entire STL volume (including rings)
by the bounding box volume. These are different quantities, not measurements
of printed mass. Reduce the blend if the joints alone exceed your target.

**Joint blend width** rounds ring connections through a smooth implicit union.
Zero preserves the sharp union. It is a field-blending width, not an exact CAD
fillet radius; it neither changes the requested envelope nor certifies strength.

The unit-cell preview shows a bounded reference cell or representative spoke,
before cylindrical placement. It is not the final clipped tire or a printable
artifact. Non-TPMS reference walls use the nominal thickness; tire-wide wall
grading is applied to the final STL and identified in the preview label when active.
The tire preview shows the envelope and, for TPMS, mapped cell
boundaries; beam families show their mapped graph. Both update after
a short input pause and preserve their own camera. **Generate STL** applies the
cell shape/VF and runs the
existing final mesh checks. One verified example is the 60/30/20 mm envelope,
2.4 mm rings, CH=20, CR=14, AC=8 and VF=0.30. Other combinations can fail geometry
or sampling checks; a valid live layout is not proof that STL generation will pass.
The displayed envelope fraction and core VF use different denominators.

**Primitive default:** CH=14 mm, CR=14 mm, AC=22, VF=0.30 and width=28 mm,
following the comparison specimen in [Kim et al., Fig. 4](https://link.springer.com/article/10.1007/s40684-023-00587-4).
The 82 mm bore and 2+26+2 mm radial section give a 142 mm outer diameter.
The radial phase of 90° is an AX4LAB choice to avoid isolated void shells at the
ring junction, not a reported paper setting. This is a literature-inspired nodal
sheet, not an exact reproduction or a validated mechanical tire.

The other families use the same envelope, with these distinct starting points:

| Family | Pattern defaults | Relation to the paper |
| --- | --- | --- |
| Honeycomb | 16 repeats; 2.23 mm wall; 14 mm radial pitch | Fig. 4 reference wall/count; our rolled-cell implementation |
| Re-entrant | 16 repeats; 1.62 mm wall; 14 mm radial pitch | Fig. 4 reference wall/count; our rolled-cell implementation |
| Straight | 38 plate webs; 2.78 mm section width | Paper count; plate width chosen for approximately 30% free-core occupancy, not the paper's 4.97 mm round columns |
| Curved / sinusoidal / twisted / crossed | Existing family-specific controls | Common envelope only; not paper comparison specimens |
| Gyroid TPMS | 8 angular repeats, 1 radial/axial period, half-band 0.8 | Common envelope only; band mode does not enforce VF=0.30 |
| Diamond / I-WP TPMS | 8 angular repeats, 1 radial/axial period; sheet band 0.6 / 2.5 | AX4LAB starting values, not a reported tire specimen |
| Neovius / Fischer–Koch S | AC=4, CH=56 mm, CR=52 mm; sheet band 0.7 / 0.6 | AX4LAB boundary-connected starting values, not a reported tire specimen |
| BCC / FCC / Octet, rhombus, anti-tetrachiral, layered hybrid | Geometry-specific values supplied by the descriptor | Research-informed families with AX4LAB defaults; no paper-equivalence claim |

The hexagon angle/h/l defaults (30°/1 and −30°/2) and radial stretch
1.1026577908435842 are AX4LAB mapping choices, not quoted paper settings. The
stretch gives a 14 mm radial period at this reference radius. These planar
sections are extruded through the width; CH does not add axial layers. Their
reference wall widths do not guarantee exactly 30% VF in our geometry. Use
generated geometry/mass evidence for quantitative comparisons.

New structure modes have their own starting values. For example, the Primitive
negative network uses a coarser 8/1/1 placement to remain connected at the rings;
it does not replace the original Primitive sheet default. Saved explicit inputs
are not silently retuned when new modes are added.

The additional families follow the scope of [Seshadri et al. (hybrid spokes)](https://doi.org/10.1007/s12008-022-01144-0)
and [Wu et al. (anti-tetrachiral spokes)](https://doi.org/10.1080/15376494.2020.1734888).
Their reported mechanical performance is not transferred to these generated
geometries. The implementation equations, validation limits and source mapping
are documented in the [geometry reference](../../system/references/airless_metamaterial_geometry.md).

This Primitive provider opts into a bounded 9-million-sample grid (including
closure padding); crossed struts allow 5 million for the common-envelope default,
and other providers retain the usual 4,251,528-sample cap. The
default STL took about 8 seconds and peaked near 2.7 GiB RAM on the development
host. Actual runtime depends on the machine; denser combinations can still exceed
the limit. Mesh connectivity and watertightness checks are unchanged.

Each viewer fits its first mesh automatically, with no automatic rotation.
Drag to rotate, scroll to zoom, or use the camera keys. Parameter updates keep
your view when the geometry, structure and envelope match, including after
reload. Changing these fits the new object once. **Fit**
fits that viewer only. **Expand** opens that same viewer in a larger overlay;
**Close** or Escape restores it without changing the camera.

The same fields and bounds are available to agents in the geometry contract.
`POST /api/design/validate` with `{"request": <geometry request>}` returns
`active_parameter_keys` and `effective_layout`. Use the active keys for the
chosen placement mode in an SDL search space; derived pitch/count values are
outputs, not additional independent variables. The generated receipt retains
the request and effective layout. This does not automatically replace a running
BO experiment's existing search-space contract.
`POST /api/design/layout` accepts the same request and additionally returns the
read-only `layout_mesh` and `unit_cell_mesh` (`geometry_validated: false`),
without creating jobs or files. A reference-cell preview failure is reported
separately as `unit_cell_error`; it does not discard the tire layout.

Hover a field label for its precise definition, or expand **Parameter guide &
sources**. A bow is not a curvature radius; attachment offset is not local spoke
inclination; axial twist is not a helical pitch. Wall thickness is an XY-section
width (including twisted webs), whereas crossed struts use a true capsule diameter.

The free radial span is `(outer diameter - bore diameter) / 2` minus the enabled
ring thicknesses. Circumferential spoke pitch is `360 / spoke count` degrees.
Counts change the arrangement; wall thickness changes the local geometry.

Published parameter studies inform the definitions, not a universal default:

- [Ali et al. (2022)](https://doi.org/10.1186/s44147-022-00093-5) distinguish
  honeycomb cell angle, inclined/vertical wall lengths and wall thickness. The
  expanded rolled honeycomb independently accepts cell angle and h/l. The angle
  is measured from the radial direction in the unwrapped plane; h is the
  tangential wall. Circumferential repeats fix scale, and radial rows are derived
  without automatic stretching to fit. Explicit radial stretch and grading are
  separate controls; boundary cells are clipped at the rings.
- [Andrä et al. (2025)](https://doi.org/10.3390/polym17040505) compare straight,
  curved and sinusoidal concepts and vary spoke geometry, count and thickness.
  Their material, scale and load conditions differ from a small printed prototype.
- [Phromjan and Suvanjumrat (2023)](https://doi.org/10.1016/j.heliyon.2023.e18984)
  study curved-spoke count and thickness. Our parabolic bow is not a reproduction
  of their tire. Twisted and crossed families remain experimental constructions,
  without a paper-validated preset.

- [Kim et al. (2024)](https://doi.org/10.1007/s40684-023-00587-4) study cylindrical
  Primitive TPMS spokes and compare re-entrant and honeycomb structures.
  **Re-entrant honeycomb** uses negative angles; **Primitive TPMS tire** uses a
  cylindrical nodal sheet. Neither choice guarantees an auxetic printed tire.
- [D’Aprile, chapter 4](https://iris.unipv.it/bitstream/11571/1532376/2/Tesi_PhD_Donato_DAprile_Defense.pdf)
  investigates Gyroid-based airless tires. **Gyroid TPMS tire** exposes angular,
  radial and axial periods plus **Sheet half-band**, the dimensionless c in
  `|f| <= c`. Increasing c thickens the sheet, but it is **not mm wall thickness**.

Numeric limits are software admission limits, not recommended experimental
ranges. The new honeycomb defaults are 30° and h/l=1; re-entrant defaults are
−20° and h/l=2. These are editable demonstration geometries, not paper optima.
Old `radial_rows` input is accepted for compatibility only; combining it with
an explicit angle or h/l is rejected. The receipt records derived wall lengths,
radial pitch and row count. See the [tire formula reference](../../system/references/airless_metamaterial_geometry.md).

**Check printability** uses the selected server-owned profile and local slicer.
It cannot upload, print or eject. Checks are immutable receipts, separate from
geometry; changing geometry or resolved profiles marks earlier checks stale.
`support_required` is true, false or null (unassessed). Required supports reach
per-job slicer options without changing saved defaults. The current workcell uses Bambu LAN registrations.
The conservative surface check does not exempt unverified bridges. Unknown
support removal is not a pass. Physical preparation requires a passed real slice.
An operator-verified `support_removal_verified: true` in the experiment specification
records a removal assessment; it cannot replace missing support toolpaths.

Earlier six-family Bambu Studio 02.07.01.57, X2D 0.4 mm, PLA, 0.2 mm layer validation
(before the expanded honeycomb and new metamaterial families):

- All six defaults generated valid STLs and G-code; the four planar defaults passed.
- Crossed struts produced support; removal remains unassessed.
- Twisted webs conservatively request support, but automatic slicing emitted none:
  that default is **not print-checked**.
- No physical output, support-removal or tire load test was performed. Prusa option
  mapping is tested; the six-family real CLI check used Bambu only.

New/changed geometry needs a fresh print check. Prior slicing evidence does not
certify the expanded honeycomb, re-entrant, Primitive or Gyroid tire defaults.

To generate a larger tire, use module `airless_tire_designer`, geometry
`airless_straight`, provider version `1.0.0`, and for example
`parameters: {"outer_diameter_mm": 70, "width_mm": 15}`. Omit the derived
`specimen_size_mm`; do not attach Gyroid wall/cell parameters. Existing fixture
limits still apply, so a 60 mm tire cannot enter a 30 mm experiment contract.

For tire spokes, resolution is a base setting: larger diameters or thinner walls
automatically refine the sampling grid without changing the dimensions or
thickness. The result shows the actual grid:

- **2D / Planar:** one XY section is triangulated, preserving the bore and cell
  holes, then extruded to the requested width. For example, 120 mm outer diameter,
  80 mm bore and 1.8 mm walls use a 201×201×1 section; increasing width does not
  copy that section into hundreds of voxels. Capsule-based spokes are checked
  against every final section edge: an entered 0.4 mm minimum must remain at
  least 0.4 mm after STL conversion. Small numerical undercuts are compensated
  in the spoke field, without changing saved inputs or ring attachment depths.
  If needed, bounded refinement increases XY resolution. The receipt records
  the verified lower bound and numerical allowance in `planar_wall_floor`.
  Intentional taper and wall ratios still determine the design's minimum width.
  This checks spoke width within the prescribed bore/outer envelope, not the
  longitudinal distance from an endpoint to that envelope. Internal ring/cell
  junction edges remain included; ring thickness is a separate design input.
  Rounded caps on a disabled-ring side are excluded and identified in the receipt.
- **3D / Spatial:** overlapping Z slabs retain the same global sampling spacing.
  The surfaces are welded without adding caps inside the tire. TPMS density is
  calibrated for the complete annulus and reused across slabs.

The existing generated-STL topology checks still apply. Working-memory, total
sampling and triangle budgets remain bounded; extreme combinations may still
require thicker features, fewer repeats or smaller dimensions. These limits do
not change your parameters or silently reduce resolution. Geometry validation
does not certify physical wall thickness or printability. The planar spoke
width check is not a thickness certificate for TPMS or other 3D surfaces.

`GET /api/design/printer-profiles` lists choices. Submit `profile_id` and a unique
`idempotency_key` to `POST /api/design/jobs/{id}/print-checks`; GET lists retained
checks with their `current` status. Paths and device commands are not accepted.

See the [mathematical/source catalog](../../system/references/metamaterial_geometry_catalog.md)
for formulas, conventions, physical-width tolerances, tested defaults, known
rejected crops/seeds and source/license notices. Implementations are independent;
no external generator source was copied. In particular GIBBON, LatticeQuery and
PyAuxetic are research references, not bundled dependencies or adopted licenses.

## API and existing agents

`GET /api/runtime/compute` reports the number of worker processes and
`geometry_threads_per_worker`. Large meshes split exact STL corner grouping,
duplicate-face detection, face checks and volume terms across CPU threads.
Each process can use up to eight geometry threads, sharing the available CPUs
across the configured processes. With 20 CPUs and three workers, each job
can use six threads. BLAS stays single-threaded. An inspection is reused only
within the same job on matching STL bytes. Cleanup that changes the mesh
requires an inspection of the new file.

Use `GET /api/design/jobs?limit=20&offset=0` for a page of summaries and
`GET /api/design/jobs/{id}` for the full receipt. For a read-only wall sample,
send `{"minimum_mm":0.4}` to `POST /api/design/jobs/{id}/thickness`.
Check the response's `stl_sha256` against the receipt before displaying markers.
See [job history and inspection](../../runtime/workspaces/design/README.md#job-history-and-inspection)
for limits and return fields.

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

The supplied catalog declares fourteen unit-cell and nineteen tire geometries. Use the enabled module descriptors in this installation to check which designs allow agent handoff. Specify the geometry, **actual XYZ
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

A single explicit geometry request fixes that design. A series and a reviewed search domain each have a separate contract. Existing
flat Gyroid wall-thickness/cell-size studies retain their established BO path.
BO excludes observations with conflicting fixed dimensions instead of assigning
their scores to new coordinates. Guardian checks the selected catalog request
and its final receipt. For example, BCC uses its strut diameter, not a fictitious
sheet thickness.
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

### Fixed geometry series

Use the [ORC comparison example](gui.md#compare-different-geometries). Review an ordered list of **2–100 specimens** with one set of outer dimensions. Each entry resolves to a saved final profile revision, one final `geometry_request`, or a catalog geometry with family-specific parameters. The same geometry can appear twice, with distinct specimen IDs. Keep the declared number equal to the list length.

For example, a Simple cubic strut uses `strut_diameter_mm` while a Schwarz P sheet uses `wall_thickness_mm`. Review each entry's representation, parameters and position. A fixed series cannot simultaneously request a supplied part, a single overriding shape or a BO domain. The [series resolver](../../runtime/workspaces/design/series.py) records the request and provider fingerprints. Check the [workcell queue](../concepts/workcell.md#plan-a-series-in-live) for the separate order in which physical tests were accepted.

### Search one parameter of a saved profile

1. Save a final profile. Record its ID, revision, representation, outer dimensions and fixed parameters. A useful example is **Simple cubic** with a 10 mm cell.
2. In **Experimental Setup**, edit the BO search space with **Edit in Chat**. Identify exactly one saved profile ID and revision, the numeric field and ordered bounds in its registered units. For example, vary only `strut_diameter_mm` from 1.6 to 2.2 mm. Avoid also locking the geometry as a fixed profile for this run.
3. Check the owner readback for the parameter, units, bounds and fixed design. Confirm the draft for the next run. Choose the BoTorch BO strategy, specify the specimen budget and initial LHS count, and review the route.
4. Check **Design** and **BO** after each result. The initial LHS size must be at least two for this search. It is bounded by the specimen budget. Integer parameters require integer endpoints and enough distinct values. A later acquisition depends on the accepted observations for this same family. A pending or rejected design cannot serve as a measured point.

The [domain validator](../../runtime/workspaces/design/setup_domain.py) binds the profile, provider, request and fixed family. The [catalog search](../../runtime/agents/bo/catalog_search.py) rejects incompatible settings. A domain that spans different families is outside this path. A graph version saved through [Setups](gui.md#save-and-load-an-experiment-setup) still requires fresh input and equipment review.

### Support-free workcell preparation

The reviewed support-free route can deliberately slice without supports while retaining an overhang warning. Inspect the final geometry hash, sliced layers and height, support state and pickup plan. The workcell review identifies the printer, selected station and any explicit duration limit. These choices apply to the reviewed request. A general printability warning remains meaningful.

The 22 December slicer check used **Simple cubic**, **Gyroid**, **Schwarz P** and an LHS Gyroid. All four generated 250-layer artifacts with support disabled and an overhang risk recorded. The bridge and Vision were simulated. See [physical and virtual evidence](gui.md#physical-and-virtual-evidence) for the separate limits of the hardware observations.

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
PYTHONPATH=. ../.venv/bin/python scripts/verify_design_workspace.py --output-root /tmp/design-check-unique
```

The root must not already exist. All mutable roots and worker bindings are
explicit and isolated. The verifier denies non-geometry tools before dispatch,
compares actual API/registered-agent request and STL hashes for TPMS/Spinodoid/
strut examples, verifies Specimen reuse, and retains receipts, previews, logs,
per-test XML and numerical/Serial regression evidence. It makes no LLM call.

Isolated validation on 2026-11-02 also completed a separate real configured
`endpoint:api-main` / `gpt-5.5` Design run through `AgentContext`, with no mock
fallback. This is bounded model/geometry evidence, not equipment execution.
The 2 November collection check covered 7,633 tests in that isolated environment. It did not run the full suite. Its counts and the specimen comparison noted at the time belong to that check. For the current behavior, inspect the [agent integration](../../runtime/tests/integration/test_design_workspace_agent.py), [fixed queue](../../runtime/tests/integration/test_catalog_queue.py) and [adaptive queue](../../runtime/tests/integration/test_catalog_search_queue.py) tests.
