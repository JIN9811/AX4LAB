# Spinodoid six-face and bimanual reorientation plan

> Execute inline using superpowers:executing-plans. User requested all six faces including two-arm adjustment after a virtual-only preview agreement.

**Goal:** Plan and replay placing the 25.6mm Spinodoid with each of six CAD faces up, including a collision-checked handover, in isolated virtual MoveIt.
**Architecture:** New pure geometry/model profile feeds a dedicated ROS planning client. Real MoveIt IK, OMPL, Cartesian and state-validity services; kinematic replay only. Use existing model/config as inputs without editing physical paths.
**Tech Stack:** Python, numpy/scipy, ROS2 Jazzy, MoveIt2, RViz.
**Spec:** Conversation: 25.6mm source STL; all six orientations; include two-arm handover; virtual only.

## Global constraints
- Source SHA256 fe7a9105dc80ee461358dca72826f1e23b545e50e09ae67c410e8552ed394ea4; source coordinates0..1; scale0.0256m/unit.
- Model axes define UP faces +X,-X,+Y,-Y,+Z,-Z. No reflected rotations.
- Domain176 only; no CAN, torque, motor clients, physical execution actions or physical startup.
- Keep collision checking between arms, cameras/mounts, table and payload. Finger contact exemptions only during grasp/transfer; restore after release.
- Preserve payload world transform across ownership transfer; receiver close before donor open; no physics/grasp-success claims.
- Report failures by stage; never count geometric pose candidates as successful robot plans.

## Review focus
1. Stale physical/virtual graph mixing: domain guard and no action execution endpoints.
2. Transformed or off-centre mesh: centered box offset and exact mesh offset agree.
3. Ownership changes: invariant world pose, no interval with neither simulated grip.
4. Opening and donor withdrawal: dense validity checks; restore pair checks.
5. Continuity: each path starts at previous endpoint, opposite arm fixed, actual FK errors at targets.

### Task1: Geometry and model
Files: module rebot_vr_mock/bimanual_reorient.py, tests/test_bimanual_reorient.py, assets/spinodoid and config/spinodoid.json.
- [x] RED tests: six proper rotations, face normal up, bottom height, offcentre grasp transform, handover invariance, invalid model/face/transfer rejected.
- [x] Implement face_rotation/placement/grasp/transfer geometry plus model hash/units loader.
- [x] GREEN focused tests; diagnostic geometry.

### Task2: Isolated planning
Files: tools/reorient_planner.py, tools/reorient_virtual.launch.py, tests/test_reorient_planner.py.
- [x] RED: guard wrong domain, ownership transfer order and failure retains donor, no replay of discontinuous trajectories.
- [x] Plan pick/close/lift, donor carry, receiver approach/close, transfer, donor open/retreat, receiver carry/place/open/retreat/home using real MoveIt services.
- [x] Joint state validity/Cartesian fractions, TCP errors and object bottom verified; save every stage and failure.
- [x] Direct routes plus forced handover test; all six target orientations attempted.

### Task3: Replay/UI/CLI
Files: tools/reorient_virtual.py, tools/reorient.py, virtual RViz config.
- [x] CLI start/status/stop, plan --face all --handover, replay; model sphere menu, perface replay.
- [x] Replay checked joint paths and exact payload pose in domain176 only; clear simulation label.
- [x] Validate ROS graph has no motor execution controller, menu endpoints available.

### Task4: Evidence and delivery
- [x] Run six-face planner matrix, report success/failures and path/endpoint metrics.
- [x] Docs: source/model scale, face mapping, workflow, references, commands and limits.
- [x] Required scoped regression suite; fresh final reviewer; fix important findings with RED/GREEN tests.
- [x] Mirror only task files to runtime and distribution; verify hashes. No physical restart, commit or push.
