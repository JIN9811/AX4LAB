# AX4LAB Manipulation Bridge · Rebot

AX4LAB owns the service adapter, the robot runtime, the MTC console and the workcell source here. The existing LeRobot module ID, ROS package names, stored task IDs and CLI aliases remain compatible with existing clients. The browser uses the registered Manipulation Bridge endpoints.

## Run and Resume

The workcell review selects automatic startup for the physical run. The confirmation stays with that run in the current process. An imported queue uses the suspended workcell review. Viewing a status page or opening a saved run is read-only.

MAN checks the controller, MoveIt, workcell, task console and vision worker. Missing services start through the bridge. An existing controller is reused when only the planner has exited. A missing controller can rejoin its idle planning session through the existing owner recovery path. Service preparation sends no task. The execution adapter follows the original run ID whenever a task is already active. Explicit stops and actual device faults are retained.

## Source and machine state

- `provider.py` supplies the service lifecycle and reports deployment details through `GET /api/manipulation/services`.
- `runtime/rebot_paths.py` resolves the local installation profile. The runtime root is the package's `runtime/` directory. The controller state, model environments, local scene state and artifacts have separate locations.
- `runtime/tools/`, `runtime/src/` and `runtime/console/` supply the host tools, ROS packages and MTC application. Docker uses the runtime at `/workspace`. The console uses the same sources at `/opt/rebot-tasks/console` and the writable task store at `/data`.
- `workcell/` and `model_sources/` contain the scene implementation and source assets. Runtime records, local calibration, build artifacts and machine profiles stay local.
- `setup/activate_when_idle.py` finishes a staged deployment after the prior session exits. It refreshes the replica, rebinds stopped containers, preserves rollback containers and replaces the profile and compatibility launchers. It never starts the robot. The previous checkout remains available for rollback.

See the [common task contract](runtime/docs/task-system-contract.md) and [task audit](runtime/docs/task-system-audit-2026-12-01.md) for editing and execution behavior.
