<!-- atr-doc
doc_type: design
subtype: architecture
status: active
authority: proposal
decision_status: approved
audience: [developer, maintainer, operator]
scope: [agent_execution, live_gui, device_bridges]
summary: One operator conversation, a direct agent runtime, MCP tools and the existing Live cards.
related_docs:
  - system/specs/2026-12-07-module-local-agent-harness.md
  - system/specs/2026-12-07-all-agent-native-decisions.md
  - system/standards/operator_interaction.md
  - system/runtime/gui/visual_structure.md
  - system/modularity.md
  - system/runtime/agent_harness.md
supersedes: []
-->

# AX4LAB agent workbench

## Approved direction

Run the installed native agent CLI directly for delegation, reasoning and tool selection. Give it the existing model endpoints, generated specialist profiles and a real MCP server. Keep experiment order in the existing graph and device work in the existing bridges. Merge Chat, ORC and System into one thread with one composer. Keep the Live report cards and their editor.

This proposal changes the engine choice in the December 7 harness design. It leaves active runs, recipes, motion paths, model configuration, operator permissions and stop behavior intact. The rollout unit is a new session. Approval covers the design direction. Each delivery phase records what has actually been implemented.

## Why the current experience diverged

The December 7 design explicitly chose to reproduce engine behavior inside Python. Native tool calling subsequently improved how modules returned a decision. AX4LAB still owns that turn loop. The reference cell instead starts the upstream executable, supplies specialist definitions and a tool server, then observes its structured event stream. Using the same model does not give the two applications the same agent behavior.

The UI has a second split. Live conversation keeps per-mode threads, planning has its own transcript and renderer, and system changes use a separate review path. A user must choose a channel before the application understands the question. The same delay can appear as chat text, an owner event and a run status without a shared link.

The tool split is measurable. In the local snapshot taken on 2026-12-24 against working tree HEAD 978c070, GET /api/tools listed 142 distinct names. Ten module manifests declared 34 distinct tools, all present in that list. The other 108 names have no exact match in those ten tool lists. The same manifests contain 61 role-local action declarations, including repeated names across roles. Those 61 are not an additional 61 independent devices or services. The ten Live pages define 61 native cards.

The registry lists ordinary handlers and installed bridge tools together. ToolRegistry.call explicitly rejects installed tools outside their owner context. A name returned by the registry establishes neither MCP discovery nor successful dispatch. The inspected application routes did not expose an MCP handler. A separate server, if deployed elsewhere, needs independent verification. The original inventory records protocol status at the time of the snapshot. See the implementation status below for the recorded review tools.

## Runtime ownership

~~~text
Live cards / one conversation / IDE / device workspaces
                  | existing HTTP endpoints and event stream
          Session service + durable turn journal
                  | one assignment and its context
          Native CLI -> specialist delegation
              |                |
       Model gateway       MCP server
              |                |
       Existing routes     Owner adapters and registered tools
       and LLM lease           |
                        Existing experiment graph
                        and device job owners
                               |
          Receipts -> journal -> Chat / Harness / Evidence
~~~

| Responsibility | Owner after migration | Existing behavior retained |
| --- | --- | --- |
| Interpret a request, delegate and synthesize | Native CLI session | Installed roles, context, local and remote model choices |
| Schedule a cycle, checkpoint and resume | Existing LangGraph runtime and compiled operations | Recipes, dependency order, pause, BO, handoffs, stop and recovery |
| Operate equipment | Owning module and bridge | Job identity, command parameters, queue, feedback and cancellation |
| Remember a conversation | Session service | Local history, attachment access, project scope and privacy |
| Present an experiment | Existing Live renderers plus shared event projections | Canvas profiles, replay, fullscreen, direct workspace links |

### One decision loop

