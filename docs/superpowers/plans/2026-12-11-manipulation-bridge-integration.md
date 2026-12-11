# AX4LAB Manipulation Bridge Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Consolidate active Rebot sources and extend the existing LeRobot bridge into Manipulation Bridge without changing established robot behavior.

**Architecture:** One bridge registration, endpoint-only GUI, existing independent processes/executors/state owners.

**Tech Stack:** Existing Python/FastAPI, BridgeModule/Agent Package, React/Vite, ROS 2 Jazzy/MoveIt/MTC, LeRobot/conda, Docker and vision/Isaac adapters.

**Spec:** [Approved design](../../../system/specs/2026-12-11-rebot-manipulation-bridge-integration-design.md)

**Execution status:** in_progress; software integration and endpoint GUI deployed on 2026-12-11. Physical CLI/container cutover and per-arm acceptance remain pending an idle control session. See the migration runbook for verified scope.

## Global Constraints

- Preserve `lerobot`, `lerobot_bridge`, `lerobot.bridge`, version `1.0.0`, configuration keys, legacy URLs and all existing LeRobot capabilities.
- New/modified internal docs, comments, identifiers and API descriptions use English. Do not alter historical execution data or algorithms merely to translate imported content.
- GUI connects through declared endpoints/workspace references only. No direct provider/process/state access from browser code or duplicate hardware/polling ownership.
- Preserve successful algorithms, task/revision, calibration, limits, speed/acceleration, observation timing, continuous motion and gripper/HOME/recovery behavior.
- Keep one common editable node library and existing executors. No task-specific hidden configuration.
- Existing collision/input/ownership contracts remain. Add no runtime checks/captures/waits/replanning for migration.
- Separate public code from local calibration/secrets/connection data/private artifacts/weights/caches.
- Use essential checks only; rerun passed checks only after relevant changes or failures.

## Review Focus

1. Dirty active/deployment trees differ: record per-file source and preserve working changes (Tasks 1–2).
2. Legacy URLs/packages must reach the same instance/behavior (Tasks 4–5).
3. Lost command responses must not cause duplicate motion or permanent busy (Task 5).
4. Optional ROS/GPU/Isaac absence must not block discovery/UI (Tasks 4, 8).
5. New checkout must not depend on old source directories (Tasks 3, 8).

## Paths and Interfaces

Relative paths refer to the integration checkout:

| Symbol | Path |
|---|---|
| B | runtime/device_bridges/lerobot |
| P | B/providers/rebot |
| R | P/runtime |
| W | P/workcell |
| M | P/model_sources |

Import actual outputs/rebot-vr-moveit into R. Compare deployment vr-moveit/other worktrees rather than creating duplicates. Import setup/firmware/patches into P/setup, ax4lab-workcell source into W, printer/table source into M. Editable LeRobot remains a pinned external upstream plus our patch. Preserve work/rs-observer state/locks. Required vendor assets are retained or pinned; build/install/node_modules/log/private artifacts are excluded from Git.

## Task 1: Baseline and Checkpoint

**Files:** Design/plan/document manifest; P/setup/manifests/source-map.json; migration runbook. Full backups stay local.

**Interface:** source-map records repository/revision/relative path, destination, SHA-256, classification and resolution. Machine-specific absolute paths/private values remain in local inventory.

- [x] Create the main-based worktree at `/home/jin/.codex/worktrees/manipulation-integration/AX4LAB` and attach it to this chat.
- [x] Read DOCS/modularity/GUI rules, translate internal design/plan into English, record endpoint-only GUI, commit/push baseline before implementation.
- [x] Inventory/back up working files, including uncommitted runtime/deployment changes, latest gripper feedback and MTC timeout fixes.
- [x] Classify source/assets versus private state/cache; preserve unrelated AX4LAB edits.

**Essential check:** manifest coverage/hash, no test code for file copying.

## Task 2: Import One Source Tree

**Files:** R, W, M, P/setup, licenses and notices.

**Interface:** Task 1 source-map; runtime-dependencies.json/assets.json contain upstream/patch/artifact hashes.

- [x] Reconcile required serving/main bridge changes individually.
- [x] Import actual runtime and reviewed independent deployment changes, preserving packages/execution code.
- [x] Import workcell/model dependencies and preserve current corrected geometry.
- [x] Store editable LeRobot changes as a patch against fixed upstream; preserve firmware/setup sources and shared task-system rules.

