---
doc_type: design
subtype: architecture
status: active
authority: proposal
audience: [developer, operator]
scope: [runtime, live_gui, module_contracts, replay]
summary: Derive a deterministic Live presentation from applied Setup and graph-bound module UI contracts without granting execution authority.
decision_status: approved
source_of_truth:
  - runtime/app/controller.py
  - runtime/app/main.py
  - runtime/app/live_presentation.py
  - runtime/app/live_slot_registry.py
  - runtime/web/static/live_presentation.js
  - runtime/orchestrator/setup_application.py
  - runtime/web/static/planning.js
  - runtime/web/static/run_review.js
related_docs:
  - system/modularity.md
  - system/runtime/runtime_ide.md
  - system/runtime/gui/visual_structure.md
supersedes: []
---

# Setup-driven Live GUI: module presentation contract v1

## Summary

An experiment should show the variables, evidence and instruments it actually uses.
Keep the Live shell and the existing owners. Let the same LLM-assisted Setup that
configures the experiment select an **approved, read-only composition** of
installed cards. Do not call a model to render a page.

## Problem and current context

The host already reconciles installed frontends. However, the planning catalog
can change while a run is pinned, the grouped Setup view special-cases two
Gyroid coordinates, and polling and attention rules live outside module
declarations. An owner may provide a custom renderer but no descriptor cards
(e.g. MAN). Replay currently asks for a generic installed layout on startup.
Filtering that list alone would lose data, break existing renderers and make
historical runs appear to use today's Setup.

## Goals and non-goals

- Preserve Report, Backend, Graph, Artifacts, Timeline, Chat, dock and shortcuts.
  Keep identity, sync, cycle, current/next or hold reason, operator attention,
  Guardian, approval, stop and recovery controls in their existing locations.
- Let owners declare what to show. Show a useful report for legacy or new
  owners without requiring one more agent-ID branch in the host.
- Keep all active alerts, approvals and actual executing owners accessible,
  including unexpected runtime branches. Never promote "not shown" to "skipped".
- No new execution route, graph mutation, physical command, background model,
  setup write path, or change to BO dimensions, print policy or stop semantics.
  A package reference or UI descriptor cannot activate an owner.

## Approaches and decision

1. Fixed report templates preserve existing views but require per-experiment
   edits and cannot reliably distinguish Setup drafts from current values.
2. Model-generated HTML or executable UI can vary freely but is difficult to
   validate and replay. No such output is accepted.
3. **Selected direction:** existing Setup assigns intent; graph-bound modules
   declare presentation; a deterministic resolver composes the run view.
   This adds a small versioned contract but keeps every render reproducible.
   The operator approved this direction and the v1 module contract.

## Architecture and contracts

### Authority and lifecycle

| Phase | Source | Operator experience |
|---|---|---|
| Planning | Active graph's OwnerCatalog, declared fields, Setup revision | Preview only. Show changes and missing inputs; no new device reads. |
| Confirmed for next run | Confirmed proposals, target and revision | Label Next run. Do not rearrange an existing run. |
| Run admitted | Pinned execution catalog, graph identity, current-run applied receipts and resolved execution settings | Freeze ordered owners, stable card slots, capabilities, variable definitions and units once. |
| Running / held / completed | Run-scoped state, owner reports, events and artifacts | Update data, attention and availability in place. Never infer success from visibility. |
| Replay | Recorded composition and selected point only | Read-only; no new observations, remote calls or approvals. |

Build the run projection in the shared controller admission path after owner
binding and Setup readback, for both normal and planning starts. Resume restores
the saved view, never recompiles it from a newer draft. A run without a Setup
proposal still uses its pinned graph and resolved settings. Omitted settings
remain unknown; do not guess from Chat, last run or the selected tab.
Only current-run receipts with status `applied` provide effective Setup values.
If resolved execution facts contradict a proposal, show the observed value
and flag the mismatch, never modify the experiment. Do not use the presence of
a draft field as a signal that a device is active.