1. Resolve the active setup, installed modules, model route and referenced evidence for the turn. A question before a run has no run ID. A follow-up to a recorded cycle retains the recorded target.
2. Compile temporary specialist profiles from module packages, including role instructions, allowed tools, model binding and context references. Keep their source in the packages. Include installed custom roles. Do not maintain a parallel roster in the web client.
3. Initialize the configured executable once per worker using an argument vector and an isolated temporary home. Send assignments through separate ACP sessions over stdio. Bind only the current assignment’s MCP catalog and inference route. Keep executable names, temporary paths and credentials out of product labels, event payloads and saved plans.
4. The native engine chooses specialists, calls tools and synthesizes a response. Adapt the existing decision entry point in the selected owner so the same request never goes through a second Python model vote. Preserve owner argument parsing, output contracts, typed actions and receipts. Do not put an entire legacy chat loop behind one MCP tool.
5. If an experiment is requested, submit its existing setup and recipe to the graph once. For a graph-owned decision, bind the assignment to that invocation. A specialist can return a proposal or dispatch its assigned operation through its owner. Only the graph advances stages. A replay assignment has access to recorded evidence.
6. A long print or test returns a job reference immediately. Persist the continuation, release model capacity and resume on the owning job's event. A user can ask about an active job without waiting for it to finish. Closing a tab or ending a model process has no implicit physical effect.

The model gateway reuses endpoint_routes, existing credentials, connection choices and llm_lease. Acquire a lease only around actual inference. Release it before waiting for a delegate, tool or external job. Assemble context from the latest brief, unresolved items and referenced records. Keep large streams, geometry and point clouds out of prompts. Load the relevant excerpt or image on demand.

## MCP coverage

Build a single catalog projection at module discovery. Each record contains a stable operation ID, package owner, schema revision, input schema, result or job schema, execution path, permitted scopes and evidence type. Derive records from the existing registration sites, BridgeTool bindings, package operations and role actions. Preserve the canonical dotted IDs. Maintain a reversible mapping for transport names where required. Qualify local verbs by owner so two return_to_owner actions remain distinct.

| Source | Adapter | Example |
| --- | --- | --- |
| Ordinary registered handler | Existing ToolRegistry.call and its existing queue | geometry.check_mesh_quality |
| Installed bridge binding | Resolve the current owning module context and invoke the installed binding | Installed device operations |
| Role action | Use the owning operation's existing typed handler | analysis.accept, manipulation.prepare_rs_services |
| Workspace-only capability | Add a typed export at its owning service and reuse it from HTTP and MCP | Balance result, planning status, recovery, saved tasks |
| Artifact or observation | Resource reference with scoped read access, plus an explicit capture tool when needed | CSV curve, camera frame, mesh, graph trace |

Expose a version-negotiated MCP endpoint at the proposed /mcp using Streamable HTTP. Support initialization, paged tools/list, tools/call, resources/list and resources/read. Refresh discovery on module changes. Resolve the caller's scope from the server-side assignment. Bind specialist tool calls to authenticated delegation context. Where a shared native process cannot identify the child reliably, issue an owner-scoped tool session for the assignment. A role name supplied in a prompt or tool argument is insufficient for that binding.

The catalog covers every exported operation. Each model turn receives only relevant schemas. The operator can search the whole catalog and inspect the owner, declaration, schema, availability, last call and receipt. Keep ordinary GUI routes, assets and event streams out of the tool count. Add typed exports for missing operator actions instead of a generic HTTP, shell or filesystem proxy. New module packages contribute tools and cards through their existing install path.

Track four separate facts per entry. Is it registered? Is an owner or shared-service binding known? Can an authorized client discover it? Did a contract call return an owner receipt? Show mismatches in the catalog with the owner responsible. The 108 unmatched names require classification into shared operations, owner exports, aliases or unavailable dependencies. They are not a reason to halt an unrelated experiment. Reconcile the inventory automatically on changes. Never test coverage by firing physical commands.

### Mapping backlog measured from the snapshot

