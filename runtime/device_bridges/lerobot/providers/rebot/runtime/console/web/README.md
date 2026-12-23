# Rebot Tasks web editor

React + Vite, pinned React Flow 12.10.0, Lucide icons. The operator interface defaults to English. KO/EN changes display labels and accessible names, and remembers the selection in this browser (ax4lab-console-locale-v1). It does not save a task, increment its revision, or change which task is executed. Preserve saved task bytes, operator input and identifiers. Map known historical display values in `src/legacyLabels.json`. API requests stay on the same origin. No external fonts, image assets, or analytics are loaded.

```sh
npm ci
npm test
npm run build
```

The Python console serves `dist/`. For frontend development, start the API at `127.0.0.1:8787`, then `npm run dev`. Vite proxies `/api` to that local port.

## Editor controls

- Fit uses the space between the branch header and graph status. The execution dock can show history while you edit a stage. Returning from a vision tool restores the active branch and dock tab.
- Use **Replace stages from preset** only when replacing the current sequence. The STL manager shows the selected task method separately from the library selection. GraspNet can use a point cloud without an STL.

- Star frequently used nodes and collapse unused categories. Drag either panel divider or adjust it with the arrow keys. Double-click to restore its width. The browser remembers these preferences separately from task data.
- Shift-click nodes or use the multi-select tool. Copy and paste with Ctrl/Cmd+C and Ctrl/Cmd+V, or use the selection toolbar to align a row or column. Group consecutive siblings in a task tree or a connected chain in a native MTC path. Fixed transfer branches retain their required structure.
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

## Component ownership

`App.jsx` composes the shell and transient dialogs; `useConsole.js` owns API synchronization, saved revision, local draft, validation and run state. `model.js` owns ordered tree operations and edit history. `nodeLibrary.js` groups common user concepts without altering stored formats. `CanvasStatus`, `CanvasControls`, and `ExecutionModeField` provide shared presentation only; runtime readiness remains in the existing model/API. `components/` contains library, canvas, inspector, toolbar, execution dock and modal.

## Verification and visual reference

The accepted reference is `../../docs/assets/bt-console/concept.png`: dark cool slate surfaces, full-height three-column editor, dotted tree canvas, turquoise selection, compact icon toolbar, and a bottom events/XML dock. Intentional additions are the requested search/undo/redo/history/reparent/order controls, bilingual labels for legacy task templates, and truthful empty/offline states without invented saved poses.

Tests cover ordering independent of canvas position, reparent constraints, undo/redo, guarded execution, cancellation pending, restored drafts without autorun, save conflict retention, and final run status after `active_run` clears.
