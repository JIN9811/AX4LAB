<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Plan and review a campaign in ORC, save a LangGraph setup, follow measurements and recover the original run.
source_of_truth:
  - runtime/web/templates
  - runtime/web/static
  - runtime/app/main.py
  - runtime/app/unified_conversation.py
  - runtime/agents/harness/turn_trace.py
  - runtime/app/routes/pages.py
  - runtime/app/routes/run_control.py
  - runtime/app/run_review_routes.py
  - runtime/app/routes/tutorials.py
  - runtime/reporting/research.py
  - runtime/workshops/harness/compare.py
  - runtime/workshops/harness/12_Reproduce_a_report.ipynb
  - runtime/app/research_setups.py
  - runtime/app/workcell_review.py
  - runtime/app/planning_schedule.py
  - runtime/experiments/specimen_queue.py
  - runtime/orchestrator/operator_followups.py
  - runtime/web/static/tool_evidence.js
  - runtime/web/static/saved_runs.js
last_verified: 2026-12-28
verified_against: cc2fab9 working tree for report export and workshop replay, d6df050 for the earlier walkthrough captures
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# Operator Walkthroughs

[Korean](user_manual.ko.md) · [First run](first_autonomous_run.en.md) · [Tutorial index](first_autonomous_run.md) · [Jupyter workshop](harness_workshop.en.md)

For a 40-minute exercise without connected equipment, open **Tutorials → Lab setup & reproduction**. Lessons 10–12 take you from a private room through a virtual study to a reproducible report. The Offline kit includes working examples.

## Before you start

After the first virtual run, follow each exercise's goal, controls and completion
check. A trained operator should handle initial setup and supervise robot or UTM motion.

Read [Requirements](../project/REQUIREMENTS.md) for installation. For an already installed
Linux checkout, run `bash runtime/install/run_local.sh` from its outer root and
open `http://localhost:7861`. `ax4lab up` works only after explicitly installing that
checkout's optional alias. An existing alias may point to another installation.
Use [Install](../../runtime/install/README.md) for profiles and moved-environment rebuilds.
Do not restart a running experiment for a documentation exercise.

The control server listens on loopback by default. For a remote browser, use an
authenticated HTTPS proxy that injects `Authorization: Bearer <AX4LAB_REMOTE_TOKEN>`
on HTTP and WebSocket requests and preserves the public host and scheme. Keep the
token out of URLs. This setting is independent of model and device credentials. For local-only actions such as managing experiment setups, open Live directly on the server using `localhost` or `127.0.0.1`.

