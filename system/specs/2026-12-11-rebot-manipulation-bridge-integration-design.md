<!-- atr-doc
doc_type: design
subtype: architecture
status: active
authority: proposal
decision_status: approved
audience: [developer, maintainer, operator]
scope: [manipulation_bridge, rebot_repository_consolidation, device_bridge_modularity]
summary: Extend the existing LeRobot bridge into Manipulation Bridge and consolidate active Rebot sources while preserving established behavior.
related_docs:
  - system/modularity.md
  - system/device_bridges/README.md
  - system/device_bridges/lerobot_bridge.md
  - system/agents/manipulation_agent.md
  - system/standards/documentation_standard.md
  - system/runtime/gui/visual_structure.md
supersedes: []
-->

# Rebot Consolidation into AX4LAB Manipulation Bridge

## Summary and Scope

Approved on 2026-12-11. This is the target architecture, not completed deployment evidence. The user authorized implementation after committing/pushing the baseline, required English internal documentation/code and **endpoint-only GUI integration**.

Extend the existing LeRobot bridge into Manipulation Bridge and consolidate our Rebot sources in the existing AX4LAB repository. Preserve successful algorithms, task definitions/revisions, calibration, limits, speed/acceleration, observation timing, continuous motion and gripper/HOME/recovery behavior.

## Evidence Basis

The active runtime and deployment repository differ; changes in the latter do not automatically update the former. Working files, including uncommitted changes, are the baseline. Git HEAD alone is insufficient.

| Source | Role |
|---|---|
| AX4LAB serving branch versus main | Existing service/API/GUI behavior to reconcile selectively |
| outputs/rebot-vr-moveit | Actual Quest/LeRobot/MoveIt/MTC source and container workspace |
| outputs/rebot-b601-rs-setup | Deployment duplicate, firmware, patches and setup material |
| rebot_lerobot/lerobot-main | Actual editable upstream and our modifications |
| outputs/ax4lab-workcell | Live workcell server, alignment, state and exports; not a Git repo |
| outputs/bambu-x2d-combo-model; outputs/2s-living-desk-1600 | Referenced printer/table model sources |
| work/rs-observer | Local locks, calibration, turn anchors, journals and runtime state |

Inventory independent changes in other worktrees; preserve unrelated dirty AX4LAB files. Do not merge old branches wholesale or import a second runnable copy.

## Architecture and Module Contract

One repository and one existing bridge registration; retain separate existing web, motor, ROS, GPU and simulation processes. Preserve internal module ID `lerobot`, runtime ID `lerobot_bridge`, resource `lerobot.bridge`, Python paths, configuration keys and legacy endpoints. Change the display name to **Manipulation Bridge**.

Keep contract version `lerobot@1.0.0` for this compatible migration because package references currently match exactly. Identify runtime changes through Git/dependency/asset/build manifests. An incompatible contract change needs a separate version migration.

Reuse BridgeModule/discovery/registration, Agent Package references, existing configuration/version storage and device effect boundaries. Do not add another plugin registry, arbitrary loader, task store or hardware owner. Import/list/config Apply must not start devices or load ROS/Torch in the web process.

Preserve Teleoperation, Recording, Dataset/Policy management, Training, Rollout, Replay, Visualization, Isaac integration and other supported robots. Add declared Rebot Services, Tasks/MTC, Vision/Grasp and Workcell capability groups. Optional environments report unavailable without preventing the rest of the module or GUI from opening.

## GUI Boundary

**The GUI connects exclusively through declared endpoints and workspace references.** Follow the existing shared shell, canvas/ports/Inspector and owner frontend rules. Browser code must not import provider internals, inspect source/state files, spawn processes or own hardware connections. Shared GUI discovery consumes the bridge descriptor; device-specific effects stay in the owning workspace/API.

