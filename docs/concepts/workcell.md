# Workcell: from experiment selection to physical handoff

The workcell is the set of stations and devices that handle one specimen. A
graph can be valid even when a transfer is unavailable. A saved task does not
prove placement, and a successful measurement does not prove that the fixture
is empty.

## Design and alternatives

Keep the existing LangGraph executor, Guardian and Experimental Setup. A second
scheduler with its own authority could dispatch twice. A UI-only checklist
would not protect an API start or a second server. Instead, inspect the saved
roles without contacting hardware, use the printer fleet's SQLite database for
transactional ownership and record evidence at the existing agent boundary.
Preserve original artifact files and keep UI-only activity out of execution
journals. No generated motion, synthetic approvals or automatic release after a
timeout. Test and replay data must not authorize a physical operation.

## Check a route before a run

1. In **Run Control**, select an experiment with a manipulation stage. Open
   its setup and check **Specimen route** and **After test**. An allowed,
   verified pickup is a candidate, not a live sensor reading. A read-only
   printer is not eligible. Fixed selection considers only the chosen printer.
2. Match the saved robot task to the pickup station, revision, specimen and
   fixture. For example, a right-printer transfer cannot collect a specimen
   from the left. Changing a display name does not change that binding.
3. Run the dry run and review the package in ORC. For a Live run proposal,
   open **Review setup and route → Review workcell**. A planning-only
   measurement review does not authorize acquisition.
4. For RS, use Fixed for one printer or Auto for eligible left/right pickups.
   Check each station, camera, saved weighing task and specimen fit. Confirm
   that the connected CAS scale pan is empty. **Saved only** means the task
   console is offline. You can review saved revisions, but they cannot authorize
   printing. If the cell is safe to energize, select **Allow MAN to start RS
   planning**. This can enable motor torque after execution approval.
   For QM100T, check the specimen dimensions and enter speed (mm/min), travel
   (mm) and load range (kgf) from the approved procedure.
5. **Confirm workcell** records inputs for this proposal for 15 minutes. It
   does not start a run. Confirm execution separately in ORC. Recheck after
   edits, a profile or task change, or a server restart. Existing preflight,
   Guardian and operator approvals still apply.

After ORC approval and design, MAN checks existing services first. If startup
is needed, MAN uses the native `prepare_rs_services` tool to request only the
reviewed setup. The robot bridge checks ownership and starts missing services;
it does not issue a transfer or reset faults. Before the first print, the live
console must match every approved pickup revision, the CAS session and the
test method. A changed route or an unconfirmed startup blocks dispatch.
Startup permission is never restored from a queue or conversation.

In Live, ORC and SPC show printer assignments and queue progress. MAN shows
the task receipt separately from the Vision checks. The mass shown in EQP,
ANL and BO is the verified, tare-corrected CAS reading for that specimen.

For a standalone ActiveCam pickup, the image must come from the camera assigned
to that print job. With RS, the saved task owns the observation and pickup.
Vision requests that observation without moving the camera a second time.
A request or a VLA/WAM prediction is not evidence that the specimen was found.

The RS receipt must match the executed task and show release, retreat and home
before the UTM camera checks placement. Only the subsequent visual and task
reviews can permit the equipment handoff. A QM100T specimen gets a stable
test number for RAW collection; resuming that specimen reuses the same number.

**RS limitation:** A transfer to the platen is not a removal task. If the
setup says **No automatic removal task**, do not schedule unattended cycles.
An independently validated removal workflow is still required. The system
does not invent a reverse trajectory or assume that the platen is empty.

## Plan a series in Live

Open the experiment name in the Live header. Check the applied graph and
revision, then open **Review setup and route → Review workcell** during an
ORC run review. Enter the number of specimens (1–100). **Suggest with ORC**
can propose the first pickup and one or two printers within the reviewed
routes. Edit the proposal before confirming. A suggestion cannot authorize
equipment or change the applied graph.

