# Airless Tire Spoke Designer

Status: geometry design approved on 2026-11-16; the user additionally requires
printability/support checks for both this module and the existing Design loop.
Implementation has not started.

## Intent and agreed scope

Add an independent **Airless Tire Designer** module to Design Workspace, displayed
below Metamaterial Unit Cell Designer. It designs the supporting spokes, not a
complete road tire. The user selected parameter-driven design and requested a
distinction between 2D and 3D geometries.

The module owns its descriptors, providers, parameters and profiles. Disabling
or removing the unit-cell module must not disable this module. Reuse the common
catalog, typed-field renderer, job queue, CPU pool, artifact store and STL viewer.
Do not reuse the unit-cell module as a required runtime dependency.

## Approaches

- **Parameterized families — selected by the user.** Choose a family and edit
  typed dimensions and shape parameters. The same contract is usable through
  the GUI and agent-facing API.
- **Freehand cross-section editor — not selected.** Drawing and constraining
  arbitrary curves would add a separate CAD editing project and is out of scope.
- A module nested inside Unit Cell Designer is explicitly rejected by the user.

## Meaning of 2D and 3D

The user approved the following interpretation and initial family scope.

- **2D / Planar:** a spoke network defined in the radial XY plane. Its shape is
  constant along the axial Z direction. Show its actual closed cross-section in
  a 2D view and export an SVG in millimetres after the solid passes validation.
  A positive width extrudes the same section to a solid STL; never export a
  zero-thickness STL.
- **3D / Spatial:** spokes vary or connect across the axial width. Initial
  families are a continuously twisted spoke web and a crossed spatial strut
  network. These are real geometry differences, not camera/view changes.
- Viewer controls are separate: a front view of a spatial structure is still a
  3D design. Its Z=0 section, if displayed, must be labelled as a section and not
  as an equivalent planar design.

## Initial families and inputs

| Design type | Family | Additional design inputs |
| --- | --- | --- |
| 2D | Straight spokes | Circumferential endpoint offset |
| 2D | Curved spokes | Tangential bow amplitude, endpoint offset |
| 2D | Sinusoidal spokes | Wave amplitude, integer wave count |
| 2D | Honeycomb spokes | Radial cell-row count, circumferential repeat count |
| 3D | Twisted spokes | Axial twist angle, in-plane bow amplitude |
| 3D | Crossed spatial spokes | Axial bay count, circumferential connection offset, strut diameter |

Common inputs are inner diameter, outer diameter, axial width, spoke count
(or family-specific repeats), spoke thickness (or strut diameter), phase angle,
inner/outer connection-ring enable flags and their radial thicknesses.
Show only the active family's inputs. Never use a single ambiguous "curvature"
value with different physical meanings between families.

Diameter convention: inner diameter is the central bore diameter and outer
diameter is the support assembly's outer diameter, including enabled rings.
Ring thicknesses consume the radial gap. Ring ends and spoke ends must overlap
by a controlled geometric construction, not touch only along zero-area faces.
All dimensions are millimetres; angles are degrees; counts are integers.

Builder-proposed demonstration defaults: outer diameter 60 mm, inner diameter
30 mm, width 20 mm, 16 spokes, 1.8 mm planar spoke thickness and 2.4 mm rings,
both rings enabled. Spatial strut diameter starts at 2.4 mm. Family-specific
defaults must pass real geometry checks before being shipped. These are small
demonstration dimensions, not literature optima or validated tire dimensions.

## Interaction

Use the existing visual style and dynamic module cards. The tire card follows
the unit-cell card vertically; ordering comes from validated display metadata,
not a hard-coded second card or an alphabetical coincidence.

Inside the selected module, use **Design type: 2D / 3D**, then **Pattern**, then
the descriptor-generated parameter fields. Keep explanatory material in the
existing collapsed parameter guide. No new wall of text in the main form.

Profiles remember the module, design type, family, parameters and revision.
Switching type does not submit a job, mix inactive parameters, or destroy a
saved profile. Restore per-family draft values when switching back. The existing
STL color selector remains a viewer-only setting.

## Integration and geometry contracts

Use `airless_tire_designer` as the independent module ID and uniquely namespaced
geometry IDs. Existing `/api/design/*` discovery, contracts, validation, jobs,
profiles and artifacts remain the public route; do not create a second server
or a parallel generation path. Expose design type and parameter units/defaults
in those contracts so an agent need not infer them from labels.

