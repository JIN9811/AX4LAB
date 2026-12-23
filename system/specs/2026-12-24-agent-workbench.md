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

The registry lists ordinary handlers and installed bridge tools together. ToolRegistry.call explicitly rejects installed tools outside their owner context. A name returned by the registry establishes neither MCP discovery nor successful dispatch. The inspected application routes did not expose an MCP handler. A separate server, if deployed elsewhere, needs independent verification. The accompanying inventory records protocol status as unverified.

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
3. Launch the configured executable using an argument vector and isolated per-assignment configuration. The reference invocation uses the native agent delegate, an MCP configuration, streamed JSON output and the existing compatible inference route. Supply the assignment on stdin. Keep executable names, temporary paths and credentials out of product labels, event payloads and saved plans.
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

Virtual Lab uses the same session and inspector with the interactive 3D cell as its primary view. Link the selected device, cycle and stage to the corresponding owner observations. Keep Progress, existing device views, alignment, standalone viewer and deep links. Distinguish simulated observations, recorded evidence and live state. Camera orbit, object selection and timeline scrubbing remain presentation actions. Execution and recovery stay in the AX4LAB control plane.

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
| agents/harness/native_session.py and profiles.py | Add a small process adapter and profile compiler. Bind the installed binary and version in deployment configuration. Use the reference stream-json output and agent delegate. Translate engine events once |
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
