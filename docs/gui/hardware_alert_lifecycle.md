# Hardware alert lifecycle

## Check a warning in Live

1. Open **Show Dock → Events → Warning** or **Error**. Check the current run ID, cycle, printer and task against the active Guardian decision. Read the latest event, including any newer resolution.
2. In the matching printer tab, inspect **Live Status** and **Connection Confirmation**. A green network connection alone cannot clear a device fault. Compare the reported job state and device identity with the original alert.
3. If the hardware alert resolved but the job is still paused, failed or uncertain, inspect [the existing printer job](printer_wait_recovery.md). If approval or a safety latch remains outstanding, follow the corresponding review in [Resume](run_resume.md).

## What clears automatically

Hardware history and active blocking evidence use a common lifecycle in the
controller, LangGraph runtime, Guardian pre-gates, Guardian agent, and Knowledge
incident projection. Resolving an alert does not erase its original code,
timestamp, run/cycle/job attribution, or incident record. A resolution includes
the newer observation that justified it. Replaying the same alert ID cannot
reactivate it; a new incident ID can block again.

Automatic resolution applies only to non-latching Bambu
`printer.status` / `BAMBU_DEVICE_ERROR` observations. It requires all of the following:

- The alert uses the `fresh_matching_device_report` policy and the report is newer than the last recorded alert.
- Physical MQTT telemetry is no more than five seconds old.
- Printer profile and connection identity match the alert.
- The observed error code is zero and the job state is known.

Terminal job states (`FAILED`, `FAIL`, `CANCELLED`, `CANCELED`, `ABORTED`) and
paused jobs do not prevent fault resolution. Resolving the fault does not change
the job state, issue a command or resume a run; printer-start and safety gates
still apply.

A successful upload, cached/unknown telemetry, simulated bridge, different
printer or elapsed time alone cannot resolve an alert. Changing a profile's
connection invalidates its identity.

Both successful GUI monitor updates and a bounded read-only refresh before a
runtime stage's Guardian gate can resolve eligible alerts. The latter does not
depend on an open browser and never uploads, prints, ejects, or moves equipment.
Guardian's own device-health check uses the same resolution rules. Failures and
timeouts preserve the active fault.

The first qualifying healthy monitor report resolves the alert and its explicitly
linked hardware incident. It does not require an IDLE transition, another job,
operator acknowledgement, or a server restart.

E-STOP/PLC flags, active safety sources, critical/latched interlocks, explicit
acknowledgement requirements, unknown error classes, and legacy records without
reliable device identity are not automatically cleared. They retain the existing
explicit recovery path. Device faults are not dismissed merely because the run
or printer job changed. Job/run IDs are provenance, not proof that a physical
fault is gone. Only resolved history is trimmed; unresolved faults are retained.

See [the alert lifecycle implementation](../../runtime/utils/hardware_alert_lifecycle.py) and [its regression tests](../../runtime/tests/unit/test_hardware_alert_lifecycle.py). The device report, job outcome and run authorization are checked independently.
