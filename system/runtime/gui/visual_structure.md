<!-- atr-doc
doc_type: reference
subtype: system
status: active
authority: descriptive
audience: [user, operator, developer, researcher]
scope: [gui_structure, page_navigation, screenshot_reference]
summary: Screenshot-backed map of the Main GUI, Live GUI, device workspaces, Runtime IDE, Knowledge and Replay.
source_of_truth:
  - runtime/app/main.py
  - runtime/app/routes/dashboard.py
  - runtime/app/routes/pages.py
  - runtime/app/run_review_routes.py
  - runtime/web/templates
  - runtime/web/static
  - runtime/agents
  - runtime/app/research_setups.py
  - runtime/web/static/tool_evidence.js
  - runtime/web/static/virtual_lab_progress.js
  - runtime/web/static/run_review_picker.js
last_verified: 2026-12-22
verified_against: d6df050 and the isolated captures described in capture_manifest.json
related_docs:
  - docs/gui/gui.md
  - docs/gui/run_replay.md
  - system/runtime/runtime_ide.md
  - system/modularity.md
  - system/agents/README.md
  - system/device_bridges/README.md
supersedes: []
-->

# GUI Structure and Screen Reference

## Summary

Start at **Main** to select the model, experimental package and execution mode. Use **Live** for conversation, review and the current run. Device workspaces own equipment settings. **Runtime IDE** edits the graph. **Virtual Lab → Progress** follows a specimen across stations. **Replay** opens recorded checkpoints.