| Registry prefix | Listed | Exact module reference | Remaining | First binding to inspect |
| --- | ---: | ---: | ---: | --- |
| lerobot | 73 | 13 | 60 | Manipulation capabilities and service actions, then profiles, training, recording and replay |
| equipment | 32 | 6 | 26 | Lab bridge result and status, then Windows worker program and recovery actions |
| objective | 11 | 0 | 11 | Objective description, evaluation and the existing revision workflow |
| pinn | 5 | 0 | 5 | Model registry, prediction, training and data preparation |
| vision | 7 | 3 | 4 | Pose snapshot and release, UTM status and stop |
| knowledge | 2 | 0 | 2 | Source search and read with current principal scope |
| Remaining prefixes | 12 | 12 | 0 | Confirm schemas and protocol calls for the matched names |
| Total | 142 | 34 | 108 | Recompute from installed packages on each deployment |

There is no explicit scale or weigh name in the captured list. Resolve the balance action through its existing serial or saved workflow owner and export its result independently when necessary. An embedded weighing step does not establish a standalone balance tool. Never infer a second weighing command from a missing independent result.

### First usable workflow

An operator asks why a transfer paused and what load the specimen reached. The coordinator requests Manipulation and Analysis evidence for the same cycle. Independent reads run concurrently. Manipulation retrieves the existing job status and feedback record. Analysis reads the force and displacement artifact. The response includes one explanation with two source links. Selecting a source opens the exact receipt or curve on its existing Live card.

For a subsequent request to run a saved printer-to-scale-to-UTM task, resolve the selected arm and saved task revision. The owner uses its existing services, prepare_service, start, status and cancel paths as applicable. The preparation action maps to the existing service preparation workflow. The graph hands off the existing saved MTC program as one unit. D555 localization, wrist observation, grasp selection, scale handling, UTM placement and HOME stay inside their current execution owners. There is no model round trip between robot movements. Scale data and transfer completion retain separate outcomes. Guardian reads the same fault and recovery receipts as the operator.

## One conversation and the Live workspace

One timeline accepts questions, research, planning and system requests. A mixed request can retrieve evidence, draft the next setup and report device status in the same turn. Optional mentions narrow scope. Switching the visible agent changes the report without clearing the conversation or silently changing its action target.

| Current surface | Unified interaction | Preserved path |
| --- | --- | --- |
| Chat | Ask, attach, cite, search history and follow up | Existing local memory, attachment ownership, sources and research review |
| ORC | Inline editable brief, route and setup changes with visible revision | Recipes, saved setups, schedule, objective, trials, BO, rehearsal and Runtime IDE |
| System | Inline current values, proposed differences and existing apply or cancel actions | Device bindings, model settings, local preferences and corresponding apply routes |
| Live | Agent rail and native report cards in the center | Report, Backend, Graph, Artifacts, Timeline, Events and Live Canvas |
| Right panel | Chat shows the answer, Harness shows delegation and tools, Evidence shows receipts | Three projections of one turn, one composer and one run target |
| Workspaces | Open the existing owning page with context | Design, Knowledge, BO, module management, model connections, virtual lab, manipulation, serial, printers, vision, equipment, PLC and teaching |

Retain the 12-column Canvas contract, card owner and ID, renderer, subscriptions, actions, fixed slots, saved labels, visibility, compact mode, order and width. Load the existing profile before drawing. The editor still owns layout. New message actions use the same public endpoints as the corresponding workspace. No device SDK is imported by the GUI. Existing global stop and recovery controls remain directly reachable.

Use one visual scale for the shell, tables, charts and chat. Keep the current agent, specimen and cycle visible. Use color for selected scope and outcomes. Collapse routine tool details under the answer. Keep chart inspection, evidence links and full screen available without losing the draft. Narrow layouts open the same inspector as a drawer. Replay remains visibly recorded. All product labels use English.

### Approved Live and Virtual Lab presentation

Keep the AX4LAB wordmark, the ten existing live_gui_icons SVGs and the navy frame. Use the #0a111c canvas, #111d2c shell, #2a3a4e separators, #69def4 curve and #18384b selection fill. The selected agent has a quiet background with no illuminated left stripe. Keep the compact blue-to-violet report tab, readable status colors, consistent spacing, collapsible sidebar and the single Chat, Harness and Evidence inspector. The interactive design study shows sample data. Retain the installed modules' actual charts, streams, scene renderers and controls.