Two simultaneous prints require two independent, writable pickup stations.
The next available print can finish first. The scale, robot and platen are
shared: only one specimen enters the test path at a time. Repeat runs require
a separately verified `clear_utm_to_disposal` task from the platen to the
collection table. Only confirm if the table is configured for collection and
the path is clear. Without this task, review clearance with the operator;
there is no automatic removal or unattended repeat.

The header counts completed tests. Open it for specimen numbers, printer,
design parameters and queue status. A pending design is reserved, not a BO
measurement. SEA on this route uses the matched gross and tare readings,
never a slicer estimate. A missing receipt, uncertain dispatch or failed
clearance needs reconciliation. Do not submit another start. Resume an
approval hold only for the same job and stage; restarting the server does
not restore authorization.

### Resume a series

- **No available printer:** check the reviewed printers, then choose **Resume**.
  The scheduler checks availability again before reserving the next specimen.
- **Printer input required:** resolve the connection or assignment issue.
  Only an explicit no-send record allows the same specimen to be submitted again.
- **Monitoring interrupted:** restore status reception, then choose **Resume**.
  The queue observes the original job ID without resubmitting the print. It
  waits for that job to be verified before admitting another print.
- **After restart:** open **Review suspended workcell**. Check the saved route,
  printer revisions, scale and removal task. Confirm the physical prerequisites,
  then choose **Resume** separately. Confirmation alone starts nothing.
- **Job mismatch:** reconcile the printer job with the original specimen. No
  second printer receives a new start while the conflicting job is unresolved.

For a fixed-design repeat, each specimen has its own ID. For BO, candidates
already reserved or measured remain excluded. Retry counts are archived when
each test is accepted, even if specimens finish printing out of order.

## Follow one specimen

`GET /api/experiments` includes a read-only `context.workcell` with candidate
routes, reservations, clearance support and reason codes. It never dispatches
a job. The Live setup shows the latest recorded operation. To audit the
sequence, open `workcell.jsonl` in the run directory. Match the run, cycle,
specimen and step ID. Artifact references point to the original manifests.

| Status | Interpretation |
| --- | --- |
| Running / waiting | An attempt started or needs more evidence. Do not issue a second command. |
| Completed | The step passed its checks. This alone does not free the platen. |
| Held | The requested physical call was blocked before the agent ran. |
| Unknown / reconciliation required | Check dispatch evidence, device state and the fixture before any recovery. Do not retry blindly. |

Two workers must share the same local memory directory. The SQLite file
`device_claims.sqlite3` coordinates one shared platen, the assigned devices
and pickup. This is not a distributed lock across independent installations.
An operation timeout or process restart never proves clearance. Normal
release requires a completed removal and a matching, non-simulated empty
fixture verification for the same removal session. Printer claims have
their own completion checks.

AX4LAB manual printer dispatch and installed device extensions reserve
resources in the same store as the graph. Manual LeRobot starts and Windows
equipment actions reserve the shared fixture before dispatch. This also
applies to physical B601 runs from either AX4LAB console route. A pending
operator handoff must match the current run, cycle and specimen. A confirmed
no-send, completed synchronous operation or matching terminal session
settles a reservation. A lost reply does not: inspect the original session.
Repeating an identical UTM start can return its receipt without a new send.
Status and emergency stop
remain available. These checks cannot lock a standalone vendor console. Never use a
manual control to work around a held experiment. If the entry check failed
before any UTM action, use the original **Resume** path: the workflow
identity and read-only first step must match. For a failed robot startup,
the owner must recheck the same terminal session and confirm no action was
sent. Neither recovery path frees the fixture for a second specimen.

Opening chat or the backend view writes to `display_events.jsonl`. These
actions should not invalidate a reviewed plan. Changes to the execution
journal outside the supported display-only events still require review.
Older reviews that only hashed the final 4 KiB of a longer journal must be
reviewed again; AX4LAB cannot verify their entire saved prefix.