Current code assumes a user-entered `specimen_size_mm` box and defaults to
30 x 30 x 30 mm. For this module derive the normalized bounding box from
outer diameter and width instead. Keep that internal field for existing artifact
and job contracts, but do not show a contradictory editable specimen-size field
in the tire UI. An explicitly supplied conflicting box is an error, not an
instruction to clip or scale the tire. In-plane phase rotation is supported;
arbitrary whole-object X/Y rotations and rotated-box estimation are out of scope.
Descriptor-controlled dimension semantics must leave old modules unchanged.

Keep the established final-only STL route and final-mesh viewer. A planar SVG
is an additional artifact from the same normalized request, with a digest and
identity in the receipt, not a separately generated low-resolution geometry.
Publish it only with a successful final STL job. This initial release has no
SVG-only job, transient failed-design preview or partial-success receipt.
Add the artifact's MIME type and safe download handling without broadening
arbitrary file access or executable metadata support.

The Design Agent uses the same module-aware request contract and generator for
connected final STL geometry. This feature does not automatically convert the
existing compression experiment to a tire test, choose a tire-specific objective,
or launch specimen manufacture. Existing manufacturing review stays in place.
Invalid/disconnected results must not masquerade as accepted manufacturing artifacts.

### Added requirement: printability and support-aware printing API

The user requires printable designs and explicit communication of required
supports to the printing API, including the existing Design -> Specimen ->
printer loop. Merely generating a manifold STL is insufficient. This is a
shared manufacturing contract, not a tire-only exception.

- Check the actual STL against the selected printer, nozzle, layer height,
  material/process profile, bed envelope, minimum features, bed contact and
  supported/unsupported geometry. Prefer the axial direction as build Z for
  planar spokes. Preserve the chosen geometry and do not silently reorient it.
- Provide a separate, immutable print-check result tied to STL SHA-256,
  orientation and resolved machine/process/material configuration hashes.
  Geometry receipts retain `manufacturing_ready: false`; they do not change
  meaning or acquire profile-dependent mutable evidence.
- Carry a versioned `printing_requirements` object through Design/Specimen and the existing
  `printer.prepare` payload. It includes `printable: true|false|null`,
  `support_required: true|false|null`, `support_reason`, build orientation,
  configured support settings and evidence references. Null means unassessed,
  never false. `printable: true` means the documented profile-based mesh and
  real-slicer checks passed, not that a physical test has been performed.
- Required supports must be applied to the effective per-job slicer profile,
  not merely mentioned in a report. Record the resolved setting and resulting
  slicing evidence. Do not overwrite the user's saved printer defaults.
- Unknown profile/evidence, inaccessible support removal, unsupported provider
  settings, or failed slicing cannot be reported as printable. Show the actual
  unmet requirement. All six default patterns must have verified, supported
  preparation paths under the explicitly recorded validation profile before
  they are described as print-checked.
- Expose a bounded print-check operation on an existing successful Design job;
  it uses existing local slicing runners and server-owned profile resolution.
  It may create G-code, but cannot upload, start printing, eject or contact a
  device. Changing geometry/profile/orientation invalidates the old print check.
- Apply the same actual-mesh, process and support checks to the current Gyroid
  loop and all installed Design geometries. Replace a blanket non-Gyroid
  `family_manufacturing_evidence_unavailable` rejection with actual evidence;
  missing evidence is still unassessed and a demonstrated failure is still a
  failure. Preserve specimen/fixture checks, design variables and BO objectives.
- Separate deterministic mesh/process preflight from final slice verification.
  Design carries the preliminary result; Specimen uses the same preparation
  route to obtain slicing evidence. Upload/print-start requires the applicable
  final check. A valid preflight with pending slicing is not an automatic stop
  and is not labelled final printability success.
- Do not retroactively invalidate historical artifacts or interrupt/re-slice a
  job already printing. Apply the shared contract at the next normal preparation
  boundary. Virtual test-mode evidence remains explicitly simulated and cannot
  authorize a physical print or claim a real-slicer verification.
- Direct legacy printer API callers without this optional object keep their
  established behavior; every newly prepared Design-loop request supplies it.
  No arbitrary one-cycle stop, new objective or tire experiment is introduced.

## Geometry, validation and boundaries