Open Virtual Lab from the left rail immediately above Tool catalog. Keep its scene mounted across tab changes so the model and camera pose persist. Virtual Lab uses the same session and inspector with the interactive 3D cell as its primary view. Link the selected device, cycle and stage to the corresponding owner observations. Keep Progress, existing device views, alignment, standalone viewer and deep links. Distinguish simulated observations, recorded evidence and live state. Camera orbit, object selection and timeline scrubbing remain presentation actions. Execution and recovery stay in the AX4LAB control plane.

Each agent uses the same report, backend, graph, artifacts and timeline views. A report keeps current results, pending decisions, failures and available controls visible. Card details reveal run identifiers, technical metadata, checklists and step evidence in place. The expansion control opens the existing card so media and interactive plots retain their state. When the initial printer list arrives, the Specimen view carries an open card over to the resolved printer. An explicit printer switch starts a fresh report.

The Analysis view pairs the measured response with the specimen preview, followed by load, travel, mass and the run record. Empty states refer to missing data for the selected run. The viewer does not substitute values from a sample experiment.

The report header uses a compact icon and color for the kind of information. A one-pixel inset preserves the hover border. Vision keeps the two numbered UTM selectors beside the title. Equipment keeps the owner’s Test, Open and Refresh actions under Details. Artifacts presents one searchable inventory with the selected agent’s outputs when available. Otherwise it opens the session inventory. Folders also exposes internal lock files. The graph viewport shares one scale for nodes and edges and retains the viewed point across live refreshes. Zoom, pan and fit are local presentation controls.

### Integrated Jupyter workshop

Main → Run Control → Tutorials opens `/tutorials` in a separate window. Lesson links use `/tutorials/workshop#1` through `#12`. The page reads `GET /api/tutorials/workshop` for availability and uses a same-origin local `POST /api/tutorials/workshop/open` to launch or reuse Jupyter from the active checkout. AX4LAB manages the child process until server shutdown. The optional portable download has its own launcher. The [harness workshop](../../docs/tutorials/harness_workshop.en.md) pairs authenticated JupyterLab with a workcell inspector. Lessons 01–03 use a teaching record, captured turns and controlled Design replies. Lessons 04–09 follow a synthetic Gyroid study through a transfer rehearsal, measurement, optimization, recovery and local MCP review. Lessons 10–12 inspect a room, run a synthetic Gyroid or tire study and replay the resulting ZIP. Lesson 12 can also load an exported run or the bundled example. The inspector shows the source function, reconstructed outputs and mass sensitivity. The course uses a private folder for notebook handoffs and preserves edited working copies. New inference and a local layout service are optional. The separate specimen selection and invocation audit exercises retain their [campaign summary](../runtime/evidence/2026-09-28-campaign-archive-summary.json) and standalone downloads. None of the exercises starts a Live run.

## Endpoints and persistence

The following routes are proposed additions. Existing clients continue using their current URLs.

| Endpoint | Contract |
| --- | --- |
| POST /api/planning/chat/turns | Accept thread, client turn ID, text, attachment references and optional target. Return the durable turn ID immediately |
| GET /api/planning/chat/threads/{id}/events?after={seq} | Return ordered authorized events after a cursor and the next cursor |
| GET /api/planning/chat/turns/{id} | Read the answer, task tree, evidence references, target and open proposals |
| POST /api/planning/chat/turns/{id}/cancel | Cancel generation or delegation. Existing run controls own device cancellation |
| GET /api/planning/chat/catalog | Project installed tool metadata, mapping gaps and latest authorized receipt |
| POST /mcp | Native client discovery, calls and resource reads through the MCP transport |

Keep the chat path under the current cookie scope. Adapt /api/planning/chat and /api/planning/message to the common service without changing response shapes. Read existing /api/planning/messages, local threads and memory by source reference. Do not concatenate unrelated private chats and run transcripts. Preserve settings review, settings apply, device apply, the existing planning brief and their current permissions. No second approval step is introduced.

