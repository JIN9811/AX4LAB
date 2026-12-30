# GUI

Use **Main** (`/`) to select an experiment and configure devices. Open **Live** (`/live`) to plan it with ORC, review what will run and follow the current specimen. The [screen tour](../../system/runtime/gui/visual_structure.md) and [operator manual](../tutorials/user_manual.en.md) provide full walkthroughs. [한국어 사용 설명서](../tutorials/user_manual.ko.md)

![Live with the agent list and the current experiment](assets/screenshots/2026-12-22/live-overview.png)

*Screens captured on 22 December 2026 use an isolated installation based on `d6df050`. The [capture record](assets/screenshots/2026-12-22/capture_manifest.json) describes the setup example, the Virtual Lab correction for specimen IDs and the Replay points reconstructed from simulation. Empty panels and sample values describe that session only.*

## Status at a Glance

| At a glance | Details |
|---|---|
| Purpose | Navigate the Main GUI, Live GUI and connected workspaces |
| Entry points | `/` · `/live` · `/ide` |
| Coverage | Run control, models, agent reports and device-workspace entry |
| Implementation | [Main GUI](../../runtime/web/static/app.js) · [Live GUI](../../runtime/web/static/planning.js) |
| Execution boundary | Controls can invoke runtime/device actions; this guide is not execution evidence |
> [Closed-Loop Runtime, Pages and Agent Execution Reference](../../system/runtime/closed_loop_and_pages_reference.md)


