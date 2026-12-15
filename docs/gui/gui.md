# GUI

For the current page map and actual 1920 × 1080 screenshots, start with
[GUI Structure and Screen Reference](../../system/runtime/gui/visual_structure.md).
This page describes detailed behavior and operating requirements.

The [Design Workspace](design_workspace.md) at `/design` provides installed
metamaterial geometry modules, profiles, preview/final jobs and receipt-linked
STL downloads. Numerical geometry success is not manufacturing approval.

![Live GUI shared shell](assets/screenshots/2026-09-29/live-overview.png)

*Live GUI, 2026-09-29: runtime strip, agent binder, selected report, chat and event
dock. Completed-session data; private values redacted.*

## Status at a Glance

| At a glance | Details |
|---|---|
| Purpose | Navigate the Main GUI, Live GUI and connected workspaces |
| Entry points | `/` · `/live` · `/ide` |
| Coverage | Run control, models, agent reports and device-workspace entry |
| Implementation | [Main GUI](../../runtime/web/static/app.js) · [Live GUI](../../runtime/web/static/planning.js) |
| Execution boundary | Controls can invoke runtime/device actions; this guide is not execution evidence |
> [Closed-Loop Runtime, Pages and Agent Execution Reference](../../system/runtime/closed_loop_and_pages_reference.md)


Web dashboard panels:
- global run metrics
- run control buttons
- registered local endpoint cards, with Loading/Unloading controls for configured managed servers
- Device Workspaces panel with dedicated launchers for [Design](design_workspace.md), 3D Printer, Windows Automation, Manipulation, Bayesian Optimization, PLC Safety, Vision, Knowledge, and [Serial Communication](serial_communication.md); device evidence lives in those workspaces and run-owned Live reports
- live loop timeline
- agent status
- device health
- structured log viewer

Real-time updates are streamed via SSE endpoint `/api/events/stream`.

### Choose an experiment

Open **Run Control → Experimental Package** on the local dashboard. The
LangGraph map shows the selected graph. **Setup & requirements** lists
its stages, owner modules, device references, skills and BO settings where
applicable. A registered skill is not evidence that the machine is ready.

- **Installed:** pick an existing graph and confirm the switch. Switch only
  when idle or after clean completion. A new session gets its own Setup;
  the previous records remain on disk. Approvals do not transfer.
- **Saved experiments:** open **Edit in IDE**, edit the graph, then use
  **File → Save as experiment**. Reload the list in Run Control (↻) and
  select the saved version. Saving the selected copy under the same name
  adds a revision. It never edits the installed graph or starts a run.
- **ORC reviews:** open **Plan in Chat / ORC**. Use **Propose Setup** to
  review the proposed values with their owners. Confirm them in
  **Experimental Setup**, then request a fresh plan. The route must use
  installed handlers and include explicit Guardian stop and error exits.
  **Save as experiment** stores the reviewed route. Selecting it previews
  the graph without replacing the session that owns the review.

For a saved experiment, click **Dry run** before execution. If dependencies
changed, review them and save a new revision. For a test, enter the research
objective and check the saved hardware paths before starting. For Live,
review Setup and confirm the required operator decisions. The Live intake
requires an eligible graph beginning with Idle → Design → Specimen. Dry run
checks the graph; it does not approve hardware actions.

An ORC review can run only in the disconnected test environment, with the
original review, matching Setup and an active Objective. After **Dry run**,
choose **Request test approval**, review the request in Live, reload the
list and choose **Start approved test**. A stale review needs a new plan.
Restarting the server retains saved packages but not the active selection
or permission to run them. Replay uses its own recording picker.

### Before you act

- **Start test** can involve hardware. Expand **Saved test paths** to compare
  the printer, robot, UTM and ejection settings. This is a list of saved paths,
  not a selection or a guarantee of the path a run will use.
- **Open Live** opens the operator view. **Open recording** opens a read-only
  session in a separate window. Use **Live controls** for the current run.
  In the IDE, **Replay last trace** uses the last completed runtime trace,
  not the recording selected on the dashboard.
- **Paused** is different from **Idle**. **Request resume** asks the controller
  to match a recovery checkpoint. If a command's result is unconfirmed, check
  the current run before retrying. The dashboard does not retry commands.
- In **Design**, changing modules keeps the edited values and **Unsaved**
  marker in this tab. Save a profile before refreshing or closing it.
- In **Lab Equipment**, **Last request: OK** reports a response, not readiness.
  Check the registered flow and its first blocked step before running it.
  In **Manipulation**, **Mode: Live** is a selection; the session badge shows
  activity. In **BO**, **Settings loaded** does not mean an objective is bound.
- **Knowledge** counts memory records and revisions separately from Wiki pages.
  In **Vision**, releasing camera ports is a recovery action, not calibration.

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
- **Runtime Backend / Agent Work:** show the selected runtime and **Idle** or **Working**. Idle does not verify connectivity.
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
  **Enable / Disable** to change API routing, including API endpoints
  with their own tokens.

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

Open **Test Mode Settings** from Run Control and set **Total Cycles**, then
select **Save profile**. This positive integer is shared by Virtual Bridge,
Installed Printer, and Physical Print test paths. New test requests snapshot
the saved count; changing it does not resize active or resumed runs. Actual
experiment mode is unaffected. The initial default comes from
`configs/test_modes.yaml` (`dry_run.max_cycles`, currently **15**).

**Total Cycles** is the requested count, not permission to exceed the
Guardian limit. For example, a 20-cycle request can stop at 15 if the
test-mode cap remains 15. Check the Guardian reason before resuming:
a cycle-budget stop is different from a device or measurement failure.

**Restore this profile** retains the shared count; **Restore all profiles**
also resets the count to the configured default. Existing profile files without
this field retain their device settings and use that default until saved.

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

BO visualization surfaces:
- LHS is a separate Design Agent-owned card backed by `lhs_design_visualization.v1`. It uses a white publication figure with actual `cell_size_mm` and `wall_thickness_mm` axes, wall-thickness strata, measured blue points, the next orange cross, and planned gray points.
- `/bo` preserves the completed initial-design card above a distinct posterior/acquisition card. LHS artifacts use `_lhs_design_step_NNN.{png,svg,csv,json}` and never reuse BO posterior filenames.
- `/bo` shows the active objective equation and one current posterior/acquisition Figure before candidate audit details.
- The Live GUI BO Agent report uses the same `bo_visualization.v1` values and shared SVG renderer; it does not maintain a second uncertainty formula.
- The BO contract strip shows the active two-dimensional Gyroid space (`cell_size_mm`, `wall_thickness_mm`), continuous cell-size bounds, wall-thickness bounds, LHS progress, ARD Matérn 5/2 plus noise, `[0,1]^2` normalization, EI, and measured SEA objective.
- While `optimization_phase=initial_design`, Live GUI labels the card `Latin Hypercube Initial Design`, shows `completed/8` and the next deterministic LHS point, and suppresses candidate ranking, combined score, and active acquisition claims. GP/EI cards become active only after eight accepted measured observations.
- New LHS payloads plot the actual `cell_size_mm x wall_thickness_mm` measured, next, and planned coordinates. Older run payloads without stored coordinates retain an empty labeled 2D design space with a missing-coordinate notice and are never backfilled with synthetic positions.
- Plot and figure interiors use a white publication-style surface with explicit axes, grid, legend, uncertainty, observations, and next-point markers.
- Current two-variable BO figures expose `cell_size_mm` and `wall_thickness_mm`: a 2D mean/uncertainty/EI triptych and stacked 3D surfaces share the same GP data. Physical axes, observations, next-candidate marker and separate colorbars are retained. The anonymous normalized 1D path is a legacy-compatible view, not the required current presentation.
- Successful DSN generation records a green **Design complete** diamond. This is not a measured objective and never enters GP training. Accepted Analysis observations remain blue measured points. Same-step design progress republishes the LHS figure with a revision and content-versioned artifact URL; stale revisions cannot overwrite it.
- An LHS step emits `lhs.visualization.updated`; an acquisition step also refreshes the completed LHS plan, then emits `bo.visualization.updated`. Their latest payloads and compact step histories are stored independently. This includes the eighth measured point when initialization transitions to GP acquisition.
- The two-variable posterior plots the full parameter domain; `Candidate pool index` remains an audit view of the finite candidate set, not a continuous GP posterior.
- Missing, invalid, or stale data renders an explicit waiting/stale card. The frontend never fabricates posterior values.
- Completed BO execution registers PNG, SVG, and CSV artifacts under the active run's BO artifact directory. PNG/SVG are publication-style Matplotlib outputs; CSV is the exact numeric source.
- CSV export follows the same view as PNG/SVG. A normalized search-path figure exports `search_x`, both physical design coordinates (when retained), posterior mean/standard deviation/95% bounds, and the displayed acquisition value. It does not export the unrelated candidate-conditioned slice. Legacy paths with only unit-hypercube coordinates label those columns `normalized_*`. The search coordinate is distance along a visualization path through the two-variable space, not a physical variable or iteration number.
- `tests/integration/test_bo_virtual_artifact_smoke.py` exercises synthetic SEA observations through the last LHS proposal, real BoTorch `SingleTaskGP`/LogEI, design handoff, and PNG/SVG/CSV/JSON export. It registers only the benchmark tool, refuses evaluation/actuation, and keeps synthetic results in pytest's temporary directory. This validates the software path, not experimental performance.

Terminal launcher:

- From the checkout root, install with `bash runtime/install/install_cli.sh`.
- `ax4lab` with no arguments must print available commands and short descriptions.
- `ax4lab up` starts the GUI server from any terminal.
- `ax4lab down` stops this checkout's GUI server process from any terminal.
- CLI mirrors the main GUI control plane for status, run control, backend switching, model load/unload, GPU clear, recent events, and Live GUI chat/bootstrap calls.
- Detailed command usage lives in [Installation](../../runtime/install/README.md).

### Live Canvas

Open **Live Canvas** next to Runtime IDE on the main dashboard, or choose
**Modules → Live Canvas** in the IDE. The graph editor defines what runs;
Live Canvas only arranges the reports.

1. Choose an agent above the grid. Select a card or search its title in the library.
2. Drag a card to reorder it, or use **Earlier** and **Later**. Drag its right edge
   or choose a width out of 12 columns. The phone view stacks cards. The eye
   toggles visibility; the lock identifies a fixed card.
3. **Preview** shows a schematic, not experimental measurements. Check the
   source and refresh policy in **Inspector**. **View recorded layout** opens
   read-only Replay with the recorded layout, never the draft.
4. Use **+** to copy a profile. **Validate** checks without writing. **Save**
   activates the profile on this server for the next run. The current run and
   resumed runs keep their original layouts. If another window saved first,
   reload before editing again.

The history button lists the 12 previous revisions. Restoring a revision or
resetting an agent page changes the draft only. Save to apply it.

From **Live → ORC → Graph**, choose **Recheck → Preview in Live Canvas**
to inspect the current proposal. The read-only tab follows the proposed
stage order using the active layout and installed report cards. A hold is
not an approval. If Setup or the draft changes, recheck in ORC and reopen
the preview. The preview never starts a run or opens a device feed.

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

Use **Enter** to send or **Shift+Enter** for a new line in Chat and System. System remains tab-only; ORC owns the running experiment and its transcript.

**History.** On direct localhost connections the latest Chat opens automatically. One trusted operator shares up to 200 conversations across local browsers. Text, drafts, research fields and up to six comparisons live in `private_live_chat/threads.sqlite3` under the server memory root. This is local storage, not an account boundary. Clearing cookies does not delete it. Use **Delete** to remove a conversation, or **Temporary chat** to work without saving history. Memory is a separate preference.

- Wait for **Saved** before closing. If another window edited the same conversation, use **Save as new chat** or reopen the saved version. **Retry** retries a failed save. Never enter credentials.
- Original text stays available. Long follow-ups use selected earlier excerpts plus the latest three exchanges, not the entire transcript. Earlier sessions, runs, model routes and Memory revisions are display-only. Files, search results and System actions are not replayed. A recovered brief needs explicit submission and a restored comparison is not a verified plan.

All three modes use the displayed endpoint. Live follows the orchestrator’s local-first route. If the destination changes, check the new model and resend. An in-flight request never silently switches providers. Two requests can use the model at once; a third waits.

**Check the setup before a run.** With a local model on localhost, ask Chat which device would move your specimen. Follow up with “Who clears the fixture afterwards?” Chat can check the selected profiles and saved task revisions again. A saved transfer is only a candidate, not proof that the robot can remove a tested specimen or that the fixture is empty. These checks do not move equipment or save inventory to chat history. Review device changes in System.

**Memory.** Open Live on localhost and select **Chat → Memory**. Memory starts off. Local Chat and each registered HTTPS API destination have separate preferences. When using an API, check the displayed model and endpoint before enabling: subsequent text questions include the preferences saved for that destination.