Each journal event carries event_id, seq, thread_id, turn_id, kind, timestamp and the applicable run, cycle, specimen, task, parent task, call, operation, receipt and card references. A shared event links to the original owner record. The journal stores sanitized summaries and references. Keep raw private content within its current retention boundary. Expose delegation summaries, tool arguments after redaction, results and errors. Keep hidden reasoning and provider logs out of the UI.

Use the existing event stream for wake-ups. On reconnect read the missing cursor range, deduplicate by event ID and update the affected cards. Keep the existing tasks-only run snapshot for metadata and the tool-evidence route for details. Preserve the existing Live Canvas endpoint. Subscribe heavy views only while visible. A tab switch must not create another job, duplicate a camera stream or trigger a full-scene refresh.

## Failure and recovery

| Situation | Behavior |
| --- | --- |
| Browser reload or duplicate submit | Return the existing turn by client turn ID. Rebuild projections from the journal |
| Model process exits before dispatch | Continue from the saved assignment and evidence. Leave unrelated runs untouched |
| Connection lost after dispatch | Reconcile owner job ID and receipt before retry. Reattach to running work and consume completed results once |
| Owner reports a recoverable error | Guardian calls the existing scoped recovery action and resumes from the recorded step after the owner reports recovery |
| Missing observation or ambiguous command result | Report exactly which result is unknown. Preserve the existing recovery path and avoid duplicating a physical action |
| Operator stops a run | Keep that stop authoritative across reconnect and restart |
| Native engine unavailable | Keep the existing engine selectable for new assignments. Never start both engines for one operation |

Use one stable effect key derived from the owner invocation and operation instance across model retries. Save dispatch intent before calling the owner. A new transport call ID does not justify repeating the effect. If the owner cannot reconcile an unknown outcome, report it through the existing recovery surface. Support and recovery work can proceed independently.

## Implementation map

All paths below are relative to runtime. Proposed files are additions.

| Location | Change |
| --- | --- |
| agents/harness/native_engine.py, native_session.py and profiles.py | Keep warm ACP workers, compile specialist profiles and translate native session events into the existing trace |
| agents/harness/integration.py and owner_decision.py | Reuse current task and endpoint binding. Select one decision engine per invocation before inference |
| agents/harness/tasks.py, journal.py and projection.py | Preserve existing task semantics. Relate native parent and child IDs to existing task IDs and project evidence references alongside metadata |
| mcp_tools/catalog.py, server.py and adapters.py | Add typed catalog projection, MCP transport and separate registry, package and role adapters. Keep tool_registry.py as the installed handler source |
| app/workbench_turns.py | Add the common session service. Keep live_threads.py, live_conversation.py and planning handlers as compatibility entry points |
| web/static/live_conversation.js and planning.js | Share the thread store and message renderer. Replace mode-specific sends with one turn request. Retain old deep links as initial context |
| app/live_card_registry.py, app/live_slot_registry.py and web/static/live_cards.js | Use existing owner and slot identities to resolve links. Preserve native renderers and existing profiles |

### Example trace for a recorded question

This is a proposed payload example. Both reads can start after the turn opens. Completion order can vary.

~~~json
{"seq":1,"kind":"turn.opened","turn_id":"t7","run_id":"r3","scope":"recorded"}
{"seq":2,"kind":"task.assigned","task_id":"arm","parent_task_id":"root","owner":"manipulation"}
{"seq":3,"kind":"task.assigned","task_id":"curve","parent_task_id":"root","owner":"analysis"}
{"seq":4,"kind":"tool.completed","task_id":"curve","call_id":"c2","receipt_id":"e2","card":"analysis.measured_response"}
{"seq":5,"kind":"tool.completed","task_id":"arm","call_id":"c1","receipt_id":"e1","card":"manipulation.execution"}
{"seq":6,"kind":"turn.answered","turn_id":"t7","evidence":["e1","e2"]}
~~~