**Essential check:** compare import with manifest once; every difference has a recorded resolution/exclusion.

## Task 3: Resolve Paths Explicitly

**Files:** new R/rebot_paths.py, W/paths.py; affected physical/planning/native/planning_services tools, console launcher/server/target_gateway, Isaac/Cosmos consumers and W layout/storage/server/build/connectors.

**Interface:** `resolve_paths(root: Path | None = None, environ: Mapping[str,str] | None = None) -> RuntimePaths`. Path fields: runtime_root, state_root, workcell_root, workcell_state_root, model_sources_root, artifact_root, lerobot_root.

- [x] Replace legacy parent-directory assumptions; preserve AX4LAB_WORKCELL/AX4LAB_SCENE_ASSETS compatibility.
- [x] Bind `/workspace` to R, use the same profile on host/container and preserve existing owner lock/calibration/turn anchors.
- [x] Separate W source/assets from live layout/connections/history/calibration. Copy state only at idle cutover.
- [x] Resolve model and temporary dependency roots through manifest/environment installation.

**Essential check:** R/tests/test_rebot_paths.py for relocation/explicit state; clean build is checked in Task 8 only.

## Task 4: Extend Existing Registration

**Files:** B/module.py, bridge.py, tools.py, runtime/configs/lerobot.yaml, new P/provider.py; preserve manipulation/vision package references.

**Interface:** side-effect-free `RebotProvider(config, paths)` with capabilities(), service_status(), service_action(service_id, action, payload). Explicit mapping to existing lifecycle operations, no arbitrary shell/URL.

- [x] Lazily attach provider to the registered lerobot.bridge; create no second instance/owner.
- [x] Extend display name/providers/tools/declared endpoints/workspaces while preserving exact package references.
- [x] Reuse existing lifecycle and device effect boundaries; no ROS/Torch import or hardware start on discovery/Apply.

**Essential check:** extend existing test_lerobot_module_contract.py/test_lerobot_tools.py only for single instance, retained tools and optional dependency absence.

## Task 5: Common Endpoint Transport

**Files:** new B/console_transport.py and manipulation_api.py; existing task_console.py/workcell_alignment.py and app/main.py.

**Interface:** async `ConsoleTransport.request(method, path, *, target, json_body=None, raw_body=None, content_type=None, timeout_s=None) -> ConsoleResponse`; fields status_code:int, content_type:str, body:bytes.

- [x] Reuse existing session/read/command behavior for legacy/new APIs.
- [x] Alias the existing console families below under `/api/manipulation`, preserving methods/payloads/revisions/errors/raw STL/XML/target.
- [x] Keep physical/Isaac gateway and same-origin boundary; never fall back from unavailable Isaac to physical.
- [x] Preserve operation-specific timeouts and pending-request cleanup. Do not replay uncertain effectful POSTs.
- [x] Use Task 4 for capabilities/services and existing workcell adapter for alignment; no duplicate task/layout DB.

