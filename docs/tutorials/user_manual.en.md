<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Practical operator exercises for devices, evidence, recovery and read-only replay.
source_of_truth:
  - runtime/web/templates
  - runtime/web/static
  - runtime/app/main.py
  - runtime/app/routes/pages.py
  - runtime/app/routes/run_control.py
  - runtime/app/run_review_routes.py
last_verified: 2026-09-29
verified_against: fcfba9f
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# Operator Walkthroughs

[Korean](user_manual.ko.md) · [First run](first_autonomous_run.en.md) · [Tutorial index](first_autonomous_run.md)

## Before you start

After the first virtual run, follow each exercise's goal, controls and completion
check. Initial device setup requires a trained operator; this guide does not
authorize unattended robot or UTM motion.

Read [Requirements](../project/REQUIREMENTS.md) for installation. For an already installed
Linux checkout, run `bash runtime/install/run_local.sh` from its outer root and
open `http://localhost:7861`. `ax4lab up` works only after explicitly installing that
checkout's optional alias; an existing alias may belong to another installation.
Use [Install](../../runtime/install/README.md) for profiles and moved-environment rebuilds.
Do not restart a running experiment for a documentation exercise.

The control server listens on loopback by default. For a remote browser, use an
authenticated HTTPS proxy that injects `Authorization: Bearer <AX4LAB_REMOTE_TOKEN>`
on HTTP and WebSocket requests and preserves the public host and scheme. Keep the
token out of URLs. This setting is independent of model and device credentials.

Figures are 1920 × 1080 captures from 29 September 2026. Some show historical or idle
state; none is a new hardware test. Private paths/connection details are redacted.
Values shown are not universal settings.

## Exercise 1 — Find the right workspace

### Before using model-backed controls

Open **Connection Settings ↗** on Main. Choose **Local LLM Connection** or **API
Connection**, then **Add Endpoint**. Enter a unique endpoint ID, display name,
reachable API base URL and the served model ID manually; add a token if required
and mark vision capability where supported. **Save Endpoint** stores the registration.
The same served model ID may appear on different endpoints with separate addresses.

For a local endpoint, choose a **Server management target** only when AX4LAB should
control that configured server. **Current Mode** provides **Load / Unload**
buttons. Without a target, the card shows **Registered** and you start/stop the
external service on its own host. Registration does not load or download a model.

**Load** reuses the configured model deployment. If its existing cluster is stopped,
it starts that cluster first; it does not create a replacement server. A successful
load requires the serving endpoint to report the selected model, not just a saved
deployment status. Failed requests show an error. Opening the page or refreshing
status does not start the cluster.

Assign the orchestrator and worker roles to endpoint IDs, replace or clear obsolete
fallback endpoint assignments, then **Save & Apply** and test each role.
**Edit** retains the endpoint ID; **Remove** requires replacement role assignments
and never deletes weights or stops a server. Use `ax4lab backend vllm` and check both roles in **Current Mode**.
Each role prefers its local model when it is serving. **API Key → Loading** enables
API fallback for new requests when that model is unavailable. **Unloading** disables
API routing. Explicit module pins take priority. Save any global key only for
the address shown in its dialog; endpoint-specific tokens can be entered in Add/Edit.