Each child inherits the session and run from the stored parent. The browser resolves e1 and e2 through authorized evidence lookups. It can show a single answer even when both specialists finish together. If the arm record is missing, the curve remains available and the answer states that the reason for the delay is unknown.

## Delivery sequence

| Order | Change | Smallest useful check |
| --- | --- | --- |
| 1 | Add the direct CLI adapter, profile compiler and event reader beside runtime/agents/harness. Connect the model gateway and two actual read tools in runtime/mcp_tools | One real native turn delegates to Manipulation and Analysis, retrieves recorded evidence and returns links without equipment writes |
| 2 | Project all installed tools, role actions and workspace gaps through the same catalog. Implement owner-aware dispatch and resource reads | Discover each declared operation or account for its absence. Exercise one representative call per adapter with recorded or test owners |
| 3 | Join the three conversation handlers in runtime/app, preserve the old URLs and introduce the durable event cursor | Follow a mixed turn across refresh. Apply one existing reviewed setup change exactly once using a test owner |
| 4 | Bind runtime/web/templates/planning.html and existing Live renderers to the shared thread and evidence projections | Reopen a saved Canvas profile, follow an answer to its original card and verify replay remains recorded |
| 5 | Migrate registered specialists and graph decisions by owner. Exercise the saved transfer through its existing driver | Compare task revision, action order, arguments and receipt count against the existing replay. Reconnect after dispatch with no duplicate start |
| 6 | Enable the new path for new sessions and retain the previous path during migration | Switch back for a new session while an in-flight job stays attached to its original owner |

Record time to first answer, tool time, duplicate dispatches and missing evidence against the same recorded run and model. The first deliverable is the working two-specialist conversation over real MCP. A visual redesign alone does not satisfy this proposal.

## Implementation status, 2026-12-24

The first workflow is available from Live → Virtual Lab → Cycle review. Select a recorded run and cycle, then ask about the transfer and the measured peak load. The two specialists read the same cycle. The answer links to the underlying records and, when available, the measurement CSV. The HUD shows the orchestrator and nine specialist projections. A recorded answer stays scoped to the selected cycle even if the workcell is currently live.

The main runtime now includes the MCP SDK. The `native-review` extra remains available to older installers. Select a connected local inference endpoint for recorded reviews. The native executable is resolved from the environment or the `AX4LAB_AGENT_CLI` override. A dedicated review worker keeps a private loopback service and credential for its lifetime. Each review binds a fresh Streamable HTTP application at `/mcp` to a single snapshot. Closing the session releases the binding and model lease. The process stays available for the next review with the same profiles.

| Interface | Current scope |
| --- | --- |
| GET /api/workbench/catalog | Registered operations, module declarations, role actions and unreadable manifests. Registration does not grant dispatch. |
| GET /api/workbench/recorded/catalog | Discoverable read tools, input schemas, specialist versions and resource URIs for recorded review. |
| GET /api/virtual-lab/hud?run_id={run_id}&cycle=1 | Observations for the selected cycle, including its live or recorded scope. |
| POST /api/workbench/recorded/{run_id}/turns | Send `{"cycle":1,"question":"How many transfer attempts were recorded and what were the two peak loads?"}` and receive the answer, calls and evidence links. |

### Operator and module dispatch

The local operator endpoint at `/mcp` accepts Streamable HTTP. Existing direct-local verification applies. A client can initialize, follow `nextCursor` through `tools/list`, inspect `resources/list`, read `ax4lab://workbench/catalog` and `ax4lab://workbench/receipts`, and submit `tools/call`. Use the canonical dotted name and an argument object. A read-only example is `experiment.queue.status` with `{}`. Discovery and resource reads do not operate equipment.

| Scope | Installed count on 2026-12-24 | Dispatch |
| --- | ---: | --- |
| Operator | 142 | MCP → module tool proxy → existing registry handler and device queue when applicable |
| Role decisions | 61 declarations | A private per-decision MCP server exposes only the actions offered by the current owner. The existing owner receives the typed proposal and continues the current graph invocation. |
| Recorded review | 9 tools and 9 resources | The review worker binds only the selected run and cycle snapshot. |

