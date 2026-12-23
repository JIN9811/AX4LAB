# X2D Combo dimensioned, articulated asset

Authorized scope: standalone model, using Walid Mafuj's GrabCAD F3D plus Bambu Lab dimensional references. No changes to the running robot environment.

1. Preserve the downloaded archive and source hashes. Convert its separate BRep components without merging the printer into a solid box.
2. Measure source geometry before applying independent printer/AMS corrections. Record official nominal dimensions separately from unverified construction details.
3. Add a Cartesian kinematic tree: base → Y gantry → X toolhead; base → descending Z bed. Also separate the front door and AMS lid. Keep fixed rails fixed and moving supports attached to the correct group.
4. Export metre/Z-up USD and URDF with moving collision geometry, plus a GLB and an interactive local preview. Preview travel is based on printable travel, not claimed firmware hard limits.
5. Check all exported meshes, transforms, dimensions, joint signs, and preview controls. Document the remaining physical measurements needed for close-clearance robot manipulation.

Revision after user review: support both MoveIt and Isaac Sim from one physical description, improve geometry using indirect dimensional evidence, and do not substitute arbitrary clearance offsets for real dimensions.

6. Replace the rough sheet/tab with Bambu Studio's X2D bed mesh and preserve upstream provenance.
7. Correct nozzle/lid/rod relationships using the X2D slicer clearances, official nominal height and MakerWorld's published X2D glass thickness; explicitly retain the remaining datum assumptions.
8. Share triangle surfaces between URDF/FCL and USD/PhysX. Supply a common equipment-state adapter without connecting to existing hardware processes.
9. Test actual MoveIt RobotModel/FCL and Isaac Sim PhysX in independent processes: head/bed coordinates, door opening, moved collision surfaces and a synthetic object resting on the bed.
10. Report dimensional uncertainty separately from simulator compatibility. Preserve the original CAD and document every derived correction.

## Official-photo geometry revision, 2026-11-28

User requested actual component geometry from official website photographs, plus research on receiving printer positions. Continue within this independent asset; no live robot/printer connection.

- [x] Replace the generic toolhead with traced front/rear photo silhouettes, annular fan, actual rear perforations, guide-rod bores, dual heatbreak/sock assemblies, side fans and camera. Retain the existing indirectly derived (not calibrated) nozzle datum.
- [x] Correct X guide rods to a vertically stacked arrangement, add carriage/belt and Z nut/support detail. Lead-screw thread pitch is unverified and not reconstructed.
- [x] Refine heatbed layers, knobs and fixing points; preserve official plate silhouette. Exact chamber duct depth/attachment remains unverified, so no invented replacement duct was added.
- [x] Export shared surfaces to USD and URDF; pass rod/nozzle regressions, valid FreeCAD solid generation, independent MoveIt FCL and Isaac PhysX checks.
- [x] Record photo provenance and dimensional assumptions; write the separate printer-position telemetry report.
- [x] Complete visual close-up checks: front/rear shell, cover removal, bed and overall interior; no browser console errors. Package refreshed after these checks.

Implementation choice: produce reusable FreeCAD solids with holes and chamfers, tessellated to retained JSON plus STEP for rebuildability. Existing external shell and AMS remain sourced from the retained CAD where the available references do not justify replacing them.