The model service may run on another PC; its weights do not need to be copied
to AX4LAB. Use an address reachable from the AX4LAB server. See
[remote endpoint setup](../gui/gui.md#connect-a-model-server-on-another-machine)
for supported endpoints and troubleshooting. These actions do not start an experiment.

### Workspace navigation

**Goal:** distinguish configuration from the run that consumes it.

1. Open Main and scroll to **Device Workspaces**.
2. Choose the device you intend to configure.
3. Keep Live GUI for run-bound commands, approvals and agent reports.

![Main workspace navigation](../gui/assets/screenshots/2026-09-29/main-workspaces.png)

| Task | Workspace | Tutorial/reference |
|---|---|---|
| Print defaults, slicing, transfer | 3D Printer, `/printer` | [Printer walkthrough](device_workspace_3dp_usage.en.md) |
| Robot devices, recording, rollout | Manipulation, `/lerobot` | Exercises 3–4 below |
| UTM camera and ROS | Vision, `/device-bridge/vision-utm` | [Vision walkthrough](device_workspace_vision_camera_bridge_usage.en.md) |
| Windows bridge and Skills | Windows Automation, `/equipment/windows` | Exercise 5 |
| BO configuration | Bayesian Optimization, `/bo` | Exercise 6 |
| Hardware interlocks | PLC Safety, `/plc` | [PLC bridge](../../system/device_bridges/plc_safety_bridge.md) |
| Retained knowledge | Knowledge, `/knowledge` | Exercise 7 |

**Checkpoint:** you can return to the same run in Live without launching another
workspace operation. Opening a page is not a stage-completion action.

### Find evidence in Chat

Use **Auto** for English or Korean questions. Ask “Find papers on gyroid lattices.” Chat can search when a public answer needs evidence or recent data. For “Compare our run with those papers,” review the public terms and select **Search**. The search service receives the terms, not your chat history or run. Never paste secrets. The selected language model still receives your message.

- Choose **Web**, **Papers**, **Check DOI** or **arXiv ID** to send just the terms or identifier in the composer. The picker returns to Auto after use. Web requires Tavily or Serper; paper search uses Crossref, OpenAlex and arXiv. A DOI match confirms metadata, not conclusions. Check **Evidence** for the available snippet, abstract or excerpt. **Add to brief** appends the reference without submitting.
- **Wiki** and **Workspaces** are available with a registered API too. To read manuals, recorded telemetry, agents, issues, run results or artifacts, use a local model from localhost. Recorded status is not a new device check.
- For changes, edit the suggested request and select **Open in System**. For an experiment, **Open in ORC** fills Orchestrator / Ask. You can also choose **To System** or **To ORC** manually. Neither action sends, approves or runs anything. An occupied editor stays intact. System changes require a local model and remain subject to the existing review limits.

### Plan an experiment from Chat

On the same computer, open Live in another browser and choose **History**. Wait for **Saved** before switching. Local browsers share one operator's conversations. Use **New chat** for a separate question or **Temporary chat** to skip history. A conflict? **Save as new chat** keeps both versions. History is separate from Memory. Files, direct searches and System are temporary.

During text chat the model can suggest a **Research brief**, outline an **ORC plan**, or ask for one missing detail. **Add to message** fills the composer without sending. Suggestions leave your edits intact. Nothing goes to ORC until you select **Create draft**.

1. In idle Live, open **Research brief** from Chat, ORC or Experimental Setup, or expand it in **Graph**. **Plan with ORC** under your Chat message fills in the question. Switching views in this tab keeps your edits. Check the model, question, conditions, references and unknowns. Typed references are unverified.
2. **Create draft** sends only these four fields and shows the **ORC review** in place. Answer follow-up questions in ORC. **Recheck** compares the proposal with current capabilities and Setup. Use **Open graph** to inspect the route. A compiled graph may still lack an installed handler. Review the same revision in Runtime IDE. None of these actions runs equipment.

   When Gemma streams a new draft, **LangGraph Runtime Map** in ORC shows **Streaming · Draft only**. Nodes appear as Gemma names each stage. A link appears only when the model specifies a transition. **Fit** recenters the map. **Replay** steps through a finished proposal, not a running experiment.

   **Repairing route contracts** means the first revision exposed a new missing-signal branch or incompatible data handoff. ORC gives the same model one more attempt within the original time limit. **Route repair verified** confirms the route checks only. **Previous draft retained** means the replacement did not pass. Check outstanding measurement and equipment requirements before approval. No repair starts an experiment.
3. Before changing the plan, choose **Keep alternative** and name it. **New alternative** starts an independent proposal and replaces the active draft. If Setup or evidence changes, recheck or request a fresh plan. Never reuse an earlier approval.
4. **Preview in Live Canvas** separates requested metrics from recorded values for the current cycle. **Unavailable** is not zero. Use **Return to ORC** to address holds. Recheck restored comparisons; they never restore an approval.
5. **Export review** saves evidence without the question. **Compare file** imports it as unverified. Keep two to six reviews for **Export RPT** (Markdown). Times are for planning, not the experiment. The latest active checkpoint belongs to ORC.

**Save brief** writes the four fields as plain text. With **Load brief**, review those fields and explicitly create a fresh draft. A brief never imports a graph, results or permissions.

Keep the original endpoint for follow-up questions. A change of destination requires a new, explicit handoff. **Recheck** separates typed Setup requests from owner readbacks and proposed measurements. A fixed value is not a range. Different clarifications, edits, stale checks and imported files are for descriptive comparison only. Use **Keep alternative** again to update the same revision after a check.

## Exercise 2 — Move from virtual testing to hardware

**Goal:** select the intended physical boundary before a new run.

1. Open **Test Mode Settings** from Main.
2. Compare **Installed Printer** and **Physical Print**.
3. Inspect each agent's boundary, print-body/cooling choices and auto-ejection.
4. Save only the profile you intend to use; reload to verify.
5. In Live, explicitly request the matching scenario. The supported Korean
   command aliases are `테스트 모드, 실제 프린터` for Installed Printer and
   `테스트 모드, 실제 출력` for Physical Print.

![Installed Printer: ejection path without printing the body](assets/screenshots/2026-09-29/profile-installed.png)

![Physical Print: printing and cooling enabled](assets/screenshots/2026-09-29/profile-physical.png)

**Checkpoint:** the admitted contract and selected profile agree.
Installed Printer is not a dry-run: it can eject and operate downstream real devices.
If supplying a specimen yourself, follow the current operator request; do not mark
a specimen present or removed before actually observing it. Physical Print uses the
full print path.

Passing the Installed Printer exercise does not validate first-layer adhesion,
full print duration or nozzle-cleaning performance. Validate physical printing
separately under supervision. Profile edits affect the next admitted run, not an
already running one. See [Test Mode](../../system/runtime/test_mode.md).

## Exercise 3 — Configure robot ports and record one demonstration

**Goal:** create an identifiable local demonstration without confusing recording,
training and experiment execution.

1. Open **Manipulation → Profile** and select the intended robot profile.
2. Expand **2. Device Port Setup**. Read the saved follower, leader and camera entries.
3. If setup is needed, use **Baseline** then **ID Detect & Save** for the intended
   device, following the displayed detection guidance. Alternatively expand
   **Manual Port Override**, select the role/camera key and **Save Manual Port**.
   These controls save configuration and detect devices.
4. Check calibration and camera ownership using the
   [LeRobot bridge guide](../../system/device_bridges/lerobot_bridge.md) before motion.

![Expanded follower, leader and camera setup](assets/screenshots/2026-09-29/robot-devices.png)

5. In **4. Local Paths**, set the dataset root and dataset repo ID/local name.
   For a new recording, choose a new dataset identity. Use **Resume dataset** only
   for an existing compatible dataset; deleting its folder is not a resume method.
6. In **6. Recording**, enter **Task Instruction**, **Episodes**, **Episode Time (s)**
   and **Reset Time (s)**. For a supervised first recording, use one episode.
7. Clear the robot workspace, then click **Start Record**.

![Recording inputs and live episode controls](assets/screenshots/2026-09-29/robot-recording.png)

8. Use **Save / Next →** to accept the episode, **Retry Current ←** to reject/retry it,
   and **Finish Gracefully (Esc)** to close normally. **Force Stop** is emergency
   cleanup, not the normal save button.
9. Inspect the action status/log and recorded dataset before training.

**Checkpoint:** a saved episode at the intended path, with the expected camera and
joint channels. A successful launch without saved frames/actions is not a recording.
If startup fails, inspect the session log, ports, calibration and dataset identity;
do not delete calibration or reconnect a device while another session owns it.

## Exercise 4 — Configure standalone inference and the experiment bridge

**Goal:** avoid saving a rollout option in the wrong place.

1. Open **10. Inference / Rollout** for a standalone supervised policy test.
2. Check the policy checkpoint, task and action rate.
3. Choose optional linear interpolation/RTC settings explicitly.
   Interpolation output Hz is distinct from policy/action FPS; the output must not
   be below the input rate and the GUI supports up to 100 Hz.
4. Click **Save Rollout Defaults**. Start only when the robot work area is clear.

![Standalone rollout options](../gui/assets/screenshots/2026-09-29/lerobot-inference.png)

5. Open **11. Manipulation Agent Bridge** for settings consumed by the loop.
6. Select the intended task, inspect its own policy/rates/options, and click
   **Save Task Defaults**. Do not assume saving standalone rollout defaults changed
   the selected agent task.

![Task-specific Manipulation Agent Bridge settings](../gui/assets/screenshots/2026-09-29/lerobot-agent-bridge.png)

**Checkpoint:** the task-specific saved configuration matches the intended next
session. Inspect MAN's live telemetry, policy tracking and artifacts during a real
run. A 3D robot display alone does not prove grasp or placement success.
Do not run a standalone rollout concurrently with a loop-owned manipulation.

## Exercise 5 — Prepare Windows/UTM automation

**Goal:** verify the actual target desktop and equipment sequence before admission.

1. Open **Windows Automation** and inspect the selected bridge/worker connection.
   For another UTM, enter a **Profile name**, then click **New Profile** or press Enter. The panels below
   switch to that instrument's own setup. Pair its Worker and click **Apply**
   in **Profile & Worker** before the next run. Selection alone only changes the
   workspace view; it does not switch an active experiment or start equipment.
   **Delete Profile** asks for confirmation before removing a custom profile from
   the list. Built-in and applied profiles are protected; saved settings and past
   experiment evidence are retained. Deletion is unavailable while a run or Equipment job is active.
2. Check that the received desktop is the intended UTM application, not a login,
   update or unrelated window. Coordinate with the equipment operator.
3. Inspect the selected Skills and their evidence without executing them just to
   populate a screenshot.

![Windows automation workspace](../gui/assets/screenshots/2026-09-29/equipment-windows.png)

4. Open `/equipment/agent-manager` and inspect **Equipment Flow** and its profile.
5. Check the ordered Skills and Vision slots against the intended method.
   Follow [Equipment Agent](../../system/agents/equipment_agent.md) and
   [Windows bridge](../../system/device_bridges/windows_pyautogui_bridge.md) for configuration.
   Do not edit an active flow to skip a failed device action.

![Equipment Agent Manager and flow composition](../gui/assets/screenshots/2026-09-29/equipment-agent-manager.png)

**Checkpoint:** correct worker, desktop, method and flow; current observation evidence
belongs to the run before EQP executes. A green connection indicator does not prove
compression or height return completed.

## Exercise 6 — Inspect one candidate from design to optimization

**Goal:** follow one candidate rather than combining unrelated cycles.

1. In Live, select **DSN → Report**. Record candidate ID, cell size, wall thickness,
   geometry artifact and constraint result.
2. Select **ANL → Report**. Check the selected cycle, SS/FD axes and units, source CSV,
   mass used in SEA, and the actual integration/strain evidence.
3. Select **BO → Report**. Check objective identity/direction and observation count.
4. If a GP exists, inspect the 2D/3D mean, uncertainty, acquisition and next candidate.
5. Open **ANL → Artifacts → Data** and search for the specimen ID or CSV filename.
   Compare **Cycle** and **Attempt** before opening the file. **Folders** shows
   the original paths; **All files** clears filters across the selected run.
   In Live, the export icon saves a JSON index of the matches, not the files themselves.

![Analysis report with curve and performance evidence](../gui/assets/screenshots/2026-09-29/live-analysis.png)

![BO posterior and recommendation](../gui/assets/screenshots/2026-09-29/live-bo.png)

**Checkpoint:** design → source measurement → analyzed metric → BO observation are
linked to the same identity. Before slicing, absent mass is unknown; afterward use
the recorded mass used by analysis, not an unrelated geometry estimate.
A BO candidate is a recommendation, not an already tested specimen.
An initial LHS view without GP data can be correct.
See [Analysis](../../system/agents/analysis_agent.md) and [BO](../../system/agents/bo_agent.md).

## Exercise 7 — Find retained knowledge without changing run evidence

1. Open **Knowledge → Wiki**.
2. Select an article and read its source references and scope.
3. Use **Source Library** to inspect provenance. Memory and Agent Delivery are
   separate views, not additional physical sensors.

![Knowledge Wiki with source-backed content](../gui/assets/screenshots/2026-09-29/knowledge-wiki.png)

**Checkpoint:** you can identify the source and whether it is historical, procedural
or current run evidence. A wiki instruction cannot prove today's device action.
Some private views require authorized access; a 401 is not an invitation to bypass
authentication. See [Knowledge operations](../../system/knowledge/markdown_memory_operations.ko.md).

## Exercise 8 — Diagnose and resume the same run

1. Note run ID, cycle, agent and the exact unresolved reason.
2. Open that agent's **Timeline**, **Artifacts**, and **Backend** as needed.
3. Correct the actual cause (connection, missing input or physical state), keeping
   the current run's evidence intact.
4. Use the existing **Resume** control if the runtime offers recovery.
5. Confirm the same run ID and intended continuation point; verify the new evidence.

![Timeline for locating a blocked step](../gui/assets/screenshots/2026-09-29/live-timeline.png)

**Checkpoint:** recovery belongs to the existing run, not a duplicate with copied
completion flags. Resume may repeat a step; it does not guarantee exactly-once
physical execution. Inspect the requested route and device state before approving
motion. Do not delete failure history, clear PLC latches
blindly, or use Start as a substitute for Resume.
See [Runtime flow and recovery](../../system/runtime/closed_loop_and_pages_reference.md).

## Exercise 9 — Open a read-only replay

1. Return to Main; choose **Mode = replay**.
2. Select an **Experiment session** and click **Start**.
3. In the new window, use the Contract-area point selector.
4. Use Left/Right to move between recorded points and Up/Down between available
   cycles. Keyboard shortcuts do not take over text/select inputs.

![Replay session selector in Main](assets/screenshots/2026-09-29/main-replay.png)

![Replay window reusing the Live layout](../gui/assets/screenshots/2026-09-29/replay.png)

**Checkpoint:** the header says **REPLAY**, selected run/cycle/point changes, and no
hardware action is issued. Missing snapshots cannot be reconstructed by fetching a
new live camera frame. Artifact files may outlive their recorded point; distinguish
point-bound evidence from a general retained file.
See [Replay reference](../gui/run_replay.md).

## Exercise 10 — Inspect runtime composition without changing the loop

1. Open `/ide` and inspect the graph and node/module configuration.
2. Follow an edge to its contract and locate the associated runtime evidence.
3. For a separate development task, use draft validation/compile/dry-run before any
   saved-version activation. Do not activate edits during this tutorial.

![Runtime IDE graph and inspector](../gui/assets/screenshots/2026-09-29/ide-graph.png)

Generated handlers must match the source reviewed at registration. If a handler
changes or a legacy registration lacks a digest, review and register it again.
Use trusted code only: registration is not process isolation.

**Checkpoint:** distinguish a UI report, a module implementation, a package connection
contract and the executing graph. Changing display metadata does not grant device
permissions. See [Runtime IDE](../../system/runtime/runtime_ide.md),
[Modularity](../../system/modularity.md) and [Module Management screens](../../system/runtime/gui/visual_structure.md).

## Completion checklist and further reference

### Optional Equipment computer use — synthetic acceptance only

The default remains **Skill flow** (`skill_flow`). To prepare the opt-in mode,
select the correct Profile in Equipment Workspace (or the Runtime IDE Equipment
projection), choose **Computer use**, and save the limits. Defaults are 64 turns,
120 seconds per request and 150 seconds maximum frame age; bounds are 1–256,
1–300 and 1–600. Saves apply to the next execution, never an active one. Vision
Link is independent and retains its existing checks. Saving/readiness does not
launch an execution or start/load a model.

Before enabling a real run, separately update the Windows worker and check
`computer_use_v1` readiness; registered programs additionally need
`computer_use_limits.program_hash_binding`. An old single-file worker may still
support legacy execution without supporting computer use. Select an already
configured vision-capable OpenAI-compatible/vLLM endpoint; there is no silent
model/provider fallback. Readiness is metadata-only, not a quality test.

Select an exact editable Skill version in Equipment Workspace and open its
**Workflow Editor**. Author `workflow.computer_use` permissions: exact window
title, allowed targets/actions and pixel-hash anchors, protected/masked regions,
allowed keys/chords/runtime values, declared programs and real postconditions.
Use **Apply**, **Check**, **Save**, then the existing compile/validate/deploy
workflow. Deployed versions cannot be edited. Never copy synthetic coordinates
into equipment permissions; physical actions belong in registered programs and
evidence programs must be read-only. See the
[permission and worker reference](../../system/device_bridges/windows_pyautogui_bridge.md#optional-computer-use-protocol).

Completion requires worker evidence and confirmed lease release, not the model
saying done. Inspect the execution's turn/observation, receipts, verification and
hash-linked `output_artifacts` / `request_log_ref`. Preserve these and the worker
ledger on failure. Unknown/ambiguous effects, interrupted actions or a lost lease
after restart require trained operator reconciliation: do not retry under a new
ID, clear records, or assume a timeout means nothing happened. There is no
automatic reset API. A release failure is not success.

To disable the feature, save **Skill flow** for future executions. This does not
unlock or convert an active/uncertain execution. The public
`computer_use_demo_v1` package fixture uses only synthetic images and a result
file in test temporary storage; it is never installed automatically. Actual
model inference, Windows focus/DPI and UTM hardware acceptance are not claimed.
The implementation is original Python code, not a UI-TARS model dependency;
pinned design references are listed in the bridge reference above.

- You can select the physical boundary before starting a new run.
- You know which save button owns printer, rollout and task settings.
- You can locate one candidate's source evidence and retained files.
- You can distinguish Resume, a new Start and read-only Replay.
- You have not treated historical screenshots as current physical proof.

Keep `runs/<run-id>/` and its referenced artifacts together when archiving.
Connection/configuration files under `memory/` can contain secrets; do not publish
them as tutorial attachments.

For developer installation, tests and contribution workflow, use
[CONTRIBUTING](../project/CONTRIBUTING.md). For the complete screen map, use
[GUI Structure](../../system/runtime/gui/visual_structure.md).