These counts describe separate scopes and can overlap. A role name in a request cannot create a module assignment. Installed bridge extensions use `ModuleRuntimeContext.mcp_server()` with the owner’s current tool proxy, ticket and checks. Module changes are picked up at discovery. Existing custom handlers can provide `description` and `input_schema` when registering with the tool registry.

When retrying the same operator action, reuse the HTTP `Idempotency-Key` header or MCP request metadata field `ax4lab/idempotencyKey`. The conversation service binds this key to the durable turn ID. The server saves the intent before dispatch and returns the receipt on duplicate delivery. An unknown outcome stays unconfirmed until the owner reconciles it. A new submission with a new key is a separate action. Operator receipts hold an ID, operation, status, reference and timestamp. The original owner retains result details.

### Unified Live conversation

The right panel combines Chat, Harness and Evidence projections. Expand it using the icon beside Close, or restore the split view without losing the draft. The composer supports Auto, explicit Planning and System targets, and a recorded cycle selected in Virtual Lab. Existing attachments, research tools, local history, experiment setup, review, apply and stop controls retain their owning routes. `Tool catalog → Use in chat` opens editable JSON. Selecting an entry does not submit it. Use **Run tool** or Ctrl+Enter to send an explicit operation. Assistant text cannot initiate this path.

1. Read `GET /api/planning/session` for the current session, run and route revision. Use one browser cookie jar throughout.
2. Open `GET /api/planning/chat/threads/{thread_id}/events?after=0` to read the visible journal and establish the browser scope.
3. Submit `POST /api/planning/chat/turns` with `thread_id`, stable `client_turn_id`, `session_id`, `run_id`, `route_revision` and `text`. For a catalog selection use `"target":"operation"` and `"payload":{"name":"experiment.queue.status","arguments":{}}`. The response is HTTP 202 with a turn ID.
4. Resume from `next_cursor` on the same thread. Use `GET /api/planning/chat/turns/{turn_id}` for the response and owner evidence. The stream only signals a change. `POST /api/planning/chat/turns/{turn_id}/cancel` stops a pending generation. Running experiments retain their own stop and recovery controls.

The journal stores browser-scoped event metadata and evidence references in SQLite. A bounded in-memory cache holds recent replies and temporary cookies for up to 30 minutes and 128 turns per process. Existing history and owner records remain the source of saved content. POSIX worker-loss recovery looks up an existing operation receipt before reporting its state. The unified conversation continues to delegate to the existing Chat, Planning and System handlers. Live Chat, Planning (ORC), System, recorded review and the compiled experiment graph use the installed native engine. Motion execution retains its existing callbacks.

### Native sessions and the control plane

The runtime binds the installed engine to registered adapters in `app/bootstrap.py` before provider selection. The normal launcher registers the local and API providers. Endpoint copies keep their own binding. Connection probes and standalone SDK clients remain independent. If the executable is absent at bootstrap, registered clients retain their direct backend behavior. A recorded review still requires the executable and a local connection.

At startup the web service initializes two ACP workers in parallel when the engine and specialist profiles are available. Chat, ORC, System and the compiled experiment graph share the Live worker. Recorded review uses its own worker with specialist delegation. Startup performs no inference or model loading. A failed warmup leaves the service available for an on-demand start.

A conversation or graph invocation can make several decisions. Each model inference opens one isolated native session on an exclusively leased worker. Its loopback gateway preserves the caller's model selection, prompt, image inputs, schema, history, timeout, lease and pre-send checks. The installed module supplies the list of available actions. The engine submits the response through a private MCP server. The original owner accepts the typed proposal through its checkpoint. Closing a batch acknowledges delivery without generating a second model response. After a confirmed session close the worker drops the assignment binding and returns to the pool. An event loop retains up to two idle owner workers per executable after concurrent sessions finish. Warmup and archive review keep one idle worker per executable and profile set. The service retires failed workers. Guardian can replace an interrupted local session once. If the provider already returned a response, the new session receives that response without another inference. Shutdown cancels active leases, closes loopback services and removes temporary homes.

