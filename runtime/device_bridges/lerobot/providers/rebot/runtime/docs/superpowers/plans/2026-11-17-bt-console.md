# Rebot Tasks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Build a functional web/CLI task console around pinned official BT.ROS2, with existing MTC integration.
**Architecture:** A shared validated task model generates restricted BT XML. GUI and CLI talk to a persistent HTTP controller; rclpy calls official ExecuteTree; C++ MTC leaves reuse existing execution. Independent GUI/runtime tasks may run in parallel under dispatching-parallel-agents; parent owns shared API/schema and integration.
**Tech Stack:** React/Vite/React Flow, Python stdlib/rclpy, C++17, ROS2 Jazzy, BT.CPP4 and official BT.ROS2.
**Spec:** ../specs/2026-11-17-bt-console-design.md

## Global Constraints
- No changes to motor gains/torque/CAN/RViz/teleoperation; no physical motion in verification.
- Exact schema and API in spec are shared contract. Pin upstream commit and npm lockfiles.
- A disconnected backend must not simulate success; explicit isolated workflow simulation is visibly labeled.
- Single unresolved run, immutable snapshot, cancel acknowledged only at terminal result.

## Review Focus
- Late goal acceptance after timeout must be canceled; don't permit overlapping new run.
- Save/import malformed graph, duplicate IDs, external XML, revision conflicts must fail without overwriting data.
- API/UI mode mismatch cannot direct a simulation run to physical planning.
- App refresh or lost HTTP client must not restart motion or erase cancellation handle.
- Physical MTC errors and canceled children propagate; cancellation never sends torque OFF.

### Task 1: Core task format, persistence and HTTP API
**Files:** console/rebot_tasks/{model,store,server,runtime,cli}.py; console/tests/test_*.py.
**Interfaces:** spec Web API / Task schema, runtime adapter execute(xml,run_id,callbacks), cancel(run_id), health(), states().
- [x] Write/run failing tests for validation/XML roundtrip, revision conflicts and active-run lifecycle.
- [x] Implement model/store/HTTP orchestration and CLI using same validation; token same-origin policy.
- [x] Run Python suite and keep evidence; deliver only new task files.

### Task 2: Official BTROS2 runtime and existing MTC adapter
**Files:** src/rebot_bt_console/{CMakeLists.txt,package.xml,src/*,config/*}; console/{Dockerfile,upstream.lock}; console/tests/ros_smoke.py.
**Interfaces:** spec ROS contract, immutable payload XML, events, trigger metadata/states.
- [x] Write isolated smoke behavior cases before implementation; failure for missing runtime expected.
- [x] Pin/build upstream; implement single-run subclass, bounded wait/repeat, MTC move/gripper adapter with termination-aware cancellation.
- [x] Build and execute real ROS action in isolated workflow simulation; cancellation and reject tests. No hardware calls.

### Task 3: Web console
**Files:** console/web/{package.json,src/*,tests/*}.
**Interfaces:** Task1 API and exact spec schema; design concept and source feature matrix.
- [x] Create design tokens; tests for ordered tree edit, import/export, undo/redo and disconnected runs.
- [x] Implement library, palette, canvas, inspector, execution log/history/XML, saved-revision run/cancel.
- [x] npm test/build, browser desktop and narrow viewport core flow.

### Task 4: Integrate, document and deploy addon
**Files:** console/rebot-tasks, tools/tasks.py, docs/task-console.md, command cheat sheet section; deployment copy new addon only.
- [x] Verify simulation GUI -> HTTP -> rclpy -> official BTROS2 -> node status and terminal history; CLI same.
- [x] Code review independent, fix important findings with targeted tests.
- [x] Deploy only new files to live and distribution, preserve unrelated dirty files; open local console, no physical run.
- [x] Document sources, workflow, commands, dry-run limits and delivered capabilities.

## Execution notes
- User explicitly chose web and requested no further questions; design/plan approval checkpoints were skipped under that instruction.
- Work isolated in `work/bt-console-20261117/workspace`; only addon paths will be mirrored, existing dirty robot files remain untouched.
- Independent reference/runtime/frontend work delegated under dispatching-parallel-agents; parent owns API and integration.
- Node catalog intentionally fixed to seven allowlisted types; no arbitrary plugin manifests, scripts, external XML or parallel motion.
- Expected execution mode added to run requests; unknown outcomes cannot be cleared while a late goal remains unresolved.
- Review fixes: native result transport/UNKNOWN latch, fresh reconciliation, accepted-action disconnect watchdog, unused Groot monitor disabled.
- Render QA fixes: success message not an error, late DDS node events retained, narrow viewport tabs/refit, local favicon.

- Completed: LIVE and DIST addon source hash match, launcher installed, default simulation console running at127.0.0.1:8787. No commit/push requested in this turn; existing unrelated dirty changes left intact.
