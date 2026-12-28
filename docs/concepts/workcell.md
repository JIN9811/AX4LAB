# Workcell: from experiment selection to physical handoff

The workcell is the set of stations and devices that handle one specimen. A
graph can be valid even when a transfer is unavailable. A saved task does not
prove placement, and a successful measurement does not prove that the fixture
is empty.

| What are you planning? | What to verify |
|---|---|
| One existing specimen | A single reviewed pickup and removal route, empty bed and the separate placement confirmation in Vision |
| A fixed list of shapes | Common dimensions, one design per specimen and the intended order |
| An LHS/BO study | Total count including the initial design, search space, reservations and measurement source |
| A virtual rehearsal | Test profile, all four device modes and the source label of each recorded result |

[Register devices](../gui/gui.md#register-devices) · [Plan in ORC](../gui/gui.md#orc-chat-route) · [Saved runs](../gui/run_resume.md#saved-runs) · [한국어 절차](../tutorials/user_manual.ko.md#chat-campaign)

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
   that the connected CAS scale pan is empty. A saved offline list is not enough.
   For QM100T, check the specimen dimensions and enter speed (mm/min), travel
   (mm) and load range (kgf) from the approved procedure.
5. **Confirm workcell** records inputs for this proposal for 15 minutes, or five minutes for a supplied specimen. It
   does not start a run. Confirm execution separately in ORC. Recheck after
   edits, a profile or task change, or a server restart. Existing preflight,
   Guardian and operator approvals still apply.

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

## Work with a supplied specimen

In ORC, identify the specimen as already made, give the outer dimensions and goal, and identify its printer station. Check the review for **Existing specimen** and a single pickup. This route requires a confirmed collection path. It can move the bed and enable physical preparation even though no deposition is planned.

1. Verify the requested empty-bed state, route and scale. Read any RS planning and camera restart permissions. The optional **Design only after final review** prepares an independent Gyroid candidate without another print.
2. Wait for the matching bed job to finish and the Vision placement request to appear. The job's finish means positioning completed. Confirm placement and hands clear only after those conditions are true. Ordinary Resume cannot acknowledge this step.
3. Follow the transfer receipt, net mass, platen verification, QM100T test number and RAW file. Reconcile the removal record with a fresh empty-platen observation. An approved workflow can continue automatically across those steps.
4. In [Virtual Lab](../gui/gui.md#virtual-lab), check whether a following design is marked as a preview. The supplied part's unknown internal structure cannot establish a training point for the reference CAD.

The [December examples](../gui/gui.md#physical-and-virtual-evidence) show one such 450 run completed after placement and a 425 run that required recovery. Both used supplied specimens.

## Plan a series in Live

Open the experiment name in the Live header. Check the applied graph and
revision, then open **Review setup and route → Review workcell** during an
ORC run review. Enter the number of specimens (1–100). **Suggest with ORC**
can propose the first pickup and one or two printers within the reviewed
routes. Edit the proposal before confirming. A suggestion cannot authorize
equipment or change the applied graph.

For example, `LHS 4 + BO 6, 2 printers in parallel` requests ten specimens.
Review the phase counts and printer capacity before confirming. The form
uses the routes, collection task and stages returned in `schedule_options`
by `GET /api/experiments/workcell`. Editing the count, printer count or first
pickup discards any pending ORC suggestion. The first available result can
enter testing while another independent specimen prints.

Two simultaneous prints require two independent, writable pickup stations.
The next available print can finish first. The scale, robot and platen are
shared: only one specimen enters the test path at a time. Repeat runs require
a separately verified `clear_utm_to_disposal` task from the platen to the
collection table. Only confirm if the table is configured for collection and
the path is clear. Without this task, review clearance with the operator;
there is no automatic removal or unattended repeat.

The header counts completed tests. **Specimen queue** lists current jobs
first and shows whether the next step needs a printer, print completion,
test results or operator input. For device-level diagnostics, call
`experiment.queue.status` to see the active job, `waiting_count` and
`waiting_job_ids` in submission order. This queue is local to the running
process. The specimen journal tracks progress across restarts.

Open the header for specimen numbers, printer and design parameters. A pending design is reserved, not a BO
measurement. SEA on this route uses the matched gross and tare readings,
never a slicer estimate. A missing receipt, uncertain dispatch or failed
clearance needs reconciliation. Do not submit another start. Resume an
approval hold only for the same job and stage; restarting the server does
not restore authorization.

### Coordinate agents and equipment in Live and Test

See [Adaptive workcell scheduling](adaptive_scheduling.md) for the forecast, allocation and replay method.

For a Live series, review two independent printer stations, the scale,
the UTM trial and the removal task in **Review setup and route**. Select two
parallel printers and at least three specimens. In **Test**, select
**Virtual bridge** and run the same LHS and BO study with real inference.
Both queues use `system.workcell_scheduling.policy` in
`runtime/configs/system.yaml`. It defaults to `coordinated`. Select
`rolling` to compare the previous handoff order. Changes take effect
when the controller loads its configuration.

| Owner | Responsibility |
|---|---|
| Equipment scheduler | Assign a distinct printer and pickup station. After the placement check, release only that printer. Keep transfer, weighing, compression and clearance in a single ordered path. |
| Agent scheduler | Schedule independent design and fabrication work alongside the current test. Give foreground workflow inference priority over background work. Collect or cancel the run's tasks when the owner exits. |
| ORC | Request a release or wait decision during transfer using the available measurements, pending points and forecast. Commit a release only after placement. Publish each accepted result once through the existing graph. |

An early BO point can use fewer measured results. For example, the fifth
point in a fully overlapped four-point LHS study can use two observations
and two pending designs. BoTorch uses pending coordinates in the acquisition
function. It fits the model on accepted measurements only. A late or
unavailable ORC response leaves the next decision to the normal rolling
path. The last observations still go into the final report.

In Live, the first completed printer can supply the first test. For
example, if P2 finishes first, ORC can propose P2 for specimen 3. The
controller waits for the recorded transfer, placement, scale reading
and measurement ticket before releasing P2. The queue links one
successor to that ticket and checks the selected printer again before
publication. Only the pickup station changes hands. The robot, scale
and platen stay with the current specimen until verified clearance.

Background fabrication uses a separate progress file. The next specimen's
camera preparation runs on the foreground controller before pickup so
it cannot restart vision during the current test. A printer input request
with a confirmed no-send receipt returns to the foreground after that test.
An uncertain publication stays in the journal for reconciliation.

Forecast values are in seconds and affect estimates only. Live uses device
receipts and Test uses accelerated virtual receipts. For a multi-specimen Live queue, history and cost evidence also work with
one available station. A paused parallel virtual run resumes with its own
reservations and accepted order. See [Common workcell execution](workcell_execution.md)
for the design interface and the capacity comparison. Older Test configurations can still use
`system.virtual_scheduling`.

In **Live → Timeline**, select the current run to inspect the ORC and
design lanes. Expand the ORC row for per-release timing and reasons.
Use **Compare schedules** to view a published timing study. A simulation
includes the configured print and compression durations. Recorded virtual
wall times include inference and agent processing with accelerated devices.
The comparison cannot start jobs. For replay inputs and commands, see the
[timing study](../../runtime/scripts/workcell_clock/README.md).

### Resume a series

- **No available printer:** check the reviewed printers, then choose **Resume**.
  The scheduler checks availability again before reserving the next specimen.
- **Printer input required:** resolve the connection or assignment issue.
  Only an explicit no-send record allows the same specimen to be submitted again.
- **Temporary status loss:** the monitor retries the status read for the same
  job within its existing retry budget. It never republishes the print.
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

### Match the schedule to the study

- **Fixed shape or ordered list.** [Design Workspace](../gui/design_workspace.md#fixed-geometry-series) can resolve 2–100 fixed requests sharing outer dimensions. Identical requests are independent specimens. The order in the list is the design order. **Accepted test order** can differ when both printers are used.
- **Two-variable Gyroid search.** Give cell-size and wall-thickness bounds and the total number of specimens. With six total and three initial LHS specimens, three remain for BO. Printing two at a time does not double the budget.
- **Single catalog variable.** Pin one saved design profile and revision in the [BO search space](../gui/design_workspace.md#search-one-parameter-of-a-saved-profile). The next acquisition needs accepted results for that family. **Waiting for other specimens** can be expected while initial work is in flight.
- **Support-free fabrication.** The review must match the printer, task, pickup station and artifact. Read the overhang warning. An independently valid slice can still produce a defective physical part. Inspect any explicit per-print duration limit in the proposal.

The saved workcell review binds the selected devices and revisions. Changing printer, UTM parameters or specimen count requires review of the new proposal. Loading a [named setup](../gui/gui.md#save-and-load-an-experiment-setup) opens a draft with its original graph version. It carries no old workcell authorization.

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

For a human-readable view, open [Live → Specimen queue](../gui/gui.md#live-cards-and-tool-evidence) and compare the ID, printer job and accepted order. In Virtual Lab, **비움 확인** indicates a recorded clearance. A fixture shown in a 3D view alone cannot verify that the physical platen is clear.

This boundary covers LangGraph experiment dispatch. It does not lock a
standalone maintenance console or prevent manual operation. Never use a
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