The model influences the layout through validated Setup only. User edits use
the same owner validation, confirmation and readback path. No second prompt,
LLM-generated UI file or new free-form layout instruction is required.

### Module-owned contract

Add an optional `ui.live` sibling to the existing renderer/cards/report_sections
in `runtime/graphs/modules/<module>/ui.yaml`. Existing descriptor lists are
fallbacks, not a second copy of a custom report. A module frontend exports the
stable slot IDs and read-only inputs it can render through the existing host.
Example target declaration, not an executable policy:

```yaml
ui:
  live:
    version: 1
    slots:
      - id: design_space
        renderer: design_space
        span: 4
        inputs: [design.coordinates, design.candidates]
        when: {fact: design.enabled, equals: true}
        actions: [open_artifacts]
    attention:
      - {checkpoint: handoff, view: report}
```

- Resolve IDs within the installed owner and graph binding. Validate stable
  unique IDs, ordered slots, integer spans 1–12, owner-registered inputs,
  renderer IDs, units, known attention pairs and allowlisted display actions.
  A renderer is either a registered owner slot or a supported descriptor type.
  No arbitrary paths, CSS, expressions, code, network destinations, arbitrary
  selectors or HTML. Escape all model- or run-derived labels and values.
- v1 predicates are bounded typed equality against registered facts, no
  evaluation language. Each fact declares its lifetime. For an immutable
  Setup fact, a confirmed false at admission omits the slot for that run.
  A later change belongs to the next run. For dynamic facts (phase, device
  availability) or an unresolved admission fact, reserve the slot even when
  false or unknown; show the reason and do not subscribe. A current-scope
  true activates the reserved slot, and a return to false or unknown detaches
  its presentation subscription. Missing predicate means unconditional.
  Capture dynamic states per review point; never use present-day availability
  for Replay. Only runtime policy and the existing bridge decide access.
- Slots follow declaration order within their existing group of sibling
  cards. Unrelated cards keep their positions. The optional `open_artifacts`
  and `open_timeline` shortcuts select existing views; neither sends a
  control command or replaces a supervised button.
- Validate on IDE read, preview, save and import as well as at admission.
  Invalid writes report the owner, slot and reason. An invalid installed
  declaration falls back for that owner alone. No new package activation step.
  Preserve the optional declaration on IDE round trips. Package metadata
  references modules, not runtime snapshots, credentials or frontend scripts.
- Owners without `ui.live` keep their packaged renderer as one opaque section;
  otherwise use existing safe descriptors or a compact evidence summary.
  Never mount custom and fallback content twice. The shared host handles
  placement, cleanup and version checks, not scientific calculations.

### Read model and UI

Expose the normalized `live.presentation.v1` additively on the existing
agent-manifests response. Include source (preview, run, recorded or legacy),
session/run ID, graph ID and digest, applied Setup revision or null, active
bindings, layout digest, ordered owners and slots, field definitions, requested
display subscriptions and attention mappings. Hash canonical public layout
content, excluding telemetry and timestamps. Keep the old agents array.
The compact session tells the browser the current layout identity; refresh
immediately when it changes, not after the manifest cache expires. Never
reload modules just because a telemetry value changed.

Use the pinned execution catalog for a run and planning catalog only for the
preview. Persist a detached, bounded, JSON-only projection in run metadata and
include its identity in checkpoint and review evidence. Never archive executable
asset locations, secrets or full state in this projection. No synchronous
archive work on the execution path.

- Keep ORC, KNW and GRD platform-owned. Pin relevant owners in graph order,
  including nested/pre-execution bindings. Collapse inactive owners into
  "Other agents"; a live task, unresolved alert or approval always surfaces
  its owner. Preserve selected agent, focus, scroll, drafts and pinned history.
- Show one binder entry per owner, with separate report contexts for each
  (owner, node_id, role, step_id) binding from OwnerCatalog. Within that
  context key evidence by run, cycle, specimen, checkpoint and slot. Keep
  Vision entry, post-placement verification and post-replay verification
  distinct even when the same module renders all three. Attention selects
  the matching context without replacing another binding's evidence.
  Ambiguous data stays in the owner's unassigned history, never the current
  verification panel. Record these keys for Replay.
