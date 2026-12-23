# Remove automatic bulk torque release

Goal: no one input failure, motor fault, cleanup or launcher stop may issue broadcast/looped disable or zero-effort commands to healthy motors. Work offline; preserve incident snapshots and do not restart hardware.

- [x] Update HoldSession/GripperSession stop semantics to request HOLD; identify/isolate faulted motor IDs without disabling healthy motors. Test transport command history, partial enable and latched hold.
- [x] Remove blanket disable/early-return-on-fault from current and older VR adapters. Keep healthy hold ticks after errors; transport close emits no motor commands. Test injected faults and cleanup.
- [x] Make launcher stop/restart request HOLD rather than terminate torque control; retire one-shot physical probes whose lifecycle has no continuing hold owner.
- [x] Audit local LeRobot B601 calibration/configuration/feedback/disconnect. Remove bulk disable and implicit clear-error, reject unsupported bulk-release settings, close transport before freeing handles.
- [x] Run offline regressions, audit remaining release calls and document paths/limits. No firmware or physical test; process/host loss and firmware protective stop cannot be guaranteed to preserve torque.