Retain `/lerobot` and its controls. Expose the existing task frontend through `/manipulation/tasks/` and the same API/executor; retain direct legacy entry. Preserve task/run/target deep links. Do not create task-specific pages, hidden JSON-only settings or a second node library. GUI representation must preserve existing execution semantics.

## Source Layout

```text
runtime/device_bridges/lerobot/
  module.py, bridge.py, tools.py
  task_console.py, workcell_alignment.py
  manipulation_api.py, console_transport.py, task_workspace.py
  providers/rebot/
    provider.py
    runtime/       # existing src/tools/console/config/assets/integrations structure
    workcell/      # existing scene server and model/registration code
    model_sources/ # printer/table source dependencies
    setup/firmware/, setup/patches/, setup/manifests/
system/hardware/rebot/
```

Preserve internal ROS package names and executable algorithms during import. Do not bundle broad refactoring, new planners or recalibration with consolidation. Required vendor geometry/viewer dependencies need licensed source or pinned artifacts; exclude disposable caches, not all vendor directories.

## API and Ownership

New `/api/manipulation/*` routes delegate to the same handlers/providers as legacy `/api/lerobot/*`, `/api/lerobot/b601/*` and the existing task console. Preserve payloads, revision/error semantics, physical/Isaac routing and operation-specific timeouts. Do not automatically replay an effectful command after an uncertain response.

Expose status/capabilities/services, tasks/runs, pause/resume/cancel/resolve, recovery/reconnect, individual cameras/models, STL browse/upload/delete/apply, teaching and workcell alignment. Preserve existing local same-origin/session protection. AX research-run IDs and robot-task run IDs stay distinct and linked.

Serial Communication Bridge retains UTM/scale serial ownership. Printer Fleet retains printer control. The existing Virtual Lab service remains the sole workcell state owner. Manipulation consumes their endpoints rather than opening their devices again. Keep layout and printer-bed revisions separate and preserve last-valid UTM state during serial loss.

## Data, Models and Paths

Public AX4LAB receives redistributable code, licenses, examples and manifests. Keep credentials, live connection values, calibration, private task data/STLs/captures, weights, logs and caches local. Exclusion from Git does not mean deletion.

Preserve private history in existing repositories/local backups; do not graft it into public AX4LAB history. Use selective source imports with provenance and hashes. Do not delete, publish or archive old repositories as an integration side effect.

Record fixed upstream commits and our patches rather than importing whole upstream histories. Use one geometry source for RViz/Virtual Lab/Isaac exports and preserve current corrected assets instead of regenerating old defaults.

Separate source/state/dependency paths. Explicitly map CLI, editable installs, container mounts and copied console builds. Keep existing CAN lock/calibration/turn-anchor paths across cutover. Web/UI restarts do not restart motor/camera owners. Optional services start through existing selected workflows only.

## Essential Verification and Rollback

The [implementation plan](../../docs/superpowers/plans/2026-12-11-manipulation-bridge-integration.md) defines ten steps. Only these verification groups are mandatory:

1. Source/task/configuration/geometry preservation using the migration manifest.
2. Existing module/API compatibility, one instance, target routing and no duplicate command replay.
3. One clean build and essential GUI open/edit path.
4. Actual source/build/mount/state paths and a single CAN owner at cutover.
5. One existing representative operation per arm when physical cutover is performed.

No extra runtime checks/captures/stops, exhaustive combinations, repetitive full suites or long benchmarks. Recheck only affected failures/changes. Existing collision checks, ownership and input contracts remain.

Rollback restores source/build, CLI/mount and state references together through existing lifecycle. Never automatically resume an interrupted physical task or overwrite newer valid state with an old snapshot. Keep data formats unchanged to avoid reverse migration.

## Completion and Limitations

Completion requires actual processes using AX4LAB-owned sources and all existing/added capabilities reachable through Manipulation Bridge endpoints/GUI with established robot behavior preserved. Distinguish source integration, deployed state, optional environments and physical execution evidence. Repository edits alone are not runtime deployment.
