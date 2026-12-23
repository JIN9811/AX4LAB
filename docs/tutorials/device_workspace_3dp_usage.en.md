<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Register and verify printers, slice without dispatch, review the finish, trace SPC jobs and reconcile uncertain starts.
source_of_truth:
  - runtime/web/templates/printer.html
  - runtime/web/static/printer.js
  - runtime/device_bridges/printer_fleet/bridge.py
  - runtime/device_bridges/printer_fleet/management.py
  - runtime/device_bridges/printer_fleet/dispatch.py
  - runtime/device_bridges/printer_fleet/artifact_delivery.py
  - runtime/utils/bambu_material_priority.py
  - runtime/experiments/support_free.py
  - runtime/experiments/specimen_queue.py
  - runtime/app/printer_wait_recovery.py
  - runtime/scripts/prepare_x2d_first_layer_lower_bed.py
  - runtime/scripts/import_printer_profile.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# 3D Printer Tutorial — Save, Slice, Inspect, Then Print

[Korean](device_workspace_3dp_usage.ko.md) · [Tutorial index](first_autonomous_run.md)

## Goal and preparation

Use **Main → Device Workspaces → 3D Printer** (`/printer`) to prepare a file you can trace back to one model and one printer profile. **For a slicing-only exercise, finish at Step 4.** Choose an existing profile, an STL or a supported 3MF on the runtime host and a matching slicer preset. Saving defaults changes that installation. Skip edits on a shared system unless you own the configuration.

The figures show the 22 December 2026 interface. Example values describe the captured installation. Use the settings verified for your machine, material, specimen and pickup route. [Start with a Virtual Lab run](first_autonomous_run.en.md) to explore an entire loop without hardware.

**Full-screen tour**

[Device Workspaces](../assets/device_workspace_usage/01_main_device_workspaces.png) → [Printer console](../assets/device_workspace_usage/02_3dp_console_overview.png) → [Connection and print defaults](../assets/device_workspace_usage/03_3dp_print_defaults_connection.png) → [Automatic ejection settings](../assets/device_workspace_usage/04_3dp_autoejection_handoff.png)

## Step 1 — Select the intended printer

![Selected printer, preparation controls and fleet](../gui/assets/screenshots/2026-12-22/printer.png)

In **Printer fleet**, check the stable profile ID and serial. The tabs in Main or an SPC report help you inspect printers. Apply an assignment in the printer workspace.

1. **Existing printer.** Select the ID, choose **Apply** and check the active device before editing. Under **LAN connection**, **Set Bridge Connection** saves changes. An empty access code keeps the saved one. **Reload Connection** reloads the saved fields.
2. **New printer.** Click **New printer**. Under **Printer registration**, enter **Registration name**, **Pickup station** and **Priority**. Choose **Bambu LAN · MQTT / FTPS** for a compatible printer. Under **LAN connection**, enter the host, serial, on-device name, model, username and LAN access code. If the local alias is blank, the device name supplies it. Confirm LAN-only and developer mode on the device before ticking those boxes. Save with **Save details**, then **Apply**. Give each printer its own address and serial.
3. **Verify the route.** Save the station first. Enter the actual **ActiveCam key** and choose **Verify**. Confirm the printer ID, station, robot route and camera in the prompt. The check reads telemetry and saves the camera association. Motion, route clearance and print approval require separate checks.
4. **Choose Assignment.** Keep **Fixed** for one printer. For **Auto · approved printers**, include the selected printer and only enabled, verified printers. Click **Apply**. Check the print profile, placement and materials on each printer before requesting run approval. A change to the reviewed set or settings requires another review.

![LAN connection and save controls for the selected printer](assets/screenshots/2026-12-22/printer-connection.png)

**Monitoring only.** Choose **Read only · monitoring only** when registering a new printer. **Refresh status** listens for a LAN report without publishing a command or changing the active printer. Use **Registration → Save name** for the alias. AX4LAB excludes this device from print assignment. Its LAN credentials remain unchanged.

| Configuration | What must match |
|---|---|
| Shared pickup station | Every eligible printer uses that station and the same ActiveCam. Confirm the actual route is shared. |
| Separate left and right stations | Use exactly one printer at `printer_left` and one at `printer_right`. Review each printer, station, camera and physical MTC pickup task revision together in the workcell. |
| Ready for dispatch | Current telemetry, approved profile and material, nozzle, support capability, build volume and no outstanding claim. Eligible devices are considered in order of increasing priority number. |