Type `Remember: use SI units` or add a preference in Memory, then confirm. Open Memory to inspect or forget individual entries. Switching off clears the Chat context without deleting saved entries. Public Wiki search stays available. ORC, System and attachments do not receive saved preferences.

On a shared browser, forget private entries before handing it over. Clearing cookies removes access to the browser profile; it does not delete the records.

**Review a UI change.** Open Live on localhost with a local vLLM endpoint and the main source checkout. Name a file such as `bo_visualization.js` and describe a small change. System can inspect Guardian and test proposed UI changes in a temporary copy using Node, bubblewrap and prlimit. Only selected BO chart colors, stroke widths and font sizes are eligible for **Apply to main**. Other proposals are for review only.

Review the diff and test result before confirming. The review expires after ten minutes. Applying requires an idle runtime and unchanged source. It edits one working file without committing, restarting or deploying. **On disk** confirms the write. A matching served file still requires a reload. A different or unverified file does not establish what the browser loaded.

From the source checkout, run `python runtime/scripts/check_live_deployment.py /path/to/deployed/runtime` to compare Live assets, routes, template links and distribution selections offline. This reads files only; it does not verify a running process.

### ORC chat route

Korean phrases below are literal supported chat aliases, not untranslated instructions: `실험 수행` means “run experiment,” `실제 시험 수행` means “run a real test,” `테스트 모드` means “test mode,” `가상 브릿지` means “virtual bridge,” `설치 프린터` means “installed printer,” and `실제 출력` means “physical print.” Combined aliases retain those meanings.

