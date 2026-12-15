# Experiment device selection

Operators choose the equipment available to new experiments once. The local UI, API, Chat, System and ORC must agree, including after reload. A selection is neither a connection test nor approval for motion. OFF excludes a device from experiments; its workspace, diagnostics, historical records, stop paths and saved policies remain accessible. Never retarget a running or suspended experiment.

## Approaches

- Updating each workspace independently leaves separate experiment defaults and saved MAN policies in effect. It also confuses browsing a profile with authorizing it.
- Blocking all workspace use prevents independent inspection and configuration.
- **Chosen:** one experiment selection boundary backed by existing registries. Keep the existing printer fleet policy and applied UTM selection authoritative. Add a persistent manipulation choice independent of transient LeRobot browsing. Restrict experimental allocation rather than disabling drivers.

## Contract

Use stable profile IDs and typed capabilities, not display names. Use a versioned snapshot, reject stale writes, require a reviewed, local, idle change. Manage one role at a time. Display both RS input profiles as variants of one robot. Include an unassigned option; never silently replace a disabled or missing role. Keep previously unconfigured installations compatible. Expose only non-sensitive metadata. Use current printer fleet eligibility, fixed/auto and read-only safeguards.

Chat reads and hands off; System reviews before applying. ORC incorporates selections in route validation and checks the bound device at use. Respect simulation, replay and existing human and Guardian approvals. For RS, saved tasks must be explicitly bound to the correct phase. Never send an OMX policy or clearance trajectory to RS, infer a task from a filename, or start a service as a side effect. Report missing tasks, disconnected services and incompatible choices without changing device state.

Local target: Rebot B601 RS and the applied QM100T, excluding OMX and the legacy Shimadzu profile. No change to either printer, calibration, motors, UTM operation, worker pairing or the currently running experiment.