**AMS / Material Slots** controls a different choice. Read the reported tray types, order the slots with ▲/▼, select **Enable priority** and use **Save priority**. Check the saved order on each printer. At start, the bridge considers occupied slots in that order against the required material and sliced filament. A stale report or no compatible slot can block starting. The preference does not change filament during a print.

![AMS priority controls and registration details without an MQTT material report](../gui/assets/screenshots/2026-12-22/printer-materials.png)

**Existing installation.** From `runtime/`, `../.venv/bin/python -m scripts.import_printer_profile SOURCE DESTINATION` imports a supported X2D PLA 0.4 mm FTPS preset once. The first printer uses `memory/printer_profile.json` and added printers use `memory/printers/<id>/printer_profile.json` under the installation root. The importer refuses an existing destination. Keep connection data and profile files private.

## Step 2 — Set geometry placement and base print settings

1. In **Print Defaults**, match material, printer/model profile, nozzle diameter, layer height and bed temperature to the validated setup.
2. Pick **Specimen placement**. For **Custom center X / Y**, enter the specimen **center** in millimetres. Check its full footprint and the pickup path.
3. Inspect skirt/brim/raft and cap-skin settings. A cap changes the specimen face and can affect compression results. Record that choice with the design.
4. Enter **Bambu Source STL / 3MF Path** on the runtime host. Keep it distinct from **Bambu Sliced Artifact Path**.

![Print Defaults and specimen-center placement](assets/screenshots/2026-12-22/printer-defaults.png)

Re-slice the original model after a placement change. Existing G-code retains the old coordinates.

## Step 3 — Save start, speed and calibration options

![Print Start and Early Layers with independent override controls](assets/screenshots/2026-12-22/printer-start-options.png)

In **Print Start & Early Layers**, save only the options required for your test.

| Control | Check |
|---|---|
| First-layer override | First-layer height, speed and bed temperature have separate fields |
| XYZ speed scale (%) | Range 1–100. At 100 there is no reduction. The historical key is `xy_speed_scale_percent` |
| Start-Point Prime | Enable and enter an extrusion length in mm. Z lift has a different purpose |
| Layers 2–5 Speed Cap | Enable and enter a speed in mm/s |
| Layers 1–5 Z Speed Cap | Check the Z limit independently of the print speed cap |
| Bed leveling and flow calibration | These request startup routines. Check actual execution on the device |

Enter the values, enable only the intended overrides and scroll to **Test Specimen Defaults → Save Print Defaults**. This shared button saves the profile. Reload and check numbers **and** checkboxes. Disabled fields can retain values. **Reset Fields** restores the last loaded profile. The fallback specimen size and cell size here do not define a BO search space. Saved defaults leave active prints and prior files unchanged.

## Step 4 — Generate a sliced artifact without printing

1. Compare the source path and printer ID with your notes. Click **Slice Bambu Artifact** at the top.
2. Read the response in **Bridge Evidence Log**. Check success, returned path, hash and placement evidence. **Bambu Sliced Artifact Path** should now identify the new file.
3. Inspect the plate and G-code. Check orientation, layers, support, adhesion structures and final moves. Label any mass and time values as slicer estimates.
4. Record source, saved profile, artifact path, digest and validation result. Verify that there was **no upload or MQTT publish**. End the slicing exercise here.

A prefilled path alone cannot establish success. If the slicer reports an error, inspect the executable, preset, input and failure code before using any generated file.

### Optional first-layer rehearsal for X2D

From `runtime/`, prepare a separate local test file from a compatible, unpatched, single-plate, multi-layer X2D slice without support or brim.

```bash
../.venv/bin/python -m scripts.prepare_x2d_first_layer_lower_bed /absolute/path/to/source.gcode.3mf
```

Inspect the new archive and `report.json` under `artifacts/bambu_cleanup_trials/`. Confirm the source and output hashes, `printed_layers=1`, `park_z_mm=256` and `will_publish=false`. `estimates_scope=full_source` refers to the original job. Preparation writes files only. If later run under separate authorization, this test prints a first layer, lowers the bed and requires manual removal. It cannot establish full-height printability.