- Opening or refreshing `/live` or `/planning` preserves the current run, planning session, goal and backend. Older links with `fresh=1` also preserve the session. A browser that identifies a new navigation from `ax4lab live` requests an orchestrator greeting. Reloading that page resumes viewing the shared conversation.
- The Runtime IDE reads the latest 40 buffered events for the selected run. `GET /api/runs/{run_id}/events` returns the full buffered selection in chronological order. Executable module traces include the graph revision, invocation ID and traversed edge.
- `ax4lab restart` checks the checkout Python environment before stopping the server. An accepted restart runs the existing stop and start sequence. Restoring a supported equipment checkpoint and resuming execution are separate operator actions.
- Opening Live GUI does not automatically load local models. Operators must use the main dashboard Loading buttons or `ax4lab model load <endpoint-id>` for configured management targets, or start external servers on their hosts, before sending model-backed chat/workflow requests.
- Server startup, Live GUI open, backend switching, and planning bootstrap are side-effect free with respect to Kubernetes vLLM scale-up.
- Agent tabs and report descriptors are backend-manifest first. On startup `web/static/planning.js` calls `/api/runtime/agent-manifests`, merges graph/module/UI descriptor data into `LIVE_AGENTS`, and uses `DEFAULT_LIVE_AGENTS` only as a fallback if the manifest request fails.
- Module-local `graphs/modules/<module_id>/ui.yaml` files control presentation-only fields such as short label, icon path, report title, descriptor cards, and report section selectors. They do not change handlers, graph routing, tool allowlists, or live execution authority.
- `graphs/modules/design/ui.yaml`, `graphs/modules/equipment/ui.yaml`, and `graphs/modules/guardian/ui.yaml` remain checked-in descriptor examples, but the built-in Design/Lab Equipment/Guardian report surfaces use their allowlisted reference renderers first so their established dashboard layout is not displaced by descriptor preview cards. Draft/custom/generic modules render `ui.yaml` descriptor cards and report sections directly in Live GUI preview. Modules without `ui.yaml` continue to use the generic Live GUI renderer.
- The manifest response is a dictionary payload with `agents[]`, not a bare array. The frontend reads `agents[]` and normalizes each entry into `LIVE_AGENTS`.
- Live GUI chat policy is manifest-driven. `ui.chat.mode` or `runtime_contract.chat_policy.mode` can use `persistent`/`always`/`required` for a visible chat panel, `open_on_demand`/`on_demand`/`collapsible` for report-first agents with a Chat button, and `disabled`/`none`/`off` to suppress chat actions. When no policy is declared, the frontend keeps the old fallback of persistent chat for `objective` and `orchestrator`, and open-on-demand for other agents.
- Generic `ui.yaml` descriptors control presentation only: cards, report sections, charts, layout and safe actions. They cannot grant tool or device authority.
  - Selectors read `report`, `state`, `spec`, `metadata` and `runtime`.
  - The backend reports support, rendering, navigation and handoff status; the frontend applies a second safe-rendering filter.
  - Only registered FastAPI GET `/api/*` actions with `kind=api` and `read_only=true` can run from a card.
  - POST, confirmation-required and non-read-only actions require a safe workspace handoff. Unsupported and physical-device actions remain blocked.
  - See [Module Management](#module-management) below for descriptor types and normalized fields.
- `ui.renderer` / custom renderer manifest ids are active only as a bounded presentation profile. `/api/modules/{module_id}/ui` normalizes `renderer.dashboard`, `renderer.report`, and `renderer.fallback` against the built-in allowlist (`descriptor`, `generic`, and the `<agent>_reference` profiles). `/api/runtime/agent-manifests` exposes the normalized object with `supported`, `execution_scope=presentation_only`, and `blocked_reason`. `planning.js` ingests this field through `LIVE_RENDERER_PROFILES` and uses it to choose the agent-specific report detail renderer and dashboard card renderer, but it does not load arbitrary external renderer code. Use `cards[]`, `report_sections[]`, descriptor charts, workspace handoff actions, and the allowlisted renderer profiles for current module-local presentation.
- **ORC history** is server-backed. `MainController` appends entries to `runs/<active_run_id>/live_planning_transcript.jsonl` and exposes older messages through `/api/planning/messages?before=<index>&limit=<n>`. This transcript does not restore Chat or System drafts.
- Live GUI message payloads are compacted before storage and SSE delivery. The compact form preserves operator-facing fields such as `experiment_spec`, `specimen`, `selected_printer`, `device_screen`, `preprint_gate`, `readiness_levels`, `operator_actions`, `analysis`, `bo_result`, and `module_runtime`; raw geometry/report internals are intentionally omitted.
- Live GUI orchestrator calls retry once internally before surfacing a chat failure, because configured local servers may JIT kernels on the first real generation after readiness. Current code does not auto-load their deployments when the page opens.
- `실험 수행` must not fabricate missing design values. If required values are missing, the chat must show current confirmed values, missing values, and one concrete example input.
- Required values before Design Agent handoff are experiment objective/metric, material, specimen size, and geometry/domain.

Experimental Setup is the canonical planning-session projection, not a second
run-start control. `Edit in Chat` only selects the same block/revision context.
Explicit confirmation schedules values for the next new run; that run's
admission validates the complete captured set, combines same-owner settings,
and completes owner readback before the affected path. A held admission does
not enter runtime/model review/LHS/Design. See the
[Orchestrator Agent Reference](../../system/agents/orchestrator_agent.md) for the limited
writable topics and recovery rules.

- Material and print defaults may come from the operator-controlled 3D Printer workspace profile when not stated in chat. This counts as a confirmed GUI default, not an LLM-fabricated value.
- Validated print defaults are shown/used when the operator does not override them. The active printer profile decides which bridge/profile values are authoritative: default is Bambu Lab X2D.
- 3D Printer workspace route:
  - Main dashboard launcher: `3D Printer` / `Workspace`
  - Route: `/printer`
  - The launcher opens the selected printer's workspace.
  - BambuLab X2D bridge architecture and operating contract are documented in `docs/hardware/bambulab_x2d_device_bridge_runtime_guideline.md`.
  - The current Main template uses a launcher, not an embedded printer-health card. The compatibility status handler in `app.js` returns without fetching when those old card elements are absent. Use `/printer` for status checks; its Test Status button is the virtual/status-only check.
  - API surface: `/api/printer/fleet`, `/api/printer/profile`, `/api/printer/status`, `/api/printer/video-status`, `/api/printer/video-stream.mjpeg`, `/api/printer/connection`, `/api/printer/upload-path-probe`, `/api/printer/bambu-slice-artifact`, `/api/printer/http-artifact-route`, `/api/printer/bambu-prestart-check`, `/api/printer/start-command-draft`, `/api/printer/start-gate`, `/api/printer/start-publish`, `/api/printer/spc-readiness`, `/api/printer/autoejection-status`, `/api/printer/autoejection-config`, `/api/printer/autoejection-test`, `/api/printer/bambu-autoejection-patch`, `/api/printer/bambu-autoejection-sweep-test`, `/api/printer/bed-clear`, `/api/printer/bambu-autoejection-proof-template`, and `/api/printer/bambu-autoejection-completion-audit`.
  - `/api/printer/status?mode=live` may reuse a short MQTT snapshot cache so GUI refreshes do not create a new MQTT client and `pushall` request on every poll. `/api/printer/start-publish` post-publish observation must bypass that cache with a fresh bridge observation.
  - Fleet memory: `memory/printer_fleet.json`.
  - Profile memory: `memory/printer_profile.json`.
  - Connection memory remains profile-specific: Bambu uses `memory/bambu_connection.json`.
  - `Printer Fleet Selection` is the first device-selection layer. `bambulab_x2d_lab_01` is the default active profile. Select an ID, not a model name.
  - All printer status/profile/start-readiness APIs consume the active fleet profile unless a request explicitly provides `printer_profile_id`. This keeps GUI, CUI, and agent tool calls aligned.
  - The Main launcher subtitle is `Workspace`. Brand/model and telemetry belong to the selected printer's workspace/report, not to a fixed brand-specific Main card.
  - Live GUI Specimen Making report is a read-only job monitor for `specimen_agent_report.v1`. It renders `Build Intent`, `Printer Telemetry`, `Readiness Gate`, `Slice Profile`, `Thermal / Material`, `Transfer Queue`, a wide central `Live Job Monitor`, `Layer Preview`, `Camera Evidence`, `Post-Print Automation`, `G-code Validation`, and `Handoff / Artifacts`. The central `Live Job Monitor` must be the only full-width focus card and must use backend values from `build_queue`, `printer_status`, `estimated_print_time`, `layer_preview`, `handoff_status`, and `artifact_ledger`; it must not invent progress, camera, or layer values when the backend has not reported them.
  - The frontend must keep the last `/api/printer/fleet` printer list while rendering later status/SPC responses. `/api/printer/status` and `/api/printer/spc-readiness` may omit `available_printers`, so the UI must not replace the printer fleet selectable list with `No selectable printer profiles reported`.
  - The profile stores print defaults only: material, printer model/profile, slicer profile hint, nozzle diameter, layer height, first-layer controls, PLA bed-temperature controls, test specimen size, storage, max print time, overwrite, and live start-after-upload preference.
- The 3D Printer workspace connection panel edits the active profile connection. For Bambu it stores host, serial, username, masked LAN access code state, LAN-mode confirmation, and Developer-mode confirmation. Blank secret fields preserve the existing saved secret.
- The Bambu connection panel also renders a `Connection Confirmation` evidence board. It is read-only and derived from the saved connection plus the latest `/api/printer/status?mode=live` or `/api/printer/spc-readiness` response. It maps `BAMBU_LAN_MODE_NOT_CONFIRMED`, `BAMBU_DEVELOPER_MODE_NOT_CONFIRMED`, `BAMBU_FTPS_WRITE_FAILED`, `BAMBU_STORAGE_TRANSFER_PATH_NOT_VERIFIED`, and `BAMBU_HTTP_ARTIFACT_ROUTE_ACTIVE` into visible operator actions. The board must not infer upload readiness from form checkboxes alone.
  - The profile never stores printer secrets. Connection secrets live only in the active connection memory file; GUI/API responses never return password, API key, or LAN access code values and only report masked `*_set` flags.
  - For Bambu, `/api/printer/profile` returns non-actuating defaults. It must expose the active Bambu slicer resolver result but must not mark upload/start ready before live status or SPC evidence. Initial profile `live_gates.allow_upload` and `allow_start_print` are therefore false for Bambu.
  - Bambu Studio CLI resolution order is `BAMBU_STUDIO_EXECUTABLE` env var, configured wrapper path, then `PATH` entries such as `bambu-studio`. The GUI should display `resolved_executable_path`, `available`, and `source` so missing wrapper paths do not hide an installed Bambu Studio binary.
  - `Slice Bambu Artifact` calls `/api/printer/bambu-slice-artifact` with a real local `.stl` or `.3mf` path from the `Bambu Source STL / 3MF Path` field. The backend runs Bambu Studio CLI with `--slice 0 --arrange 1 --ensure-on-bed --outputdir ... --export-3mf <basename>.gcode.3mf --debug 2`, records size/hash/stdout/stderr tails, and writes the resulting `.gcode`, `.3mf`, or `.gcode.3mf` path back into `Bambu Sliced Artifact Path`. `--export-3mf` must be a basename inside the output directory; passing an absolute path can make Bambu Studio concatenate the output directory twice. This operation never uploads to the printer and never publishes MQTT start.
  - Unless the request explicitly supplies `load_settings`, the backend preserves the Bambu Studio default machine/process/filament presets and does not auto-inject `--load-settings` or `--load-filaments`. Purge, cleaning, and filament start/end defaults stay enabled. The backend only post-processes the sliced `.gcode`/`.gcode.3mf` artifact to remove the front build-plate test/intro/nozzle-load line block and refreshes the plate G-code md5 sidecar when present.
  - `Pre-start Check` calls `/api/printer/bambu-prestart-check`. It runs the same real backend path in sequence: camera/video status, Bambu Studio slicing if a source STL/3MF is present, native autoejection patch when enabled, HTTP artifact route export and fetch proof, guarded start gate, SPC readiness, and bed-clear evidence. It returns stage cards under `Bambu Pre-start Checklist` and always keeps `will_publish=false` / `published=false`; it is an output-before-start validation surface, not a print-start button.
  - `Pre-start Check` also returns the Bambu camera evidence in its own response as `video_status` plus `device_screen.camera_panel`. Camera/video refresh is a parallel plane and must never clear already loaded MQTT/status/material cards if the video probe fails.
  - Live write gates (`allow_upload`, `allow_start_print`) are read from `configs/devices.yaml`; the GUI displays them so the operator sees what the runtime will actually permit.
  - Skirt/brim/raft generation is controlled by the 3D Printer workspace profile field `skirt_enabled`; default is off, check the effective process preset before slicing.
  - TPMS cap skins are controlled independently by `bottom_cap_enabled`, `top_cap_enabled`, and `skin_thickness_mm`; default is bottom-only with `skin_thickness_mm=0.8`. `top_bottom_cap` remains a compatibility field equal to either cap being enabled. `require_flat_compression_faces` is true only when both caps are enabled.
  - Bambu printer-side start calibration is controlled by the 3D Printer workspace profile checkboxes `bed_leveling_enabled` and `flow_calibration_enabled` (both default on, matching Bambu Studio). They become `bed_leveling` and `flow_cali` in the MQTT `project_file` command for Live GUI `실제 시험 수행` and Live GUI `테스트 모드, 실제 출력`. The `설치 프린터` ejection-only project file and the standalone autoejection publish always send both as false because they extrude nothing.
  - When `allow_ejection=true`, the same ejection request is applied to Main GUI test mode, normal Live GUI mode, and Live GUI `테스트 모드`.
- In normal Live GUI mode, `실험 수행` enters the configured LangGraph route at Design Agent, reaches Specimen Making Agent for the selected printer bridge, and then continues through the active graph tail. The current default printer profile is Bambu Lab X2D through `PrinterDeviceBridgeManager`.
- The 3D Printer workspace exposes the Bambu bridge readiness surface through `/api/printer/spc-readiness`. This aggregates live `printer.prepare`, Bambu device screen, preprint gate, start gate, and autoejection gate into `ready_for_live_print` and `autonomous_cycle_ready` flags for Specimen Making handoff. It does not publish MQTT start commands.
- The SPC readiness panel renders backend-provided `operator_summary`, `readiness_levels`, `next_actions`, `evidence`, and gate `sections`. The frontend must not invent readiness, estimated action state, or fake camera/transfer status; action cards and level cards are derived from real blocker codes, gate checks, and operator actions returned by the backend.
- Running SPC Readiness refreshes the same `Connection Confirmation` board so the operator can see exactly which saved connection field or transfer route is blocking the current Bambu handoff.
- SPC Readiness also refreshes the top Bambu Device Screen from the same backend `device_screen` payload. This prevents stale virtual/test evidence from remaining after a live readiness check.
- For Bambu Lab, native autoejection status is shown as G-code patch/validation evidence first: patched artifact path, validator blockers, internal plate path, and bed-clear gate. If the backend also returns `autoejection_handoff`, the SPC Readiness next-action area may render it as a recovery/downstream-transfer card only. That card is evidence display only; it must not start robot motion.
- `readiness_levels` separate connection, sliced-artifact transfer, owner-managed publish defaults, MQTT publish command, and autoejection loop readiness. `technical_ready_for_start=true` means the printer/transfer/start-command technical gates are clear; actual publish still depends on backend start-gate evidence, camera/bed-clear evidence, safe printer state, and post-publish observation.
  - **Check versus start:** `Start Gate Check` calls `/api/printer/start-gate` without publishing. `Publish Start` needs a successful `Pre-start Check` or `Start Gate Check` for the current printer, artifact and material, and no known bed-clear block. After browser confirmation, `/api/printer/start-publish` rechecks the gates.
  - **Defaults:** `web/static/printer.js::readStartGateOptions()` sends `operator_confirmed=true`, `guardian_approved=true`, `dry_run=false`, true ejection-path fields and `release_surface_profile=operator-admin-managed`. The backend still checks the request, `project_file` draft, preprint gate, `can_start_print`, camera evidence for `.autoeject.*` and bed-clear state.
  - **Artifact:** Bambu `project_file` accepts plate-sliced `.gcode.3mf`, not plain `.gcode`. The backend verifies `Metadata/plate_<id>.gcode` before FTPS upload or HTTP export. A missing or mismatched plate path blocks readiness with `BAMBU_PROJECT_FILE_PARAM_MISMATCH`.
  - **Confirmation:** after publish, a fresh bridge observation supplies `post_publish_observation`, `post_publish_status` and `post_publish_failure_code`. An acknowledgement with `IDLE`/not-started reports `BAMBU_PROJECT_FILE_ACCEPTED_BUT_NOT_STARTED`, not print success.
- The 3D Printer workspace does not expose manual operator/Guardian/dry-run checkbox controls. The workstation owner/operator manages physical clearance at the printer, while the backend remains the safety boundary for printer state, artifact validity, camera evidence, bed-clear evidence, and post-publish status.
- The 3DP Bambu Device Screen consumes backend `device_screen` panels, not ad-hoc frontend guesses:
  - `progress_panel`: print state, job name, progress, prepare percent, layer, remaining time source.
  - `camera_panel`: MQTT-reported live preview metadata plus explicit Bambu LAN video probe/proxy state. `Video Status` calls `/api/printer/video-status`, probes RTSPS `:322` before JPEG `:6000`, and shows blockers such as `BAMBU_VIDEO_PORT_UNREACHABLE` or `BAMBU_VIDEO_PROXY_FFMPEG_MISSING`. If `ffmpeg` is installed and the port is reachable, `/api/printer/video-stream.mjpeg` exposes a browser MJPEG proxy and `/api/printer/video-frame.jpg` exposes a single-frame preview without echoing the LAN access code.
  - `control_panel`: upload/start gate visibility, speed/queue, Guardian requirement, motion disabled state.
  - `material_panel`: AMS/material slot summary from the latest Bambu report.
  - `evidence_cards`: MQTT, transfer, video, and safe-state evidence used by the operator-facing screen.
  These panels are derived from actual Bambu MQTT/FTPS/upload/start-gate evidence. If live video or material data is absent, the GUI must show that absence instead of rendering fake camera or filament state.
- The printer runtime card must show storage readiness plus upload/start status. For Bambu, FTPS write readiness, HTTP artifact route readiness, start-command draft, owner-managed publish defaults, camera/bed-clear evidence, and autoejection evidence are separate gates.
- Bambu GUI evidence is grouped as five planes: `artifact`, `validation`, `transport`, `runtime`, and `bed-clear`. Buttons may update one plane without clearing the others; for example `Video Status` updates camera/runtime evidence but must not erase MQTT/progress/material status, and `Validate G-code Preview` updates validation evidence without creating publish intent.
- The 3D Printer workspace may briefly render print-profile policy defaults before the live bridge probe finishes. That text must be labelled `policy ...`. Once `/api/printer/status?mode=live` or `/api/printer/spc-readiness` returns, the same gate summary must switch to `actual ...` and use backend `device_screen.actions`, not profile policy defaults.
- Bambu FTPS is not upload-ready just because login/list works. The bridge first attempts marker write/delete at root, then probes candidate directories by changing directory and writing a marker basename. If no writable path is found, transfer remains `read_only` with blockers such as `BAMBU_FTPS_WRITE_FAILED` or `BAMBU_STORAGE_TRANSFER_PATH_NOT_VERIFIED`.
- Bambu HTTP artifact readiness is a first-class transfer route only when `/api/printer/http-artifact-route` returns a printer-reachable `http://` or `https://` artifact URL and its `server_fetch_probe.ok=true` with matching sha256. A plain remote path such as `cache/specimen.gcode.3mf` must not be treated as an HTTP route and must not bypass FTPS write verification. If the fetch probe fails, the GUI must keep Upload blocked and must not pass that URL into SPC readiness as verified transfer evidence.
- To start a Bambu print:
  1. Select the active Bambu profile and save/confirm its connection.
  2. Enter a source STL/3MF and select `Pre-start Check`.
  3. Inspect the stage cards and generated artifact URL/hash.
  4. Select `Publish Start` and confirm in the browser.

  `Slice Bambu Artifact`, `Prepare HTTP Artifact` and `Start Gate Check` remain available for step-by-step diagnosis. GUI defaults do not bypass artifact, camera, bed-clear, safe-state or post-publish requirements.
- For Bambu HTTP artifact transfer the configured listener must be reachable. Check the effective host selected by `AX4LAB_HOST` or the checkout’s `server.host`. The artifact URL must use that reachable address. The client-only `AX4LAB_URL` setting does not change the listener.
- `http_artifact_ready_not_started` means the sliced artifact URL and guarded MQTT `project_file` draft are prepared. In this state `technical_ready_for_start` and `device_screen.actions.can_start_print` may be true because the technical transfer/start-command gate is clear, but `Publish Start` still requires safe printer state, camera/bed-clear evidence when relevant, owner-managed publish defaults, and backend start gate success before any MQTT command is sent.
- For `.autoeject.*` artifacts, `Publish Start` also requires the Bambu camera gate to report an available frame URL. If the video probe cannot produce camera evidence, the backend adds `BAMBU_AUTOEJECTION_CAMERA_FRAME_REQUIRED` and no MQTT command is sent.
- For `.autoeject.*` artifacts, the workstation owner/operator manages front path, ramp/bin, toolhead cover, release surface, and supervision directly at the printer. GUI requests send the publish-capable defaults (`operator_confirmed=true`, `guardian_approved=true`, `dry_run=false`, `operator_managed=true`); the backend does not use `BAMBU_AUTOEJECTION_*_NOT_CONFIRMED` checklist gates.
- When a guarded `.autoeject.*` publish succeeds, the backend immediately stores `bed_clear_required=true`, `bed_clear_verified=false`, and camera evidence as `camera_snapshot_path`. The preferred evidence is a saved local JPEG under `artifacts/bambu_camera_evidence/`; if frame capture is unavailable, the backend falls back to the current preview URL and still keeps the next-cycle blocker active.
- Bambu autoejection evidence is configured through `/api/printer/autoejection-config` and stored locally in `memory/bambu_autoejection.json`. The Bambu native actual-print path is `bambu_gcode_patch`: source sliced artifact -> `.autoeject.gcode.3mf` artifact -> validator evidence -> transfer/start gate -> bed-clear gate. The Live GUI must not mark the autonomous loop ready from the print-profile checkbox alone.
- Design/Specimen reports expose `bambu_autoejection_readiness` separately from generic FDM printability. The GUI should treat it as design-side context: ejection contact edge, projected bed contact area/ratio, minimum pushable height, pushable edge height, object height, and skirt/brim/raft policy. It does not authorize motion by itself; it explains whether the later patcher/validator blockers are caused by geometry or printer state.
- Bambu native autoejection follows the Looprint/Factorian-style parameter model but uses AX4LAB-generated deterministic tails, not copied external G-code. The operator-visible fields are `push_direction`, `z_push_offset_mm`, `push_lane_offset_mm`, `push_speed_mm_min`, `enable_full_bed_sweep`, `sweep_z_mm`, and `sweep_speed_mm_min`. Defaults are conservative test values and can be reduced or blocked by validator based on object bounds and printer profile. The same safety caps are enforced at both API and local memory/config layers: `z_push_offset_mm<=200`, `push_lane_offset_mm<=120`, `push_speed_mm_min<=12000`, `sweep_z_mm<=50`, and `sweep_speed_mm_min<=12000`.
- Bambu autoejection is not a Manipulation Agent provider handoff in the primary path. Manipulation Agent remains available only for failed-ejection recovery or downstream specimen transfer after the printer-side bed-clear gate has made the state explicit.
- `/api/printer/autoejection-status`, `/api/printer/autoejection-config`, `/api/printer/autoejection-test`, `/api/printer/bambu-autoejection-patch`, `/api/printer/bambu-autoejection-sweep-test`, `/api/printer/bed-clear`, `/api/printer/spc-readiness`, and `/api/printer/bambu-prestart-check` expose native patch readiness, validator blockers, artifact paths, internal plate path, and bed-clear evidence. If the backend also returns a manipulation handoff payload, the GUI renders it as recovery/downstream-transfer evidence only.
- The 3D Printer workspace may offer `Fill Native G-code Defaults` for the Bambu autoejection fields, but this button only fills local form values. It must not write `memory/bambu_autoejection.json`, mark the gate ready, or run motion until the operator explicitly clicks `Save Autoejection Config`.
- The 3D Printer workspace offers `Validate G-code Preview`, `Generate Ejection Test Artifact`, `Generate Sweep Test Artifact`, and `Generate Patched Artifact`. The preview calls the patch API with `validate_only=true`, returning the would-be tail, object bounds, and blockers without writing `.autoeject.*` artifacts, sidecar manifests, or run workspace manifests. The three Generate controls create local artifacts without publishing a Bambu print. Left/center/right are choices in the direction selector, not separate validation or live-ejection buttons.
- The Bambu autoejection panel includes a collapsed `Validation Evidence` area. It summarizes only audit fields such as schema marker, source plate path, plate id, loop index, validation state, blockers, object bounds, sweep path parameters, patched artifact path, and manifest path. It must not render full plate G-code or raw ejection-tail G-code into the browser.
- `Generate Ejection Test Artifact` sends the selected direction to `/api/printer/autoejection-test` with `mode=test` and `start_immediately=false`; for Bambu it returns an artifact with `motion_started=false`. The API remains live-capable: an explicit live request with immediate start and successful live gates starts the `.autoeject.gcode.3mf` through the normal upload/start `project_file` path, not direct MQTT `gcode_line`.
- The verified Bambu standalone path is recorded in `memory/bambu_autoejection.json.runtime_paths` as a project-file artifact path. `home_after_standalone=false` is intentional: the autoejection tail does not perform full `G28` homing, and an unexpected `G28` inside the generated tail is a blocker.
- The Bambu autoejection evidence must preserve the execution boundary: `source_artifact_path`, `patched_artifact_path`, `internal_plate_path`, `validation.ok`, `validation.blockers`, `bed_clear_required`, `bed_clear_verified`, `requires_guardian_approval=true`, and `requires_operator_confirmation=true`. The 3D Printer workspace status line and Live GUI Specimen runtime report must show these fields so operators do not mistake artifact generation for physical ejection.
- After `Video Status` or `Pre-start Check` refreshes the Bambu camera panel, `Mark Bed Clear` must submit the latest preview/evidence reference as `camera_snapshot_path` in `/api/printer/bed-clear`. This keeps the operator bed-clear decision tied to visible camera evidence instead of a bare checkbox state.
- When the latest bed-clear evidence has `BAMBU_POST_EJECT_BED_NOT_CLEAR`, the 3D Printer workspace disables the `Publish Start` button in addition to relying on backend `/api/printer/start-gate` and `/api/printer/start-publish` blockers. `Mark Bed Clear` re-enables the button only after the bed-clear payload has no blocker.
- Every Bambu patch/test artifact records a sidecar `.manifest.json` next to the generated artifact. When the patch API or pre-start check has a `run_id`, the backend also writes `runs/<run_id>/workspace/printer/bambu_autoejection_manifest.json` as the stable run workspace manifest. For `.gcode.3mf`, patched plate G-code must keep hash metadata consistent by updating an existing `Metadata/plate_#.gcode.md5` or adding it when missing. The GUI/API may summarize the manifest fields, but it must preserve source/patched sha256, internal plate path, `plate_id`, `loop_index`, object bounds, cooldown-wait validation, validation blockers, and `will_publish=false` / `start_enabled=false` until the guarded publish route is explicitly used.
- The 3D Printer workspace print profile includes `first_layer_height_mm`, `slow_first_layer_enabled`, `first_layer_speed_mm_s`, `bed_temperature_c`, and `first_layer_bed_temperature_c`; defaults are 0.2 mm first-layer height, slow first layer enabled at 10 mm/s, and 60 C bed targets for PLA adhesion.
- The 3D Printer workspace's `Test Specimen Defaults` section retains the active test-mode fallback inputs: specimen X/Y/Z dimensions (`test_specimen_size_mm`) and fallback cell size (`test_unit_cell_size_mm`) in `memory/printer_profile.json`. They supply missing `specimen_size_mm`, `max_specimen_size_mm`, and `cell_size_mm` values, including Physical Print test routes; explicit contract values take precedence. The single fallback cell size does not pin LHS/BO candidates or configure their search range. Current test-mode search defaults are cell size 5–10 mm and wall thickness 0.6–1.2 mm. Save through `Save Print Defaults`; existing runs are not mutated.
- In Live GUI `테스트 모드`, the generated test spec uses FDM-printable gyroid TPMS with the 3D Printer workspace saved test unit-cell size, defaulting to `cell_size_mm=10.0`, starts with physical printing off, and routes to Specimen Making Agent's printer-path selection: virtual bridge, Installed Printer scoped execution (including the authorized ejection-only path; not universally read-only), or explicit Physical Print.
- One-shot Live GUI commands `테스트 모드, 가상 브릿지`, `테스트 모드, 설치 프린터`, and `테스트 모드, 실제 출력` set the printer path during orchestration and continue without the separate path prompt.
- `테스트 모드, 실제 출력` must not keep the browser fetch open through the selected printer's potentially long slicing, transfer, and start steps; it schedules the Physical Print workflow in the background and updates the chat via planning events/session refresh.
- Physical TPMS gyroid output uses the operator/profile-controlled cap setting. The default profile generates a 0.8 mm bottom cap for bed adhesion and leaves the top cap off to avoid unsupported FDM sag; the operator may enable the top cap only when a flat upper compression face is required.
- Main GUI `test` defaults do not by themselves authorize physical printing; the resolved device profile and explicit printer-path selection determine effects. Only an all-virtual profile guarantees simulated equipment I/O. Main GUI `live` opens the Live GUI so the operator can provide values and trigger actual printing from the chat.
- The current workspace exposes validation and artifact generation, not standalone left/center/right live-ejection buttons. The guarded standalone API remains available and does not print a specimen body: Bambu generates a standalone `.autoeject.gcode.3mf` and may start it through `project_file` only when the explicit live request passes its gates. Removing the GUI buttons does not make that API artifact-only or non-actuating.
- Direct 3D Printer workspace autoejection results must be mirrored into the active Live GUI session as a `printer_ai`/`SpecimenMakingAgent` message, not only written to the `/printer` log. The mirrored specimen payload must preserve `selected_printer`, `autoejection`, `autoejection_handoff`, `ejection_result`, `motion_started`, `published`, `failure_code`, artifact path, and `step_trace`. Live GUI runtime event sources must merge run-scoped events with `/api/events/recent` so standalone workspace events remain visible in the device strip/timeline even when a run is active.
- While Live GUI is open, the Live GUI 3D Printer card polls `GET /api/printer/status?mode=live&emit=1` on the existing bounded refresh interval and refreshes device screen/progress/material/connection fields. These monitor updates emit `workspace_monitor_snapshot` events for Live GUI device-strip status, but must not append chat transcript messages or register artifact files. `/printer` remains the dedicated manual workspace for operator actions and detailed logs, not the owner of Live GUI heartbeat polling.
- The 3D Printer workspace includes a `Physical Proof Package` subsection for Bambu native autoejection. `Build Fail-Closed Proof Template` writes a proof JSON scaffold through `/api/printer/bambu-autoejection-proof-template`; `Run Completion Audit` reads a selected or latest package through `/api/printer/bambu-autoejection-completion-audit`. Both actions are non-actuating and must not upload, publish MQTT, capture new camera frames, or move printer axes. A proof template success message only means the audit file exists; physical success requires the completion audit to verify file-backed camera evidence, patch manifest, post-publish observation, bed-clear evidence, and next-job gate evidence.
- Design Agent messages render preview images and experiment-spec links only; direct STL links and browser STL viewer canvases are disabled for Design Agent cards to avoid heavy WebGL/DOM state in Live GUI refreshes.
- Specimen Making Agent messages must focus on manufacturing runtime state, not STL preview duplication.
- Specimen Making Agent runtime cards show:
  - selected slicer/artifact profile, material, layer/nozzle, bed, cap-skin, and first-layer settings
  - input model path and output G-code path
  - resolved slicer command template
  - selected printer profile/provider and bridge transport state
  - Bambu `device_screen.connection`, `device_screen.actions`, `preprint_gate`, `readiness_levels`, `operator_actions`, and `autoejection` when Bambu is active
  - upload/start HTTP result when physical live mode is used
  - print/ejection gate result
  - `printer.prepare` step trace
- Live GUI Specimen report compacting must preserve the Bambu/SPC runtime contract from `printer.prepare`: `selected_printer`, `device_screen`, `preprint_gate`, `readiness_levels`, `operator_actions`, and `autoejection`. The frontend renders these as `Printer Bridge / SPC Readiness`; it must not label the generic card as vendor-specific.
- `printer.prepare` may stream per-step events into the same chat while the tool is running.

UTM ROS System workspace:
- Main dashboard launcher: `Vision` / `Workspace`, opening `/device-bridge/vision-utm`.
- Purpose: expose cloned UTM ROS vision runtime state without replacing the Windows/PyAutoGUI UTM control path.
- Buttons: `Loading` calls `POST /api/equipment/utm-runtime/start`, `Probe` calls `POST /api/equipment/utm-runtime/probe` plus graph/frame refresh, and `Unloading` calls `POST /api/equipment/utm-runtime/stop`.
- Graph panel: reads `GET /api/equipment/utm-runtime/graph` and renders the UTM repo flow `usb_cam -> rectify_node -> green_dot_monitor -> yolov8`. The expected flow is derived from `~/external_repos/UTM` launch/script files; actual ROS nodes/topics are read from `ros2 node list`, `ros2 topic list`, and `ros2 node info`.
- Image panel: reads `GET /api/equipment/utm-runtime/frame`. If `/image_utm` or fallback image topics produce a frame, the GUI renders the JPEG data URL. If no frame exists, it shows `frame unavailable` with the ROS failure code instead of hiding the evidence.
- Camera runtime profile: use the configured BRIO settings described in the [UTM runtime reference](../../system/hardware/utm_ros_vision_runtime_bridge.md#verification-commands). `Loading` applies `v4l2-ctl --set-ctrl=exposure_dynamic_framerate=0` as a best-effort pre-start control and reports the result in `startup_camera_controls`.
- Live GUI device strip: renders a compact `UTM ROS Runtime · usb->rect->green->yolo` card with runtime, graph, topic, and frame state.
- Test mode: if ROS topic/camera evidence is absent, `vision.equipment_cross_check` continues through `virtual_utm_bridge` and leaves an explicit fallback trace. Live mode must not claim physical UTM completion from virtual evidence.

Windows PyAutoGUI Bridge GUI route:
- Main dashboard launcher: `Windows Automation` / `Workspace`
- Route: `/equipment/windows`
- Hardware workspace entry points, including Windows Bridge, live under Main GUI Device Workspaces, not Live GUI.
- **Profile & Worker:** enter a **Profile name**, then click **New Profile** or press Enter to save another UTM profile. Creating or selecting a profile reloads the lower panels for that instrument: connection, recordings, Skills, settings and execution evidence. New profiles do not inherit the original machine's coordinates, credentials or Skills.
- **Delete Profile:** confirm the displayed profile name to remove a custom profile from the list. Built-in and applied profiles are protected, and deletion is blocked during an active run or Equipment job. Saved settings and experiment evidence are retained.
- Pair and select the instrument's Worker under **Saved Workers**, then click **Apply** to make that profile/Worker combination the default for future execution. Apply does not start equipment and is unavailable while a run or equipment job is active. Browsing another profile does not change the applied selection.
- **Demonstration → Skill:** record at 15 FPS on Windows, import the recording, review the VLM's interpretation in the existing workflow editor, then compile, validate and deploy. See [demonstration authoring and visual recovery](equipment_demonstration.md) for review and recovery boundaries.
- The original UTM keeps its existing files. Additional profiles use separate files under `memory/equipment_profiles/<profile_id>/`; browser tabs are scoped by `profile_id` rather than sharing their current selection.
- The Workspace also exposes a manually controlled `local_development` target
  at `127.0.0.1:8767`. Start registers it as standby, Health verifies X11 and
  PyAutoGUI, Select saves it for the viewed profile, and Stop terminates only the
  AX4LAB-owned local process. It uses the same proxied console and Program Manager
  as Windows; `8766` remains reserved for Isaac Sim OMX mirror.

<a id="module-management"></a>

Module Management route:
- Main dashboard/runtime entry: `/module-management`
- API surface: `/api/modules`, `/api/modules/management-state`, `/api/modules/{module_id}`, `/api/modules/{module_id}/validate`, `/api/modules/{module_id}/dry-run`, `/api/modules/{module_id}/load`, `/api/modules/{module_id}/unload`, `/api/modules/{module_id}/ui`, `/api/modules/templates/{template_kind}`, and `/api/modules/{module_id}/register-generated`.
- `Create Draft Agent` calls `POST /api/modules/templates/agent` and creates an inactive preview module. The generated module has `status=draft`, `enabled=false`, `handler=runtime.step_complete`, `execution.capability=ui_only`, and `graph.attached=false`.
- Draft modules may appear in Live GUI manifest/card preview after manifest refresh, but their dry-run evidence is non-executable until the operator attaches the module to a graph, selects allowlisted handlers/tools, validates, dry-runs, and saves a version.
- `GET/PUT /api/modules/{module_id}/ui` edits only the presentation descriptor. Use it for card/report layout and labels; use `module.yaml` plus validation/dry-run for execution-affecting changes.
- `ui.yaml` supplies dashboard `cards` and selectable/exportable `report_sections` for draft, custom and generic modules. Built-in reference agents keep their own layout unless switched to the descriptor renderer. Selectors read `report`, `state`, `spec`, `metadata` and `runtime`; they do not change execution authority.
  - **Layout:** `span` uses supported dashboard spans; `density` accepts `normal|compact|dense|comfortable`; `priority` accepts `normal|low|high|critical`; `mobile_behavior` accepts `stack|compact|hide|scroll`. Normalized values are returned in `layout_intent` and mapped to bounded classes such as `density-compact`, `priority-high` and `mobile-stack`.
  - **Charts:** `mini_bar_chart` reads numeric selectors; `scatter_plot` reads `points[]`; `line_chart` reads `points[]` or `items[]`; `table` reads `columns[]` and `rows[]`; `heatmap` reads `cells[]`. Each maps to its matching `render_mode`.
  - **Chart groups:** `compound_chart`, `compound`, `chart_grid`, `dashboard_grid` and `panel_grid` normalize to `render_mode=compound_chart`. Each panel has a supported nested chart; the frontend uses a bounded one-, two- or three-column grid. Backend limits cap nesting.
  - **Actions:** descriptors support safe internal navigation, read-only GET calls and workspace handoffs. Status fields include `supported`, `render_mode`, `safe_navigation`, `live_card_runnable`, `execution_scope`, `handoff_required`, `handoff_workspace` and `blocked_reason`.
  - **GET calls:** a callable action requires `kind=api`, `method=GET`, `read_only=true` and an actual FastAPI GET route. It uses `execution_scope=read_only_api` and browser `fetch()`, without a physical action.
  - **Handoffs:** POST, confirmation-required and non-read-only API actions use `execution_scope=workspace_handoff` only if the route exists and a safe workspace is supplied or inferred. Navigation passes `descriptor_action`, `descriptor_endpoint` and `descriptor_method` as query context.
  - **Blocked actions:** unsupported actions and `kind=device|physical|hardware|actuator` do not execute here. Physical descriptors report `blocked_reason=physical_device_action_requires_bridge_workspace`; device work belongs to the owning workspace and Guardian/device gates.
  - **Renderers:** `ui.renderer.dashboard/report/fallback` selects allowlisted presentation profiles with `execution_scope=presentation_only`. It cannot load arbitrary renderer or plugin code.
- Module Designer creation (`POST /api/modules`) is different from draft template creation. It stores the original source, optionally transforms it with the active module-designer LLM route, writes `handler.py`, and marks the module as pending generated-adapter registration unless the handler already maps to an allowlisted runtime handler.
- `Register Generated` calls `POST /api/modules/{module_id}/register-generated`. The backend validates `handler.py`, switches the handler to `module.generated_adapter`, writes `generated_adapter_approved=true`, saves a version, and writes the active module config. This does not bypass graph validation: the module must still be attached to a graph node and the graph must validate/dry-run before live execution.
- Load/Unload buttons are workbench state controls. API responses include `runtime_effect.scope=management_workspace`, `changes_graph_config=false`, and `changes_runtime_execution=false`. The lifecycle card is deliberately there to prevent confusing a selected/loaded module in Module Management with an activated runtime node.
- The lifecycle card also renders `supervisor_policy_gate` when a module defines `supervisor_policy.required_outputs[]`. The backend compares those required outputs with `module.output_contracts[]` and list-valued `module.io_contract.output`; missing declarations add the `supervisor_policy_outputs` activation requirement and keep the module out of the `ready_for_live_activation` state until the contract is fixed.
- The current Module Configuration Workspace exposes typed controls for handler, LLM role/backend/model, timeout, retry, tool allowlist, prompt path/system/developer overrides, safety checkboxes, pre/internal step lists, and `supervisor_policy` required outputs, opinion/recommendation templates, response-required statuses, concern rules, and options. Advanced fields outside that typed surface can still be edited through the collapsed raw JSON panel and saved through the normal validate/dry-run/version path.
- If the selected module is already referenced by a graph node, Module Management graph-usage rows open Runtime IDE with `/ide?graph=<graph_id>&node=<node_id>`. If it is not referenced yet, the Runtime IDE button opens `/ide?module=<module_id>&action=attach`; Runtime IDE highlights that module in the Module Library and instructs the operator to drag it onto the main graph canvas, connect ports, validate, dry-run, and Save Version. This is an attach handoff only and does not auto-edit graph YAML.
- `/api/bridges` exposes the graph-backed device bridge registry for GUI/IDE discovery. It is not a fallback selector and does not execute devices by itself.
- Runtime IDE Infra includes a `Custom Bridge Action` descriptor editor. Saving calls `POST /api/bridges/{bridge_id}/actions`, updates `graphs/configs/atr_closed_loop.yaml` metadata through the backend, records a graph version, and refreshes the shared bridge registry. This is descriptor authoring only: POST, confirmation-required, non-read-only, or custom actions still render as workspace handoff and are not executed from the Live GUI bridge card.
- Live GUI's device strip reads `runtime_ide_contract.device_bridges` and shows each normalized bridge as a read-only card with workspace, health/preflight endpoint, `actions[]` summary, and evidence-contract count. Backend-standard actions (`open_workspace`, `health_check`, `preflight`) and Runtime IDE-authored custom actions share the same `actions[]` shape. The `open_workspace` action only opens the bridge workspace route in a new window. `health_check` and `preflight` can run from the card only when the manifest action is `read_only=true`, `method=GET`, and points at an `/api/` endpoint. POST, confirmation-required, non-read-only, or custom device actions are rendered as workspace handoff and still belong to bridge-specific workspaces/APIs plus Guardian/device gates.
- Current `/api/bridges` entries are graph metadata bridges only: Printer Fleet, LeRobot, Windows PyAutoGUI, Camera/UTM, and PLC safety. Bambu Lab X2D is exposed through the printer fleet layer (`/api/printer/fleet`) and `/api/printer/*` APIs, not through this registry.

BO Workspace GUI route:
- Main dashboard button: `Open BO Workspace`
- Route: `/bo`
- API surface: `/api/bo/config`, `/api/bo/benchmark`, and `/api/bo/run`.
- The workspace has a `Save Settings` control. Saved settings are persisted in `memory/bo_workspace_settings.json` and are reapplied when a new BO GUI window is opened.
- `Design Space` provides decimal Min/Max inputs for cell size and wall thickness (mm). These synchronize in both directions with the collapsed `Advanced · Parameter Space JSON` editor, preserving other JSON fields. Invalid JSON, empty/non-positive endpoints, and Min ≥ Max block submission; fix the input or use `Reset Defaults`. Saving, loading, and resetting keep both editors aligned.
- New automatic test-planning requests snapshot only the saved LHS initial-design count and the continuous cell-size / wall-thickness bounds. Explicit request or chat values take precedence. The agreed values enter the ordinary design contract and stay fixed for that run; saving the workspace again does not change a running test. This applies to virtual-bridge, Installed Printer, and Physical Print test paths. Real experiment planning still uses chat-agreed research inputs, not the workspace preset. Other saved BO settings (including mode and objective) are not imported into the test loop. An absent file retains the standard 8-point LHS and 5–10 mm / 0.6–1.2 mm ranges; `auto` resolves to 8, and invalid saved test inputs are reported before admission.
- Saved BO settings include mode, objective, strategy, numeric backend (`botorch` by default or explicit `lightweight_pool` comparison), Latin Hypercube initial-design size, acquisition function, optimizer restarts/raw samples/timeout, budget, seed, LLM preference audit controls, and parameter-space bounds. Legacy `botorch_optional` settings migrate to `botorch`.
- Benchmark and BO Agent actions remain virtual optimization controls only; the BO GUI does not directly start printer or robot hardware. `/api/bo/run` shows LHS initialization state or, after initialization, evidence intake, LLM reasoning audit, candidate ranking, and `next_design_request.v1` handoff.
- During acquisition, Live GUI BO Agent messages render surrogate/acquisition graphs in a collapsed state by default. During LHS initialization, the card instead shows deterministic sample progress and does not imply that a GP or acquisition function has selected the point.
- Live GUI Analysis Agent messages with `fem_artifacts` render the FEM/CAE contour card directly in the agent chat bubble and in report/artifact views. If a saved session or browser audit injects an existing transcript, the transcript hydrates immediately; only new live updates after the surface is initialized use the staged reveal queue.

Manipulation Bridge workspace (LeRobot compatibility)
- The device workspace uses the common header, status card and section navigation. On narrow screens, use the section selector to jump to a panel.
- The task editor keeps the dark Runtime IDE theme. Star a node in the library, resize the side panels or Shift-click nodes to copy, align or group compatible selections. Panel and library preferences are local to the browser.
- Open **Manipulation** and select **Tasks · Vision · Workcell** for service health, saved task bindings and receipt export.
- **Tasks / MTC** opens `/manipulation/tasks/`. **Next start mode** applies to the next console start. Check **Running now** for the current mode. **Open latest** opens the latest saved version of the selected task on the displayed target. **Copy binding** pins the displayed revision. Run export covers all tasks on that target.
- **Cameras**, **Grasp models** and **STL files** open their respective tools. In **Virtual Lab / Workcell**, review D555 results separately for the device position and bed height. A retained value is the last accepted value. A measurement timestamp describes the observation, which may have been rejected.
- The profile section shows both the selected and saved profiles. Live confirmation starts cleared and resets on a profile or mode change. Episode controls follow the active recording for the selected profile and mode. The stop action remains separately available.
- Review the checkpoint, instruction source and PLC Stop setting beside the policy action. **Restore task default** returns the current instruction to the preset. Use **Save task defaults** to persist it. Preview again after changing the inputs.
- Dataset Manage suggests an 80/20 split from the source episode count. A hyphen includes the final ID and a colon excludes it. Review overlaps, bounds and output location before applying. Select the second merge source explicitly. Training links open augmentation settings and provide a return path to training.
- Task and service operations use the HTTP endpoints declared by `GET /api/manipulation/capabilities`. Selecting a revision or copying its binding does not start a run.
- Use English for all interface text, including errors, empty states, default task names, node labels, tooltips and accessible names. Preserve user input, recorded evidence and stored task IDs. Use display translations for known legacy labels. Test a browser with an existing locale preference after changing the editor.
- Route: `/lerobot`
- API surface: `/api/lerobot/config`, `/api/lerobot/ports`, `/api/lerobot/ports/*`, `/api/lerobot/camera/test`, `/api/lerobot/mirror/*`, `/api/lerobot/teleoperate/*`, `/api/lerobot/record/*`, `/api/lerobot/train/*`, `/api/lerobot/rollout/*`, `/api/lerobot/manipulation-agent/*`, `/api/lerobot/dataset/inspect`, `/api/lerobot/sessions`.
- The route is a control/configuration workspace for ROBOTIS/LeRobot manipulation workflows.
- **Rebot profiles:** choose **Rebot B601 RS · Dual-arm Leader** or **Rebot B601 RS · Quest VR**. Both use the existing Teleoperation and Recording buttons, with the installed Rebot LeRobot environment instead of OMX wrappers. Policy inference, replay, training and OMX-specific camera/Isaac controls are not connected for these profiles and are hidden.
- **Rebot setup:** enter the Rebot environment's absolute Python executable and native robot/leader/camera JSON. Click **Save profile**, then **Validate Profile**. Settings are local to each profile in `memory/lerobot_device_ports.json`. Validation imports the installed plugins and parses their configuration without connecting hardware. `test` mode generates a command preview only; `live` starts the native CLI after confirmation. Control FPS and recording dataset/episode fields are taken from the existing GUI. Camera settings come from the native JSON.
- **Rebot recording controls:** Next, Retry and Finish send keys only to that recording subprocess. **Stop Record** requests native cleanup; it is not an emergency stop. `STOPPING` remains visible until the process exits, and success requires a cleanup marker. Hardware emergency controls remain necessary. Settings/parser checks and isolated lifecycle tests do not substitute for a supervised physical test.
- The dual-leader profile uses `bi_rebot_b601_follower` with RS/SocketCAN arm options and `bi_rebot_102_leader`. Quest uses `rebot_vr` / `quest3` from the actual VR workspace, not the deployment checkout. Quest action tickets are not a generic VLA policy interface. Existing OMX defaults and external Rebot sources are unchanged.
- Opening the route does not start robot motion. Actions require explicit button calls.
- Test mode shows deterministic fake sessions, fake ports, command previews, and step traces.
- Device setup follows the LeRobot unplug/reconnect port-identification pattern: save a baseline, disconnect or reconnect one target MotorBus, detect the changed port, and save it separately for follower and leader.
- Camera setup is key-based multi-camera setup. Default camera keys are `top` and `wrist`; the GUI exposes `+ Camera` for additional camera keys and a `-` control for removing non-default camera keys. Each camera key has its own baseline, detect/save, capture-test controls, and action status box.
- Live camera capture tests use the LeRobot conda environment's OpenCV backend when the main app virtualenv does not provide `cv2`.
- Saved follower/leader/camera ports are profile-scoped and persisted in `memory/lerobot_device_ports.json`; cameras are stored under `devices.cameras.<camera_key>`. New GUI windows reconstruct this state through `/api/lerobot/config`.
- Device saves prefer persistent Linux identity links. If the operator saves `/dev/ttyACM*`, `/dev/ttyUSB*`, `/dev/video*`, or a camera index in live mode, the bridge stores a matching `/dev/serial/by-id/*`, `/dev/v4l/by-id/*`, or `/dev/v4l/by-path/*` path when available, with `raw_port`, `device_id`, and `device_link` preserved.
- Live LeRobot execution resolves those saved identity links back to the current kernel node just before use, so teleoperation, recording, rollout, and camera capture tests survive `/dev/ttyACM*` or `/dev/video*` renumbering.
- Every action button group has a local status message box showing `RUNNING`, `OK`, or `ERROR` with the latest structured tool status. Live LeRobot subprocess failures also render the filtered `log_tail` directly inside the same action box, so Teleop startup errors appear under the Teleop controls.
- Live LeRobot session IDs include a timestamp, and subprocess logs are written to that unique session file instead of reusing `lr-teleoperate-000N.log` across server restarts. This prevents old failed logs from appearing in a later Stop/Status result.
- For the current ROBOTIS OMX setup, leader means Dynamixel motor IDs `1-6` and follower means IDs `11-16`; saved profile ports must preserve that role mapping.
- Isaac Sim mirror mode is exposed through `/api/lerobot/mirror/*`. `joint-mapping` and `state-probe` provide one-shot inspection; `receiver-health` checks the configured Isaac receiver `/health` endpoint; `receiver-verify` posts one bounded sample and confirms the receiver `/state` reports that sample as latest; `receiver-process/start`, `receiver-process/status`, and `receiver-process/stop` manage the local mirror receiver process for the configured endpoint; `loop/start`, `loop/status`, and `loop/stop` run a standalone continuous follower-state mirror session. The LeRobot GUI presents this as `3. Isaac Sim Link`, with operator-facing steps `Open Isaac Sim Mirror`, `Check Isaac Link`, `Send Test Pose`, and `Mirror during Teleop / Recording`; lower-level receiver/status/probe/standalone-loop controls are grouped under advanced diagnostics. `Open Isaac Sim Mirror` starts `~/IsaacSim/isaac-sim.sh` with `--ext-folder sim/robotis_omx/extensions --enable atr.omx.mirror`, opens the OMX table scene, starts the Isaac timeline from a delayed update callback, and applies queued samples on Kit update ticks. In `live` teleop/record, the mirror checkbox enables a pre-start receiver health gate and switches the LeRobot entrypoint to `scripts/lerobot_isaac_mirror_runtime_wrapper.py`; the wrapper publishes Isaac samples from the same LeRobot `send_action()` process instead of opening a second Dynamixel connection. Standalone `loop/start` still uses measured follower `Present_Position` through one persistent reader subprocess and writes JSONL evidence under `runs/isaac_mirror_sessions/`; live record-attached wrapper evidence writes under `<dataset_path>/sidecar/isaac_mirror/` and updates `<dataset_path>/meta/atr_pipeline.json` with the mirror session id/path and `sync_summary`. Receiver `/state.last_apply_result.stage_summary.physics_ready=true` means the active Isaac stage has the physics-lite scene contract: PhysicsScene, static workspace colliders, and the dynamic red specimen block. Details are in `docs/hardware/isaac_sim_robotis_omx_mirror_mode.md`.
- Live mode uses the selected profile gates from `configs/lerobot.yaml` and fails closed by default.
- The recorded ROBOTIS OMX workstation example used the terminal command shape (not a guarantee of current kernel device numbering): `python -m lerobot.teleoperate`, `robot.id=omx_follower_arm`, `teleop.id=omx_leader_arm`, no extra project calibration directory, follower resolved to `/dev/ttyACM0`, leader resolved to `/dev/ttyACM1`.
- Current ROBOTIS OMX live profile allows teleoperation, recording, training, and policy rollout when mode is `live`, the operator checks live confirmation, and the selected profile gate allows the workflow.
- Recording commands must include LeRobot's required `--dataset.single_task=<task>` argument. The GUI sends the Recording `Task Instruction` field as this value; the current default is `Pick up the cylinder`, with default repo `jin/record-test`.
- Recording uses the same saved follower, leader, and camera resolver as teleoperation. In the recorded workstation example, the live ROBOTIS OMX command resolved to follower `/dev/ttyACM0`, leader `/dev/ttyACM1`, top camera OpenCV index `2`, and wrist camera OpenCV index `0` when those device identities are connected.
- Camera capture is independent of the display checkbox. The display checkbox controls LeRobot visualization; saved cameras are still passed to recording so datasets contain camera observations.
- RealSense recording preserves two depth products. The normal LeRobot dataset keeps `observation.images.top_depth` and `observation.images.wrist_depth` as 8-bit 3-channel video features for policy compatibility. In live recording, the bridge also enables 16-bit raw depth sidecars at `sidecar/depth_raw/<camera_key>/frame_*.png` and writes `sidecar/depth_raw/transform_manifest.json`. The bridge passes `ATR_LEROBOT_RAW_DEPTH_DIR`, `ATR_LEROBOT_RAW_DEPTH_CAMERA_KEYS`, `ATR_LEROBOT_RAW_DEPTH_FORMAT=png16`, `ATR_LEROBOT_DEPTH_ALIGNED_TO=color`, and the configured metric scale / clip range to the LeRobot subprocess.
- Isaac Sim data augmentation is exposed through `/api/lerobot/augment/isaac` and the LeRobot GUI section `7. Isaac Sim Data Augmentation`. It reads `sidecar/isaac_rgbd/**/manifest.jsonl`, keeps the original dataset immutable, overwrites `<dataset_path>/sidecar/isaac_augmentation/latest`, writes `manifest.jsonl` plus `summary.json`, applies common RGB/depth image augmentations when rendered files exist, and emits camera-pose/render-domain metadata for Isaac re-rendering when source render metadata is available. The standard training data pipeline is LeRobot original frames plus 16-bit raw-depth sidecar overlay plus Isaac RGB-D original renders plus Isaac augmentation variants; each optional sidecar is auto-enabled when present and skipped when absent. The same standard pipeline is used for ACT, Pi0.5, X-VLA, and SmolVLA, with Pi0.5-family policies using the v3.0 converted local dataset copy.
- If the target local dataset already exists and the operator did not check `Resume dataset`, live recording does not silently resume it. The bridge records into a fresh suffixed dataset path, shows `existing dataset detected; recording to fresh dataset ...` in the action trace, and returns the effective dataset repo/path so the GUI can update the Dataset Repo ID field. This avoids timestamp-sync failures from partial/corrupt prior runs while preserving the old dataset.
- Live recording controls send the actual LeRobot keyboard events instead of only changing GUI state: `Save / Next` sends Right Arrow, `Retry Current` sends Left Arrow, and `Finish Gracefully` sends Esc. `Force Stop` performs emergency cleanup of tracked and stale LeRobot live process groups tied to this checkout.
- Recording controls must target the active `record` session first. If older stopped record sessions exist in the session list, the GUI and backend must not send `Save / Next`, `Retry Current`, or `Finish Gracefully` to the stopped session ID.
- Recording controls must not send extra Right/Left Arrow events while LeRobot is saving parquet/video after reset. During that phase the operator should wait for the next `Recording episode` or `Reset the environment` log line; otherwise LeRobot can start the next episode with zero frames.
- The LeRobot runtime is expected in conda env `lerobot`; `configs/lerobot.yaml` should keep `conda_executable: conda` unless a machine requires an absolute conda path.
- Live subprocess execution uses `conda run --no-capture-output -n lerobot ...` plus unbuffered Python output so Teleop/Recording logs stream into the GUI status box while the process is active.
- Dataset workflow is local-first. Default dataset root is `~/.cache/huggingface/lerobot`; Browse buttons first open a native OS folder picker through `/api/lerobot/files/pick` so the operator can select real local folders on this workstation. The Dataset Repo ID browse button stores a path relative to Dataset Root when possible, for example selecting `~/.cache/huggingface/lerobot/jin/record-test` writes `jin/record-test`. The older in-page path browser remains only as fallback if the native picker is unavailable, and its Refresh button reloads newly created folders without closing the browser.
- Training output and local policy checkpoints default to `outputs/train`. If live training has to avoid an existing `output_dir`, the bridge returns the fresh output directory and the GUI updates the Policy / Output Root field. Rollout policy browsing starts from that output root, shows folders plus LeRobot policy output files such as `model.safetensors`, and normalizes a selected model file to its parent `pretrained_model` checkpoint folder before execution.
- `Inference / Rollout` has a `Save Rollout Defaults` action backed by `/api/lerobot/rollout/config` and `memory/lerobot_rollout_profile.json`. The saved policy checkpoint, policy type, task instruction, duration, observation, and rollout safety options are restored after page/server restart instead of implicitly selecting the newest local checkpoint. On the first run after this feature is installed, the currently selected task in `memory/manipulation_agent_bridge.json` is used as the migration source so an existing operator-approved rollout remains selected.
- Rollout has an explicit task-instruction field. If filled, it overrides the shared task field and is sent to LeRobot as `--dataset.single_task=<instruction>`.
- Rollout has its own `Rollout Policy Type` selector (`act`, `pi05`, `xvla`, `smolvla`) instead of implicitly sharing the training policy selector. Policy presets and `Use Latest` synchronize training, rollout, and Manipulation Agent policy types, while manual rollout changes only affect rollout/manipulation execution payloads.
- Rollout has a dedicated optional duration field. Blank duration means run until `Stop Rollout`; the bridge converts this to `continuous_rollout=true`, `episode_s=86400.0`, and `num_episodes=1` for the installed LeRobot `lerobot-record --policy.path=...` runtime.
- Rollout commands that execute a local checkpoint use `--policy.path=<checkpoint_dir>` without `--policy.type=<type>`, because the installed LeRobot CLI rejects both together.
- Rollout has a default-enabled ACT Temporal Ensemble filter. It is applied only when `Rollout Policy Type=act`; the command includes `--policy.temporal_ensemble_coeff=0.01` and `--policy.n_action_steps=1`; ACT requires `n_action_steps=1` for temporal ensembling. Pi0.5 uses RTC fields instead, and X-VLA/SmolVLA omit ACT temporal-ensemble and RTC flags.
- Rollout has a default-enabled Safe Action Clamp checkbox. When enabled, the command includes `--robot.max_relative_target=<limit>` with GUI default `5`, limiting per-step target jumps in the LeRobot follower.
- Rollout/evaluation output dataset repo names are automatically normalized to `eval_*` by the bridge. GUI input may be `jin/pick_and_place_cube_rollout`, but the executed LeRobot repo id becomes `jin/eval_pick_and_place_cube_rollout`.
- Training GUI exposes the LeRobot CLI fields needed for practical local training: dataset repo/root, policy type, policy repo ID, output dir, job name, device, batch size, steps, num workers, eval/log/save frequencies, checkpoint saving, resume, AMP, optimizer, scheduler, policy chunk/action/observation windows, WandB controls, and one-safe-arg-per-line advanced CLI options. Supported operator-facing policy types now include ACT, Pi0.5, X-VLA, and SmolVLA.
- Training GUI includes `WandB Local Server` controls. `Start` launches W&B Server through the TorchCodec-ready conda env on `http://127.0.0.1:8081`, switches the train form to `wandb.enable=true` and the operator-facing `wandb.mode=local server`, and fills `WANDB_BASE_URL` for the backend. The bridge maps local server mode to the W&B CLI's `--wandb.mode=online` because W&B treats a self-hosted/local server as an online sync target. `Open` opens the local dashboard. Port `8081` is the default because port `8080` is already used by a Docker proxy on the local workstation. On the Spark `aarch64` host, run `docker run --privileged --rm tonistiigi/binfmt --install amd64` once if the local W&B Docker image reports `exec format error`.
- The LeRobot workspace also acts as the Manipulation Agent management GUI. Its `Manipulation Agent Bridge` panel calls `/api/lerobot/manipulation-agent/run`, which runs the actual `ManipulationAgent` with selected strategy, Pi0.5/X-VLA/SmolVLA/generic policy type, profile, policy checkpoint/repo, source/target locations, specimen handoff metadata, and vision observation JSON.
- Manipulation Agent Bridge has `Save Task Defaults` and `Test Agent Bridge` actions. Save persists the selected task's live/test loop defaults in `memory/manipulation_agent_bridge.json`; Test forces the same agent-mediated execution path through `mode=test` so the operator can validate payload/profile/policy wiring before live orchestration.
- Policy paths for Manipulation Agent Bridge must be selectable through the same local browse mechanism used by rollout. This keeps operator selection consistent between direct LeRobot rollout and agent-mediated manipulation.
- The current ROBOTIS OMX default GUI training shape maps to `lerobot-train --dataset.repo_id=<dataset> --dataset.root=<root> --policy.type=<policy> --output_dir=<output> --job_name=<job> --policy.device=<device> --policy.repo_id=<repo> --batch_size=<n> --steps=<n> --num_workers=<n>` plus explicit eval/log/save and optimizer/scheduler fields.
- ACT training defaults follow Hugging Face LeRobot defaults: `batch_size=8`, `steps=100000`, `num_workers=4`, `eval_freq=20000`, `log_freq=200`, `save_freq=20000`, `policy.n_obs_steps=1`, `policy.chunk_size=100`, and `policy.n_action_steps=100`.
- Pi0.5 training is routed to the dedicated conda environment `lerobot-pi05-torch211`, worktree `~/lerobot_pi05`, and Hugging Face cache `~/.cache/huggingface_pi05`. Select policy type `pi05 (Pi0.5)` and use `Train Source Policy / HF Base=lerobot/pi05_base`; the bridge command includes `--policy.type=pi05` and resolves the base policy to a compatible local snapshot when available.
- When Pi0.5 is selected, the GUI switches defaults to `batch_size=16`, `steps=3000`, `num_workers=12`, `eval_freq=500`, `log_freq=50`, `save_freq=500`, `policy.chunk_size=50`, `policy.n_action_steps=50`, W&B local/offline logging, and seeds fine-tuning args: `--policy.compile_model=true`, `--policy.gradient_checkpointing=true`, `--policy.dtype=bfloat16`, `--policy.freeze_vision_encoder=false`, and `--policy.train_expert_only=false`. The bridge allows Pi0.5 `num_workers` up to 20 for faster local data loading, while keeping the GUI default at 12 as the current local throughput/safety balance. The train video backend prefers `torchcodec` and falls back to `pyav` for live runs if the selected conda env cannot import TorchCodec. If a stale browser payload sends `wandb_enable=true` without a mode and no W&B API key is configured, the bridge forces `--wandb.mode=offline` instead of allowing a login-prompt failure. If `lerobot/pi05_base` is selected and local cache contains a compatible snapshot whose preprocessor no longer references `relative_actions_processor`, the bridge passes that local snapshot path to LeRobot instead of the stale HF ref.
- X-VLA training is an additive low-data VLA candidate, not a replacement for Pi0.5. Select policy type `xvla (X-VLA)` and use `Train Source Policy / HF Base=lerobot/xvla-base`; the bridge runs it in the TorchCodec-ready conda environment `lerobot-pi05-torch211`, passes `--policy.type=xvla`, `--policy.path=lerobot/xvla-base`, and seeds `--policy.dtype=bfloat16`, `--policy.action_mode=auto`, `--policy.freeze_vision_encoder=false`, `--policy.freeze_language_encoder=false`, `--policy.train_policy_transformer=true`, and `--policy.train_soft_prompts=true`. The GUI default is `steps=20000` while keeping ACT-like `batch_size=8`, `num_workers=4`, and default eval/log/save frequencies unless the operator overrides them.
- SmolVLA training is an additive LeRobot VLA candidate. Select policy type `smolvla (SmolVLA)` and use `Train Source Policy / HF Base=lerobot/smolvla_base`; the bridge runs it in the TorchCodec-ready conda environment `lerobot-pi05-torch211`, passes `--policy.type=smolvla`, `--policy.path=lerobot/smolvla_base`, and seeds `--policy.freeze_vision_encoder=true`, `--policy.train_expert_only=true`, and `--policy.train_state_proj=true`. The GUI default is `steps=20000`, `batch_size=8`, `num_workers=4`, `policy.chunk_size=50`, and `policy.n_action_steps=50`. The local environment must have the LeRobot SmolVLA modules and cached `lerobot/smolvla_base` plus `HuggingFaceTB/SmolVLM2-500M-Video-Instruct`.
- For Pi0.5 live training, v2.1 datasets are copied/converted to `local-pi05-v30/<slug>` and `meta/stats.json` is augmented with local `q01/q99` quantile stats when missing. This prevents QUANTILES normalization failures during the first training batch.
- Training status shows current step, total steps, percent, elapsed time, steps/sec, parsed latest loss, and ETA when the live LeRobot log exposes step progress.
- Policy selection supports configured HF policy repo IDs and discovered local checkpoints; dataset expansion through Hugging Face Hub is not part of the current GUI scope.
- Live subprocess execution occurs only when mode is `live`, the profile live gate is enabled, and the operator checks the live execution confirmation box.
- Dataset visualization is local: the GUI reads metadata under the selected dataset path and previews local video/image media through `/api/lerobot/visualization/file`.

Runtime IDE graph workspace:
- Route: `/ide`.
- The Runtime IDE graph canvas uses a fixed `Main System` tab for the active orchestration graph. The old visible graph dropdown and `Load Graph` button are intentionally hidden from the operator surface.
- Runtime IDE graph canvas must show the actual backend runtime contract: executable stage nodes, non-executable Orchestrator/Guardian/device/evidence overlay planes, declared bridge contracts from graph metadata, and module contracts loaded from `graphs/modules/*/module.yaml`. Overlay edges are informational only; route editing and readiness checks remain bound to `logical_transition` edges.
- Double-click an agent or press Enter on it to open its module alongside `Main System`. Focus a tab and use Left/Right or Home/End to switch documents. Delete closes an optional tab; discarding edits requires confirmation. Unsaved drafts are local to this page.
- Use the left rail to choose a right-hand panel. **Inspector** separates the selected node’s overview, routes and configuration. Pin a panel to keep it open when selecting a different node. **Versions** follows the document, not the controller run.
- Use **Graph → Validate / Compile / Dry Run** to inspect the draft and **Save & Apply** to activate the checked graph or module for future runs. Inspect checks or open **Run Launcher** separately. **File** exchanges YAML and packages; the settings button opens the JSON draft.
- The header controls the controller run, even when viewing another document. The bottom panel can be collapsed independently. Select **Runtime** for health and stage, **Approvals** for pending decisions, or **Run Timeline** for recorded evidence. A dot marks an event, not a duration. Selecting it opens details without replaying anything.
- Graph nodes expose four connection ports: top, right, bottom, and left. Operators connect nodes by dragging from a source port and dropping on another node or target port; the legacy click-connect control is hidden from the operator surface. The editor stores the selected port side in logical edge metadata so the canvas reopens with stable edge attachment points. Node hit-testing uses `elementsFromPoint` plus bounding-box fallback, so drop targets still resolve when ports/icons overlap.
- Port connections update `transitions` plus the corresponding logical transition edge metadata. This keeps the visual graph, dry-run path, and saved runtime config aligned.
- **Modules** opens the categorized library. Drag a module onto Main System to create a draft graph node bound to `modules/<module_id>`, or onto an agent's internal tab to create a module step.
- While dragging a node, the canvas exposes a bottom trash zone. Dropping the node there removes it from the graph draft; in module tabs it removes the corresponding `internal_graph` or `pre_execution` step from the module draft. Save still requires explicit validate/save.
- Module Designer accepts a Python file and sends it through the active backend's `module_designer` route for AX4LAB protocol conversion. If the Main GUI API-key cell is loaded, OpenAI is the first inference route for this transform; otherwise the active route primary model is tried first, the active route model fallback second, and the configured backend fallback such as OpenAI last. The result is saved as `graphs/modules/<module_id>/handler.py` plus `module.yaml` metadata, category, tool allowlist, internal steps, and version history. The generated handler remains pending until it is registered in the allowlisted runtime handler registry; the GUI never executes arbitrary uploaded Python directly.
- GUI and CUI are cross-compatible: both read/write the same `graphs/modules/*/module.yaml` files through `/api/modules`, and the `ax4lab modules` / `ax4lab module show|validate|dry-run|create` commands use the same Runtime API.
- Node labels, tab labels, status cards, and output rows are constrained with ellipsis/overflow guards to prevent text overlap in the reference 1536x1024 Runtime IDE layout.

Design Agent report surface:
- The Live GUI selected-agent report for Design Agent reads `state.run_metadata.design_report`, latest message `design_report`, or event payload `design_report`.
- The current Design report shows objective metric/direction, hypothesis, candidate counts, validity, constraint margins, estimated physical quantities, performance-evidence status, LLM decision/tool trace and handoff readiness. Candidate performance is `unassessed` when no candidate-matched evidence exists; it is not a synthetic prediction.
- `design_evaluation.v1` selects the evidence-based display. Selected-score, information-gain and risk strips remain only for legacy payloads without that evaluation; they are not the current candidate-selection criteria. See the [Design Reference](../../system/agents/design_agent.md).
- The expanded Design detail area shows candidate board, rejected/repair log, decision register, Knowledge/BO/failure prior context, and missing handoff fields.
- The Agent Report API `/api/agents/design/report` returns the same structured report under `sections.design_report`, plus role-specific `candidate_board`, `manufacturability`, `decision_register`, and `handoff_packet` fields.


Specimen Making report:
- The Specimen Agent report is `Manufacturing Digital Thread / Printer Runtime`.
- Live GUI Specimen cards must surface `fabrication_report.v1`: fabrication intent, digital thread, process plan, quality gates, printer runtime, monitoring plan, fabrication outcome, and feedback to Design/Knowledge/BO.
- `specimen_fabricated.v1` is the downstream handoff packet; Vision/Manipulation should treat its location/readiness as pending physical confirmation when `requires_after_print_confirmation=true`. The packet exposes a compact `fabrication_summary`; the report view reads the full `fabrication_report.v1`.
- Report view should summarize manufacturing evidence. Raw printer payloads, full command arrays, and raw logs remain backend-trace material.

Vision Agent report:
- The Vision Agent report is `Lab Perception Signal Bus / Visual Evidence`.
- Live GUI Vision cards must surface `vision_report.v1`: scene task, camera
  source, zone state, detection/tracking evidence, signal board, evidence
  timeline, dataset ledger, safety/anomaly, and `vision_signal.v1` handoff.
- The report view should show confidence, `expires_at`, and blocking reasons in
  human-readable rows. Raw capture payloads remain backend-trace material.
- Vision report does not imply action execution. Robot/printer/equipment actions
  remain owned by downstream agents and Guardian gates.

Vision chat card requirement:
- During planning/live handoff, Vision completion messages are represented as
  `live_chat_message.v1` / `message_type=signal` entries. The card text should
  summarize camera source, zone state, pickup-ready confidence, expiry time,
  anomaly state, and visual evidence path without exposing raw JSON.

Manipulation Agent / Pi0.5 GUI:
- The LeRobot workspace `Manipulation Agent Bridge` panel exposes the two bounded tasks used by the live loop: `transfer_to_utm` and `clear_utm_to_disposal`.
- Task selection updates the default source, target, task instruction, and Vision observation template; operators may still override those fields.
- The panel includes Policy Backend, Policy Type (`pi05`, `xvla`, `smolvla`, or `act`), Pi0.5 RTC Execution Horizon, Pi0.5 RTC Max Guidance Weight, Max Duration Seconds, Safe Action Clamp, camera/display, and continuous-rollout controls. X-VLA and SmolVLA use the generic LeRobot rollout path unless a future policy-specific runtime adapter is added, and the bridge does not attach ACT temporal-ensemble flags to VLA rollout commands.
- `Save Task Defaults` persists these values for the selected task to `memory/manipulation_agent_bridge.json`; `Test Agent Bridge` runs the same Manipulation Agent path in forced test mode; `Run Manipulation Agent` runs the actual agent-mediated path for the selected GUI mode.
- The Manipulation runtime report panel summarizes Skill Episode Board, Preflight, Pi0.5/Policy Runtime, Vision Dependency, Observed Task Stage, Decision/Handoff, and Evidence. It is a human-readable report surface; raw JSON remains in backend trace/output.
- Live GUI selected-agent report for Manipulation Agent reads `state.run_metadata.manipulation_report` and `state.run_metadata.robot_task_result`, then renders the same task, policy, preflight, Vision, stage machine, rollout, decision, and evidence sections.

GUI browser inspection requirement:
- Use Selenium from the main `.venv` when GUI layout, report rendering, route wiring, Runtime IDE canvas behavior, or Live GUI chat/report surfaces are changed.
- Preferred local stack: Firefox + `/snap/bin/geckodriver` + `selenium` from `requirements.txt`.
- Repeatable 3DP/Bambu proof-package route audit: `tests/ui/printer_gui_browser_audit.py`. It opens `/printer`, verifies `Physical Proof Package` controls, creates a fail-closed proof template at a caller-controlled local path, and runs the non-actuating completion audit. The expected visible state is `template_written_fail_closed · fail-closed` followed by `incomplete · blockers=<n>` until real physical evidence is supplied.
- Standard inspection flow:
  1. In an isolated development checkout, run from `runtime/`, for example `../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 7862`, after configuring its private data roots. Do not start a second server against an active experiment's state. For explicitly authorized Bambu HTTP artifact fetch validation, bind to a LAN-reachable address instead, for example `--host 0.0.0.0`, and use `http://<AX4LAB-SERVER-LAN-IP>:7862` as `public_base_url`.
  2. Use Selenium to open the changed route at a fixed viewport such as 1920x1080.
  3. Check that required labels/buttons/panels exist in the DOM and that key report content renders without raw JSON dumps where a human report is expected.
  4. Save screenshots to `runs/` or `artifacts/` for audit evidence.
  5. Stop the temporary server and any headless browser/geckodriver process.
- For quick route-specific checks, a one-off Selenium script is acceptable. For repeatable UI contracts, add or update a script under `tests/ui/` and reference it from the relevant test notes.


LeRobot rollout queue / Pi0.5:
- LeRobot GUI execution buttons call backend ToolRegistry tools, not a separate direct bridge, so rollout/record/train/teleop execution observes the same device queue and session state as the live loop.
- Live rollout has an active-session guard. A second rollout request is blocked with `LEROBOT_ROLLOUT_ALREADY_ACTIVE` until the operator stops the active rollout.
- Pi0.5 rollout uses the local RTC wrapper `scripts/lerobot_pi05_rollout_wrapper.py` in the `lerobot-pi05-torch211` conda environment, because that environment exposes `lerobot-eval` and RTC examples rather than a `lerobot-rollout` binary.

Lab Equipment report surface:
- The Live GUI selected-agent report for Lab Equipment is `Lab Equipment / UTM Visual Control`, not a generic bridge-command summary.
- The report reads `state.run_metadata.equipment_report`, `equipment_result`, `utm_data_ready`, and `equipment_handoff`.
- The front-end summary rows show registered UTM `program_id`, bridge/provider state, saved control profile, screen assertion count, Vision physical gate, CSV data artifact status, Linux CSV path, and Analysis handoff gate.
- The expanded detail area must render: Bridge / Protocol Profile, Preconditions, Screen-State Assertions, Vision Physical Cross-Checks, UTM Data Ledger, Handoff Gate / Blocking Reasons, and Evidence Refs.
- Raw bridge payloads and command logs remain backend-trace material; the report surface is for operator-readable evidence that screen, physical, save/export, file, and parse gates were actually satisfied before Analysis.

Equipment report browser audit:
- Repeatable browser audit script: `tests/ui/equipment_report_browser_audit.py`.
- The script launches headless Firefox through Selenium/geckodriver, injects a representative `equipment_report.v1` debug payload into `/live`, selects the Equipment report view, and verifies the 1920x1080 DOM contains the UTM visual-control report sections without horizontal overflow.
- Required visible sections are Bridge / Protocol Profile, Preconditions, Screen-State Assertions, Vision Physical Cross-Checks, UTM Data Ledger, Handoff Gate / Blocking Reasons, Safety Gate / Guardian, Live Evidence Audit, Artifact / Evidence Ledger, Failure / Recovery, and Evidence Refs.
- Audit evidence screenshot path: `artifacts/ui/equipment_report_browser_audit.png`.

Windows Bridge GUI browser audit:
- Repeatable browser audit script: `tests/ui/windows_bridge_gui_browser_audit.py`.
- Bridge implementation: `Pyautogui_server_for_window/bridge/windows_pyautogui_bridge_server.py`. The legacy `install/windows_pyautogui_bridge_server.py` entry point forwards to it.
- The script opens the standalone Windows PyAutoGUI bridge root page and checks the compact Console, four-digit pairing display, idle recording controls, collapsed Diagnostics, and layout. Its Program Manager check imports, validates, saves, and deletes a bounded log-only draft without executing it. Use a disposable unpaired test worker: this audit writes local program state and may issue a new pairing code; it is not read-only.
- Required sections are Bridge Status, Program Manager, Recording, Latest Local Result, and Diagnostics. The audit rejects removed token-entry and UTM/proxy controls; it also checks that built-in `program1` is read-only and the 1920px layout has no horizontal overflow.
- Audit evidence screenshot path: `artifacts/ui/windows_bridge_gui_browser_audit.png`.

Windows Equipment live preflight:
- The Linux `/equipment/windows` workspace exposes `Live Preflight` under selected-Profile settings and diagnostics, next to the UTM profile/readiness controls. This is not a Windows standalone Console control.
- The action calls `/api/equipment/windows/live-preflight` with explicit confirmation and displays the structured result in the Result Log.
- The preflight is non-actuating: it may check bridge health, program registry, locator listing, and optionally capture one screenshot, but it must not call `/execute`.
- Operators should use this after `Save UTM Profile` and before the UTM `Run Profile Action` or an autonomous Lab Equipment run.

<a id="2026-05-30-live-gui-lab-equipment-evidencerecovery-surface"></a>

## Live GUI Lab Equipment Evidence/Recovery Surface

The Live GUI Equipment selected-agent report exposes the Lab Equipment failure-memory contract:

- `Artifact / Evidence Ledger`: all artifact refs, screen evidence refs, data evidence refs, and normalized bridge artifact records.
- `Failure / Recovery`: recovery status, operator intervention flag, retry count, fallback macros, recommended action, and failure/retry rows.
- `Handoff Gate / Blocking Reasons`: remains the workflow gate; screen evidence does not replace the UTM CSV required for Analysis.

This gives operators a visible path from Windows PyAutoGUI screen evidence to Guardian/Knowledge failure review without confusing screenshots with UTM curve data.

<a id="2026-05-30-lab-equipment-report-safety-gate"></a>

## Lab Equipment Report Safety Gate

The Live GUI Equipment report includes a dedicated `Safety Gate / Guardian` section. It surfaces Guardian/hardware-alert evidence next to UTM handoff gates so operators can distinguish these cases:

- UTM is ready and Guardian status is `allow`;
- UTM data/screen/Vision evidence is incomplete and workflow is blocked;
- Guardian requires human approval or safe-stop/recovery before retry.

The Equipment report also displays request-audit details under Live Evidence Audit, including whether the Windows bridge request log proves the live `/execute` command.

<a id="2026-05-30-windows-pyautogui-bridge-local-gui-proof-checklist"></a>

## Windows PyAutoGUI Bridge Local GUI Proof Checklist

The former Windows-side `Live Proof Checklist` is no longer part of the compact Console. Open the Console locally at `http://127.0.0.1:8765/`; use the Linux workspace for UTM proof and handoff decisions.

- Bridge Status shows server, desktop/PyAutoGUI, endpoint, data-root, and pairing state; use `Health` or `Refresh` for a fresh read.
- Expand `Diagnostics` and select `Request Log` for request-audit evidence. It is loaded on demand, not polled every five seconds.
- Program Manager validates and tests bounded programs; a successful local test is not UTM completion or Analysis approval.
- Check UTM locator readiness, applicable safety confirmation, `/execute` identity, screen evidence, save/export responsibility, and CSV parse evidence in Linux's Profile-specific readiness/evidence views. Linux workflow gates remain authoritative.

<a id="2026-05-30-windows-equipment-evidence-proof-checklist"></a>

## Windows Equipment Evidence Proof Checklist

The Linux-side Windows Equipment workspace renders a proof checklist from `/api/equipment/windows/evidence-audit`.

- API fields: `proof_checklist[]` and `proof_ready`.
- Required proof items: Windows bridge `/execute` audit, UTM screen-state evidence, physical UTM motion cross-check, Linux UTM artifact pull, CSV parse probe, and Vision frame evidence.
- The UI shows the open proof item IDs in the UTM Evidence Audit card so operators can see why Analysis handoff is blocked, including save/export responsibility and `/execute` identity-audit failures.
- The request-audit parser accepts both recent request paths and Windows bridge summary fields such as `execute_event_seen`, `execute_event_count`, and `last_execute_at`.

<a id="2026-05-30-windows-equipment-utm-pre-execution-gate"></a>

## Windows Equipment UTM Pre-Execution Gate

The Windows Equipment workspace blocks UTM live execution before contacting Windows `/execute` when setup readiness is incomplete.

- A UTM `Run Profile Action` request first evaluates passive readiness with the exact payload overrides from the GUI.
- Non-simulated UTM control requires `ready_for_autonomous_profile=true`.
- If blocked, the Result Log shows `UTM_PRE_EXECUTION_READINESS_BLOCKED`, `bridge_not_called=true`, and the readiness blockers. This is intentionally non-actuating.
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

The standalone Console no longer renders a seven-gate proof strip. Linux `/equipment/windows` owns the current seven evidence cards: Windows Bridge, Skill / Program, Vision, Screen, Equipment Effect, Data Transfer, and Analysis Handoff. Their evidence audit preserves Profile-specific locator, safety, request-identity, save/export, and CSV checks; a green connection card alone cannot authorize handoff. The standalone browser audit checks Console structure, not these Linux proof gates.

### Windows PyAutoGUI Bridge Field Runbook

The former `Field Runbook` cards are not present in the compact Windows Console. The operational sequence still applies across the two owners: pair/select the intended worker, validate Profile-specific locators, execute only the exact approved program/Skill, and verify handoff evidence.

Use the Windows Console for desktop readiness, local program validation/testing, and raw recording. Use Linux `/equipment/windows` for discovery, saved Profile/worker management, locator and execution setup, artifact transfer verification, and autonomous Lab Equipment handoff checks. A recording starts after a five-second countdown; stop it through the topmost overlay's `STOP`, then inspect its saved frames. Recording does not compile or approve a Skill on Windows.

<a id="2026-05-30-windows-pyautogui-bridge-gui-update"></a>

## Windows PyAutoGUI Bridge GUI

The standalone page has four sections: Bridge Status, Program Manager, Recording, and Latest Local Result, plus collapsed Diagnostics. The former Bridge Command Kit, token-entry field, sticky UTM command rail, and proof-driven next-action banner have been removed.

Pair Linux from the four-digit code in Bridge Status; the saved internal key is reused after restart. `New Code` refreshes an unpaired code; `Reset Pairing` clears the current pairing and requires Linux to pair again. Local setup/recording controls do not require pasting a secret into the browser. Recording lifecycle and preview routes are pairing-optional, but package transfer and remote execution require authentication; restrict network access with the firewall. Raw result JSON is collapsed under Latest Local Result; request logs are loaded through Diagnostics. For equivalent PowerShell checks and exact authentication boundaries, see the [Windows Bridge usage guide](../../runtime/Pyautogui_server_for_window/docs/USAGE.md).

Orchestrator Supervisor report:
- The Orchestrator report is `Orchestration Supervisor / Follow-up Control`.
- Live GUI Orchestrator cards surface mission contract, compiled orchestration plan, route map, planned parallel read-only checks, latest executed parallel check batch, serial physical actions, expected artifacts, latest supervisor opinion, follow-up timeline, decision register, handoff registry, and loop reflection.
- Runtime chat receives `orchestrator.followup` as a concise supervisor message: current stage, trigger, judgment, concerns, recommendation, optional choices, and whether operator response is required.
- The report reads the same server state as the runtime: `state.run_metadata.latest_mission_contract`, `latest_orchestration_plan`, `latest_orchestrator_parallel_checks`, `orchestrator_followups`, `orchestrator_decision_register`, `orchestrator_handoff_packets`, and `loop_reflections`.
- Agent-produced packets remain visible in each agent report; Orchestrator handoff packets are the cross-agent broker layer and should not replace Design/Specimen/Vision/Equipment/Analysis/BO packets.
- Raw prompt/tool JSON remains backend trace material. The report view should show the operator-facing decision narrative and compact evidence links.

<a id="2026-07-14-manipulation-joint-telemetry-cards"></a>

## Manipulation Joint Telemetry Cards

The Manipulation Agent report starts with three read-only rollout telemetry cards:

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
