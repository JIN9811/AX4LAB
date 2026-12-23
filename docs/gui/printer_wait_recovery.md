# Resuming an existing printer job

A running print is followed by **job identity and printer status**. Open **Live → Specimen Making** and the matching printer tab. Compare printer, station, specimen and task ID before acting. The local **Speed / Queue** field and the experiment's **Specimen queue** answer different questions.

| Value | Meaning |
|---|---|
| Slicer prediction | The selected plate's `Metadata/slice_info.config` prediction or supported G-code header provides an estimate. Speed and remaining time can change. |
| `max_print_time_min` | An explicit plan constraint can reject a slice that exceeds the requested budget. A legacy 120-minute profile value does not set an automatic cutoff. |
| `printer_completion_timeout_sec` | Explicit monitoring deadline, when supplied. By default polling has no elapsed-time limit. There is no automatic ETA margin or six-hour fallback. |
| Terminal status | Completion requires evidence for the assigned job. Lost telemetry, another task ID or an unresolved device error requires review. For supplied-specimen handling, the completed job can be empty-bed positioning only. |

See [timing](../../runtime/utils/printer_wait_timing.py) and [job classification](../../runtime/app/control/printer_wait.py). Repeated status queries are expected while waiting and do not represent additional starts.

## Resume the matching job

After an interrupted wait with a verified started task, check for `printer_wait_recovery`. **Resume** rechecks the run, specimen, cycle, task identity and safety conditions before observing that same job. It skips slicing, upload and print start. Fresh Vision evidence and downstream checks still apply. A conflicting or unverified start requires reconciliation. Keep the original reservation and inspect the device, job and records before deciding what was sent.

## After an interruption

Use [Saved runs → Restore paused](run_resume.md#saved-runs) for an eligible checkpoint on an idle controller. Match the task ID and any reconnected CAS profile. On a suspended workcell queue, reconfirm the reviewed route and physical conditions. Resume is a separate action.

For a maintenance checkpoint, [the printer recovery module](../../runtime/app/printer_wait_recovery.py) preserves an eligible inactive boundary in `recovery/printer_wait.json`. The restore route `POST /api/runs/{run_id}/recovery/restore-printer-wait` validates the checkpoint, owner result, sliced artifact and transcript. Existing holds such as `stop_after_this_cycle` or a pause before equipment can limit continuation. Reading the checkpoint does not change the run's approved budget.

Live printer monitoring runs independently of agent running/error/idle status,
throttles requests to two seconds, and releases stalled requests after 15 seconds.
[Replay](run_replay.md) reads retained state. Check [hardware alerts](hardware_alert_lifecycle.md) separately from the state of the printer job.
