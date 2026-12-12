# Robot45 main-model integration

Approved specification: promote the inspected `/ table \` outward 45-degree placement to the main model. Stand bottom footprint starts 50mm from world X=0 and is flush with table Y=±450mm. Official all-zero home and joint/motor mappings remain unchanged.

Implementation uses the existing isolated snapshot, then copies only verified changed files to the live workspace and distribution repository. No hardware commands, motor restart, model-generation hot reload into a live controller, or commit/push is part of this request.

- [x] Add regression checks for stand footprint, mounting rotation, official home, collision exclusions, and measured world/base transforms. Verify failure on the flat model.
- [x] Package the existing converted user STEP mesh in vendor/robot45. Add rigid stand visual/collision geometry and the approved mount transforms to model.py. Correct measured_kinematics.py to invert the complete mount rotation.
- [x] Verify layout, IK frame round trips, web export, gravity calculation, and existing relevant tests offline. Inspect home collision pairs without changing limits or disabling moving-link collisions.
- [x] Copy only these changes to live and distribution, preserving unrelated dirty files. Update table-layout documentation with dimensions, paths, scope and verification results.

Mount origin: left=(0.175, +0.39307790466239195, 0.056922095885517096)m; right uses negative Y. Local pitch=-pi/4; existing yaws left=-pi/2, right=+pi/2. Stand mass is unknown and omitted; fixed support geometry does not add load to moving joints.

Verification: 101 relevant tests passed in isolated ROS; 13 core checks passed again against the actual live source via a read-only mount. Both old/new static homes had zero collision pairs. Full collection blocked by missing lerobot in the isolated image; Python package installation confirmed the stand asset. No live controller restart or motor command was performed.
