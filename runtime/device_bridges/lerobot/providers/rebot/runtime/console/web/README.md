# Rebot Tasks web editor

React + Vite, pinned React Flow 12.10.0, Lucide icons. The operator interface defaults to English. KO/EN changes display labels and accessible names, and remembers the selection in this browser (ax4lab-console-locale-v1). It does not save a task, increment its revision, or change which task is executed. Preserve saved task bytes, operator input and identifiers. Map known historical display values in `src/legacyLabels.json`. API requests stay on the same origin. No external fonts, image assets, or analytics are loaded.

```sh
npm ci
npm test
npm run build
```

The Python console serves `dist/`. For frontend development, start the API at `127.0.0.1:8787`, then `npm run dev`. Vite proxies `/api` to that local port.

## Task projects

Use **Tasks → New project** to create a folder. Drag a task onto a folder or use **Move tasks** to file several at once. Search by project or task name. Choose a project when creating or duplicating a task. The folder menu lets you rename or delete a project. Deleting a folder moves its members to **Unfiled** and keeps their history. Archived tasks retain their project.

Back up `task-projects.json` alongside the `tasks/` directory in the console data root. The index tracks project names and task IDs independently of task revisions. Read it from `GET /api/tasks?archived=all` and send its `revision` with `create`, `rename`, `move` or `delete` actions to `POST /api/tasks/projects`. The AX4LAB routes use the `/api/manipulation/tasks` prefix. To unfile tasks, send `move` with `task_ids` and a null `project_id`.

## Editor controls

- The lower-left controls beside zoom switch between **Detailed** (default) and **Simple**. Detailed shows each task card with its stages expanded. Simple uses the original task tree with compact cards, saved positions and numbered branches. Switching views keeps the same draft, selection context and execution order.
- Use **Go to node** on an expanded workflow to find a stage. Select the stage to edit it, or **Focus on this path** to work on one graph. Select a task card for the parent settings. The dotted lines show membership. Solid arrows are connections in the native graph.
- Click **+** on a task card or **Node library → Add row**. Choose a position and type, optionally name the row and click **Add row**. Use **MtcTask** for a native path, **MtcTransfer** for the existing transfer adapter or **Sequence**, **Fallback**, **Repeat** and **Retry** for task flow. A single-root action can be followed by a new row in an explicit Sequence. Undo restores the previous structure.

- [VLA](../../docs/vla-node.md) loads a policy without connecting a robot. The live instruction applies only to the active playback.

- Fit uses the space between the branch header and graph status. The execution dock can show history while you edit a stage. Returning from a vision tool restores the active branch and dock tab.
- Use **Replace stages from preset** only when replacing the current sequence. The STL manager shows the selected task method separately from the library selection. GraspNet can use a point cloud without an STL.
- On a weighing transfer, **Compression axis** defaults to **Z · Direct to UTM**. Choosing **X** or **Y** inserts 12 table placement and regrasp stages followed by **Pass HOME toward UTM** in each branch. The same arm regrips the part without a second scan, lifts it and passes through HOME with the gripper closed. The planner combines that MoveTo and the UTM carry into one timed trajectory. The earlier HOME on the way to the table stays independent. Remove the second MoveTo to use the direct exit from the table.
- The default table point is world X 345 mm, Y −85 mm for the right arm or +85 mm for the left. Edit these coordinates and enter the print yaw relative to the printer bed in degrees. Switching between X and Y keeps stage edits. Selecting Z removes the table stages and settings. Undo restores them.

- Star frequently used nodes and collapse unused categories. Drag either panel divider or adjust it with the arrow keys. Double-click to restore its width. The browser remembers these preferences separately from task data.
- Shift-click nodes or use the multi-select tool. Copy and paste with Ctrl/Cmd+C and Ctrl/Cmd+V, or use the selection toolbar to align a row or column. Use explicit flow nodes to change execution structure. Multi-select never bundles the selected stages into an opaque action. Fixed transfer branches retain their required structure.
- The editor shows camera and planner availability alongside the execution target. Open Vision for detailed camera status. An empty event log stays compact. Active, completed and failed steps use amber, green and red highlights.