[First virtual run](../../../docs/tutorials/first_autonomous_run.en.md) · [한국어 실습](../../../docs/tutorials/first_autonomous_run.ko.md) · [ORC and setup versions](../../../docs/tutorials/user_manual.en.md#setup-versions) · [Recovery](../../../docs/gui/run_resume.md#saved-runs)

## Scope

The 22 December 2026 figures show the application in an isolated browser at 1920 × 1080 and 100% scale. Select a figure to inspect its original resolution. The examples use several sessions, including a saved planning draft and retained TEST checkpoints. Device names, addresses, model names and measurement values belong to those examples. Use the active run and your own device readbacks for operating decisions.

## Source of Truth

Under `runtime/`, page routes are defined in `app/routes/dashboard.py`, `app/routes/pages.py`, `app/routes/plc.py` and `app/run_review_routes.py`. The Design, Serial and task pages have their own routers. See `web/templates/`, `web/static/` and `agents/<agent>/frontend/` for browser behavior. The current controller, owner records and retained artifacts supply the values. [Capture conditions](#verification) identify the sources used for these figures.

## 1. Page Map

| Surface | Route | Inspect or configure |
|---|---|---|
| Main dashboard | `/` | Model status, Run Control, experimental package, device roles and workspace launchers |
| LLM Connections | `/llm-connections` | Local and API endpoints, role assignments, optional fallbacks and connection tests |
| Test Mode Settings | `/test-mode-settings` | Cycle count and physical boundaries on subsequent test admissions |
| Live | `/live` | Chat, ORC, System, Experimental Setup, workcell review, run controls and agent evidence |
| Virtual Lab | `/static/virtual-lab.html#progress` | Specimen timeline, tool records, curve intervals and comparison |
| Design | `/design` | Geometry, generation checks, saved profiles and pinned revisions |
| Printer | `/printer` | Fleet, route, material, print defaults, slicing, post-print action and guarded start |
| Manipulation | `/lerobot` | RS task selection and services, LeRobot policies, recording, training, rollout and agent settings |
| MTC tasks | `/manipulation/tasks/` | Task editor, targets, versions and run history |
| Serial Communication | `/serial` | CAS scale profiles and passive QM100T telemetry |
| Vision | `/device-bridge/vision-utm` | Camera profile, ROS runtime, preview, pose diagnostics and calibration |
| Lab Equipment | `/equipment/windows` | Test system, Windows worker, Skills, automation and evidence |
| Equipment Agent Manager | `/equipment/agent-manager` | Profile-bound Skill sequence, branches and Vision slots |
| Expert Teaching | `/equipment/teaching` | Demonstrations, source evidence and proposed automation |
| BO workspace | `/bo` | Optimization configuration, metric registry, objective and available figures |
| PLC | `/plc` | Transport, decoded inputs, latched safety state and guarded recovery |
| Runtime IDE | `/ide` | Graph, contracts, validation, dry run, experiment version and activation |
| Live Canvas | `/ide/live-canvas` | Report layouts, data contracts and preview sizes |
| Module Management | `/module-management` | Library, workbench, draft configuration and registration |
| Knowledge | `/knowledge` | Wiki, Memory, Source Library and Agent Delivery |
| Replay | `/replay?run_id=…` | Archived run, cycle, point and retained files |

Read measurements in **Live → ANL** or the retained run's results. The former CAE workspace is retired. Use [the rehearsal](../../../docs/tutorials/experiment_recipes.en.md) to check a calculation without hardware.

## 2. Main GUI: Entry and Runtime Control

![Main dashboard with model status and Run Control](../../../docs/gui/assets/screenshots/2026-12-22/main-dashboard.png)

**Figure GUI-1.** **LLM Control → Connection Settings ↗** opens [LLM Connections](../../../docs/gui/assets/screenshots/2026-12-22/llm-connections.png). Verify the exact served model and role at each endpoint. Choose the inference backend in **Run Control**. A saved endpoint may still need to be brought online.

![Run Control and Device Workspaces](../../../docs/gui/assets/screenshots/2026-12-22/main-workspaces.png)

**Figure GUI-2.** Choose the **Experimental Package**, read **Setup & requirements** and inspect the planned route. **Plan in Chat / ORC** opens planning for the selected package. Under **Device Workspaces**, [Experiment devices](../../../docs/gui/assets/screenshots/2026-12-22/main-experiment-devices.png) shows robot, test-system and printer selections. Verify robot and UTM roles there. Change printer assignment in **3D Printer**.

| Main selection | What the primary control does |
|---|---|
| **live → Open Live** | Opens the conversation and runtime interface |
| **test → Start test** | Submits a test request. Review saved paths first |
| **fault-injection → Start fault test** | Submits a fault test using the selected fault and stage. Check the device scope before use |
| **replay → Open recording** | Opens a read-only archive for the chosen **Experiment session** |

![Test Mode Settings showing the selected virtual path and four agent boundaries](../../../docs/gui/assets/screenshots/2026-12-22/test-mode-settings.png)

**Figure GUI-3.** **Total Cycles** is shared across the test profiles. For a disconnected first exercise, select **Virtual Bridge · Virtual Lab** and check **Preflight only** for specimen making, vision, manipulation and lab equipment. Reload the stored profile. [Test Mode](../test_mode.md) explains how an installed printer or physical print can use real hardware.

## 3. Live GUI: Persistent Shell and Selected Agent

![Live with the ORC report and Runtime Chat at cycle 20](../../../docs/gui/assets/screenshots/2026-12-22/live-overview.png)

**Figure GUI-4.** This illustration uses the twentieth cycle of a simulated run. The retained checkpoint is at Guardian. ORC is selected for inspection. Selecting a report changes the view and leaves the active stage unchanged.

| Region | How to read it |
|---|---|
| Top strip | Check run ID, cycle, active agent, sync and current controls. **Experiment details** groups session and recovery information |
| Left agent list | Select ORC, DSN, SPC, VIS, MAN, EQP, ANL, KNW, BO or GRD to inspect that owner |
| Toolbar | Switch between **Report**, **Backend**, **Graph**, **Artifacts** and **Timeline** |
| Report body | Scroll inside the report to see lower cards. Check the run, stage and evidence scope before interpreting a value |
| Chat | Choose the full-page conversation or open Runtime Chat next to a report. **Hide** returns space to the report and setup |
| Bottom dock | Inspect events and device evidence independently of report scrolling |

### Chat, ORC and Experimental Setup

![Chat with the three conversation modes](../../../docs/gui/assets/screenshots/2026-12-22/live-chat.png)

Use **Chat** for questions, evidence and supported setting changes. **Research brief** lets you draft the question and conditions. **Create draft** sends the brief to ORC. **ORC** on the conversation toolbar opens the [runtime conversation](../../../docs/gui/assets/screenshots/2026-12-22/live-chat-orc.png) for the chosen route. **System** supports bounded source questions and change review. Read the [ORC example](../../../docs/gui/gui.md#orc-chat-route) before sending an execution request.

![Experiment setups library with a saved Gyroid experiment and a new name entered](../../../docs/gui/assets/screenshots/2026-12-22/live-setup-library.png)

Open **Setups** locally to compare the current research inputs with a saved experiment. The example shows eight specimens, four initial LHS points and four BO points, with two printers. The graph has 19 nodes and 73 edges. Expand **All inputs** to check the graph SHA-256 and revision. The comparison name in the figure has yet to be saved.

![Research objective in an editable draft restored from a saved setup](../../../docs/gui/assets/screenshots/2026-12-22/live-setup-restored.png)

**Load as draft** reopens research inputs for review. Check **Research objective**, [Design range and BO search space](../../../docs/gui/assets/screenshots/2026-12-22/live-setup-domain.png), acquisition and any missing settings. Confirm or discard proposals individually. Review the workcell and run approval separately. **Saved runs** is the place to restore an eligible original checkpoint. See [saving and reloading](../../../docs/gui/gui.md#save-and-load-an-experiment-setup).

### Agent Reports

Open each linked reference for the full-resolution report and the evidence behind its cards.

| Agent | Main information in its report | Illustrated reference |
|---|---|---|
| ORC | Experiment contract, decision register, handoff route and next action | [Orchestrator](../../agents/orchestrator_agent.md#gui-screen-reference) |
| DSN | Generated specimens, physical design space, candidate comparison and constraints | [Design](../../agents/design_agent.md#gui-screen-reference) |
| SPC | Selected specimen, printing progress, video, thermal/material and connection evidence | [Specimen Making](../../agents/specimen_agent.md#gui-screen-reference) |
| VIS | Live observation, Active Cam evidence, UTM Verification 1/2 | [Vision](../../agents/vision_agent.md#gui-screen-reference) |
| MAN | Robot pose, measured/target policy tracking and motion/grasp state | [Manipulation](../../agents/manipulation_agent.md#gui-screen-reference) |
| EQP | Agentic Progress, deployed Skill sequence, bridge and test evidence | [Lab Equipment](../../agents/equipment_agent.md#gui-screen-reference) |
| ANL | Objective, SS/FD curves, evaluation region and measured metrics | [Analysis](../../agents/analysis_agent.md#gui-screen-reference) |
| KNW | Recorded knowledge activity, supply and accessible references | [Knowledge](../../agents/knowledge_agent.md#gui-screen-reference) |
| BO | Objective, posterior/acquisition and separate initial-design/LHS evidence | [BO](../../agents/bo_agent.md#gui-screen-reference) |
| GRD | Decision, gates, approval queue, incidents and stop verification | [Guardian](../../agents/guardian_agent.md#gui-screen-reference) |

### Trace and Evidence Views

![Guardian Backend with a recorded gate event selected](../../../docs/gui/assets/screenshots/2026-12-22/live-backend.png)

**Figure GUI-5.** **Backend** shows execution details for the selected agent. In this example the Events dock selects `guardian.gate`. For model evidence, check the owner, cycle and scope of **도구 기록**. Separate a native response, a runtime tool request, a status poll and the device result. See [Live cards and tool evidence](../../../docs/gui/gui.md#live-cards-and-tool-evidence).

![Live Graph with Design selected, gates and stage transitions](../../../docs/gui/assets/screenshots/2026-12-22/live-graph.png)

**Figure GUI-6.** **Graph** shows the selected Design node and stage transitions. Compare the graph used for the run with the graph revision in Runtime IDE before editing a workflow.

![Artifacts filtered by posterior with an opened BO result](../../../docs/gui/assets/screenshots/2026-12-22/live-artifacts.png)

**Figure GUI-7.** **Artifacts** can search across agents and cycles. Narrow by **Cycle** and **Attempt** before attributing a recovered file to a specific action. **Folders** retains path context and **All files** clears filters. See [Artifact preservation](../../../docs/gui/artifact_preservation.md).

![Timeline with retained events through Guardian](../../../docs/gui/assets/screenshots/2026-12-22/live-timeline.png)

**Figure GUI-8.** **Timeline** orders events and helps identify the attempt that reached a hold. Verify the matched job or test before choosing a continuation.

### Follow a specimen in Virtual Lab

![Virtual Lab Progress with simulated cycle 17, events, curve and final review](../../../docs/gui/assets/screenshots/2026-12-22/virtual-lab.png)

Open **Virtual Lab → Progress** or **Experiment details → Virtual Lab**. Select **실험** and **시편**, then choose a station or event. This example shows cycle 17 of the longer simulation. **작업 이력** follows an event to its recorded result. Compare **계획 구간** with **전체** before reporting a peak. Use **비교 실험** only after checking source, dimensions and units. A retained next design may have no print or measurement. See [Virtual Lab](../../../docs/gui/gui.md#virtual-lab).

## 4. Device Workspaces: Setup Is Separate from Reporting

### Design

![Airless Tire Designer with a Primitive TPMS cell and generated STL](../../../docs/gui/assets/screenshots/2026-12-22/design-airless-primitive.png)

In **Design**, compare the input profile, orientation and selected revision with the final STL. This example uses the CPU-generated Primitive TPMS tire at resolution 128. The preview and final mesh use the same input. The image establishes neither mechanical performance nor physical printability. For a compression study, check specimen dimensions and use [Plan with saved revision](../../../docs/gui/design_workspace.md) for a supported profile.

### Printer

![Printer fleet with connection status and action gates](../../../docs/gui/assets/screenshots/2026-12-22/printer.png)

**Figure GUI-9.** Match the active printer ID, serial, pickup station and camera before changing the fleet. [AMS / Material Slots](../../../docs/gui/assets/screenshots/2026-12-22/printer-materials.png) orders compatible trays within a printer. **Assignment** selects an eligible printer. The [Speed / Queue panel](../../../docs/gui/assets/screenshots/2026-12-22/printer-queue.png) has no active printer report in this example. Use **Specimen queue** in Live to follow scheduled work.

![Early-layer settings and the shared Save Print Defaults button](../../../docs/gui/assets/screenshots/2026-12-22/printer-print-options.png)

**Figure GUI-10.** Check **Print Start & Early Layers** and scroll to **Test Specimen Defaults → Save Print Defaults**. Re-slice the original model for changed placement or speed. **Post-print action** separates slicer shutdown, Lower Bed with the specimen retained and Auto Ejection. See the [printer walkthrough](../../../docs/tutorials/device_workspace_3dp_usage.en.md), [한국어 실습](../../../docs/tutorials/device_workspace_3dp_usage.ko.md) and [Bambu bridge](../../device_bridges/bambu_x2d_bridge.md).

### Manipulation

![Manipulation Bridge with LeRobot profile and execution gates](../../../docs/gui/assets/screenshots/2026-12-22/lerobot.png)

**Figure GUI-11.** Choose the installed robot. For Rebot B601-RS, compare the saved MTC task, physical or simulation target, station, camera and revision in **Tasks · Vision · Workcell**. The **LeRobot** tab groups ports, teleoperation, recording, training and rollout. This installation had no physical robot backend.

![Standalone Inference and Rollout configuration](../../../docs/gui/assets/screenshots/2026-12-22/lerobot-inference.png)

**Figure GUI-12.** **Save Rollout Defaults** stores standalone rollout settings. Check the policy rate, interpolation output and RTC selection. No rollout was started for the figure.

![Manipulation Agent Bridge task and evidence controls](../../../docs/gui/assets/screenshots/2026-12-22/lerobot-agent-bridge.png)

**Figure GUI-13.** In **Manipulation Agent Bridge**, inspect the selected task and use **Save task defaults** for the loop. Confirm the session or task receipt in Live before reporting a successful transfer. See the [LeRobot bridge](../../device_bridges/lerobot_bridge.md).

### Vision, Equipment and PLC

![Vision Workspace with Runtime Bridge and Camera Profile](../../../docs/gui/assets/screenshots/2026-12-22/device-bridge-vision-utm.png)

**Figure GUI-14.** The [Vision workspace](../../../docs/tutorials/device_workspace_vision_camera_bridge_usage.en.md) owns the UTM camera profile and ROS checks. A preview can precede the actual decision. In Live VIS, match the pickup observation, **Verification 1** for placement and **Verification 2** for clearance to the specimen and attempt.

![Lab Equipment Workspace showing a selected profile and automation progress](../../../docs/gui/assets/screenshots/2026-12-22/equipment-windows.png)

**Figure GUI-15.** **Lab Equipment** binds the selected test system to its worker. Verify the exact profile, method and RAW collection for the intended station. [Expert Teaching](../../../docs/gui/assets/screenshots/2026-12-22/equipment-teaching.png) shows the demonstration workflow before any session is selected.

![Equipment Agent Manager displaying a UTM Skill flow](../../../docs/gui/assets/screenshots/2026-12-22/equipment-agent-manager.png)

**Figure GUI-16.** Agent Manager shows the selected Flow, deployed Skill versions, branches and Vision slots. Check **Live → EQP** for the actual execution ID, step, test number and collected file. See [Equipment](../../agents/equipment_agent.md) and the [Windows bridge](../../device_bridges/windows_pyautogui_bridge.md).

![Serial Communication with a disconnected Qmesys QM100T profile](../../../docs/gui/assets/screenshots/2026-12-22/serial.png)

Use [Serial Communication](../../../docs/gui/serial_communication.md) to identify a CAS scale or inspect passive QM100T telemetry. The QM100T is disconnected in this figure. For a transfer, check the actual CAS zero, loaded readings and specimen binding. Keep the approved RS transfer's scale session free of background polling.

![PLC Safety Bridge offline with monitoring stopped](../../../docs/gui/assets/screenshots/2026-12-22/plc.png)

**Figure GUI-17.** Monitoring is stopped in this illustration. Verify fresh transport, decoded inputs, active latches and the actual workcell before any recovery. See the [PLC contract](../../device_bridges/plc_safety_bridge.md).

### BO Workspace

![Bayesian Optimization workspace with the objective compiler and metric registry](../../../docs/gui/assets/screenshots/2026-12-22/bo.png)

**Figure GUI-18.** Use `/bo` to inspect the objective, metric and search space. In **Live → BO** compare the admitted objective and accepted observations with the initial Latin hypercube sampling (LHS) points and later model-based proposals. A fitted posterior requires supporting data. See [BO](../../agents/bo_agent.md).

## 5. Runtime IDE and Module Management

![Runtime IDE with the fitted closed-loop graph and inspector](../../../docs/gui/assets/screenshots/2026-12-22/ide.png)

**Figure GUI-19.** Under **Graph**, use **Validate**, **Compile** and **Dry Run**, then inspect **View → Dry-run Trace** and **Activation Checklist**. **File → Save as experiment…** creates an experiment version. **Graph → Save & Apply** activates configuration for future runs. Keep the current experiment's graph ID and digest for comparison.

![Runtime IDE execution links with the Design Agent node selected](../../../docs/gui/assets/screenshots/2026-12-22/ide-graph.png)

**Figure GUI-20.** Open **View → Graph Explorer** and **Node Inspector**. Check the actual owner and handler behind the selected Design node. Review data and transition contracts on each link. See [Runtime IDE](../runtime_ide.md).

![Module Management with Analysis selected](../../../docs/gui/assets/screenshots/2026-12-22/module-management.png)

**Figure GUI-21.** **Modules → Module Management** opens the library and workbench. Loading a descriptor, attaching a module, adding it to a package and activating a graph have separate effects. See [Modularity](../../modularity.md).

![Live Canvas with the Orchestrator layout, card library and inspector](../../../docs/gui/assets/screenshots/2026-12-22/ide-live-canvas.png)

For report layout, open **Modules → Live Canvas**. Check the card's data contract and preview sizes. Layout history is independent of experiment graph versions and device permissions.

## 6. Knowledge: Reference, Memory and Delivery

![AX4LAB Wiki platform overview](../../../docs/gui/assets/screenshots/2026-12-22/knowledge-wiki.png)

**Figure GUI-22.** A Wiki article provides background. Check its references, freshness and scope before citing it.

![Source Library and source evidence search](../../../docs/gui/assets/screenshots/2026-12-22/knowledge-sources.png)

**Figure GUI-23.** Use Source Library to trace the original record and retrieval evidence. The [Memory](../../../docs/gui/assets/screenshots/2026-12-22/knowledge-memory.png) and [Agent Delivery](../../../docs/gui/assets/screenshots/2026-12-22/knowledge-delivery.png) examples show the private identity requirement. Keep a source match, delivery receipt and citation separate. See [Knowledge contracts](../../knowledge/wiki_memory.md).

## 7. Replay: The Same Layout, Recorded Data

![Read-only Replay with the report, Chat and point selector](../../../docs/gui/assets/screenshots/2026-12-22/replay.png)

**Figure GUI-24.** From Main select **replay · read-only review → Experiment session → Open recording**. Look for **REPLAY** and choose the run and **Replay point**. This illustration is point `000010` of an archive assembled from BO and Guardian checkpoints in simulation cycles 1, 2, 8, 12 and 20.

Left/Right moves between recorded points and Up/Down between available cycles while focus is outside an input. Use **Cycle results** to check test number, planned and full-curve peaks, removal and Guardian outcome. A retained file may have arrived after the point shown. Inspect capture and creation times. See [Replay](../../../docs/gui/run_replay.md) for missing frames and archive coverage.

## 8. Choosing the Right Surface

| Question | Start here | Follow through |
|---|---|---|
| Which endpoint serves this role? | Main → LLM Control | Test the assigned connection and check the served model |
| How do I reuse a plan? | Live → Chat → Setups | Load as draft, compare graph and inputs, then review |
| Where is the current specimen? | Live → Specimen queue | Compare station, assigned job and actual test order |
| Did a tool call move equipment? | Live → Response Evidence | Inspect the matching request, bridge result and terminal job evidence |
| Why is Vision waiting? | Live → VIS | Match capture and verdict to the correct slot and attempt |
| What did the robot execute? | Live → MAN | Check saved RS task revision or LeRobot session and completion evidence |
| What did the test measure? | Live → EQP, then ANL | Compare original CSV, specimen, mass, axes, units and analysis interval |
| Was the observation used by BO? | Live → BO | Compare accepted points with any next-design suggestion |
| Which knowledge reached the owner? | Knowledge → Agent Delivery | Match the delivery record and any citation |
| How are modules connected? | Runtime IDE | Inspect Module Management and the package and graph contracts |
| Can I resume? | Live → Saved runs | Inspect the eligible checkpoint and outstanding physical checks |
| What happened earlier? | Replay or Virtual Lab → Progress | Check point, attempt, archived artifacts and provenance |

## Limitations and Known Gaps

- Each image shows a single browser viewport. Scroll within a page or report to inspect lower cards.
- The short TEST example is paused at entry to the third Guardian step. The header counts two completed cycles while reports can already show the third specimen. The longer example is at entry to the twentieth Guardian step. These are different retained sessions.
- Measurements, transfer and equipment events in those simulations are synthetic. The camera, PLC and printer examples cannot establish hardware readiness. The LeRobot installation lacked a physical backend. Private knowledge tabs require an authorized identity.
- The original short archive contains incomplete snapshots. Illustrations use recovered previews where available. See [physical and virtual evidence](../../../docs/gui/gui.md#physical-and-virtual-evidence) before interpreting a numerical result.

## Verification

The [22 December capture inventory](../../../docs/gui/assets/screenshots/2026-12-22/capture_manifest.json) lists each route, fixture, viewport and image digest. The companion [tutorial inventory](../../../docs/tutorials/assets/screenshots/2026-12-22/capture_manifest.json) describes the rehearsal and device forms. The base revision was `d6df050`. The Virtual Lab figure uses the specimen-transition correction identified by digest in the GUI inventory.

Chromium and Playwright used an isolated application server with device scale factor 1. Browser access was restricted to that server. The capture process allowed bounded local queries, numerical rehearsal and design preview. Credential fields were cleared and private addresses, paths and serials were masked where detected. No experiments, robot motions, printer jobs, camera captures, ROS commands or production server restarts were initiated for the figures.

## Related Documents

- [Documentation index](../../../docs/README.md)
- [Live GUI behavior](../../../docs/gui/gui.md)
- [Agent references](../../agents/README.md)
- [Device bridge references](../../device_bridges/README.md)
- [Runtime IDE](../runtime_ide.md)
- [Modularity](../../modularity.md)
- [Knowledge](../../knowledge/wiki_memory.md)
- [Replay](../../../docs/gui/run_replay.md)
