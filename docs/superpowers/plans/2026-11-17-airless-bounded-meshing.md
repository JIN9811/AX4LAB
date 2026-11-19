# Airless bounded meshing implementation plan

> **For agentic workers:** Use superpowers:executing-plans task-by-task.

**Goal:** Generate thin planar tires without a dense 3D grid and resolve spatial tires with bounded working memory.

**Architecture:** Descriptor-selected host meshing strategies retain the existing field providers, API, source fingerprints and STL checks. Planar fields use one XY section, contour triangulation and exact axial extrusion. Spatial fields use overlapping Z slabs, global coordinates/calibration and a welded surface without internal caps.

**Tech Stack:** NumPy, scikit-image, trimesh, mapbox-earcut.

**Spec:** User-approved 2D extrusion and 3D resource countermeasure in the current conversation.

## Global constraints

- Preserve dirty work, unrelated modules, current API and immutable artifact identities.
- Do not lower feature sampling, alter geometry parameters, certify printability or run equipment.
- Bound working samples, total samples and output triangles; reject unsupported sizes explicitly.
- Integrate only the nine installed airless families; other providers retain their existing path.

## Review focus

- Holes, disconnected pieces and extreme widths remain faithful in planar extrusion.
- Chunk seams must not create duplicate internal caps or cracks.
- TPMS VF is calibrated once for the entire annulus, not independently per slab.
- Rotations, empty slabs and global end caps must match monolithic sampling.
- New numerical code/dependencies are packaged and fingerprinted; old artifacts remain readable.

### Task 1: Planar extrusion

Files: new `runtime/workspaces/design/planar_meshing.py`; engine/catalog/airless provider integration; `test_airless_bounded_meshing.py`.

- [x] Reproduce the user's 142/82/15 mm, 0.4 mm honeycomb failing the old resource check.
- [x] Add descriptor strategy validation and a bounded single-section grid, contour hierarchy, hole-aware triangulation, axial extrusion.
- [x] Verify connected watertight output, bore, exact width, section SVG and unsupported-budget rejection.

### Task 2: Spatial slabs

Files: new `runtime/workspaces/design/chunked_meshing.py`; engine/catalog/descriptors; same tests.

- [x] Add dense-vs-chunked tests for twisted, crossed and TPMS fields, including rotation and small slab sizes.
- [x] Implement globally indexed overlapping slabs, external-only closure, mesh welding and total-work/output caps.
- [x] Verify volume/bounds equivalence, watertight seams and identical VF calibration across slabs.

### Task 3: Integration and measurement

Files: dependency locks/distribution manifest; Design docs.

- [x] Run targeted airless/API/distribution tests and actual thin-wall generation with peak RSS measurement.
- [x] Obtain a fresh numerical-code review, resolve important findings and repeat affected tests.
- [x] Apply verified changes to the idle development server; validate GUI/API generation without equipment actions.

## Decisions / progress

- Native execution follows the user's explicit implementation request; no separate design-approval pause.
- No commit or push in this request; preserve existing uncommitted work.
- Tests: 160 targeted unit/distribution checks passed; 51 API/service/distribution checks passed plus both updated section-artifact checks; 34 Design JavaScript checks passed.
- Fresh review identified overlap/retry work accounting: retained a 192M unique-lattice cap and added a separate 384M processed-point cap covering overlaps and regularization retries. Added its regression test and nested-hole/island coverage.
- Contours simplify only below STL roundoff; internal cap-diagonal flips remove numerical slivers without moving boundary vertices. All nine defaults and legacy row-fitted honeycomb cases pass serialized topology checks.
- Local measurement: 142/82/15 mm honeycomb, 0.4 mm walls: 3.559 s, 1068.75 MiB peak RSS, 56,440 triangles, 1066×1066×1 samples. Thin twisted web, 0.6 mm walls and 10° twist: 38.225 s, 3453.08 MiB peak RSS, 2,756,104 triangles, 712×712×76 global samples in 13 slabs. RSS includes library baseline and final STL validation, not just field buffers.
- Main development server was idle before applying files. Automatic reload stalled in graceful shutdown; SIGINT to the old worker completed shutdown and its existing supervisor started the new worker. No hardware commands were issued.
