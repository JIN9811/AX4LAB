# Airless research expansion implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Preserve the existing dirty baseline; no blanket commits.

**Goal:** Expand usable tire cells, material structures and layouts through the existing GUI/API.

**Architecture:** Shared mathematical providers with independent dynamic descriptors. Keep final generation, reference previews, validated contracts and immutable artifacts on the existing routes.

**Tech Stack:** Python/NumPy/SciPy/scikit-image/trimesh, descriptor JSON/YAML, vanilla JS/vtk.js, pytest/Node tests/Playwright.

**Spec:** docs/superpowers/specs/2026-11-18-airless-research-expansion.md

## Global Constraints

- No hardware, experimental-loop changes, commits/pushes or automatic active-run changes.
- Preserve old explicit inputs and all nine existing families; no hidden wall/VF reinterpretation.
- Independent tire module, existing three columns, manual-only viewers and latest-response-wins previews.
- Physical mm, dimensionless nodal band, relative density and strut diameter are separate concepts.
- Never relax mesh validity, silently remove components, or assert mechanical/print certification.
- Edit with apply_patch in the existing feature worktree; baseline snapshot is /tmp/ax4lab-airless-expansion-baseline-Az4rM7.

## Review Focus

- Switching structure must not reuse inappropriate hidden controls or relabel an old STL.
- Cell mapping must close at the angular seam and preserve bore/rings.
- Wall-target and VF modes must report achieved/calibrated evidence, not assert incompatible targets.
- Gradients/zone interfaces must not create unjoined surfaces or change envelope dimensions.
- Catalog/API packaging must include every new provider; removing the other module must not break discovery.

### Task 1: Spatial topologies and material structures

**Files:** providers/airless_tpms.py, airless_density.py, airless_preview.py; new airless_spatial.py/airless_material.py as needed; new spatial geometry descriptors; existing two TPMS descriptors; tests/unit/test_airless_spatial_expansion.py.

**Interfaces:** Existing provider preflight/sampling_shape/generate_field/describe_parameters/layout_mesh/unit_cell_mesh hooks. New TPMS IDs airless_tpms_diamond, airless_tpms_iwp, airless_tpms_neovius, airless_tpms_fischer_koch_s. New beam IDs airless_bcc, airless_fcc, airless_octet. Representations cylindrical_sheet (legacy), network_positive, network_negative; physical wall mode as density_mode=wall_thickness with wall_thickness_mm where supported. Preserve old default representation.

- [x] Write failing tests for discovery, complementary network fields, VF calibration, representative mm target evidence, seam closure and independent unit preview.
- [x] Run focused tests and record expected missing-feature failures.
- [x] Reuse nodal/gradient/cell_graph functions; family-aware sampling bounds, physical-space wall handling and bounded annular graph mapping. Add descriptors with active controls and provenance; final generation and previews share geometry equations.
- [x] Run focused tests, representative real STL and existing TPMS/preview regressions. Report exact supported and rejected cases. Do not commit the dirty baseline.

### Task 2: Planar cell families and tire assemblies

**Files:** new providers/airless_planar_cells.py and airless_assembly.py; narrow hooks in airless.py/airless_preview.py/airless_parameters.py; new rhombus, anti-tetrachiral and layered descriptors; tests/unit/test_airless_layout_expansion.py.

**Interfaces:** Same existing provider hooks. New IDs airless_rhombus, airless_antitetrachiral, airless_layered. Layered parameters distinguish radial/axial assembly, zone families, split fraction, joining-band thickness and phase offset; cell parameters are separate from assembly controls.

- [x] Write failing tests for new families, changed node radius/ligament width/rhombus angle, seam closure, radial and axial zone changes and explicit join geometry.
- [x] Observe failures. Implement geometry and descriptors, reusing capsule fields and planar wall-floor checks where applicable. Add bounded unit previews and layout display.
- [x] Run public contracts, representative valid STL, invalid/overbudget inputs and existing planar regressions. Report source/default provenance and mathematical limitations.

### Task 3: GUI/API integration and research crosswalk

**Files:** web/static/design_workspace.js, web/templates/design.html, contracts.py, distribution-files.json, docs/gui/design_workspace.md, system/references/airless_metamaterial_geometry.md, tests/js/design_workspace.test.cjs, focused API/UI tests.

**Interfaces:** Descriptor representations and parameter sections from Tasks 1–2. Surface the existing representation selector in annular mode, with concise Sheet / Solid network (+/−) / Strut / Extruded wall labels. Never invent unsupported options.

- [x] Add failing GUI tests for visible structure selection, preservation of per-mode drafts and emitted requests; then implement the narrow rendering change.
- [x] Update API/distribution and docs with implemented family/parameter/source/default crosswalk; distinguish unavailable work from shipped controls.
- [x] Verify GUI on isolated server, independent preview refresh, save/load and accepted-result staleness. Generate selected real STL without hardware.
- [x] Review the complete scoped delta against the baseline, apply only verified files to operating checkout and verify served GUI/catalog. Report any pending restart explicitly; no implicit completion claims.
