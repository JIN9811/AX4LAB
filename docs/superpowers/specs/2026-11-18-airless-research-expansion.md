# Research-backed cell and tire expansion

Approved scope: the user accepted the expansion table, then explicitly added
selection of internal solid versus wall structures. This continues the existing
parameter-driven independent tire module; it is not a new workspace layout.

## Intent and constraints

Enable SDL exploration of cell topology, material distribution and annular
placement through the same dynamic GUI, saved profiles and Design-agent API.
Keep Unit cell | Tire | Final result, equal-height viewers, manual cameras and
the immutable last accepted result. Do not operate hardware or modify the loop.
Work in the existing airless worktree, preserve its dirty baseline, and do not
commit/push unrelated work. Old explicit requests must preserve their semantics.

## Selected approach

Reuse shared equations/graphs with independent module descriptors and a common
annular mapper. Copying a separate mathematical implementation per tire family
would diverge; a new general CAD editor is outside the parameter-based request.
Unit-cell-module removal must not break the tire module.

## Structure and topology

- TPMS: Primitive, Gyroid, Diamond, I-WP, Neovius and Fischer–Koch S.
- Spatial beam graphs: BCC, FCC and Octet, distinct from existing crossed spokes.
- Planar additions: Rhombus and anti-tetrachiral alongside the current five.
- TPMS structure selector: sheet, positive solid network, negative solid network.
  Legacy `cylindrical_sheet` means the existing nodal band, unchanged. A physical
  wall target is a separate calibrated mm mode, never a relabelled band value.
  VF and wall are alternative controls, not independently enforced constraints.
- Struts expose diameter; planar cells expose in-plane wall thickness. Neither
  is disguised as a TPMS sheet. These choices change STL geometry, not slicer infill.

## Parameters and placement

Cell-specific dimensions, angles and thickness controls remain distinct from
tire OD, bore, width, ring dimensions, CH/CR/AC, counts/pitches and phases.
Expand tire layout with two-zone radial or axial cell assemblies, independently
selected planar cell families, zone wall widths, split fraction, phase offset,
and an explicit joining band. Include uniform/graded controls and ring-junction
rounding where numerically supported. Never silently pretend a smooth implicit
blend is an exact circular fillet or a structural-strength guarantee.

Default parameters must generate connected watertight STL under bounded host
limits. Invalid alternate inputs fail explicitly without remeshing into another
design, deleting components or inventing printed/mechanical validation.
The supplied wall-floor acceptance remains scoped honestly to planar paths;
new physical TPMS walls require numerical width evidence and clear limits.

## Research traceability

Each family documents equations, units, defaults and parameter coupling. Separate
paper-reported values, inferred mappings and AX4LAB choices. Tire topology
extension from a known cell equation is not proof of a tested tire in that paper.
Primary references include Kim 2024 (10.1007/s40684-023-00587-4), Seshadri 2023
(10.1007/s12008-022-01144-0), Wu 2021 (10.1080/15376494.2020.1734888), Zhou 2025
(10.1186/s10033-025-01235-5) and Sim 2021 (10.3390/app11052369). Do not copy
publisher figures or code. Keep long explanations in the collapsed guide/docs.

## Acceptance

Catalog discovery and active parameter contract; saved profile and agent roundtrip;
independent parameter changes affect actual geometry; angular seam closure;
bounded previews; representative final STL with preserved bore and envelope;
structure choices visibly and numerically differ; existing behavior regressions.
No experiment/hardware actions. Apply tested code to the operating checkout only
after preserving its current state and checking for conflicting edits.