- Show the current goal, metric, direction and constraints from effective
  settings. Render all owner fields with bounds, unit, fixed/variable role and
  provenance; unknown fields remain visible in a generic list. Keep draft,
  next-run and current values distinct, including partial application.
- Use one coordinate definition for Setup, DSN and BO. Preserve existing
  Gyroid two-coordinate views. For a catalog design use the registered
  coordinate and its fixed parameters. One variable gets an ordered series;
  two get the existing plot only when matching data exists; higher dimensions
  get a table or explicitly labelled slice. Never invent posterior data.
  LHS and GP occupy a stable slot with phase-specific content and history.
- SPC distinguishes virtual, installed-printer and physical paths. Show real
  telemetry only when applicable and available. Do not open a video stream
  for virtual fabrication. MAN uses the bound motion source; do not label MTC
  data as a VLA policy target. VIS, EQP and ANL show only the selected evidence
  sources and valid quantities. Keep raw FD data when strain inputs are absent.
- Derive monitor demand from the selected view, applicable slots and existing
  background monitoring policy. Stop only presentation-owned timers, video and
  listeners when detached. Never disable Guardian, equipment supervision or a
  workflow consumer. Do not poll a device just to determine its relevance.
- Accept presentation-only attention events once per current execution scope
  and attention ID, using registered checkpoint/view pairs. No forced switch
  while editing, looking at pinned history or viewing Replay. Discard late
  requests on session, run, graph, layout, cycle or specimen change.

### Replay, failure and safety

The existing bounded review recorder writes the sanitized layout once per
digest; review points reference it. Use a run-scoped read-only review lookup,
reload on run change, and reject a mismatched or missing digest. Resolve
renderers only from compatible installed assets, never a URL from an archive.
Older runs and missing assets show a labelled read-only fallback using recorded
data. No Live API fallback. Exact historical pixels are not guaranteed.

A missing contract, failed renderer or layout read cannot cancel, delay or
start an experiment. Leave unaffected owners intact and keep evidence and
operator controls accessible. On sync loss retain last-known values as stale;
do not reuse prior-run approvals or show a stale value as a current measurement.
The server independently checks all approvals and runtime commands.

## Delivery and acceptance criteria

1. Contract and read model first: test validation, IDE round trip, attached
   owner discovery, legacy compatibility, malformed packages and no writes or
   extra LLM/device calls. Verify both launch paths and an unchanged run after
   next-run edits, resume and reload.
2. Bind Setup, DSN and BO to shared field descriptors. Test Gyroid, a single
   registered tire parameter with units, unknown and mixed fields, and missing
   posterior evidence. Preserve existing charts and templates where applicable.
3. Adopt remaining owner slots, monitoring and attention. Test no hidden
   physical subscriptions for simulation, pending approvals on collapsed owners,
   disposal on detach, two simultaneous windows and delayed replies.
4. Verify two dissimilar archived runs, unsupported renderer and missing layout
   in Replay. Check the existing 1920×1080 shell, Chat, focus, timeline and
   controls with isolated fixtures. No command POSTs, real equipment or live
   model required. Invalid or missing v1 descriptors keep legacy rendering.
5. Exercise a dynamic fact from false to true to unknown, allowing at most one
   active display subscription. Verify two Vision nodes and a pre-execution
   binding share a binder without sharing a receipt, photograph or approval.

## Limitations and open questions

Version 1 does not add a new optimizer, experiment type or physical capability.
Exact module file names, cache implementation and fixture organization are
builder decisions. The design defines the software boundary, not a hardware
validation claim.

## Related evidence and plan

- [Owner and package boundaries](../../../system/modularity.md)
- [Runtime IDE descriptors and activation](../../../system/runtime/runtime_ide.md)
- [Live shell and Replay](../../../system/runtime/gui/visual_structure.md)
- [Setup activation and readback](../../../runtime/orchestrator/setup_application.py)
- [Current UI host](../../../runtime/web/static/agent_module_host.js)