| Family | Existing operations to expose |
|---|---|
| status, connector, catalog, states, trajectories | Read status/catalogs |
| tasks, tasks/{id}, tasks/{id}/xml | GET, existing PUT/DELETE revision contract |
| tasks/{id}/archive, restore; validate, import | Existing editing/import |
| runs, runs/{id}; pause, resume, cancel, resolve | Existing run creation/control |
| mtc/status, transfer-graph, recovery, reconnect, recover; target/reconnect | Existing connection/recovery |
| recovery/config, start, cancel | Existing recovery controls |
| grasp/cameras, grasp/cameras/{id} | GET/PATCH per-camera state/mode |
| grasp/models/status, grasp/models/... | Individual model/backend load/unload |
| grasp/stls, grasp/stls/{id}, grasp/stls/{id}/apply | Browse/binary upload/delete/apply |
| grasp/specimen/reset; teaching/status, pose, trajectory | Cleanup/teaching |
| workcell/* | Existing scene/beds/alignment |
| capabilities, services, services/{id}/{action} | Declared capability/lifecycle adapter |

**Essential check:** existing test_b601_task_console_api.py/test_workcell_alignment_api.py fixtures for aliases, target and one command attempt after timeout; changed contracts only.

## Task 6: Endpoint-Only GUI Integration

**Files:** new B/task_workspace.py; web/templates/lerobot.html, web/static/lerobot.js, app/main.py; R/console/web/src/api.js, vite.config.js and RViz MTC URL configuration.

**Interface:** bootstrap `{apiBase: string, managedSession: boolean}`. AX task endpoint `/manipulation/tasks/` uses `/api/manipulation`; direct console keeps `/api` and existing session handling.

- [x] Rename the bridge display and expose endpoint-backed Tasks/Vision/Workcell while retaining all LeRobot/Dataset/Isaac controls.
- [x] Declare entry points in metadata for shared GUI consumption. No provider internals or duplicate hardware/polling in the host.
- [x] Serve the existing task build via its endpoint with correct assets/bootstrap/deep links; preserve direct legacy entry and connect RViz/CLI links.
- [x] Open a saved task and add/remove/save common nodes in an empty task; viewing must not modify existing tasks/revisions.

**Essential check:** one build/walkthrough and ApiBase.test.js for direct/managed routing. No screenshot matrix or motor motion for UI changes.

## Task 7: Common Workcell and Simulation Sources

**Files:** W export/model/state modules, R/tools/planning_services.py, existing AX/Isaac/Cosmos integrations and assets manifest.

**Interface:** unchanged frames/units/layout revision/bed revision/etag/schema.

- [x] Connect viewers/exporters to the same source/state owner and preserve corrected geometry/calibration.
- [x] Keep independent bed/layout updates and last-valid UTM state; consume existing serial/printer endpoints rather than reopening devices.
- [x] Keep optional simulation dependencies outside the AX web environment.

**Essential check:** asset hashes and one exported scene's frame/pose values; no exhaustive simulation matrix.

## Task 8: Build and CLI Installation

**Files:** existing Docker/build files; P/setup/install.py, cli_manifest.json, dependency/asset manifests and runbook.

**Interface:** `install.py --profile <local-file> --prepare-only` prepares builds; `--activate` applies cutover mapping. Reuse existing installation and preserve state.

- [x] Preserve rebot-vr/planning/tasks/grasp/objects/reorient command syntax through new mappings.
- [ ] Match operational image console copies and `/workspace` at idle cutover; source build is prepared.
- [x] Pin upstream/environment dependencies; reuse matching installed environments.
- [x] Build the relocated ROS source without old source mounts and build the task UI; discovery/read-only API checks passed. Optional Isaac/Cosmos execution was not run.

**Essential check:** one selected build with explicit paths/build ID, no unrelated benchmark suite.

## Task 9: Operational Cutover

**Files/state:** local profile, CLI links, image/mount mappings, existing owner/task state, workcell state and rollback record.

**Interface:** record old/new source/build, CLI, mount, state and task revisions together.

- [ ] At an idle operating window, stop only affected services through existing lifecycle.
- [ ] Pause workcell writes and copy live state once; preserve task store/CAN lock/calibration.
- [ ] Switch source/CLI/editable/image/mount together; start selected services only.
- [ ] Confirm actual PID/container source/build/state and one owner. Add no automatic torque ON or task restart.

**Essential check:** existing process/service status once; never equate a repository edit with deployed runtime.

## Task 10: Essential Acceptance and Handoff

**Files:** bridge/agent references, migration runbook, document manifest and old repository migration notices.

- [ ] Compare task/revision/settings/geometry with baseline.
- [ ] When physical cutover is performed, run one existing representative successful task per arm, unchanged.
- [ ] Recheck failed/changed areas only; record actual source/build/deployment and optional targets not exercised.
- [ ] Commit/push integration; make AX4LAB the source, retain old private history/backups and end manual duplicate-source copying.

## Verification Budget, Rollback and Limits

Only preservation, compatibility, build/GUI, operational ownership/paths and representative per-arm behavior are mandatory. Exclude exhaustive joint/camera/model combinations, repeated physical cycles, long load tests and unrelated full suites unless an observed defect requires a targeted check. Migration hashes do not become task-time checks.

Rollback restores the recorded source/build/CLI/mount/state mapping through existing lifecycle; never automatically replay an interrupted task or replace newer valid state with an old snapshot. Keep data formats unchanged.

Execute Tasks 1–10 with focused commits. New planner algorithms, recalibration, camera pipeline redesign and package framework replacement are outside scope. This heading-first plan uses the documentation-standard exception and is linked from the governed Design; it is not completed runtime evidence.
