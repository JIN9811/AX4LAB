# FoundationPose robot integration implementation plan

> **For agentic workers:** Use superpowers:executing-plans; one final independent review.

**Goal:** Use the reviewed YOLO + FoundationPose result in the existing scan/pick/place path.
**Architecture:** RGB-D + YOLO instance mask → official pinned FoundationPose → one model pose and CAD bounds shared by collision box, TCP candidates and placement. Existing executor remains authoritative.
**Tech Stack:** Python, NumPy, official FoundationPose CUDA, ROS 2 Jazzy, MoveIt.
**Spec:** User approved the saved 30 mm TPMS STL result and requested robot integration. Keep existing control behavior. No new physical pick this turn: right arm currently holds a specimen.

## Global constraints
- No changes to motor owner, torque, gains, VR, IK solver or AGENTS.md.
- No RViz restart, no automatic actuation, no overwriting attached objects.
- Runtime and distribution files must match verified worktree files; retain old yolo_obb backend.
- Object frame is not TCP: derive grasps from model centre and face axes. All lengths metres.
- No fallback to stale geometry when pose estimation fails.
- No commit/push requested; dirty tree contains pre-existing work.

## Review focus
- Non-centred mesh and arbitrary object-axis permutation must preserve metric geometry.
- Occlusion must not be mistaken for high-quality complete observation; use depth agreement, not scorer probability.
- Failed new capture must not leave a previous pose executable.
- A held object must survive worker reload without scene or torque changes.
- Full CAD dimensions must survive attachment and placement despite partial observed cloud.

### Task 1: Geometry and inference boundary
Files: new foundation_grasp.py, tools/foundationpose_infer.py, config/foundationpose.json, tests/test_foundation_grasp.py.
Interface: model_geometry(object_world, mesh_bounds_m) → pose/dimensions/corners; model_candidates → explicit world TCP/pregrasp. Inference JSON binds capture, metadata, mesh hash and geometry.
- [x] RED: transforms, non-centred mesh, candidates, metric width and rejected invalid/poor-depth result.
- [x] GREEN: pure helpers and adapt proven official inference runner. Run saved clear capture through production adapter.

### Task 2: Existing scan/pick/place integration
Files: tools/grasp_search.py, grasp_pick.py, grasp_place.py, grasp_search_cli.py, integration tests.
Consumes Task 1 result; produces yolo_foundationpose backend using original executor.
- [x] RED: new backend selects matching pose/candidates, no stale pose fallback, CAD box and placement points.
- [x] GREEN: wire backend, source manifest, per-capture invalidation, ROS collision object, preserve old backend.

### Task 3: Verification and deployment
- [x] Verify production adapter on saved frame; isolated ROS domain 175 tests pregrasp, approach, closing, attachment and lift (never execution).
- [x] Independent whole-change review while documenting sources, commands, limitations and outcomes.
- [ ] Copy only touched files with backup + hashes to LIVE/DIST. Reload idle search worker only, preserve current attached specimen and owner/RViz.
- [ ] Fresh backend/status/scene checks; describe actual verification limits.