LangGraph keeps the recipe, node order, pause, recovery and effect receipts. The owner keeps the only dispatch path to the bridge. A proposal receipt says that the engine submitted a choice. Consult the separate job receipt for the outcome of a device command. The existing operator MCP server at `/mcp` and the recorded review server have separate catalogs and credentials.

The Harness panel groups a session with its model call and proposals. Run snapshots include `native_sessions`, `native_ms`, `native_proposals`, `native_errors` and `native_owners`. A decision delegated from Vision to Manipulation counts toward Manipulation in the owner breakdown. Summed inference time may overlap. System identifies a read-only Live template by SHA-256 and scopes the excerpt to the matched form. Edit proposals remain tied to a Git commit.

### Reproduce the checks without actuating devices

Run from the runtime directory with the project Python environment. The native checks require the installed executable. The first command uses fixed model responses and virtual devices. The second uses a running registered local model with the same virtual device boundaries. It does not load or unload the model.

```sh
export AX4LAB_VERIFY_NATIVE_SESSIONS=1
python -m pytest -qs tests/unit/test_native_runtime.py tests/integration/test_orchestrator_setup_loop.py::test_native_wire_confirmed_cycle
AX4LAB_VERIFY_REGISTERED_MODEL_CYCLE=1 AX4LAB_VERIFY_MODEL_BACKEND=vllm \
  AX4LAB_VERIFY_VLLM_URL="$LOCAL_MODEL_BASE_URL" AX4LAB_VERIFY_VLLM_MODEL="$LOCAL_MODEL_NAME" \
  python -m pytest -qs tests/integration/test_specimen_registered_model_cycle.py
```

For a completed printer, scale, press and removal run, supply local paths to one loop directory, the saved task console run directory and the equipment execution directory. The replay rebuilds the recorded transfer and removal choices under fresh owner requests. It matches command identities and the original CSV at intercepted transports. It simulates readiness, authentication and serial timing. It cannot prove the current physical position, connectivity or hardware behavior.

```sh
AX4LAB_VERIFY_NATIVE_SESSIONS=1 AX4LAB_VERIFY_CYCLE="$LOOP_DIR" \
  AX4LAB_VERIFY_CONSOLE_RUNS="$SAVED_CONSOLE_RUNS" \
  AX4LAB_VERIFY_EQUIPMENT_EXECUTIONS="$EQUIPMENT_EXECUTIONS" \
  python -m pytest -qs tests/integration/test_native_boundary_replay.py
```

### Live request activity, 2026-12-26

The same turn ID links the reply, Harness and Evidence. A recorded review can begin in Virtual Lab or in Evidence. The browser can select a saved cycle without changing the running experiment. Explicit registry operations continue to use the existing owner, queue and receipt key. Planning, System, setup and chat retain their handlers. The stop path remains direct.

The thread events endpoint can also return an `active` array for the same browser and thread. Each snapshot carries a trace revision. Snapshots do not advance the cursor. The terminal record includes wall time and up to 128 step summaries with an omitted count. A step records its kind, public identifiers, timing and outcome. Prompts, raw tool data, attachments and credentials stay out of the trace. Only available owner responses supply raw result detail. A reconnect reads the prior turn and never resends it.

Native delegation and MCP calls use their original IDs. The model gateway supplies the role and interval. The inspector groups a model step under a specialist only when a single assignment of that role covers the interval. The original metadata remains unchanged. The live run tree consumes the existing task snapshots and task events separately from conversation activity. Expanding **Recorded tasks** queries the selected archive with `GET /api/runs/{run_id}?tasks_only=true` and shows only the matching run and cycle.

The curve viewer reads the linked CSV on demand. It requires displacement in mm and load in N, kN or kgf. A reported displacement limit enables a second view when the recording extends past the limit. Both displayed peak values come from the analysis record. The chart never updates the measurement or the optimization objective.