| What would you like to do? | Start here |
|---|---|
| Run a notebook or reproduce a report | [Tutorials](#tutorials-and-reproduction) · [Workshop guide](../tutorials/harness_workshop.en.md) |
| Plan or edit a series | [Chat and ORC](#orc-chat-route) · [Save inputs and graph version](#save-and-load-an-experiment-setup) |
| Connect a model or instrument | [Model endpoints](#llm-connections-window) · [Device registration](#register-devices) |
| Run a rehearsal | [Test profile](#test-mode-settings-run-length) · [Virtual Lab](#virtual-lab) |
| Follow or investigate a run | [Live cards](#live-cards-and-tool-evidence) · [Warnings and recovery](#when-progress-stops) |
| Review a measurement | [Replay](run_replay.md) · [Artifacts](artifact_preservation.md) · [Evidence summary](#physical-and-virtual-evidence) |

[Main dashboard](assets/screenshots/2026-12-22/main-dashboard.png) · [Run Control and Device Workspaces](assets/screenshots/2026-12-22/main-workspaces.png)

**Main → Run Control** shows the selected **Experimental Package**, objective, mode and inference route. Open **Setup & requirements** before planning. **Dry run** checks the graph, while **Start test** can use the real devices configured for that test. The [CLI reference](../cheatsheet.md) covers the same server and the [Runtime IDE](../../system/runtime/runtime_ide.md) covers graph versions.

### Check the selected package

Switching packages opens a fresh Setup. Save any inputs you need first. On Main, check the package name and version, then expand **Setup & requirements**. The selected path determines the next step.

| Main shows | What to do |
|---|---|
| **Not dry-run** on a saved version | Select **Dry run** on Main and check for **Dry-run passed** on that version. An IDE check of an unsaved draft does not record this result. |
| **Changed** | Inspect the listed dependencies. Review the changes and save a new version before trying to use it. |
| **Test only** | Use the permitted test path. This package cannot launch Live execution. Check the device settings for the test. |
| **ORC review only · original approval required** | Return to **Open current ORC** for the original proposal. A disconnected test requires **Dry run**, **Request test approval**, approval for that review and **Start approved test**. |
| Installed closed-loop package | **Plan in Chat / ORC** opens planning. **Mode → live → Open Live** also opens Live with the selected inference backend. **Mode → test → Start test** sends a run request. |

A dry run checks the graph without starting devices. For Live execution, verify that the selected version supports Live and has the required matching dry run. A reviewed workflow, a dry run and execution approval are separate checks.

### LLM Connections window

Open **Connection Settings ↗** in the Main GUI's LLM Control panel. The separate
window reuses the existing cards instead of introducing another run-control page.

- **Current Mode:** shows the current runtime, model status, API key status and
  resolved endpoints. **Load Current Mode** refreshes this view. Viewing it does
  not change the inference route.
- **API Connection / Local LLM Connection:** register and edit endpoints in the
  corresponding provider view. **Add Endpoint** takes a unique **Endpoint ID**,
  display name, API base URL, manually entered **Served model ID**, optional access
  token and vision capability. There is no automatic model discovery. Two endpoints
  may serve the same model ID while keeping distinct addresses and credentials.
- **Role Assignments:** select registered endpoint IDs for **Orchestrator** and
  **Worker / vision**. Optional fallback selectors also refer to endpoint IDs;
  leave them at **None** when no fallback is intended.
- **Server management target:** links a local endpoint to an operator-configured
  server for Loading/Unloading. It is separate from the served model ID. External
  servers without a target show **Registered** and must be started on their hosts.
- **Edit / Remove:** edits keep the endpoint ID stable. Remove only unregisters
  an endpoint; it does not stop its server or delete model files. Save replacement
  role and fallback assignments before removing an assigned endpoint.
- **Runtime Backend / Agent Work:** show the selected runtime and **Ready** (or **Working**).
- **Test Connection:** sends one short request to the chosen role's endpoint, without
  fallback, saving settings, loading models or starting an experiment. API tests
  can incur a small charge. Load a local model before testing it.
- **Save Endpoint / Save & Apply:** the first saves the endpoint registration;
  the second saves role assignments for future requests. Settings survive refresh
  and server restart. Neither action changes the selected inference mode.
  Active runs and LLM requests block editing the runtime connection.
- **API Key:** uses the existing private key store. After changing the API
  address, save its role assignments and explicitly register a key for the address
  shown in the dialog. A key belonging to another address is not sent to it.
  Per-endpoint tokens can instead be entered in Add/Edit Endpoint. Use API Key
  **Enable** / **Disable** to control API routing, including API endpoints
  with their own tokens.

![Current mode and connection settings for model endpoints](assets/screenshots/2026-12-22/llm-connections.png)

For a standalone local vLLM server, set `AX4LAB_VLLM_DOCKER_CONTAINERS` in
`.env` to the existing reusable container name (or comma-separated names).
Restart AX4LAB, edit the local endpoint, and select **Docker · container name**
under **Server management target**. Match the published loopback port and
`--served-model-name`. **Unload** stops that container and **Load** starts
it with its original settings and waits for the model in `/v1/models`.
Status polling never starts a container. Remote services can stay **Registered**.

When multiple endpoints serve the same model, choose the card with the
**Orchestrator** or **Worker / vision** role. Loading an **Unassigned** server
does not change role assignments. The cards show Docker or Kubernetes and
report startup stages when available. If a load fails, the error appears on
the affected card. Retry with **Load** after resolving the reported issue.

The window is also available at `/llm-connections`. Connection settings stay in
the local, Git-ignored `memory/llm_connections.json`; do not share this file if it
contains an endpoint token.

#### Connect a model server on another machine

AX4LAB can use an existing OpenAI-compatible model server without installing
its model weights or GPU runtime on the AX4LAB PC. The endpoint must be reachable
**from the AX4LAB server**, not just from the browser. It must support chat
completions (`POST /v1/chat/completions`).

1. Start the model service on its host. Obtain its API base URL, exact served model
   ID and token, if authentication is enabled.
2. Open **Connection Settings ↗ → Local LLM Connection** (or **API Connection**
   for the API route), then **Add Endpoint**. Choose a stable, unique endpoint ID
   and enter the display name, URL and served model ID manually. Do not append
   `/models` or `/chat/completions` to the base URL. Enter a token if required and
   enable **Supports vision input** only when the server supports it.
3. Leave **Server management target** at **External server** for a server managed
   elsewhere. Select a configured target only when AX4LAB should control that
   specific server's Loading/Unloading. Click **Save Endpoint**.
4. Choose the saved endpoint in **Orchestrator endpoint** and/or **Worker / vision
   endpoint**, and replace or clear obsolete fallback assignments. One endpoint
   can serve both roles if it supports the required tasks. Use **Save & Apply**;
   if using the global API key, register it for the address shown by **API Key**.
5. Choose each role in **Test role** and click **Test Connection**. Text replies
   confirm connectivity, not vision/task accuracy.
6. Use `ax4lab backend vllm`. Check **Current Mode** for the orchestrator and worker.
   Each uses its registered local model when the serving endpoint reports that model.
   **API Key → Loading** allows API fallback for new requests when the local model
   is unavailable. **Unloading** disables API routing. Explicit module pins take priority.

**Checkpoint:** after reopening the window, the registrations and role assignments
remain saved, and each selected endpoint returns a test reply. External endpoint cards
show **Registered**, not a claim that the remote model is healthy. Start and stop
those services on their own hosts; AX4LAB's Loading/Unloading buttons apply only
to their configured management targets. The CLI equivalents are
`ax4lab model load <endpoint-id>` and `ax4lab model unload <endpoint-id>`.
No repository-local model path is needed.

| Symptom | Check |
|---|---|
| Connection test fails | Host/port, service binding and firewall. `127.0.0.1` refers to the AX4LAB server itself; use the model host's reachable address for another PC. |
| HTTP 401/403 | Endpoint token and permission. Tokens are not reused across different addresses. |
| Text works but image tasks fail | The worker must accept image inputs; a text-only model is insufficient for vision agents. |

Use a trusted LAN, VPN or authenticated HTTPS endpoint. Do not expose an
unauthenticated model server publicly or copy private connection files into Git.

### Test Mode Settings: run length

Open **Run Control → Test Mode Settings** (`/test-mode-settings`). Read **Physical boundaries** for Specimen Making, Vision, Manipulation and Lab Equipment. Each row can be **Preflight only** or **Real device**. The **Real** and **Preflight** summary shows the saved path's effects as you edit.

| Path | What to check |
|---|---|
| Virtual Bridge | For an all-virtual exercise, verify all four rows are **Preflight only** and the summary lists **Real: none**. Review the resolved profile again before starting. |
| Installed Printer | A skipped print body can still involve real printer motion. Review the cooling, ejection, specimen placement, camera and handoff requirements. |
| Physical Print | A real printer may start a job. Check the selected device, material, plate, route and every downstream stage. |

**Total Cycles** is shared by the three test profiles. Use a positive integer and **Save profile**. **Restore this profile** keeps the shared count. **Restore all profiles** returns it to the configured default, initially 15 in [test_modes.yaml](../../runtime/configs/test_modes.yaml). A new test snapshots its budget. The active run and subsequent Resume retain the admitted count. A Live workcell series uses the reviewed specimen schedule. Read the actual Guardian decision for a hold.

Selecting a profile tab edits that path only. **Save profile** records its settings and the shared count. Use **Reload** to verify them. Main's **Start test** does not send the name of the tab you last opened. For a virtual exercise, use the [explicit Virtual Bridge request](../tutorials/first_autonomous_run.en.md#step-4--request-and-review-the-test-plan) after checking all four boundaries.

**Dry run**, a **physical preflight with no actuation** and **Virtual Bridge** are three different checks. A graph dry run validates the route. A legacy no-actuation physical preflight without a virtual measurement source ends at `preflight_complete` when the UTM provides no CSV. No Analysis or BO result follows. For a complete simulated series, use the resolved all-virtual **Virtual Bridge** profile, which supplies synthetic measurements.

![Test profiles, run length and device modes](assets/screenshots/2026-12-22/test-mode-settings.png)

### Agent-owned report attention

`agent.attention_requested` is a presentation-only event issued by an agent at
an execution checkpoint. Generic `stage_transition` events remain routing trace
and do not select a report. Attention performs one existing left-binder click,
without window focus, scrolling, capture, approval, or device commands.

| Owner | Checkpoint | Additional UI action |
|---|---|---|
| DSN | Entry into its design handoff | None |
| SPC | Current fabrication call confirms a published, started print | Play printer video |
| VIS | Post-print Active Cam check | Show the report with Active Cam |
| VIS | Home interlock ready, then a fresh placement photo is published | Select Verification 1 |
| VIS | Verified replay completion, then a fresh clearance photo is published | Select Verification 2 |
| MAN | Inference start returns POLICY_ACTIVE or RUNNING | None |
| EQP, ANL, KNW, BO | Entry into their respective handoff | None |

Printability checks, passive printer status, and routing alone cannot request SPC
attention. Requests are deduplicated by run/cycle/specimen/checkpoint. The browser
rejects foreign runs, older cycles, and events older than 30 seconds. A delayed
panel can retry its UI action for up to 10 seconds; operator navigation cancels
the pending action. Presentation failure does not fail an experiment.

Vision navigation follows capture-preview publication, before model review. A
waiting home interlock or failed capture does not navigate. These display events
do not change robot completion, verification, or equipment handoff decisions.

**Live → Design** and **Bayesian Optimization** distinguish an initial LHS design, a generated candidate, a measurement and a BO proposal. A completed design can have an STL while its score is still pending. On `/bo`, the LHS figure retains separate `_lhs_design_step_NNN` artifacts. Check axis labels, objective and observations before interpreting a posterior or acquisition plot. A waiting or stale plot requires current data for that run.

### Live conversations

Live opens in **Chat**. Select **Orchestrator** in the agent list to see its report alongside **Experimental Setup**. Use **Chat** on the report toolbar to open the runtime conversation, then **Hide** to return to Setup. Your draft stays in the chat. The **Chat** button above the agent list returns to the full-page conversation.

- **Connected** means the event stream and state sync are working. **LIVE** lights up cyan when the orchestrator is ready. A sync error dims it until the next successful refresh.
- Select the experiment title to see the goal, run ID, stage, agent, connection details and token usage. On smaller screens, the run mode, elapsed time and resource readings move into the same panel. Emergency controls remain available in both views.
- The cycle bar shows one segment per cycle up to 32, then switches to a continuous bar. An unlimited run shows **∞**. If the total is unknown, only the current cycle appears.
- The highlighted agent is the selected report, not necessarily the running agent. Select an agent to return to its report. On narrow screens, scroll the agent list horizontally.
- The bottom bar shows the current and next agents and pending actions. Select **Show Dock** to see events and device connections. The dock starts collapsed.

| Mode in Chat | Where the message goes |
| --- | --- |
| Chat | General questions, reviewed Wiki context and file discussion on the displayed endpoint. Text such as `start` is not an experiment command. |
| ORC | Choose **Selected**, **Current** or a specific agent next to the attachment button. Suggestions fill a draft. Press **Ctrl+Enter** to send. The dashboard and this view share one runtime conversation. |
| System | Local source inspection, latest Guardian decision codes and reviewed UI changes. On remote endpoints, confirm each public question; no source lookup, previous turns or changes. |

**History** manages conversation threads. Use **New chat** or **Temporary chat** to separate questions. Check the destination and any selected source before sending. A thread, a saved experiment setup and a run ID have separate lifetimes. Use **To ORC** or **Research brief** to review the content being transferred into planning. Chat and System use Enter to send and Shift+Enter for a line break. The ORC composer uses Ctrl+Enter to send.

**Memory.** Open Live on localhost and select **Chat → Memory**. Memory starts off. Local Chat and each registered HTTPS API destination have separate preferences. When using an API, check the displayed model and endpoint before enabling: subsequent text questions include the preferences saved for that destination.

Type `Remember: use SI units` or add a preference in Memory, then confirm. Open Memory to inspect or forget individual entries. Switching off clears the Chat context without deleting saved entries. Public Wiki search stays available. ORC, System and attachments do not receive saved preferences.

On a shared browser, forget private entries before handing it over. Clearing cookies removes access to the browser profile; it does not delete the records.

**Review a UI change.** Open Live on localhost with a local vLLM endpoint and the main source checkout. Name a file such as `bo_visualization.js` and describe a small change. System can inspect Guardian and test proposed UI changes in a temporary copy using Node, bubblewrap and prlimit. Only selected BO chart colors, stroke widths and font sizes are eligible for **Apply to main**. Other proposals are for review only.

Review the diff and test result before confirming. The review expires after ten minutes. Applying requires an idle runtime and unchanged source. It edits one working file without committing, restarting or deploying.

### ORC chat route

Choose **Live → Chat → ORC** and target the Orchestrator for planning. Main's **Plan in Chat / ORC** opens planning for the selected experimental package. **Research brief** can organize the goal, constraints and proposed steps before submission. Review the proposed graph against registered capabilities. A reviewed route, a saved plan, and permission to execute have separate states.

#### Plan an initial search

Give units, dimensions, a measurable objective, bounds, material and resource limits. This is a planning example. Adapt parameters to the registered equipment and intended procedure.

> On the current compression route, maximize absorbed energy for PLA Gyroid specimens, 50 × 50 × 50 mm. Use a cell size of 8–12 mm and wall thickness of 0.8–1.2 mm. Plan 8 specimens with 4 initial LHS points and BO for the rest. Use 2 printers in parallel.

Then check the reply with two different follow-ups.

> Change to 6 specimens with 3 initial LHS points. Keep the other inputs.
>
> What total, initial count and printer assignment are under review?

[Initial Chat](assets/screenshots/2026-12-22/live-chat.png) · [ORC composer with a loaded setup](assets/screenshots/2026-12-22/live-chat-orc.png)

The draft should now read **6 specimens · LHS 3 · BO 3**. Verify the remaining bounds and material. A status question preserves the proposal. To choose a particular printer, identify its registration name. To switch to two, name both and ask for parallel printing. Check the resulting IDs, pickup stations and revisions. Two printers share the robot, scale and test machine. The next available print may reach the test first.

Use digits with the count units. A Live series accepts 1–100 specimens. When specifying initial LHS points, choose an integer from 2 through the total count. The remainder is the BO budget. Select one or two printers, up to the number of specimens. Independent print jobs can overlap. Weighing and compression still use the shared stations in turn.

For QM100T, send the instrument values as a separate message, for example, “UTM crosshead speed 50 mm/min, end displacement 35 mm, load range 2,000 kgf.” Verify all three fields under **Requested trial**. Then send “Change only the test speed to 25 mm/min.” The other two values should stay unchanged. The load range is an instrument setting. The measured peak is reported in N.

#### Compare different geometries

For an ordered comparison, describe each specimen and explicitly exclude optimization.

> Plan 2 specimens, both 50 mm PLA cubes. First use Simple cubic with a 10 mm cell and a 1.5 mm strut diameter. Second use Schwarz P sheet with a 12 mm cell and a 1.6 mm wall. Compare absorbed energy without optimization. Show the order and dimensions before execution.

Read back the representation and relevant dimension per specimen. A strut diameter and sheet thickness describe different structures. For a saved geometry, use [Design → Plan with saved revision](design_workspace.md#use-the-same-designs-through-designagent). See the [workcell guide](../concepts/workcell.md#plan-a-series-in-live) for reservations and processing order.

#### Review and start

1. Open **Review setup and route** when offered. Inspect the goal, graph version and digest, proposed measurements, constraints and any missing inputs. **Propose Setup** creates drafts when supported. Confirm individual values in **Experimental Setup** and review again if the proposal becomes stale.
2. In **Review workcell**, check the specimen count, parallel printers, first pickup, camera, transfer task revision, CAS scale and QM100T parameters. Resolve any missing or mismatched route. Some fields are pinned to the proposal. To change them, edit the plan in ORC and reopen the review.
3. Read each permission. Permission to start RS planning includes motor torque. Camera restart, a clear collection area and support-free printing have their own scope. **Confirm workcell** records the reviewed choices for this proposal. The run stays stopped until execution is authorized separately.
4. Confirm execution in ORC only for the intended run and review any **Approval required** request. Check the experiment title for the active run ID, graph and current stage. Normal agent handoffs proceed without another message for each step. A request for placement, approval or recovery is a real wait.

#### Follow up during the run

Open **Live → Harness → Agent evaluation** for the current run or select an archived run and cycle. Expand an agent to see its task duration percentiles, model queue, calls, provider time, token counts, repeated text inputs, proposal checks, recovery and delegated sessions. Refresh reads existing task receipts only. The read-only endpoints are `GET /api/harness/runs` and `GET /api/runs/{run_id}/agent-evaluation` with optional one-based `?cycle=1`.

Task completion records an attempt finishing. The owner outcome reports acceptance, deferral or an unsuccessful result. Tool validation checks the proposal contract. Assess decision correctness against reviewed handoffs or experimental outcomes separately. Native time sums concurrent sessions within the enclosing agent, including delegated calls. It overlaps provider time and can exceed elapsed run time. Root task durations exclude child rows. Token totals use reported usage, and missing data in older receipts appears as a dash. Repeated inputs count comparable text requests within one task, including legitimate retries. Images are excluded from comparison. The evaluation records counters without prompts, images, fingerprints or raw provider errors.

Open **Timeline → Workcell schedule** or use the shortcut in **Specimen queue**. The run view shows recorded fabrication, pickup waits and agent stages in local time. Use the date picker, specimen search or range controls to inspect a long run. Selecting grouped marks zooms in. **Stage times** lists the visible stages or the selected specimen. Historical runs without timestamps do not gain estimated events.

**Compare schedules** shows a separate accelerated replay, when published. The summary reports medians across matched trials. The bars show one matched trial in elapsed time. **Agent scheduling** compares an ORC advisory call during placement checks with a call after the checks. Expand **Decisions and agent timing** for the recorded decisions and the source run's cumulative native session time. Task queue latency tracks queued-to-running events. These controls do not change the active experiment, model settings or device dispatch.

Ask “What stage is the current specimen in? Explain without operating equipment.” For a review note, try “At the next orchestrator review, report the peak through 25 mm separately from the full-curve peak.” Check the pending note count and the next **orchestrator.followup** message. An accepted note is queued for review. It cannot change an ongoing compression command. Confirm any objective change through its own review and use the run controls for pause, resume or stop.

### Save and load an experiment setup

Open Live directly on the AX4LAB computer at `localhost` or `127.0.0.1`. Use **Live → Chat → Setups**, the experiment title's **Experiment setups**, or **Save or load setup** in the Setup panel. These open the same library.

1. In **Current setup**, check the LangGraph name, version, nodes and edges. **All inputs** exposes stages, graph SHA-256, experiment revision and draft values. Check the geometry or saved design reference, specimen count, LHS/BO split, printers and UTM settings.
2. Enter a unique single-line **Setup name** of 1–80 characters and choose **Save setup**. For example, save the eight-specimen review as `Gyroid 8 A` before editing a second version.
3. With the runtime idle, save any current draft you still need. Under **Saved setups**, choose **Load as draft**. Live opens ORC in a new planning session with the saved graph version and editable inputs. Check the graph digest and review any **Review separately** entries. Supported proposals such as research goal, BO search space and acquisition return as drafts, including values previously confirmed.
4. If a different graph digest is reported, select the original saved graph version in Run Control. Where the graph matches and equipment or experiment settings have changed, **Use current settings** requires another review. The chat shortcut asks you to inspect such changes in the library.
5. Inspect **Planning · not started**, **Draft inputs** and **Review setup drafts**. Reconfirm the values that should apply, verify the route and authorize a new run separately. Approvals, results, reservations and prior progress stay with their original run.

![Experiment setups with saved graph versions and input summaries](assets/screenshots/2026-12-22/live-setup-library.png)

For a shortcut, send one command at a time with the exact saved name. Use **Auto** in **Chat** or type directly in **ORC**. Leave attachments out. These shortcuts are handled locally by the page.

```text
/setup save Gyroid 8 A
/setup load Gyroid 8 A
/셋업 저장 자이로이드 8개
/셋업 불러오기 자이로이드 8개
```

![Loaded inputs awaiting review in ORC](assets/screenshots/2026-12-22/live-setup-restored.png)

[Review a BO search space draft](assets/screenshots/2026-12-22/live-setup-domain.png)

**Edit** opens ORC with the selected block and revision. Check **Editing** above the composer. **Exit editing** clears that context. **Confirm** schedules a proposal for the next new run. **Discard** removes a proposal. Loading or removing a named setup leaves the earlier run intact. To continue an interrupted experiment, use [Saved runs](run_resume.md#saved-runs). For proposal, readback and admission semantics, see [Live GUI runtime contracts](reference/live_gui_reference_alignment.md).

## Register devices

Use **Main → Device Workspaces** to configure each device. **Experiment devices** then assigns the registered Robot and UTM roles for new experiments. An inherited selection offers **Pin**. A changed selection offers **Apply**. Confirm one change at a time. **Off**, **Unavailable** or an incompatible policy requires a route review. The printer list links to its own assignment screen.

![Experiment device choices and printer assignments](assets/screenshots/2026-12-22/main-experiment-devices.png)

### 3D Printer

1. Open `/printer` and select **New printer**. Give the Bambu LAN registration a distinct name, pickup station and priority. In **LAN connection** enter the host, serial number and credentials for that printer. Confirm LAN and Developer mode only when verified on the unit. **Save details** creates the entry. **Read only** entries are for monitoring.
2. For an existing entry, **Set Bridge Connection** saves LAN changes separately. Recheck the identity and save the pickup station before verifying again. Select **Apply**, enter the station's **ActiveCam key**, then **Verify**. The confirmation covers this printer, station, robot route and camera. Selecting a tab only changes what you inspect.
3. In **Assignment**, choose **Fixed** for one printer or **Auto · approved printers** and select eligible, verified printers. Apply the assignment. Compare the registration names, profile IDs and stations with the ORC review. A read-only or disabled printer cannot take a scheduled print.
4. Compare **Live Status**, **Video Status** and **SPC Readiness**. MQTT reports, camera evidence, storage or transfer readiness and permission to publish are independent. **Test Status** can show a simulated response. Check **Connection Confirmation** and the actual blocking reason before using hardware.
5. Check **Print Defaults** and **AMS / Material Slots**. A missing MQTT slot list means material evidence is unavailable. If using priority, put the intended slots in order, check **Enable priority**, then **Save priority**. Printer assignment and AMS slot selection have different purposes.

[Printer screen](assets/screenshots/2026-12-22/printer.png) · [Material slots](assets/screenshots/2026-12-22/printer-materials.png) · [Control Gate and Speed / Queue](assets/screenshots/2026-12-22/printer-queue.png) · [Print defaults](assets/screenshots/2026-12-22/printer-print-options.png)

| Control or message | How to interpret it |
|---|---|
| **Slice Bambu Artifact** | Builds a local artifact from the chosen STL/3MF. Re-slice after changing placement, presets or first-layer settings. Record the file hash and selected plate. |
| **Upload Path Probe** / **Prepare HTTP Artifact** | Checks transfer or makes the artifact available over the configured route. These can write or expose a file. A successful connection alone does not prove file transfer. |
| **Pre-start Check** | Reviews video, slicing, applicable postprocessing, transfer and start checks. Inspect the returned stages and hash. A prepared artifact has no print-start receipt. |
| **Print Command Draft** / **Start Gate Check** | Checks the proposed command and its prerequisites. `http_artifact_ready_not_started` still means waiting for a start decision. |
| **Publish Start** | A separate physical action. Never duplicate the controller's scheduled dispatch. After a start, verify the matching printer task ID and fresh job status. |
| **Speed / Queue** | Printer telemetry. Use the Live **Specimen queue** for experiment-wide reservations and accepted tests. |

For a support-free workcell route, review the overhang warning, printed geometry, material and pickup fit. The selected specimen stays available for the reviewed pickup. A standalone ejection routine is a different procedure. For a supplied specimen, follow the **empty bed** and **placement** prompts in [the workcell guide](../concepts/workcell.md). Use the [3DP walkthrough](../tutorials/device_workspace_3dp_usage.en.md) for detailed controls and [printer recovery](printer_wait_recovery.md) for interrupted monitoring.

### Vision, serial, robot and instrument

| Workspace | Register and verify |
|---|---|
| [Vision](../tutorials/device_workspace_vision_camera_bridge_usage.en.md) · `/device-bridge/vision-utm` | Use **Load Config**, **Detect Devices**, **Apply Camera** and **Pre Start Check** for the intended camera. **ROS Loading** manages the configured process. Check the frame source and timestamp. **Virtual Pose Test** and live snapshots have different effects. |
| [Serial Communication](serial_communication.md) · `/serial` | Choose CAS MWII Plus or Qmesys QM100T, create a profile and save the port and settings with **Set**. **Connect** opens a device. Check units, identity and ownership. Use [QM100T model](qm100t_model.md) for a read-only view of an existing stream. |
| Manipulation · `/lerobot` | Match the saved profile, station, controller and task version. In **Tasks · Vision · Workcell**, inspect **Refresh status** and **Open selected task**. For RS check the scale, camera, transfer and removal tasks. An offline list proves only that tasks were saved. |
| Windows Automation · `/equipment/windows` | Choose **New Profile**, the appropriate equipment module and its Worker. In **Saved Workers**, select the paired Worker for this profile. Check **Worker Health** and **Apply** the profile. Select **Open Agent Manager** to review the exact [Skill Flow](assets/screenshots/2026-12-22/equipment-agent-manager.png). See [demonstration authoring](equipment_demonstration.md). |
| PLC Safety · `/plc` | Inspect the configured source, connection and active stop or latch before an operation. Follow the [PLC guide](../../system/device_bridges/plc_safety_bridge.md) for recovery. |

[Serial screen](assets/screenshots/2026-12-22/serial.png) · [Vision screen](assets/screenshots/2026-12-22/device-bridge-vision-utm.png) · [Equipment profile](assets/screenshots/2026-12-22/equipment-windows.png) · [Manipulation workspace](assets/screenshots/2026-12-22/lerobot.png) · [PLC status](assets/screenshots/2026-12-22/plc.png)

The Linux **Bridge on This PC** is a separate local development Worker. **Start**, **Health**, **Select** and **Stop** target that managed process. Verify which Worker is selected before using a profile. Acquisition and result export must reference the actual instrument and its test number.

### Manipulation and policy workspaces

**Tasks / MTC** opens the task console. **Cameras**, **Grasp models** and **STL files** are supporting tools. Check the chosen target before opening a task or starting any service. A plan, a saved node and a robot execution receipt are distinct records. For detailed binding and effects, see [Manipulation Bridge](../../system/hardware/manipulation_bridge_migration.md).

Check the [Manipulation Agent Bridge](assets/screenshots/2026-12-22/lerobot-agent-bridge.png) for the saved task and runtime evidence. For LeRobot recording and [Inference / Rollout](assets/screenshots/2026-12-22/lerobot-inference.png), inspect the selected and saved profile, persistent port IDs, camera keys, task description and policy checkpoint. Ensure the environment and dataset format match the selected policy. A test preview can show simulated ports. Live controls can start subprocesses or operate hardware. A completed recording, training job or simulated policy does not commission a station-specific transfer. Follow the [LeRobot operating guide](../../system/hardware/lerobot_robotis_manipulation_runtime_guideline.md) and [dataset naming rules](../../system/runtime/lerobot_dataset_policy_naming.md).

### Module Management

Open [Module Management](assets/screenshots/2026-12-22/module-management.png) (`/module-management`) to inspect the owner, execution order, allowed tools and UI descriptor. A draft agent can be previewed while it is inactive. Saving or applying a module changes a different object from a graph or a named research setup. See [modularity](../../system/modularity.md) for execution contracts.

**Runtime IDE → Modules → Live Canvas** (`/ide/live-canvas`) controls report presentation. Choose a page and card, inspect its data contract, then adjust display title, width, density, order or visibility where allowed. Use **Preview → Validate → Save**. Check **Revision history** or **View recorded layout** when comparing archived reports. Fixed cards retain module constraints. Layout changes cannot grant tools, revise evidence or authorize an operation.

![Live Canvas profile editor with card library and inspector](assets/screenshots/2026-12-22/ide-live-canvas.png)

In the [Runtime IDE](assets/screenshots/2026-12-22/ide.png) (`/ide`), inspect the [selected node and execution links](assets/screenshots/2026-12-22/ide-graph.png). **Graph → Validate**, **Compile** and **Dry Run** check the draft. Inspect the **Activation Checklist** and **Dry-run Trace**. **Save & Apply** changes the runtime configuration. **File → Save as experiment…** stores an experimental package. Check **Version History** before opening an earlier draft. **Run Launcher** has separate controls for running the saved graph. A Live **Setup** captures planning inputs against an exact graph version. See [Runtime IDE](../../system/runtime/runtime_ide.md).

For a new version, open the existing saved experiment and keep its name in **File → Save as experiment…**. A different name starts a separate experiment. Resolve pending module edits first. Select the saved version in [Run Control](#check-the-selected-package) and check its own **Dry run**. Save sealed proposals from ORC.

### Objective and BO workspace

Open the [BO workspace](assets/screenshots/2026-12-22/bo.png) (`/bo`) to configure a search or review an objective. **Unbound** means the displayed objective has no active binding. The screenshot shows the editor before an objective was selected.

1. Select an **Objective Version** or use **Compose Draft** and check the metric, units, direction and constraints. **Load as Draft** here loads an objective preset. The [Live setup library](#save-and-load-an-experiment-setup) restores a whole experiment draft.
2. Use **Validate**, then enter at least one matching row under **Preview observations** and choose **Run Preview**. Check the scores before approving a version. **Approve Version** requires **Operator**. **Activate for Run** also requires the intended **Run ID**. Review both fields even if prefilled. An objective binding does not authorize an equipment run.
3. For a numerical search, review **Initial Sampler → Latin Hypercube**, **Initial Design Size**, the parameter bounds and **Acquisition Function**. **Save Settings** persists the BO workspace settings. An ORC test scenario can use the saved initial count and Gyroid bounds as defaults. Check a Live campaign's own inputs separately.
4. **Run Benchmark** runs a comparison. **Run BO Agent** calculates from a copy of the session state. The numerical form uses test mode and leaves the controller mode unchanged. Both actions publish charts and require an idle session. During an experiment, inspect the search in **Live → BO → Report**.

Compare each proposed point with the [Design report](../../system/agents/design_agent.md) and the accepted observation for the same specimen. In the [20-cycle TEST example](assets/screenshots/2026-12-22/live-bo.png), **Final assessment** counts simulated observations. **Initial Design / LHS** plots the initial phase and **Live Posterior** shows the selected fit. Check each panel's step number.

### Knowledge and sources

Use `/knowledge` to answer four separate questions. Private records require the appropriate identity and scope. A sign-in prompt leaves the underlying records unknown.

| Open | Question |
|---|---|
| [AX4LAB Wiki](assets/screenshots/2026-12-22/knowledge-wiki.png) | What does the reviewed platform documentation say? Check freshness and the linked source. |
| [Memory](assets/screenshots/2026-12-22/knowledge-memory.png) | What was retained? For experiment evidence, expand **Execution knowledge** and filter by run, cycle and agent. Open the record to inspect its source. Live Chat preferences have their own controls. |
| [Source Library](assets/screenshots/2026-12-22/knowledge-sources.png) | Which preserved manual or curated source supports the answer? Check applicability to the device and version. |
| [Agent Delivery](assets/screenshots/2026-12-22/knowledge-delivery.png) | Which records reached the agent? Check retrieval, delivery and citation separately before attributing a decision to a source. |

## Tutorials and reproduction

Open **Main → Run Control → Tutorials**. Select **01** to inspect agent calls, **04** to follow a specimen or **10** to configure a teaching lab. A separate tab opens Jupyter. **Source** shows the installed function behind a completed step. **Run → Run All Cells** executes the open notebook. Teaching runs stay in the workshop folder.

For a short demonstration, open **Example study → View report**. Lesson **12** can use the same ten synthetic trials on a fresh installation. Running **11** first gives **12** the new study from that room. The workshop shows the number of matching outputs and the change in specific energy absorption (SEA) when you vary the mass.

To review an archived experiment, open **Live → Evidence → Research report**, choose the run and select **Reproduction ZIP**. In Replay, use **Cycle results**. Follow the [comparison steps](../tutorials/user_manual.en.md#reproduce-a-run) to load the archive. **Offline kit** downloads the complete classroom environment.

## Live cards and tool evidence

Open **Report** for an agent, then inspect the route in [Graph](assets/screenshots/2026-12-22/live-graph.png), the stage order in [Timeline](assets/screenshots/2026-12-22/live-timeline.png), tool traces in [Backend](assets/screenshots/2026-12-22/live-backend.png) and retained files in [Artifacts](artifact_preservation.md). Match the run, cycle, specimen and attempt. Use **Show Dock → Events** to filter **Warning**, **Error**, **Tool**, **Artifact** or **Handoff**. The selected card can remain visible while another agent works.

| Card | Evidence to check |
|---|---|
| [Orchestrator](assets/screenshots/2026-12-22/live-orchestrator.png) | Admitted objective, route, next action, pending input, latest follow-up and **Response Evidence**. |
| [Design](assets/screenshots/2026-12-22/live-design.png) | Candidate, geometry, constraint checks, rejected alternatives, preview and saved design identity. |
| [Specimen Making](assets/screenshots/2026-12-22/live-specimen.png) | Slicer result, selected printer, job identity, fresh progress, finish or hold. |
| [Vision](assets/screenshots/2026-12-22/live-vision.png) | Capture source, task, specimen, placement or clearance verdict and time. A preview can arrive before review. |
| [Manipulation](assets/screenshots/2026-12-22/live-manipulation.png) | RS preparation, station, task revision, camera step, MTC result, measured mass and placement. |
| [Lab Equipment](assets/screenshots/2026-12-22/live-equipment.png) | Active Skill Flow, step, Worker, test number, export receipt, blocking reason and terminal review. |
| [Analysis](assets/screenshots/2026-12-22/live-analysis.png) | Original CSV, mass source, calculation window, baseline, force, work, specific energy and objective units. |
| [Knowledge](assets/screenshots/2026-12-22/live-knowledge.png) | Linked observations, applicable references and handoff evidence. |
| [BO](assets/screenshots/2026-12-22/live-bo.png) | Accepted points, reserved proposals, next design or final report. Waiting for other specimens can be normal. |
| [Guardian](assets/screenshots/2026-12-22/live-guardian.png) | Current decision and unresolved evidence. Read historical incidents with their resolutions. |

![Generated Specimens shows 20 designs and 19 previews in a Test run](assets/screenshots/2026-12-22/live-design-20.png)

In this Test run the first design was supplied without a saved preview. Its card says **No preview recorded**. The next 19 cards use images from their own Design Workspace attempts. **Generated** counts design entries. **Synthetic** identifies scores derived from simulated tests. Look for separate printer and transfer receipts to confirm fabrication.

**Specimen queue** appears on ORC, Specimen, BO and Guardian when the scheduler has a queue. Compare the ordinal, printer, pickup side, geometry, job ID and accepted test order. **RS** cards show only the relevant fields for each agent. **Task camera · Step executed** means that observation step ran. Look for the placement or clearance verdict before treating the transfer as verified.

**Agentic Progress** in Windows Automation tracks the selected execution. A stage change may arrive before detailed step evidence. If it appears stuck, compare the active profile, execution ID, latest step and timestamps with Live. A new screen frame alone cannot establish that a macro, compression or file transfer completed.

The **도구 기록** panel uses saved events. The **Backend** view can show the whole run for ORC or one agent. Virtual Lab displays the selected cycle.

| Label | What the counter measures |
|---|---|
| Native 응답 | Provider evidence of a named function request or a `tool_calls` finish reason. The breakdown distinguishes the two. **미확인** indicates insufficient evidence of a direct model call. |
| 도구 실행 요청 | Runtime tool starts, including deterministic calls made by the agent. A request can fail or be refused. |
| 그중 상태 조회 | Status queries already included in the runtime count. Repeated queries can refer to a single job. |

Use the actual receipt and stage result to verify a physical effect. In the recorded 450 run, Design named `inspect_candidate` and `accept_candidate`. Equipment returned `tool_calls` finish reasons for selection and terminal review, alongside 15 runtime requests. The experiment recorded **one** compression. See the [agent harness](../concepts/agent_harness.en.md) and [tool evidence source](../../runtime/app/tool_evidence.py).

### Reading Operator Attention

![Operator Attention with 12 unread warnings from the recorded test](assets/screenshots/2026-12-22/live-attention.png)

In the archived Test example just before the final Guardian decision, **14 flagged events** in the recent window include two gate and incident pairs. **12 warnings** remain after pairing. Two have open records and ten have no confirmed resolution. The summary also identifies four open records outside this window. These are counts from the displayed snapshot.

Open **Run Control → Alerts & decisions** or select **Attention** in Live. The header error and warning count opens the same view. **Active** includes open and unconfirmed alerts, including read items and open session records outside the event window. The four counters above the list show pending requests and unread alerts. **Errors** includes read errors. Use **Previous** and **Next** to browse older entries without marking them read.

Guardian warnings that explicitly allow the next stage and successful Orchestrator follow-ups that request no response appear as **Info** in the Decision Register. They do not add to the alert count or unread badges. The original timeline and chat retain the underlying messages. Errors, holds, hardware faults, acknowledgements and requests for operator input stay visible in Attention.

**Mark Read** updates the current view only. **Open Backend** selects the related trace. Session records without a matching event show their source and incident ID instead. **Resolved** requires recorded resolution evidence. See [hardware alert lifecycle](hardware_alert_lifecycle.md).

### Decision Register

In **Orchestrator** or **Attention**, filter by outcome and expand a row to inspect the selected action, owner, cycle, time, reason and record ID when supplied. Pending items appear first. **Review approvals** opens the existing operator queue. A recorded block describes a decision at that time. Check **Active** for current faults.

The Live projection includes up to 30 recent Orchestrator records, agent registers supplied by the session, exceptional Guardian decisions and identified approval records. The same approval ID counts once. Routine telemetry and ordinary chat messages do not contribute to the decision count. The register covers the current snapshot and does not replace the saved run history.

## Virtual Lab

Open **Live → Virtual Lab → Monitor** for the 3D workcell. The experiment can be on standby while a station is receiving data. Select a label or use **Focus station** for its readings, world coordinates and local sample time. Choose a channel above the 60-second trend to switch signals. **Fit** returns to all stations. **HUD** hides the overlay without unloading the scene.

| Station | What to check |
|---|---|
| Printer L and Printer R | Match the printer label and job to the active cycle. Check progress, layers, remaining time and temperatures. Bed height is relative to the printer support. **Held** means the last bed estimate remains in the model. |
| Left arm and Right arm | Inspect tool center point (TCP) coordinates, six joint angles and travel of each gripper jaw. Jaw travel is measured individually. |
| UTM | Compare the indicator channels and their native units with the model gap and platen heights. The gap and the load have independent timestamps. |
| Scale | Check the serial link and last weight. **Awaiting reading** means no weight has been received. Pan height is a model estimate from the tabletop. |

The activity strip inside the scene follows the active agent, specimen and next scheduled task. Select it to inspect parallel jobs, specimen IDs, coordinates, sources and the next pickup. A filled diamond marks a D555 observation or a held gripper reference. A hollow diamond marks a process station inferred from the workflow. When you orbit, station dots move to visible edges and leaders skip intervening equipment. In **Replay**, the strip follows the selected event and previews the next distinct operation.

**Last sample** marks delayed observations. **Replay** shows events on the current layout and hides physical telemetry. Switching back to **Monitor** starts a new trend window. For the spatial data contract, see [Workcell HUD](../../runtime/device_bridges/lerobot/providers/rebot/workcell/README.md#spatial-hud-data).

From **Main → Virtual Lab** or **Live → experiment title → Virtual Lab ↗**, open **Progress** (`/static/virtual-lab.html#progress`). This read-only page can show physical, virtual or synthetic records. The source label and the selected run determine how to interpret each result.

![Virtual Lab progress view with specimen and comparison controls](assets/screenshots/2026-12-22/virtual-lab.png)

1. Select **실험** (run) and **시편** (specimen). **최근 실험 따라가기** follows the latest run. Pin a run before comparing. Check its ID, specimen, printer, job and source.
2. Choose a station to jump to its latest record. Use **재생** (play), the arrows or slider to inspect earlier events. **마지막** returns to the last record. The process diagram shows event order. It does not report a robot pose.
3. Use **설계 형상 보기** when a design image is available. A supplied specimen can have a reference CAD image with unknown internal geometry. **다음 설계** is a preview. Check the training flag before assuming that the previous result informed it.
4. Compare **계획 구간** (planned window) with **전체** (full travel). Check whether the target travel was reached. Read the corrected energy and raw full-travel work with their own units. Distinguish an unavailable original from an archived preview.
5. Select **비교 실험** to overlay a second curve. The viewer prefers the same cycle and can fall back to the latest recorded curve in that run. Verify the displayed specimen IDs and units before drawing conclusions. For the full archive, open [Replay → Cycle results](run_replay.md).

![Virtual Lab on cycle 17 showing the Gyroid, its dimensions and the synthetic score](assets/screenshots/2026-12-22/virtual-lab-design.png)

**Try the same comparison.** In the two screenshots, cycle 17 of `55d4daea` ends with specimen `specimen-cand-17-01-gyroid-bf9633c4`. Check that switching between **하중 곡선 보기** and **설계 형상 보기** keeps the same ID. The archived 30 mm Gyroid has a cell size of 9.69411 mm, a wall thickness of 0.601403 mm and a synthetic score of 0.0653986 J/g. A dash in a station shows no corresponding event in this record.

All 20 cycles in this example used the same simulated force–displacement data. Starting with the second cycle, **앞 회차와 같은 가상 곡선** identifies a repeated, verified CSV digest in this run. The simulated mass changes the score in J/g. Use this series to check the scheduling and evidence flow. It provides no comparison of the physical performance of the shapes.

The URL preserves the chosen run, loop, step, range and comparison. Treat it as internal experiment information. **Scene**, **Models** and **X2D** need the local scene service. **UTM** opens the local model. **Alignment** displays the selected left printer, scale or right printer. These views have separate dependencies. A missing 3D service does not invalidate a recorded event.

## When progress stops

| Observation | Next check |
|---|---|
| **Planning · not started** | Review Setup drafts and the run proposal. A saved setup, dry run or workcell confirmation leaves execution pending. |
| Live shows stale cards or an old stage | Verify the run ID, stream connection and state sync. Use **Alt+Shift+U** to refresh state, then inspect the latest event and active agent. Refresh is a read operation. |
| Printer job still running, status missing or another ID appears | Follow [printer monitoring](printer_wait_recovery.md). Preserve the current reservation while reconciling job evidence. |
| Vision preview pending or rejected | Check the capture identity, freshness, station and required verdict. Follow [same-run Vision recovery](vision_review_recovery.md). |
| Equipment stops before or after compression | Identify whether any action ran. Use [unexecuted selection recovery](equipment_selection_recovery.md) only for the corresponding hold. After a test, review the original measurement through [Saved runs](run_resume.md#saved-runs). |
| Historical warning after recovery | Compare the new report and resolution with the current [hardware alert](hardware_alert_lifecycle.md). Active stop or PLC latches still apply. |
| Missing receipt, unknown effect or conflicting identities | Preserve the run and records. Reconcile the real equipment, test and specimen before any retry. Starting a new run risks repeating the effect. |

## Physical and virtual evidence

The following checks were recorded on 22 December 2026 (KST). Run suffixes identify the corresponding local records. The interface screenshots illustrate navigation and do not reproduce private workcell evidence.

| Record | Observed outcome | Boundary |
|---|---|---|
| 450, `bd4bf3bc` | After the empty bed lowered and the operator placed the supplied specimen, the system transferred and weighed it (31.31 g), performed one QM100T compression, removed and discarded the part, verified the empty platen, analyzed the data and generated the next Gyroid design without another intervention. | The next design was an independent candidate. The supplied part's internal geometry was unverified and excluded as a training point. Its generated successor was not printed. |
| 425, `10c546ba` | A supplied specimen weighed 31.32 g. The recorded run included one compression, operator recovery, result review and pickup recovery. | A recovered run. Neither 425 nor 450 demonstrates an uninterrupted physical print-to-finish cycle. |
| Virtual series, `55d4daea` | A 20-cycle test reached `final_report`. One fixture design was followed by 19 STLs from the geometry engine, seven initial LHS and twelve BoTorch candidates. | Printing, transfer, weighing and testing used simulated devices. Virtual Lab showed distinct IDs for all 20 specimens and synthetic nine-point preview curves with derived metrics. |
| Registered local model, `6128abeb` and `5cc9688d` | Each Test run passed through ten model owners, 34 responses, 33 with named tools, a Guardian review and the next Design handoff. | Device boundaries were simulated. Vision used 90 seconds on the first test and the application default on the second. Neither run actuated hardware. |
| Isolated planning | The local-model session changed eight specimens to six, four LHS to three, updated one UTM field, selected individual or paired printers and read back an ordered pair of different geometries. An active-run note queued once. | No run launch or physical command in those chat checks. |
| Saved setup | After two graph versions were saved, loading v1 restored its digest, 19 nodes and 73 edges after a new app process. Three owner proposals appeared as drafts. | Counts belong to that example. Visible map links depend on filters. |
| Support-free preparation | Real Bambu Studio CLI slicing produced checked artifacts with the equipment bridge and Vision simulated. Separate physical checks observed first layers. | No complete support-free print and subsequent autonomous physical test was verified. |

For example, the 450 specimen's peak through **25 mm** was **39.23 N at 2.69 mm**. The **full** record reached **3,685.34 N at 35.00 mm**. The values answer different questions about the same test. Inspect both windows and the original CSV before comparing designs. See [Replay](run_replay.md) and the [measurement guide](../tutorials/user_manual.en.md#measurement-audit).

<a id="2026-05-30-live-gui-lab-equipment-evidencerecovery-surface"></a>

## Live GUI Lab Equipment Evidence/Recovery Surface

Select **Equipment** in Live. Check **Bridge / Runtime** and **Active Program / Skill** to identify the worker and selected program. **Agentic Progress** follows the stages and **Recovery Boundary** shows where execution stopped. For a supported test cycle, compare these three cards before interpreting **Handoff**.

| Card | Check |
|---|---|
| **Method Values** | Match the observed settings to the reviewed method. |
| **Screen Transitions** | Check what the Windows workflow observed after each step. |
| **Raw Data / Next Specimen** | Verify CSV validation, save state, **Next Test** and clearance separately. A saved result alone cannot establish that the platen is ready. |

Use **Execution Evidence** and the detailed report to investigate a hold.

- **Artifact / Evidence Ledger** identifies the screens, data files and bridge artifacts.
- **Failure / Recovery** shows the recorded failure, recovery status, retries, fallback macros and recommended action.
- **Handoff Gate / Blocking Reasons** lists the unmet checks. Analysis of a physical test still requires the corresponding UTM CSV.

If the workflow stopped before test selection, check [Equipment selection recovery](equipment_selection_recovery.md). For a hold after compression, review [Saved runs](run_resume.md#saved-runs) for the original result.

<a id="2026-05-30-lab-equipment-report-safety-gate"></a>

## Lab Equipment Report Safety Gate

In **Safety Gate / Guardian**, check both the Guardian decision and the hardware alerts. An `allow` decision still leaves data quality, screen evidence and any required Vision checks to verify. A human approval request or safety stop takes priority over the next workflow action. [Hardware alert lifecycle](hardware_alert_lifecycle.md) explains how to distinguish a current hold from its history.

**Live Evidence Audit** shows whether the Windows request log includes the matching `/execute` command. Check the run and test identity before associating it with a saved measurement.

<a id="2026-05-30-windows-pyautogui-bridge-local-gui-proof-checklist"></a>

## Windows PyAutoGUI Bridge Local GUI Proof Checklist

The former Windows-side `Live Proof Checklist` is no longer part of the compact Console. Open the Console locally at `http://127.0.0.1:8765/`; use the Linux workspace for UTM proof and handoff decisions.

- Bridge Status shows server, desktop/PyAutoGUI, endpoint, data-root, and pairing state; use `Health` or `Refresh` for a fresh read.
- Expand `Diagnostics` and select `Request Log` for request-audit evidence. It is loaded on demand, not polled every five seconds.
- Program Manager validates and tests bounded programs; a successful local test is not UTM completion or Analysis approval.
- Check UTM locator readiness, applicable safety confirmation, `/execute` identity, screen evidence, save/export responsibility, and CSV parse evidence in Linux's Profile-specific readiness/evidence views. Linux workflow gates remain authoritative.

<a id="2026-05-30-windows-equipment-evidence-proof-checklist"></a>

## Windows Equipment Evidence Proof Checklist

On Linux, open **Evidence & Data Transfer → Audit Evidence**. Inspect each open proof item. Expand **Evidence details and request audit** and use **Load Request Log** for the worker's authenticated requests. For a physical UTM profile verify the request identity, screen checkpoints, physical motion evidence, save/export responsibility, Linux file transfer, CSV parse and any required Vision frames.

The endpoint `/api/equipment/windows/evidence-audit` returns `proof_checklist[]` and `proof_ready`. Its request audit reads recent paths and worker summary fields such as `execute_event_seen`, `execute_event_count` and `last_execute_at`. Match them to the current execution.

<a id="2026-05-30-windows-equipment-utm-pre-execution-gate"></a>

## Windows Equipment UTM Pre-Execution Gate

The Windows Equipment workspace blocks UTM live execution before contacting Windows `/execute` when setup readiness is incomplete.

- A UTM `Run Profile Action` request first evaluates passive readiness with the exact payload overrides from the GUI.
- Non-simulated UTM control requires `ready_for_autonomous_profile=true`.
- If blocked, expand **Evidence details and request audit**. The result log shows `UTM_PRE_EXECUTION_READINESS_BLOCKED`, `bridge_not_called=true`, and the readiness blockers. This is intentionally non-actuating.
- Simulation-mode UTM requests use the weaker `ready_for_setup_test` gate.


### Windows Equipment Proof Package

The Linux Windows Equipment workspace exposes `Build Package` for the Lab Equipment/UTM stage. The button calls `/api/equipment/windows/proof-package` and renders a single JSON package containing readiness, live preflight summary, evidence audit, proof checklist, request-log `/execute` proof, screen/data evidence refs, Vision frame IDs, blockers, warnings, and next actions. `Verify Package` re-checks the persisted package and re-runs the Linux UTM CSV signal-quality gate, so flat/all-zero force or displacement files remain blocked even if the summary claimed a parseable CSV. This is a non-actuating review/export path; it must not call the Windows bridge `/execute` endpoint.

### Windows Equipment Proof Package Artifact

The Linux Windows Equipment workspace `Build Package` action saves a JSON artifact for the current run under `artifacts/equipment/<run_id>/utm/`, returned as `package_artifact` from `/api/equipment/windows/proof-package`. The proof checklist remains available after page refresh, server restart, or later audit.

### Windows Equipment Browser Audit

The Linux-side `/equipment/windows` workspace has a repeatable Selenium browser audit: `tests/ui/windows_equipment_browser_audit.py`.

- The audit opens `/equipment/windows`, injects passive readiness/evidence/proof payloads into the browser-side renderers, and verifies the operator can see readiness, preflight, UTM run, evidence, abort, request audit, proof package, and proof verification controls.
- It checks blocked proof states such as `UTM_SAVE_EXPORT_RESPONSIBILITY_REQUIRED` and `UTM_DATA_NO_FORCE_SIGNAL` are visible without reading backend JSON first.
- Audit evidence screenshot path: `artifacts/ui/windows_equipment_browser_audit.png`.

### Windows Standalone Bridge Proof Gates

Linux `/equipment/windows` displays seven evidence cards for the active profile. Check Worker, Skill / Program, Vision, Screen, Equipment Effect, Data Transfer, and Analysis Handoff. Their evidence audit preserves Profile-specific locator, safety, request-identity, save/export, and CSV checks; a green connection card alone cannot authorize handoff. The standalone browser audit checks Console structure, not these Linux proof gates.

### Windows PyAutoGUI Bridge Field Runbook

The former `Field Runbook` cards are not present in the compact Windows Console. The operational sequence still applies across the two owners: pair/select the intended worker, validate Profile-specific locators, execute only the exact approved program/Skill, and verify handoff evidence.

Use the Windows Console for desktop readiness, local program validation/testing, and raw recording. Use Linux `/equipment/windows` for discovery, saved Profile/worker management, locator and execution setup, artifact transfer verification, and autonomous Lab Equipment handoff checks. A recording starts after a five-second countdown; stop it through the topmost overlay's `STOP`, then inspect its saved frames. Recording does not compile or approve a Skill on Windows.

<a id="2026-05-30-windows-pyautogui-bridge-gui-update"></a>

## Windows PyAutoGUI Bridge GUI

The standalone page has four sections: Bridge Status, Program Manager, Recording, and Latest Local Result, plus collapsed Diagnostics. The former Bridge Command Kit, token-entry field, sticky UTM command rail, and proof-driven next-action banner have been removed.

Pair Linux from the four-digit code in Bridge Status; the saved internal key is reused after restart. `New Code` refreshes an unpaired code; `Reset Pairing` clears the current pairing and requires Linux to pair again. Local setup/recording controls do not require pasting a secret into the browser. Recording lifecycle and preview routes are pairing-optional, but package transfer and remote execution require authentication; restrict network access with the firewall. Raw result JSON is collapsed under Latest Local Result; request logs are loaded through Diagnostics. For equivalent PowerShell checks and exact authentication boundaries, see the [Windows Bridge usage guide](../../runtime/Pyautogui_server_for_window/docs/USAGE.md).

### Orchestrator review

Use **Orchestrator → Report** for the current contract, reviewed inputs, proposed next action, pending questions and evidence. An ORC follow-up describes what happened and what the controller plans next. Check **Backend** for the owner event, **Timeline** for stage ordering and **Artifacts** for source files. For a stopped handoff, start with [When progress stops](#when-progress-stops).

<a id="2026-07-14-manipulation-joint-telemetry-cards"></a>

## Manipulation Joint Telemetry Cards

When an RS workcell is selected, inspect **Printer assignments** for pickup and camera status, then **Transfer tasks** for the task revision and platen removal registration. An offline assignment needs verification. The **Completion & handoff** card shows separate receipts for observation, scale, placement, UTM verification and platen removal. Check the matching specimen and cycle before continuing.

The following three read-only rollout cards describe the **OMX** telemetry view. The joint ranges and grasp display apply only to that profile.

- `Live Robot Pose` loads the repository OMX MJCF/STL model and overlays the measured follower pose with a translucent policy-target pose. It does not open a MotorBus or send a robot command.
- `Policy Tracking` plots the selected joint as `Measured follower` versus `Policy target`. It uses the unmodified values from `latest_observation` and `requested_action`, rather than the Isaac visualization conversion. The white publication-style chart uses `Elapsed time (s)` and `LeRobot joint value` axes. The X domain always starts at zero and expands with session time; bounded downsampling retains the full span instead of dropping the oldest interval. Each joint keeps a stable Y domain for the session and expands it only when a new extreme arrives.
- `Robot Motion State` uses one shared four-state track. Measured activation has a white glow matching the measured robot pose; requested-policy activation has a cyan glow matching the policy ghost. If both channels select one state, both glows are visible on that segment. `home/moving` form the arm base-state axis, while `grasping/ungrasping` form an independent gripper axis, so combinations such as `moving + grasping` are displayed simultaneously. A stable arm outside Home remains `moving`; `holding` is not emitted. The measured Home Gate remains a stricter six-axis check and exposes current native values. It requires 0.5 seconds of stable telemetry with Joint1 `[-15,-6.5]`, Joint2 `[-61,-53]`, Joint3 `[52,61]`, Joint4 `[43,52]`, Joint5 `[-11,-3]`, and Gripper `[55,65]`. Policy Home is evaluated independently in requested-action space and uses the same ranges except Joint2 `[-72,-65]`; this accounts for the follower motor-2 limit without weakening the measured interlock.
- Motion-state transitions use recorded-run hysteresis. Arm motion enters at `4.0` native units/second and exits only after remaining at or below `2.0` for `0.3` seconds. Gripper motion enters at `2.0` in either direction and exits only after absolute speed remains at or below `0.5` for `0.2` seconds. Measured and policy channels keep independent latches.
- Grasp outcome uses `abs(measured Gripper - policy target Gripper) >= 2.0` as success. Arm transport remains visible as evidence but does not force failure. Successful grasp evidence attaches the specimen cube to the measured gripper in the local viewer; ungrasping releases it, with target-cylinder surface clamping to prevent visual fixture penetration. Failed grasp evidence leaves the cube at its pre-attempt pose.

All three cards consume the existing action evidence written by `scripts/lerobot_omx_action_logger.py` under `runs/lerobot_action_logs/<session_id>/`. The browser receives an initial snapshot from `GET /api/lerobot/joint-telemetry/snapshot` and incremental samples from `WS /ws/lerobot/joint-telemetry`. Browser history is capped at 1200 representative samples; report rerenders reuse the loaded OMX geometry, current telemetry, stable axis domains, and motion state instead of opening a second device connection.

When rollout reaches a terminal state, the backend writes:

- `policy_tracking.png`: six-joint Matplotlib figure using LeRobot-native measured/requested values on a white background;
- `policy_tracking_summary.json`: sample count, `value_space=lerobot_native`, native source metrics, and compatibility degree metrics;
- existing `motor_events.jsonl` and `motor_events.csv`: raw measured/requested/sent action evidence produced by the rollout logger.

The card exposes only artifacts that exist. A missing CSV in synthetic tests remains disabled; real OMX rollout logging writes JSONL and CSV together.
