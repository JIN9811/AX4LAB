# Seeed official soft gripper assets

Source: https://github.com/Seeed-Projects/reBot-DevArm/tree/d9d28a06b2636dad88e4286d12188f6bdba3b021/hardware/reBot_B601_RS/3D_Printed_Parts/Soft_Gripper

Copyright and licence remain with the upstream authors. Repository licence: CERN-OHL-W-2.0; full text in LICENSE.upstream. Original STEP files are bundled under source/.

Local changes, 2026-11-10: tessellated official CAD, rigidly registered mounting holes to the existing RS finger links, mirrored the opposite jaw, converted millimetres to metres. Geometry and transforms are recorded in import.json; reproducible conversion is tools/build_soft_gripper_assets.py. No shape scaling other than unit conversion and no simulated TPU deformation.
