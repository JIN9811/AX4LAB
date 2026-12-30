# AX4LAB Manipulation Bridge · Rebot

AX4LAB owns the service adapter, the robot runtime, the MTC console and the workcell source here. The existing LeRobot module ID, ROS package names, stored task IDs and CLI aliases remain compatible with existing clients. The browser uses the registered Manipulation Bridge endpoints.

## Dual StarArm teleoperation

The native `bi_rebot_102_leader` and `bi_rebot_b601_follower` pair uses the same setup for teleoperation and recording. On this Linux installation the two leaders are identified by their USB sockets. Keep the sockets assigned to their original sides. The RS adapters are identified by serial number. The bridge and CLI resolve the devices on each launch, including commands saved with old `ttyUSB*` and `canN` numbers. A missing socket stays missing. Other explicit device links keep their configured meaning.

The machine-local `runtime/.runtime/stararm-ports.json` maps `left` and `right` to the leaders' absolute `/dev/serial/by-path/` links. Keep this file with the station calibration. The paired CAN identities come from the existing RS profile. The leader ports can be omitted from the paired CLI command. Each follower port can be set to `auto`.

Native teleoperation and recording use the original RS position tracking gains with zero additional arm torque. Gripper impedance and the separate planning controller retain their own settings.

In **Manipulation Bridge → LeRobot → Profile**, select **Rebot B601 RS · Dual-arm Leader**.
The left and right connection fields name physical devices. **Use automatic ports** uses
the paired installation above. **Save profile** applies port, camera and display edits
on the next start. The front and each wrist have independent serial, resolution,
frame rate, RGB, depth and clipping controls. Advanced JSON retains additional fields.

**Swap arms** in Profile or Teleop changes the saved pairing immediately. Direct maps
each leader to its own side. Crossed routes every joint and the gripper to the other
side. An active bridge teleoperation blends from the last command without reopening
USB, CAN or cameras. Recordings keep their starting pairing until the next recording.
For a standalone CLI use `--teleop.swap_arms=true` at startup. The Teleop display
shows the measured loop rate and the sent angles when visualization is enabled.

For a paired RS gripper with impedance control the existing station calibration maps
its travel to LeRobot's 0 to −270 degree range. Teleoperation and planning share the
last confirmed encoder turn for the matching adapter and measured travel. Changing
the pairing does not change motor zero, calibration or the wrist-camera frame.

### Reset errors while retaining support

Run `rebot-vr reset-errors --arm both` or `rebot-planning reset-errors --arm both`. A specific `left` or `right` selection is also supported.

- In native teleoperation and recording, the CLI sends the request to the live LeRobot loop. Only fresh, stopped, faulted motors receive a clear. A new fault-free stopped status confirms the result. Cleared motors stay stopped. Healthy motors keep their torque.
- With the planning controller, **Error Reset** retries a recoverable CAN read gap in HOLD. For one eligible isolated arm joint, it asks the existing recovery coordinator to restore that joint's support at the measured position and stay in HOLD. The acknowledgement starts recovery. Check the recovery result before resuming. **Recover & Home** remains separate.
- When one arm has already been released, the shared button can reset that arm alone. With no live owner, a one-shot reset can clear a stopped drive in an otherwise powered arm. A full bank clear still requires that bank to be stopped. An uncertain response never triggers a second clear or a torque cycle.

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