## Step 5 — Inspect auto-ejection separately

Under **Bambu G-code Autoejection → Post-print action**, choose the finish appropriate to the handling plan.

| Choice | Effect to verify in the resulting program |
|---|---|
| **Default · Slicer shutdown** | Original slicer end routine |
| **Lower Bed · Z256, no ejection** | Retain the part on the bed for pickup. Check the final lower-bed move and absence of a push or sweep |
| **Auto Ejection** | Expose the native provider, direction, Z offset, lane, push and optional sweep. Review the bed temperature. **High · 100 °C** can reheat the bed |

![Auto Ejection selected to expose temperature, push and sweep parameters](assets/screenshots/2026-12-22/printer-ejection.png)

1. **Fill Native G-code Defaults** fills the local form. Check every value before **Save Autoejection Config**.
2. Use **Validate G-code Preview** to inspect the proposed routine without creating a patched output file.
3. For a reviewed patch, **Generate Patched Artifact** creates a separate file. Recheck the returned path, hash, final moves and validation. Ejection and sweep test files can move hardware when executed.

**For one Live experiment**, ask Chat to set **Lower Bed** for the named printer for **This experiment only**. Inspect the proposed change, apply it and check **Pending**. Then review the ORC setup. A supplied specimen uses a separate empty-bed positioning job followed by confirmed placement. A new support-free print requires explicit workcell review covering the real print, overhang risk, lower-bed finish and pickup. Inspect the slice for one specimen with support, brim, skirt and raft disabled. A geometry warning can remain even when the toolpath has no support.

## Step 6 — Understand physical proof and start gates

![Physical Proof Package and completion audit](assets/screenshots/2026-12-22/printer-proof.png)

**Build Fail-Closed Proof Template** creates a package for actual observations. **Run Completion Audit** checks the evidence supplied. Use **Mark Bed Clear** only after matching the terminal job and physically verifying clearance. If the part remains on the bed, keep the station occupied. **Mark Not Clear** records that condition.