Use independent code-owned mathematical providers. Reuse pure numerical utilities
where useful, but not another module's enable state or its installed descriptors.
The builder will choose bounded field/contour algorithms and document the exact
formula and dimensional meaning for each family before implementing it.

- Validate positive radial gap after rings, positive width/thickness, count
  bounds, finite values and feasible endpoint geometry before admission.
- Preserve the common resolution/memory/queue bounds. Detect undersampled thin
  features and explain which dimension/resolution needs adjustment; do not
  silently change thickness, dimensions or spoke counts. The STL-generation
  hotfix treats resolution as the base sampling setting: refine unresolved thin
  features within the same total grid budget and disclose the actual grid in the
  receipt and GUI. Already-resolved requests keep their original grid.
- Final STL must retain current watertight, positive-volume, envelope, source
  identity and single-component checks. Do not loosen unit-cell validation.
- Ring switches remain independent. If a ring-free configuration consists of
  separated spokes, the whole generation job fails with an explicit
  connected-geometry message; no new SVG or accepted STL is published.
  The draft remains editable. Do not silently add a ring or discard components.
  A separate multi-body or SVG-only export contract is outside this initial change.
- A planar contour artifact must contain closed, finite paths in the declared
  mm coordinate system; SVG is generated data, never user script/HTML.
- Do not claim that a mesh pass proves stiffness, fatigue life, self-intersection
  absence, printability or vehicle suitability. Preserve unchecked fields and
  `manufacturing_ready: false`.

No FEA, automatic topology optimization, freehand CAD, tread, rim/bolt pattern,
material models, multi-material export, physical printing or hardware operation
is included. Profile-based printability and slice-only verification are included;
real-world printing/strength guarantees are not. No server restart or experiment
changes occur during development.

## Evidence and validation scope

Use isolated mutable stores and no device/network calls in tests. Cover:

1. Independent discovery/order and operation with Unit Cell Designer disabled.
2. Type/family-specific fields, invalid values, parameter restoration and profile
   save/reload; current unit-cell profiles and rendering remain compatible.
3. Real final geometry for all six shipped defaults, a non-default size, ring
   combinations, and at least one invalid/undersampled input per applicable rule.
4. Same request through GUI/API/Design Agent gives the same normalized identity
   and geometric dimensions; a bogus bounding box is rejected.
5. 2D sections remain constant across interior Z slices; twisted/crossed spatial
   families demonstrably change or connect across width at nonzero settings.
6. SVG and STL artifacts belong to the same immutable request and stay available
   after profile changes and reloads. An invalid STL cannot be handed off.
7. Short browser checks for selecting both design types, editing, generating,
   saving/reloading, viewing and downloading; no long full-system hardware test.
8. Printability/support yes, no and unknown cases; required supports reach both
  supported slicer adapters, conflicting/unsupported settings are visible,
  legacy direct API requests without the new contract keep their behavior, and
  stale STL/profile evidence is never reused. Include old Gyroid-loop and other
  family requests, simulation/physical evidence separation, and a currently
  printing resume state. Run bounded real slice-only checks and assert
  upload/start/ejection transports are never invoked.

Update user-facing Design Workspace documentation and the installed-provider
contract. Include new assets in the explicit distribution manifests. Do not
merge, push or restart the operating server without a separate deployment step.

## Research basis and attribution

References support geometry families and meaningful parameters, not our exact
defaults, equations, software implementation or performance predictions.

- [Andra et al., Polymers 2025](https://pmc.ncbi.nlm.nih.gov/articles/PMC11859909/)
  compares straight, curved and sinusoidal spoke concepts and studies geometric
  parameters. Use mathematical ideas only; do not copy implementation code.
- [Multi-Objective Optimization, Machines 2022](https://www.mdpi.com/2075-1702/10/12/1183)
  studies spoke thickness, curvature-related geometry and width. Its phrase
  "three-dimensional stiffness" is not evidence that every spoke is a spatial
  lattice. Our 3D classification is defined explicitly above.
- [Yang et al., Applied Sciences 2024](https://www.mdpi.com/2076-3417/14/13/5425)
  provides a parameterized honeycomb-spoke example. Our initial uniform geometry
  does not reproduce that paper's gradient optimization or measured results.

Twisted and crossed spatial families are proposed AX4LAB parameterizations.
They must not be labelled as exact replicas of a cited paper or commercial tire.
