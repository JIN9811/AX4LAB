# User-supplied 45-degree robot stand

Source: user's `robot45_FINAL.stp`, downloaded from Google Drive on 2026-11-29.
Canonical source/mesh: `robot45_FINAL.stp` and `robot45_FINAL.stl`.
The existing `robot45.stp` / `robot45.stl` paths are relative symlinks so URDF,
installed ROS package paths, and older preview URLs remain valid.
The final mesh is tessellated at 0.08mm / 0.16rad, in metres and in
the robot `base_link` frame, centred on the four mounting holes (170 × 90mm).
`cad.json` records the millimetre-to-metre conversion and CAD frame transform.

The approved main installation is `/ table \`: local mount pitch −45°,
left/right yaw −90°/+90°. The base origin is 56.922095885517mm above the
table. The stand's tabletop-contact footprint is 250 × 113.137mm; its
full side profile also includes the sloping top edge. Placement uses the
bottom contact footprint, not the robot base or the full mesh bounding box.

These are user-provided assets, not an official Seeed stand. Mass, material,
bolt strength and load capacity are unspecified. The stand is a fixed
visual/collision link with no invented inertia.

The four 9mm mounting holes have the exact same centers as the previous CAD.
Robot mount transforms, table clearance and 45-degree orientation are unchanged.
The final shape has 35,138 triangles; both visual and collision use this mesh.
Source provenance and SHA-256 values are in `cad.json`.
