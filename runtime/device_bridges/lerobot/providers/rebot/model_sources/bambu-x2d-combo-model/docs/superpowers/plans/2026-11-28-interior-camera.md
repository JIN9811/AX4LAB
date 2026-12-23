# X2D camera-visible interior refinement

> Execute inline, extending the existing approved photo-based model; no hardware operation.

**Goal:** Improve the internal surfaces seen by robot cameras; retain the machine coordinate and travel contracts.
**Architecture:** Official maintenance photo references → FreeCAD link-local solids → the existing common model → Blender/USD/URDF. Emissive chamber lighting is shared in metadata; renderer-specific light power remains explicitly uncalibrated.
**Tech Stack:** FreeCAD, Python, Blender, OpenUSD.
**Spec:** User: internal design matters because the camera sees it; existing model requirements in README.md and docs/assembly-photo-audit.md.

## Constraints
- No physical robot/printer commands or live robot workspace changes.
- Preserve joint frames, nozzle datums and ranges.
- Photograph-derived dimensions remain estimates; no invented claim of factory CAD.
- Do not add photographed transport fixtures as installed mechanisms.

## Work
- [x] Check installed references for bed supports, Z guides, purge wiper and chamber camera; retain source URLs.
- [x] Replace supported simple internal shapes, remove superseded geometry, preserve link attachment.
- [x] Give the visible LED actual emissive/light representation in Blender and USD; label intensity uncalibrated.
- [x] Render open-front and oblique robot inspection views with RGB and metric axial depth; record synthetic camera poses and intrinsics, not claimed D405/D555 calibration.
- [x] Verify unchanged kinematics, regenerated formats and camera outputs; document remaining cable/hidden-structure uncertainty and refresh archive.

## Review focus
Moving-bed parts must follow bed_z; fixed supports must stay fixed. No duplicate obsolete grilles. Chamber light must not leak through opaque geometry. Camera depth is metres along camera optical Z and is not a simulated RealSense measurement. No estimated dimension is silently reclassified as measured.

## Result
24 photo-based internal parts replace 24 superseded parts. Same kinematic contract; 467 visuals and 137 common collision meshes. Offline geometry, MoveIt and Isaac checks passed. Three synthetic camera views retain RGB, optical-Z depth and camera parameters. Full cables, surface photometry and actual-camera calibration remain explicitly incomplete. No live equipment was commanded.