For an experiment, prefer the [ORC plan and Live SPC handoff](user_manual.en.md#chat-campaign). In **Review setup and route → Review workcell**, verify station, task revision, camera and pickup order. **Confirm workcell** and run approval are separate actions. Avoid submitting a duplicate job through the standalone page.

| Standalone control | What it establishes |
|---|---|
| **SPC Readiness**, **Pre-start Check** | Inspect prerequisites and blockers. Check the associated printer and file |
| **Upload Path Probe**, transfer, **Prepare HTTP Artifact** | Can access printer storage or expose a prepared file for retrieval. Use only the approved transport. A managed HTTP export is bound to the destination and digest and expires or closes after a complete printer fetch |
| **Print Command Draft** | Review target, plate, file, AMS mapping and options before dispatch |
| **Start Gate Check** | Check current blockers and permissions for this artifact |
| **Publish Start** | Can actually start a printer. Reserve this for a separately authorized, supervised standalone job |

Keep transfer URLs private. See the [Bambu bridge](../../system/device_bridges/bambu_x2d_bridge.md) for completion and cleanup requirements.

## Step 7 — Watch the run-owned SPC evidence

![SPC report for a selected run](../gui/assets/screenshots/2026-12-22/live-specimen.png)

1. In **Live → SPC → Report**, match run ID, specimen, printer, station, file and job ID. Compare transfer response, start result, time of latest telemetry, progress, remaining time and camera timestamp separately.
2. For multiple specimens, open **Specimen queue**. Match ordinal and job to each row, then check **Test** order. Independent designs can print in parallel on reviewed separate stations. Weighing and compression remain sequential.
3. Follow fresh status to the matching terminal state. An ETA, elapsed time, frozen frame, idle printer or previous job's finish alone cannot establish completion. Check the final action, bed state and vision handoff before transfer.

![Printer Control Gate and Speed / Queue without an active device report](../gui/assets/screenshots/2026-12-22/printer-queue.png)

**Scope of verification.** Printers 425 and 450 each demonstrated a first layer. The 450 sequence that reached compression and a next design started with a lowered empty bed and an existing specimen placed by an operator. The 425 sequence required recovery. A newly printed, support-free 50 mm specimen has yet to complete that whole physical sequence. See the [measurement walkthrough](user_manual.en.md#measurement-audit).

## Troubleshooting and completion

| Symptom | First check |
|---|---|
| Setting changes after reload | Check the active ID and **Save Print Defaults** response |
| Placement or speed stays unchanged | Re-slice the original model and compare digests |
| Slicer cannot open input | Check the runtime host's path, executable and preset |
| No approved printer ready | Recheck station, claim, material, nozzle, size and preset. Use `retry` only for an eligible wait **before assignment** |
| Transfer succeeds but start is blocked | Inspect gate reasons, current approval, material selection and bed state |
| FTPS, camera and MQTT disagree | Inspect freshness and status on each channel |
| Job assigned, acknowledgement missing | Keep the original reservation. Check the original printer and run. Never resend an uncertain start |

### Identify an unresolved job

For a known job ID, use [printer wait recovery](../gui/printer_wait_recovery.md) on the original run. A manual job needs matching completion evidence before physical bed clearance can release its reservation.

When Chat reports **Not applied · Reconcile the previous printer job**, stop applying changes. From `runtime/`, replace `RUN_ID` below with the original ID. The first command reads local records. The second also queries the original printer for a recorded empty-bed positioning attempt.

```bash
../.venv/bin/python -m app.printer_wait_recovery RUN_ID --inspect-claims
../.venv/bin/python -m app.printer_wait_recovery RUN_ID --compare-park
```

| Evidence | Interpretation |
|---|---|
| `park_attempt` | Match sequence, unique filename and SHA-256 against the archived request |
| `previous_job` | The job predates this request. Do not use its ID or the MQTT sequence as this attempt's job ID |
| `matching_finish` or `matching_cancel` | A distinct job, matching filename and empty queue were observed. The comparison alone keeps the reservation and leaves placement unapproved |
| `rejection` | A matching explicit refusal and fresh path error were recorded. A timeout or empty history is insufficient |

If the outcome remains unclear, obtain the original printer's diagnostic record. Where the comparison permits it, `--compare-park --report-no-motion SUBTASK` records an operator's observation only. Use `park_attempt.subtask_name` for `SUBTASK`. The observation leaves the reservation in place and cannot establish a terminal state.

### Operator reconciliation

Only after independent verification, `../.venv/bin/python -m app.printer_wait_recovery RUN_ID --reconcile-claim evidence.json` can release the reservation. It does not resume a run, dispatch or authorize placement.

- Provide the original `device_assignment` including `action`, verified `task_id` string, `reason` and paths to distinct `terminal_file` and `clearance_file` JSON records.
- Both records need matching `action`, `resource`, `station`, `printer_profile_id` and `task_id`, a `timestamp`, `verified: true` and their respective `kind` values `terminal` and `clearance`.
- For a **late job ID**, put `outcome: "observed_park_terminal"`, `task_id: null` and the returned `park_attempt` in the document and both records. Recovery rechecks the printer for the matching terminal job.
- For a **recorded refusal**, use `outcome: "rejected_before_start"` and `task_id: null` in all three. Copy the exact `rejection` to both records.
- Both special cases require the original `revision` and time-zone-aware timestamps from the last five minutes in both records. Include `station_clear: true` and `pending_jobs: 0` in the clearance record. Keep the reservation if evidence is missing.

**Abandoned empty-bed positioning only.** After the original process has ended, an operator can use `../.venv/bin/python -m app.printer_wait_recovery RUN_ID --release-idle-park SUBTASK` for the identified abandoned request. The printer and station must be free of other claims. A fresh check must show an empty queue and either an idle printer with no job or an older terminal job. Active, paused or uncertain status keeps the claim. The journal records `idle_park_released` and leaves the old outcome `unknown`. This cannot replay the attempt or authorize placement. Review any new request in Live.

## Further reading

- [Printer fleet](../../system/device_bridges/printer_fleet_bridge.md)
- [Bambu settings and implementation](../../system/device_bridges/bambu_x2d_bridge.md)
- [SPC agent evidence](../../system/agents/specimen_agent.md)
- [Execution profiles](../../system/runtime/test_mode.md)
- [Operator walkthroughs](user_manual.en.md)