## Editing and execution

- The single **Node library** combines task and native path nodes. Sequence/SerialContainer, Fallback/Fallbacks, MoveTo and Merger use one concept entry each with explicit format choices; no existing saved types are migrated. Pick a parent and add a node; selecting a leaf adds its new sibling to the existing parent. Path formats use the existing MtcTask adapter.
- The inspector edits typed parameters, explicit sibling order, and parent. Dragging a valid parent handle to an existing non-root child reparents that subtree. Canvas position never controls execution order. Automatic layout follows the stored order.
- Undo/redo covers tree, parameter, metadata and layout changes. Save uses an expected revision; conflicts preserve the draft. The browser keeps its current draft in local storage and never silently replaces it with a remote update.
- Validate the current task and save before explicitly running. The run request includes task ID, revision and displayed backend mode. The backend is authoritative. No initialization, refresh or reconnect path submits a run.
- Planning is labeled **Run robot**. Simulation is labeled **Simulate** and is explicitly workflow-only. Cancellation remains pending until the returned lifecycle becomes terminal. UNKNOWN blocks replacement.
- Runtime node colors are shown only when the displayed task is the same saved revision as that run. Events and persisted history retain the actual backend statuses.
- JSON and supported XML imports become new drafts. XML export validates the current tree; JSON export also preserves layout.

The [project-wide system contract](../../docs/task-system-contract.md) governs every task. The [task audit](../../docs/task-system-audit-2026-12-01.md) records preserved execution definitions. New remote revisions are announced without overwriting drafts.

## Calling a saved task

In the task tree, choose **Node library → Flow control → Call Task** and select a **Saved task** in the inspector. Use separate call blocks for separate invocations, or place one under Repeat, Retry or Fallback. The call is a workflow action. Edit the linked task itself to change its native stages.

The editor saves only the reference. A call node can be represented as follows.

```json
{"id":"call_1","type":"CallTask","label":"Call Task","params":{"task_id":"workflow_demo"},"children":[]}
```

- The task list provides the execution modes and linked revisions. Each run resolves the latest saved definitions once. The editor sends the displayed `call_revisions` map with a linked run. After a concurrent edit, the next resource refresh shows the new revision. Changes during a run take effect on the next run.
- Normal JSON and draft XML export retain links. The destination task store must contain the referenced IDs. `POST /api/manipulation/validate` shows expanded XML and `GET /api/manipulation/tasks/{id}?resolved=1` returns the expanded definition and revision map without dispatching it.
- Both physical and Isaac targets receive one native tree. A call takes the result of its linked root. Cancellation, pause, retries and normal completion belong to the parent run. Recursive, missing or archived links are reported at the calling block.

## Component ownership

`App.jsx` composes the shell and transient dialogs; `useConsole.js` owns API synchronization, saved revision, local draft, validation and run state. `model.js` owns ordered tree operations and edit history. `nodeLibrary.js` groups common user concepts without altering stored formats. `CanvasStatus`, `CanvasControls`, and `ExecutionModeField` provide shared presentation only; runtime readiness remains in the existing model/API. `components/` contains library, canvas, inspector, toolbar, execution dock and modal.

## Verification and visual reference

The accepted reference is `../../docs/assets/bt-console/concept.png`: dark cool slate surfaces, full-height three-column editor, dotted tree canvas, turquoise selection, compact icon toolbar, and a bottom events/XML dock. Intentional additions are the requested search/undo/redo/history/reparent/order controls, bilingual labels for legacy task templates, and truthful empty/offline states without invented saved poses.

Tests cover ordering independent of canvas position, reparent constraints, undo/redo, guarded execution, cancellation pending, restored drafts without autorun, save conflict retention, and final run status after `active_run` clears.
