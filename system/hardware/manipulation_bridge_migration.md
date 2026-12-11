<!-- atr-doc
doc_type: guide
subtype: operations_runbook
status: active
authority: procedural
audience: [developer, maintainer, operator]
scope: [manipulation_bridge, rebot_migration]
summary: Prepare and activate the consolidated Rebot source without duplicating state or changing robot behavior.
source_of_truth:
  - runtime/device_bridges/lerobot/providers/rebot/setup/install.py
  - runtime/device_bridges/lerobot/providers/rebot/setup/cli_manifest.json
  - runtime/device_bridges/lerobot/manipulation_api.py
last_verified: 2026-12-11
verified_against: caee55b + integration working tree
related_docs:
  - system/device_bridges/lerobot_bridge.md
  - system/specs/2026-12-11-rebot-manipulation-bridge-integration-design.md
supersedes: []
-->

# Manipulation Bridge Migration

## Source and Entry Points

The existing `lerobot@1.0.0` package is displayed as Manipulation Bridge.
Open `/lerobot`, then **Tasks · Vision · Workcell**. The task workspace is
`/manipulation/tasks/`; its only backend boundary is `/api/manipulation`.
Old APIs, saved tasks/revisions and direct console URLs remain compatible.

Under `runtime/device_bridges/lerobot/providers/rebot`:

- `runtime/`: actual Rebot VR, MoveIt/MTC, vision, task UI and simulation adapters.
- `workcell/`: layout owner and exporters, separate from mutable layout/bed state.
- `model_sources/`: printer, table and UTM generators.
- `setup/`: CLI map, installer, firmware, pinned LeRobot patch, licenses/manifests.

`source-map.json` records the original per-file hashes. Path/API changes are
subsequent Git diffs; never rewrite that baseline to pretend an edited file is
unchanged. `assets.json` describes local model/artifact dependencies, including
machine calibration. These bytes, logs, weights and current connection data are
not published into the public repository. Historical imported references retain
their language; new integration code and internal documentation are English.

## Prepare

Create a local JSON profile (default `~/.config/ax4lab/rebot.json`) with a `paths`
object. `AX4LAB_REBOT_PROFILE` selects a different file. Keys are:
`REBOT_RUNTIME_ROOT`, `REBOT_WORK_ROOT`, `REBOT_STATE_ROOT`, `AX4LAB_WORKCELL`,
`REBOT_WORKCELL_STATE_ROOT`, `REBOT_MODEL_SOURCES_ROOT`, `REBOT_ARTIFACT_ROOT`,
`REBOT_LEROBOT_ROOT`. Environment values override profile values. Store local
absolute paths here, not in Git. The active runtime can remain at its current
location while the new web/API boundary is deployed.

Restore declared artifacts into `<artifact-root>/<first-two-hash-characters>/<sha256>`.
Run from repository root:

```bash
python3 runtime/device_bridges/lerobot/providers/rebot/setup/install.py \
  --profile ~/.config/ax4lab/rebot.json --prepare-only --build-ui
```

Preparation verifies artifact bytes once, copies them into ignored local paths,
and preserves existing mutable files. It does not run motors or modify CLI links.
Existing compatible environments may be reused. LeRobot upstream revision and
patch digest are pinned in `setup/manifests/runtime-dependencies.json`.

Build the existing ROS packages from the consolidated `runtime/` mounted at
`/workspace`, using its Dockerfile dependencies. Use `colcon build --symlink-install
--packages-up-to rebot_vr_mock rebot_rviz_controls`. The BT console is a separate
image built by `console/Dockerfile.runtime`; its BehaviorTree.ROS2 revision is
pinned there. Do not build the BT package in the ROS-only image.
Old workstation images may lack the MTC packages now declared by the Dockerfile;
install/build those declared dependencies before compiling the RViz package.

## Idle Cutover

Use existing stop commands to end affected tasks, camera workers, scene writers
and control sessions at an operator-chosen idle window. Stop does not imply a
new torque command. The installer never stops them automatically. Stop the task gateway through its
existing `rebot_tasks.gateway_control.stop()` lifecycle as well; it must not retain
the previous source after cutover.

Rebuild the ROS image from `runtime/Dockerfile` and the task image with
`python3 runtime/console/rebot-tasks build` from the provider root. Then preview
and apply the stopped ROS container rebind (substitute the local paths):

```bash
python3 setup/rebind_containers.py --runtime /new/provider/runtime \
  --state /existing/rs-observer --image rebot-vr-mock:jazzy
python3 setup/rebind_containers.py --runtime /new/provider/runtime \
  --state /existing/rs-observer --image rebot-vr-mock:jazzy --apply
```

This preserves the existing command, environment, hardware flags and mounts,
changes only the source/state/image mapping, retains the old stopped container
under a timestamped name, and starts nothing. Archive the stopped task container
with `docker rename rebot-task-console rebot-task-console-pre-ax4lab` before
activation; the new task lifecycle creates its replacement from the rebuilt image.
Activation rejects stale named container mounts. The planning lifecycle starts
an already configured container; it does not recreate one on its own.

```bash
python3 runtime/device_bridges/lerobot/providers/rebot/setup/install.py \
  --profile ~/.config/ax4lab/rebot.json --activate
```

Activation requires idle owners/containers and a prepared ROS/UI build. It copies
runtime-local state once into a real directory visible at `/workspace/.runtime`
(task DB/history/recovery snapshots), retains external owner locks, and copies
workcell state only where no newer destination exists, records the previous
profile/CLI links, switches source mappings and CLI links, and starts **nothing**. The web provider
resolves the current profile on demand, so activation and rollback do not retain
a cached lifecycle path.
Use the same profile for all host consumers. Containers retain the established
`/workspace` and `/runtime-state` conventions; recreate them through the existing
lifecycle so their mounts use the selected source. Rebuild the console image
from that same source before restarting it. Do not reuse an old copied console
image with a new workspace.

Existing `rebot-vr`, `rebot-planning`, `rebot-tasks`, `rebot-grasp`, `rebot-objects`
and `rebot-reorient` syntax remains unchanged. Explicit service API actions call
these lifecycle entry points; status is read from the existing owners.

## Rollback and Verification

The activation writes a timestamped rollback JSON beside the local profile.
At idle, restore that profile and its recorded CLI symlink targets, then recreate
the affected containers from their former source/image mapping. Preserve newer
valid task/layout state; do not overwrite it with a backup or replay a task.

Essential checks are boundary contracts, one frontend build/walkthrough, source
and calibration preservation, one selected ROS build and deployed path/owner
inspection. Physical per-arm acceptance belongs to the idle operational cutover,
not to a web-only deployment. No extra per-task checks, captures, waits or motion
conditions are added by this integration.

## Current Deployment Scope — 2026-12-11

The consolidated source and endpoint-based GUI are implemented. The existing
AX4LAB web process serves the new workspace/API. The local active profile still
points to the existing live Rebot/workcell owners; their processes, task revisions,
calibration and motion algorithms were retained. CLI/control-container cutover
and physical per-arm acceptance have **not** been performed while that control
session remains active. Repository integration must not be reported as physical
runtime replacement.