The 22 December 2026 figures illustrate an isolated installation. Use your own saved profiles and device readbacks. For the shortest path through this guide, go to [Plan in ORC](#chat-campaign), [Save and reload](#setup-versions), [Follow an active run](#follow-up) or [Check measurements](#measurement-audit).

| You have… | Open… | What changes |
|---|---|---|
| An idea or references | **Chat → Research brief** | Editable text and route proposals |
| A concrete study on the selected path | **Chat → ORC** | Reviewed inputs and an execution decision in the current session |
| A named setup | **Setups** | A fresh draft tied to the saved graph |
| A paused experiment | **Saved runs** | A recoverable checkpoint of the original run |
| A finished experiment | **Replay** or **Virtual Lab → Progress** | The displayed recording or comparison |

## Exercise 1 — Find the right workspace

### Before using model-backed controls

1. On Main, open **Connection Settings ↗**. Choose **Local LLM Connection** or **API Connection → Add Endpoint**. Enter a unique **Endpoint ID**, display name, **API base URL** (usually ending in `/v1`) and exact **Served model ID**. Use an address reachable from the AX4LAB server. A remote model host keeps its own weights.
2. Add a token if needed. A blank token preserves the existing secret only at the same address. Mark **Supports vision input** only for an endpoint that accepts images. **Save Endpoint** registers the connection. Two endpoints can serve the same model at different addresses.
3. In **Role Assignments**, select the **Orchestrator endpoint** and **Worker / vision endpoint** by registration. Review **Optional fallback endpoints**. Choose **Save & Apply**, then select each **Test role → Test Connection**. This sends a short text request and can incur API charges. Check image capability independently.
4. In **Current Mode**, confirm both role destinations and the models actually served. **Save & Apply** changes role assignments. Choose **Inference** separately on Main. For the installed CLI, `ax4lab backend vllm` selects the local backend.

![Connection Settings with endpoint and role selections](../gui/assets/screenshots/2026-12-22/llm-connections.png)

Use **Server management target** only for a server AX4LAB should manage. **Load** can start its existing cluster and checks the served model. A **Registered** external service with no target is managed on its own host. Merely registering or refreshing a card does not start or download a model.

For local-first routing, **API Key → Loading** enables API fallback on new requests if the local model is unavailable. **Unloading** disables API routing. Explicit module pins take precedence. Use the global key only for the address in its dialog. **Edit** keeps the registration ID. Before **Remove**, replace assigned roles and fallbacks. Removing an endpoint leaves the server and model files intact. See [remote endpoint setup](../gui/gui.md#connect-a-model-server-on-another-machine).

### Workspace navigation

Open **Main → Device Workspaces**. Each workspace owns a different setting. Keep Live open for the run that consumes those settings.

![Device Workspaces and Experiment devices](../gui/assets/screenshots/2026-12-22/main-workspaces.png)

| Workspace | What to register or inspect |
|---|---|
| [Design](../gui/design_workspace.md) · `/design` | Saved geometry, revision, orientation and final STL |
| [3D Printer](device_workspace_3dp_usage.en.md) · `/printer` | Printer identity, pickup station, material and slicing profile |
| Manipulation · `/lerobot` | RS task revisions or LeRobot devices and policies in exercises 3–4 |
| [Serial Communication](../gui/serial_communication.md) · `/serial` | CAS scale and passive QM100T telemetry |
| [Vision](device_workspace_vision_camera_bridge_usage.en.md) · `/device-bridge/vision-utm` | UTM camera and ROS feed |
| Windows Automation · `/equipment/windows` | UTM profile, Windows worker and skill versions in exercise 5 |
| Bayesian Optimization · `/bo` | Objective, initial design and acquisition settings |
| [PLC Safety](../../system/device_bridges/plc_safety_bridge.md) · `/plc` | Interlocks and active faults |
| Knowledge · `/knowledge` | Source Library, Wiki and retained references |

For a **new** run, open **Experiment devices** on Main. Choose **Robot** and **UTM** separately. **Apply** changes the selected role. **Pin** makes an inherited selection explicit. Check the summary for the left/right task revisions, CAS connection and removal task. **Saved only** means the runtime is using a saved inventory. Verify current readiness before movement. Changing a printer tab only changes the view. Save the assignment policy in the printer workspace.

To prepare the scale, use **Serial Communication → CAS MWII Plus**, select an existing profile or give **New** a name, choose the identified port and communication options, then **Set**. When available for supervised setup, **Connect** and **Read once** request a single reading with `P`. CAS needs a separate binding to attribute this reading to a specimen. For the reviewed RS transfer, keep exactly one available CAS profile connected, with polling off and its current settings revision. The transfer performs its own zero check and weighing. Do not open a second port session or start polling during that transfer. Manual QM100T serial monitoring is passive. The Windows worker handles the test and raw-file collection. See [device registration](../gui/gui.md#register-devices).

### Find evidence in Chat

Use **Auto** for English or Korean questions. Ask “Find papers on gyroid lattices.” Chat can search when a public answer needs evidence or recent data. For “Compare our run with those papers,” review the public terms and select **Search**. Only the search terms go to the search service. Never paste secrets. The selected language model still receives your message.

- Choose **Web**, **Papers**, **Check DOI** or **arXiv ID** to send just the terms or identifier in the composer. The picker returns to Auto after use. Web requires Tavily or Serper. Paper search uses Crossref, OpenAlex and arXiv. A DOI match verifies publication metadata. Read the paper before drawing conclusions. Check **Evidence** for the available snippet, abstract or excerpt. **Add to brief** appends the reference without submitting.
- **Wiki** and **Workspaces** are available with a registered API too. To read manuals, recorded telemetry, agents, issues, run results or artifacts, use a local model from localhost. Recorded status is not a new device check.
- For changes, edit the suggested request and select **Open in System**. For an experiment, **Open in ORC** fills Orchestrator / Ask. You can also choose **To System** or **To ORC** manually. Neither action sends, approves or runs anything. An occupied editor stays intact. System changes require a local model and remain subject to the existing review limits.

### Inspect a reply and its evidence

1. In **Live → Evidence → Review a saved cycle**, choose a run and cycle. Select **Ask in Chat**, enter a question and send it. For example, ask “What was the specimen mass, which peak load was used for evaluation, and how many transfer attempts were recorded?” A recorded review uses the selected cycle and a connected local model.
2. Select the activity indicator while waiting or **Inspect request** beside a reply. **Harness** shows the reported model calls, specialist assignments, tool results and elapsed times. Select a specialist in Chat to jump to its branch. Parallel calls overlap, so use the total on the request for wall time.
3. Open **Evidence** from the reply. On supported UTM records, expand **Load–displacement curve**. Switch between **Full curve** and the recorded evaluation limit when available. **Source CSV** opens the underlying measurements. **View request** and **Show in Chat** return to the same exchange.

For a saved cycle, expand **Recorded tasks** in Harness to inspect the original experiment. **All requests** returns to the thread. **Run activity** shows tasks for the active experiment separately. **Roles & tools** lists available declarations. Opening a tool or switching tabs does not invoke it. To submit a registered operation explicitly, choose **MCP tool catalog → Use in chat**, check the JSON and select **Run tool**.

### Plan an experiment from Chat

On the same computer, open Live in another browser and choose **History**. Wait for **Saved** before switching. Local browsers share one operator's conversations. Use **New chat** for a separate question or **Temporary chat** to skip history. If a conflict appears, **Save as new chat** keeps both versions. History is separate from Memory. Files, direct searches and System are temporary.

During text chat the model can suggest a **Research brief**, outline an **ORC plan**, or ask for one missing detail. **Add to message** fills the composer without sending. Suggestions leave your edits intact. Use **Create draft** to send the four brief fields. A direct ORC message follows the separate path below.

1. In idle Live, open **Research brief** from Chat, ORC or Experimental Setup, or expand it in **Graph**. Choose **Use a chat message…** in the brief to copy one of your messages into the research question. The other fields stay as you edited them. Switching views in this tab keeps your edits. Check the model, question, conditions, references and unknowns. Typed references are unverified.
2. **Create draft** sends only these four fields and shows the **ORC review** in place. Answer follow-up questions in ORC. **Recheck** compares the proposal with current capabilities and Setup. Use **Open graph** to inspect the route. A compiled graph may still lack an installed handler. Review the same revision in Runtime IDE. None of these actions runs equipment.

   When Gemma streams a new draft, **LangGraph Runtime Map** in ORC shows **Streaming · Draft only**. Nodes appear as Gemma names each stage. A link appears only when the model specifies a transition. **Fit** recenters the map. **Replay** here steps through a finished proposal.

   **Repairing route contracts** means the first revision exposed a new missing-signal branch or incompatible data handoff. ORC gives the same model one more attempt within the original time limit. **Route repair verified** confirms the route checks only. **Previous draft retained** means the replacement did not pass. Check outstanding measurement and equipment requirements before approval. No repair starts an experiment.
3. Before changing the plan, choose **Keep alternative** and name it. **New alternative** starts an independent proposal and replaces the active draft. If Setup or evidence changes, recheck or request a fresh plan. Never reuse an earlier approval.
4. **Preview in Live Canvas** separates requested metrics from recorded values for the current cycle. **Unavailable** is not zero. Use **Return to ORC** to address holds. Recheck restored comparisons and obtain fresh approval.
5. **Export review** saves evidence without the question. **Compare file** imports it as unverified. Keep two to six reviews for **Export RPT** (Markdown). The time column measures planning and validation. The latest active checkpoint belongs to ORC.

**Save brief** writes the four fields as plain text. With **Load brief**, review those fields and explicitly create a fresh draft. A brief never imports a graph, results or permissions.

Keep the original endpoint for follow-up questions. A change of destination requires a new, explicit handoff. **Recheck** separates typed Setup requests from owner readbacks and proposed measurements. Give both bounds for any variable being optimized. Different clarifications, edits, stale checks and imported files are for descriptive comparison only. Use **Keep alternative** again to update the same revision after a check.

<a id="chat-campaign"></a>

### Schedule a campaign in the ORC conversation

Use this path when the experiment already has an installed workflow. Select the **Experimental Package** on Main, inspect **Setup & requirements** and choose **Plan in Chat / ORC**. In Live, select **Chat → ORC**. Check **Orchestrator / Ask** and send your plan. **Open in ORC** moves a draft into the composer. Click **Send** when it reads correctly.

![ORC composer after loading the Gyroid 50 mm setup](../gui/assets/screenshots/2026-12-22/live-chat-orc.png)

Try the following in a planning session. The numbers belong to this example. **End the exercise before execution approval** if you only want a plan.

> Plan a compression experiment on the current route to maximize absorbed energy. Use 50 × 50 × 50 mm PLA Gyroid specimens. Use a cell size of 8–12 mm and wall thickness of 0.8–1.2 mm. Plan 8 specimens with 4 initial LHS points and BO for the rest. Use 2 printers in parallel.

Send the test conditions as a separate ORC message. Label each value so the operator can check all three fields in **Requested trial**.

> UTM crosshead speed 50 mm/min, end displacement 35 mm, load range 2,000 kgf.

1. Open **Review setup and route**. Check the exact metric, optimization direction, specimen, ranges and units. Verify graph ID, version and entry in **Configured route**. If ORC proposes the wrong energy metric, specify absorbed energy (check mJ or J), SEA (J/g) or energy density (MJ/m³). Confirm that the route supports your measurement and the intended strain window before proceeding. To compare revisions, [save the 8-specimen setup](#setup-versions) as `Gyroid 50 mm A` before editing it.
2. Send “Change to 6 specimens total with 3 initial LHS points.” Verify **6 total**, **3 LHS**, **3 BO** and **2 printers**. A Live series can contain 1–100 specimens. An explicit initial LHS count must be at least 2 and cannot exceed the total. The remaining specimens form the BO budget. Main’s **Total Cycles** is a separate test setting.
3. Send “Change only the test speed to 25 mm/min.” Ask “Which printers, quantity and compression settings are under review?” Check that speed changed and the 2,000 kgf range and 35 mm stop remained. A question should leave the inputs intact. In a separate review, name the actual registrations to constrain the pair, e.g. “Print on both printers 425 and 450.” Check the two pickup stations. Those numbers identify this example installation.
4. In the ORC agent report, collapse chat to see **Experimental Setup**. Check whether each item is a saved conversation input, a proposal for review or a value already applied to the current run. Use **Edit** to request corrections. Review any new proposal before accepting it.

**Choose the design policy before reviewing the queue.**

| Intended study | What to ask for and verify |
|---|---|
| Two-variable Gyroid optimization | Give both cell-size and wall-thickness ranges. Initial LHS points can be prepared independently. Later BO candidates use accepted observations. |
| One variable on a saved catalog design | In **Design → Save profile → Plan with saved revision**, send the prepared selection, then the goal. For a supported search, confirm a matching **BO search space** draft in Experimental Setup. Check the same profile revision, one numerical variable, bounds, fixed parameters and initial count in review. For example, hold a Simple cubic cell at 10 mm and vary strut diameter from 1.6 to 2.2 mm. Use BoTorch and at least two initial LHS points. If no search is shown, treat the design as fixed. |
| Fixed sequence of different shapes | In a fresh draft, list every specimen in order, with common outside dimensions. Check **Catalog sequence**, representation and parameters for each entry. Repeated entries have distinct specimen IDs. Keep BO bounds out of this fixed list. |
| Supplied specimen | Review one specimen and one station. Follow the placement procedure in exercise 2. |

For a fixed comparison, try a separate plan.

> Compare absorbed energy in 2 specimens, both PLA cubes measuring 50 × 50 × 50 mm, on the current compression route. First make a Simple cubic strut with 10 mm cells and 1.5 mm strut diameter. Second make a Schwarz P sheet with 12 mm cells and 1.6 mm walls. Use two printers. Keep this sequence fixed without optimization.

Ask ORC to read back the order and thicknesses. Expect **diameter** on the first design and **wall thickness** on the second. A fixed sequence supports 2–100 entries under one envelope. The workcell still needs pickup and collection routes for those dimensions. [Design Workspace](../gui/design_workspace.md) describes final profiles and mesh checks.

<a id="setup-versions"></a>

### Save a LangGraph experiment and reuse its inputs

The graph version and named setup are saved separately. A graph defines the workflow. A setup remembers which saved revision and research inputs to reopen. Open Live directly on the AX4LAB host. If you are keeping the installed graph, begin at Step 3.

1. For a custom graph, open **Edit in IDE** from Main. Check **View → Graph Explorer**, **Node Inspector** and **Graph JSON Draft**. Under **Graph**, run **Validate**, **Compile** and **Dry Run**. Inspect the **Dry-run Trace** and **Activation Checklist**. Correct missing handlers or input contracts before use.
2. Resolve any pending module edits. In the main graph tab, select **File → Save as experiment…**. Keep the name of the saved experiment you opened to create its next version. A new name starts a separate experiment. **Graph → Save & Apply** activates configuration for future runs. Use **Save as experiment…** to keep an alternative.

   On Main, reload **Experimental Package** and select that exact version. Switching packages opens a fresh Setup. Select **Dry run** and verify **Dry-run passed** on the saved version. An IDE test of an unsaved draft cannot clear this check. **Test only** rules out Live execution. For **ORC review only**, return to the original proposal in ORC. [Check the package status](../gui/gui.md#check-the-selected-package) before proceeding to **Plan in Chat / ORC**.
3. After entering your inputs, open **Chat → Setups**, **Experiment details → Experiment setups**, or **Experimental Setup → Save or load setup**. Under **Current setup**, check the LangGraph name, version, node and edge counts, specimen, schedule, printers and UTM values. Expand **All inputs** for **Graph SHA-256**, stages and revision. Check **Review separately** for excluded device settings.
4. Enter a unique single-line name of 1–80 characters such as `Gyroid 50 mm A` and choose **Save setup**. Use a new name for each variant. If saving is disabled, select a saved graph or enter research inputs first. For a shortcut, send `/setup save Gyroid 50 mm A` or `/setup load Gyroid 50 mm A` as a text-only message in **Chat → Auto** or **ORC**. Use the exact saved name.

![Experiment setups showing current and saved versions](../gui/assets/screenshots/2026-12-22/live-setup-library.png)

The screenshot shows the original 8 specimens, 4 LHS, 4 BO and 50 mm/min. If you followed the edits above, check for 6 specimens, 3 LHS, 3 BO and 25 mm/min before saving the revised setup under a different name.

5. While Live is idle, save any draft you still need, then choose **Load as draft** for A. Verify ORC reopens with A's original version and digest. If only configuration changed under the same experiment, **Use current settings** explicitly brings the inputs onto the current settings for another review. A changed graph digest requires reopening the saved graph version. Refresh after session conflicts. If a chat shortcut asks you to inspect changed settings, open the setup library.
6. In the ORC report, select **Hide** to collapse the conversation. Expand **Research objective**, **Design range** and **BO settings** as applicable. Review restored goal, BO search space and acquisition proposals. Use **Edit**, **Confirm** or **Discard** on each available draft. Ordinary conversation values can be edited in ORC. Request a fresh plan review and check any missing fields.

![Restored ORC setup with reviewable inputs](../gui/assets/screenshots/2026-12-22/live-setup-restored.png)

![The BO search-space proposal in Experimental Setup](../gui/assets/screenshots/2026-12-22/live-setup-domain.png)

A successful load can show **Planning · not started**, three items for review and zero approvals. In an isolated check, saving versions `1.0.0` and `1.0.1` and reopening the earlier setup recovered its original SHA-256, 19 nodes and 73 edges even after a process restart. The map displayed 49 links. Use the digest and saved counts when comparing versions. Your graph can differ.

Saved setups exclude past approvals, completed actions and measurement results. **Remove → Remove setup** deletes the named entry while keeping runs and drafts. Renew device-specific checks. **Save brief** stores text. **Saved runs** restores eligible checkpoints. See [setup storage and revision checks](../gui/gui.md#save-and-load-an-experiment-setup).

## Exercise 2 — Move from virtual testing to hardware

<a id="virtual-test"></a>

### Choose the first message for a virtual test

As in Step 2 of the [first run](first_autonomous_run.en.md), verify **Preflight only** for all four agents under **Virtual Bridge · Virtual Lab**. Automatic replies can approve the plan and lead to execution. For planning alone, use the [ordinary ORC conversation](#chat-campaign).

Send just one opening message in an idle **Live → Chat → ORC** session. `테스트 모드, 가상 브릿지` uses the saved **Total Cycles**. To set counts for this request only, include the total and both phases in the opening message.

```text
Test mode, virtual bridge, 8 specimens total, LHS 4 points then BO 4 points
```

These counts are examples. Use **N total = m initial LHS points + n subsequent BO points**. While the draft is open, check **ORC → Report → Research draft → Schedule** for the proposed counts. The request leaves saved test settings unchanged.

For optional **Gyroid boundary cleanup**, append `, boundary cleanup on` once at the end of the same message. Use `, boundary cleanup off` to disable it explicitly. Omitting the choice sends no cleanup option through this conversation.

Cleanup considers detached pieces only if all touch the specimen boundary, together account for **at most 0.1%** of the original material volume and leave the outer dimensions unchanged. Interior pieces and other mesh defects remain. Removal is not guaranteed and the final STL can still fail validation. If cleanup was enabled and the file is available, check `design_workspace_export.boundary_cleanup.removed_components` in the saved `experiment_spec.json` for the actual count removed.

- **Pending input or hold** — Read the request and reason in the same session. Supply only verified inputs. Leave any physical confirmation unanswered.
- **Design failure** — Keep earlier results. Compare the error in chat, such as `Planning handoff 실패했습니다.`, with the last completed cycle in **Timeline**. An earlier cycle can finish even if the campaign fails. Do not resend the opening message. Check [progress and follow-ups](#follow-up) and use [same-run recovery](../gui/run_resume.md#saved-runs) when available.

### Test profiles and the Live workcell

Compare **Installed Printer** and **Physical Print** under **Test Mode Settings**. Inspect the four agent boundaries, **Print body**, **Cooling wait** and **Auto-ejection**. Save and reload only when you intend to affect future tests. The ORC test commands `테스트 모드, 실제 프린터` and `테스트 모드, 실제 출력` can launch the corresponding physical test paths. Keep them out of a planning-only exercise.

![Installed Printer profile for an ejection-only job](assets/screenshots/2026-12-22/profile-installed.png)

![Physical Print profile with printing and cooling](assets/screenshots/2026-12-22/profile-physical.png)

Passing an ejection-only test leaves first-layer adhesion and full-height printing unverified. For a custom Live experiment, use the reviewed ORC plan. Where **Review workcell** is offered, complete these checks on the current revision.

1. Under **Review setup and route → Review workcell**, compare **Specimens**, **Parallel printers**, **First pickup**, CAS profile, transfer task versions and camera. **Suggest with ORC** can propose an order. One or two printers can be scheduled for up to 100 specimens where supported. Two require independent pickup stations. Multiple specimens require a reviewed collection task.
2. Verify the actual fixture fit, pickup path, empty scale pan and collection area. Confirm only conditions you have checked. Review **Speed (mm/min)**, **Travel (mm)** and **Range (kgf)** against the intended method. Revise locked inputs in ORC.
3. Read any optional or required permissions. MAN startup can engage motor torque. A camera permission can allow the specified UTM camera restart before each reviewed specimen. A support-free print permission covers real printing on run approval, lowering and pickup. Verify the displayed printers and overhang risk.
4. **Confirm workcell** records this review. Check the summary and validity shown, normally 15 minutes or 5 minutes for a supplied specimen. Reopen the review after edits or expiry. If a **Measurement plan** appears instead, check required evidence, units, method and holds. Its confirmation is for planning.
5. Only when you intend actual execution, explicitly confirm the current execution request in the same ORC session. Review any further **Approval required** prompt against the exact graph and stage. Verify the run ID and advancing stage. A review receipt alone leaves the equipment idle.

### Start with a supplied specimen

In a fresh ORC plan, request an existing specimen, named printer, empty-bed lowering without printing, size, objective and test settings. In **Chat**, request **Lower Bed** as the selected printer's **Post-print action** for **This experiment only**. Check the target and change, choose **Review** if prompted, then **Apply**. Verify **Pending** for the next experiment. Return to ORC and review the updated plan.

Confirm an **empty** bed and clear travel before the approved homing/lowering sequence. Wait for the matching job to finish and for the explicit placement prompt. Only then place the specimen as instructed, withdraw and acknowledge the actual placement. The optional **Design only after final review** produces one independent, uncapped Gyroid candidate within the reviewed ranges. Unknown internals of the supplied specimen are excluded from training. No next print is scheduled by that option.

<a id="follow-up"></a>

### Follow a running campaign

- Open **Specimen queue** in ORC, SPC, BO or Guardian when the pipeline is active. Match each row's ordinal, printer, station, job ID and state. **Test** numbers show the actual acceptance order. Independent fixed designs and unused LHS points can print concurrently. CAS and UTM stay sequential. A reserved slot or `ready` print is still awaiting measurement. BO may wait for outstanding observations.
- With two printers and BoTorch expected improvement, the scheduler can prepare one new candidate while another specimen awaits measurement. For LHS 4 + BO 6, the first BO candidate can use three measured LHS points and the fourth as `X_pending`. Only measured values train the model. The ten-specimen budget includes pending jobs.
- On the **RS** cards, follow task camera, MTC result, **CAS · net mass** and **Platen**. **Requested** and **Step executed** describe distinct events. Check **Experiment details → Event stream / State sync** and **Timeline** if a card looks stale. **Refresh runtime state** requests an update.
- Ordinary stages advance without another chat message. Ask “What stage are we at? Describe the current state without operating devices.” For the next review, send “For this specimen, report the peak through 25 mm and the full-test peak separately.” Check the acknowledgement and **Operator Follow-up**. A queued note waits for the next matching ORC review. A changed run, cycle, specimen or checkpoint can expire it. Check the resulting decision before treating it as applied.
- A note leaves the current action running. Use the run controls for an actual pause or stop request. Follow the displayed hold if a physical confirmation, approval or recovery is required. See [Live cards and tool evidence](../gui/gui.md#live-cards-and-tool-evidence) and [test profiles](../../system/runtime/test_mode.md).

## Exercise 3 — Configure robot ports and record one demonstration

Choose the workflow that actually owns the transfer.

- **Rebot B601-RS** uses **Manipulation → Tasks · Vision · Workcell → Saved task**. Inspect **Latest saved revision**, **Target** and **Task binding**. Match the station, task ID, revision and camera with the proposed route. **Refresh status** checks the service. Selecting an Isaac target, opening the editor or copying a binding does not prove a physical transfer. Leave **CAN On** and service controls untouched during inspection.
- **LeRobot** demonstrations use the separate **LeRobot** tab. Record a local episode with an identifiable dataset before training. The steps below concern this path.

1. Open **Manipulation → LeRobot → Profile** and select the intended robot profile.
2. Expand **2. Device Port Setup**. Read the saved follower, leader and camera entries.
3. If setup is needed, use **Baseline** then **ID Detect & Save** for the intended
   device, following the displayed detection guidance. Alternatively expand
   **Manual Port Override**, select the role/camera key and **Save Manual Port**.
   These controls save configuration and detect devices.
4. Check calibration and camera ownership using the
   [LeRobot bridge guide](../../system/device_bridges/lerobot_bridge.md) before motion.

![Expanded follower, leader and camera setup](assets/screenshots/2026-12-22/robot-devices.png)

5. In **4. Local Paths**, set the dataset root and dataset repo ID/local name.
   For a new recording, choose a new dataset identity. Use **Resume dataset** only
   for an existing compatible dataset. Keep the dataset folder intact.
6. In **6. Recording**, enter **Task Instruction**, **Episode count**, **Episode Time (s)**
   and **Reset Time (s)**. For a supervised first recording, use one episode.
7. Clear the robot workspace, then click **Start Record**.

![Recording inputs and live episode controls](assets/screenshots/2026-12-22/robot-recording.png)

8. Use **Save & next →** to accept the episode, **Retry episode ←** to reject/retry it,
   and **Finish Gracefully (Esc)** to close normally. **Force stop recording** is for a stuck recording. Use the normal finish action to save.
9. Inspect the action status/log and recorded dataset before training.

**Checkpoint** — a saved episode at the intended path, with the expected camera and
joint channels. Check the saved frames and actions after recording.
If startup fails, inspect the session log, ports, calibration and dataset identity.
Preserve calibration and avoid reconnecting a device while another session owns it.

## Exercise 4 — Configure standalone inference and the experiment bridge

Save standalone rollout settings and per-task defaults in their respective panels.

1. Open **10. Inference / Rollout** for a standalone supervised policy test.
2. Check the policy checkpoint, task and action rate.
3. Choose optional linear interpolation/RTC settings explicitly.
   Set interpolation output Hz at or above the policy/action input rate. The GUI supports up to 100 Hz.
4. Click **Save Rollout Defaults**. Start only when the robot work area is clear.

![Standalone rollout options](../gui/assets/screenshots/2026-12-22/lerobot-inference.png)

5. Open **11. Manipulation Agent Bridge** for settings consumed by the loop.
6. Select the intended task, inspect its own policy/rates/options, and click
   **Save task defaults**. Do not assume saving standalone rollout defaults changed
   the selected agent task.

![Task-specific Manipulation Agent Bridge settings](../gui/assets/screenshots/2026-12-22/lerobot-agent-bridge.png)

**Optional remote SmolVLA inference** — **Local** is the default. Cameras, recording, interpolation and robot control stay on this workstation. The remote policy receives observations and the instruction and returns action chunks.

- Under **Inference servers → Add endpoint**, enter a name and Zenoh address (e.g. `tcp/127.0.0.1:17447` for an SSH tunnel). A server is independent of the robot profile. The client discovers its active model and action rate when connecting. Existing pinned deployments still work.
- For externally operated servers, start the policy server and tunnel before using **Check**. For managed servers, the MTC **Load** operation starts both.
- Select the deployment under **Inference target**. Use **Save Rollout Defaults** for standalone runs. The MAN selector saves automatically per task. Remote runs use the deployment's action rate and chunk mode, with no automatic fallback to a local checkpoint.

**MTC task editor → VLA** — Choose Local or a managed remote under **Inference server**, then choose `model.safetensors` under **Model file**. **Load** does not connect to a robot. For a managed remote, the worker transfers only the inference files, verifies their checksums and loads the model on the server GPU. It reuses cached files. Local and managed remote inference require CUDA; neither falls back to CPU.

Use **Play loaded** to reuse the policy, or **Load & play** for a single step. **Live instruction → Apply instruction** changes only the active playback. **Unload** stops the worker-owned server and tunnel but retains the cached checkpoint. [Worker setup and robot binding](../../runtime/device_bridges/lerobot/providers/rebot/runtime/docs/vla-node.md)

**Checkpoint** — the task-specific saved configuration matches the intended next
session. Inspect MAN's live telemetry, policy tracking and artifacts during a real
run. A 3D robot display alone does not prove grasp or placement success.
Do not run a standalone rollout concurrently with a loop-owned manipulation.

## Exercise 5 — Prepare Windows/UTM automation

1. In **Windows Automation → Equipment Profile**, inspect **Selected profile**. To register a new Qmesys instrument, open **New equipment profile**, enter **Profile name**, choose **Equipment module → Qmesys QM100T** and click **New Profile**. Existing connections and Skills are not cloned.
2. Open **Worker connection**. Locate the intended **Saved Workers** entry or use the configured discovery area and select the paired Windows worker. Verify the actual application window, focus and available evidence with the instrument operator. Use **Apply** under **Equipment Profile** for the intended next execution. Merely viewing a profile leaves the selection unchanged.
3. **Delete Profile** requires confirmation for a custom profile. Built-in, applied and busy profiles are protected. Preserve the historical settings and experiment records.

![Lab Equipment Workspace with profile and worker controls](../gui/assets/screenshots/2026-12-22/equipment-windows.png)

4. Choose **Open Agent Manager** (`/equipment/agent-manager`). Compare the selected profile, ordered Skills, branches and Vision slots with the intended method. The reviewed QM100T route has 13 blocks. The generic `utm_windows_v1` flow has eight. Verify the deployed versions and hashes, including both QM stop variants `0.5.2` and `0.5.3`, against the same Windows worker.
5. Read **QM100T trial parameters** in the workspace. For a Live run verify the actual approved dimensions, speed, range and travel in ORC. In **Agentic Progress** and **Execution details**, check the execution ID, current block, worker, return and RAW collection. **Agentic Progress Run** can start a separate job. Do not use it to refresh a card.
6. For a new Skill, keep the source demonstration, check evidence completeness, use **Create Draft** and **Edit workflow**, and review each action and postcondition before compilation, validation and deployment. The Linux checkout and running Windows worker require independent updates. See [Equipment demonstrations](../gui/equipment_demonstration.md).

![Equipment Agent Manager for reviewing a flow](../gui/assets/screenshots/2026-12-22/equipment-agent-manager.png)

A connected worker shows availability. Confirm the actual test from its number, CSV and returned state. Keep uncertain or completed actions out of a fresh execution. See [Equipment Agent](../../system/agents/equipment_agent.md) and [Windows bridge](../../system/device_bridges/windows_pyautogui_bridge.md).

## Exercise 6 — Inspect one candidate from design to optimization

<a id="measurement-audit"></a>

1. In **DSN → Report**, record the specimen and candidate IDs, shape, variable values and final STL digest. Check the same identity in **SPC** and on the transfer task. For a supplied part, label any reference shape explicitly.
2. Check the CAS evidence on a physical RS transfer. The empty pan is zeroed (`Z`) and read three times (`P`). Three later loaded readings from the same scale session are bound to the transfer. Net mass is the loaded median minus the empty median. A missing scale receipt cannot be replaced by a slicer estimate.
3. In **EQP** tie the test number, raw CSV and SHA-256 to this specimen. In **ANL → Artifacts → Data**, search the specimen ID or CSV name. Check **Cycle** and **Attempt**. **Folders** preserves path context, **All files** clears filters, and Live export saves the matching file index as JSON.
4. In **ANL → Report**, inspect the loading branch, force–displacement units, stress–strain axes, integration window, mass and metric. In **Virtual Lab → Progress**, select the final event for this specimen. Toggle **계획 구간** (planned window) and **전체** (full trace). Use **비교 실험** to overlay a comparable record after checking source, size, metric and units. **설계 형상 보기** can show reference geometry or an untested next design.

**Find a specimen across two views**

The [DSN list](../gui/assets/screenshots/2026-12-22/live-design-20.png) shows 20 designs and 19 previews. The initial input has no saved image. On the [cycle 17 curve](../gui/assets/screenshots/2026-12-22/virtual-lab.png), choose **설계 형상 보기** to display the [corresponding Gyroid](../gui/assets/screenshots/2026-12-22/virtual-lab-design.png). Match the ID ending in `bf9633c4`, the 9.69411 mm cell and the 0.601403 mm wall. The 0.0653986 J/g score belongs to this simulated specimen.

![Analysis report showing the curve and metric context](../gui/assets/screenshots/2026-12-22/live-analysis.png)

**Worked example from an existing specimen at station 450.** A 50 mm starting height gives 25 mm at 50% compression. The machine stopped at 35 mm. Both peaks are valid for their respective intervals.

| Observation | Recorded value |
|---|---|
| Tare-corrected CAS mass | 31.31 g |
| Peak through 25 mm | 39.2266 N at 2.69 mm |
| Full curve peak | 3,685.33907 N at 35.00 mm |
| Baseline-corrected energy through 25 mm | 10.473502 mJ, or about 0.00033451 J/g |
| Raw work over the full travel | 4,841.425425 mJ, about 4.84 J |

If you see **Target travel not reached**, keep the incomplete window visible. Do not use the full trace to fill it. Compare the underlying test and CSV if **Measurement unavailable** appears.

### Check whether BO used the measurement

In **BO → Report**, check the objective and direction, observation count and whether the current measurement was accepted for training. For a fitted Gaussian process, inspect mean, uncertainty, acquisition and candidate coordinates. Verify the next DSN output against the proposal. An initial LHS phase can legitimately have no posterior. Check the final report when the budget ends.

![BO report showing the state of the search](../gui/assets/screenshots/2026-12-22/live-bo.png)

In this **Test** screenshot, **OBSERVATIONS 20** counts simulated observations. **Live Posterior** shows step 20. The **7 / 8 observed** count in **Initial Design / LHS** covers only the eight initial points in the chart saved at step 19. For objective versions and the difference between **Run Benchmark** and **Run BO Agent**, see the [BO workspace](../gui/gui.md#objective-and-bo-workspace).

### Check what the model and devices actually did

In **ORC → Report → Response Evidence** or **Virtual Lab → Progress**, find **도구 기록**. Record whether it covers the whole run, one agent or the selected cycle.

| Display | What it establishes |
|---|---|
| **Native 응답** | Recorded native model tool responses. Direct function names and provider `finish_reason=tool_calls` are distinguished. **미확인** means the saved evidence cannot establish a direct call. |
| **도구 실행 요청** | Requests made through the runtime. A single model choice can lead to many requests. |
| **그중 상태 조회** | The subset used to read status. Repeated polls do not imply repeated movements. |
| **작업 이력**, job or test receipts | Device outcome, attempt, identity and verification for the selected stage |

The 425 and 450 records include Design's `inspect_candidate` and `accept_candidate` calls and native responses for Equipment selection and terminal review. This evidence does not establish direct model tool calls by every agent. Look for a named function or recorded provider response before attributing a direct call. A structured answer by itself leaves the calling method unverified.

**Physical scope.** The 450 bed was lowered empty, then an operator placed an existing specimen. Transfer, weighing, one compression, removal, disposal, analysis and an independent next design followed without further intervention. The supplied specimen had no known internal geometry and was excluded from training (`used_as_training_point=false`). The 425 run needed recovery. Both printers separately demonstrated a first layer. A complete support-free 50 mm print followed by this entire physical chain remains unverified. See [physical and virtual evidence](../gui/gui.md#physical-and-virtual-evidence), [Analysis](../../system/agents/analysis_agent.md) and [BO](../../system/agents/bo_agent.md).

**Interpreting a simulated score**

All 20 cycles integrated the same simulated response to 15 mm. From cycle 2, **앞 회차와 같은 가상 곡선** indicates that the verified CSV digest matches an earlier cycle in the run. Converting 460.929427 mJ to joules and dividing by each simulated mass produces the different scores in J/g. This example verifies scheduling and score handoff. The data cannot establish a performance advantage for any geometry.

<a id="reproduce-a-run"></a>

### Reproduce one run in Jupyter

1. Open **Live → Evidence → Research report**. Choose a run ID, then **Open report** to check the trial count and the source of each measurement. **Reproduction ZIP** captures the inputs and outputs at download time. Export again to include later cycles.
2. In **Main → Run Control → Tutorials**, open **12 · Reproduce a report**. Use **JupyterLab** to upload the ZIP beside the notebook under `runtime/workshops/harness/`. Set `ARCHIVE` to the filename in quotes. With `ARCHIVE = None`, the lesson uses the last study from 11 in this room or the bundled example.
3. Select **Run → Run All Cells**. Check the matching outputs in **Evidence** and open `comparison.json` for the per-file result. A match means that the archived inputs reproduced that output. Use the run record to distinguish measured and synthetic values.
4. Change `MASS_FACTOR` from `1.10` to `1.0` and rerun. With work fixed, a 10% increase in mass reduces SEA by 9.09%. Returning to 1.0 recovers the original value. The exercise writes a new comparison directory without changing the run or its optimization history.

## Exercise 7 — Find retained knowledge without changing run evidence

1. Open **Knowledge → Wiki**.
2. Select an article and read its source references and scope.
3. Use **Source Library** to inspect provenance. Memory and Agent Delivery are
   separate views for retained records.

![Knowledge Wiki with source-backed content](../gui/assets/screenshots/2026-12-22/knowledge-wiki.png)

**Checkpoint** — you can identify the source and whether it is historical, procedural
or current run evidence. A wiki instruction cannot prove today's device action.
If a private view returns HTTP 401, check the current identity and access rights. See [Knowledge operations](../../system/knowledge/markdown_memory_operations.ko.md).

## Exercise 8 — Diagnose and resume the same run

Open [Operator Attention](../gui/assets/screenshots/2026-12-22/live-attention.png) and review **ATT → Runtime Faults / Warnings**. In this capture 14 flagged events among 242 recent entries include two duplicate pairs. Of the 12 warnings, two have open records and ten lack confirmation of resolution. Four other open records fall outside the list. **Open Backend** retrieves the corresponding event. Marking the first eight cards read leaves four unread and 12 warnings. Check incident resolutions separately before resuming.

1. Record run ID, cycle, specimen, attempt, agent, printer job or test ID and the exact hold. Inspect **Timeline**, **Artifacts** and **Backend**. Resolve the actual input, connection or workcell issue.
2. If the original run is still paused in Live, use its existing recovery action. After a restart, open **Saved runs** from Chat or **Experiment details**. Select the original checkpoint, verify **Mode**, **Cycle**, **Specimen**, **Test** and **Robot task** where present. **View run** opens the recording.
3. When Live is idle, choose **Restore paused** for an eligible checkpoint. For Live checkpoints the option to load missing support programs can be selected by default. Check it before restoring. **Refresh** the AI model, camera, PLC and robot service status. **Load missing programs** can start support services. Restoration itself keeps robot power and motion unchanged.
4. Use the action that matches the restored state.

| Checkpoint | Correct continuation |
|---|---|
| Queue, printer wait or interrupted monitor | Verify the original job and reservation. Use **Resume** when available. If prompted, review the suspended workcell and confirm the actual empty pan. A second **Resume** may be necessary after review. Never republish an uncertain start. |
| Existing QM measurement | **Review completed test** checks the original CSV and captures the test screen, leaving compression and motion on hold. |
| Tested specimen still on the platen | **Review disposal** shows the physical checks. Verify both arms, path, platen and bin. **Start pickup & disposal** or **Start disposal & finish results** authorizes robot motion. The latter continues results after the platen is confirmed clear. |
| Cleared platen and linked result | Check whether the offered checkpoint continues at analysis. Keep the completed physical steps intact. |
| No eligible checkpoint or uncertain effects | Preserve failure evidence and reconcile the original job before proceeding. **Run archive** is available for inspection. |

![Timeline for identifying the unresolved step](../gui/assets/screenshots/2026-12-22/live-timeline.png)

Check that the original ID and continuation point remain correct. A retry can repeat an eligible stage. Avoid a new start, forced reset or clearing a PLC latch as a substitute for recovery. See [Saved runs](../gui/run_resume.md#saved-runs), [printer waits](../gui/printer_wait_recovery.md) and [runtime recovery](../../system/runtime/closed_loop_and_pages_reference.md).

## Exercise 9 — Open a read-only replay

1. Return to Main and choose **Mode = replay**.
2. Select an **Experiment session** and click **Open recording**.
3. In the new window, use **Replay point**. Open **Cycle results** for the recorded cycle and compare the test number, **Peak through…**, **Full curve peak**, removal and Guardian decision. Where available, use **Download CSV** and compare the SHA-256. A result can have been recorded after the selected point.
4. Use Left/Right to move between recorded points and Up/Down between available
   cycles. Keyboard shortcuts do not take over text/select inputs.

![Replay session selector in Main](assets/screenshots/2026-12-22/main-replay.png)

![Replay window reusing the Live layout](../gui/assets/screenshots/2026-12-22/replay.png)

The illustration uses ten archived BO and Guardian points from cycles 1, 2, 8, 12 and 20 of a simulation. Other cycles have no recorded points in this example.

**Checkpoint** — the header says **REPLAY**, selected run/cycle/point changes, and no
hardware action is issued. Missing snapshots cannot be reconstructed by fetching a
new live camera frame. Check whether each file was already available at the selected point.
See [Replay reference](../gui/run_replay.md).

## Exercise 10 — Inspect runtime composition without changing the loop

1. Open `/ide` and inspect the graph and node/module configuration.
2. Follow an edge to its contract and locate the associated runtime evidence.
3. For a separate development task, use draft validation/compile/dry-run before any
   saved-version activation. Do not activate edits during this tutorial.

![Runtime IDE graph and inspector](../gui/assets/screenshots/2026-12-22/ide-graph.png)

For a display change, use **Modules → Live Canvas**. Choose the agent and layout profile, inspect the card's **Data contract**, and check **Desktop** and **Mobile** previews. **Revision history** belongs to the layout. For a workflow change, use the [experiment version procedure](#setup-versions).

![Live Canvas layout library and inspector](../gui/assets/screenshots/2026-12-22/ide-live-canvas.png)

Generated handlers must match the source reviewed at registration. If a handler
changes or a legacy registration lacks a digest, review and register it again.
Run only trusted code because registration does not isolate the process.

**Checkpoint** — distinguish a UI report, a module implementation, a package connection
contract and the executing graph. Changing display metadata does not grant device
permissions. See [Runtime IDE](../../system/runtime/runtime_ide.md),
[Modularity](../../system/modularity.md) and [Module Management screens](../../system/runtime/gui/visual_structure.md).

## Completion checklist and further reference

### Optional Equipment computer use — synthetic acceptance only

The default remains **Skill flow** (`skill_flow`). To prepare the opt-in mode,
select the correct Profile in Equipment Workspace (or the Runtime IDE Equipment
projection), choose **Computer use**, and save the limits. Defaults are 64 turns,
120 seconds per request and 150 seconds maximum frame age. The respective limits are 1–256,
1–300 and 1–600. Saved settings apply to the next execution. Vision
Link is independent and retains its existing checks. Saving/readiness does not
launch an execution or start/load a model.

Before enabling a real run, separately update the Windows worker and check
`computer_use_v1` readiness. Registered programs additionally need
`computer_use_limits.program_hash_binding`. An old single-file worker may still
support legacy execution without supporting computer use. Select an already
configured vision-capable OpenAI-compatible/vLLM endpoint. There is no silent
model/provider fallback. Readiness checks metadata. Evaluate model quality separately.

Select an exact editable Skill version in Equipment Workspace and open its
**Workflow Editor**. In `workflow.computer_use`, specify the exact window
title, allowed targets/actions and pixel-hash anchors, protected/masked regions,
allowed keys/chords/runtime values, declared programs and real postconditions.
Use **Apply**, **Check**, **Save**, then the existing compile/validate/deploy
workflow. Deployed versions cannot be edited. Never copy synthetic coordinates
into equipment permissions. Physical actions belong in registered programs and
evidence programs must be read-only. See the
[permission and worker reference](../../system/device_bridges/windows_pyautogui_bridge.md#optional-computer-use-protocol).

Confirm the worker receipt, postconditions and lease release. Check the required Vision, current-cycle CSV and clearance evidence. Inspect the execution's turns, observations, receipts, verification and
hash-linked `output_artifacts` / `request_log_ref`. Preserve these and the worker
ledger on failure. Unknown/ambiguous effects, interrupted actions or a lost lease
after restart require a trained operator to reconcile the actual equipment state and records. Do not retry under a new ID or clear records. A timeout leaves the effect unresolved. There is no automatic reset API. Keep a failed release open for review.

To disable the feature, save **Skill flow** for future executions. This does not
unlock or convert an active/uncertain execution. The public
`computer_use_demo_v1` package fixture uses only synthetic images and a result
file in test temporary storage. It is never installed automatically. Actual
model inference, Windows focus/DPI and UTM hardware acceptance are not claimed.
The implementation is original Python code, without a UI-TARS model dependency.
Pinned design references are listed in the bridge reference above.

### Finish the walkthrough

- You can select the physical boundary before starting a new run.
- You know which save button owns printer, rollout and task settings.
- You can locate one candidate's source evidence and retained files.
- You can distinguish Resume, a new Start and read-only Replay.
- You have not treated historical screenshots as current physical proof.

Keep `runs/<run-id>/` and its referenced artifacts together when archiving.
Keep connection and configuration files under `memory/` private because they can contain secrets.

For developer installation, tests and contribution workflow, use
[CONTRIBUTING](../project/CONTRIBUTING.md). For the complete screen map, use
[GUI Structure](../../system/runtime/gui/visual_structure.md).
