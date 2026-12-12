---
doc_type: design
subtype: architecture
status: active
authority: proposal
audience: [developer, operator]
scope: [runtime, live_gui, module_contracts, replay]
summary: Extend the approved Setup-driven Live presentation with a shared card shell and a non-executable Canvas Manager.
decision_status: approved
related_docs: [system/modularity.md, docs/gui/gui.md, docs/superpowers/specs/2026-12-12-setup-driven-live-gui-design.md]
supersedes: []
---

# Live cards and Canvas Manager

The operator needs one layout vocabulary for new and older module reports, with
a way to edit the display independently of the experimental graph. This is an
extension of the Setup-driven Live GUI design, not a new orchestration mode.

## Approaches

Editing individual agent CSS would leave inconsistent focus, dimensions and
updates. Editing executable renderer settings or graph YAML from a canvas
would couple a cosmetic change to execution. Use a versioned presentation-only
overlay over installed cards, as agreed. Keep provider inputs, units, conditions,
attention, command authority, refresh and replay policy owned by the module.

## Experience

Open Live Canvas from the main GUI or Runtime IDE in its own workspace. Use the
existing dark AX4LAB palette, 10 px outer radius, 6 px controls, 1 px borders,
10 px gap, 12 px normal padding, 14 px semibold titles, 13 px values and
11–12 px secondary labels. Chat is not a report. A shared shell wraps the
native card title, optional category, status, controls and report body.

The toolbar selects a named profile, creates a copy, undoes/redoes, previews,
validates and saves. Pick an agent and search its library. Reorder by dragging
or buttons and change width by snapping to a 12-column grid or using the
inspector. Support compact density, optional labels, hiding, defaults,
desktop and narrow previews, revision history and restoring as a draft.
The inspector distinguishes editable properties from read-only capabilities.
Preview uses the same card shell and layout rules with clearly identified
illustrative bodies, not invented measurements. Existing archived runs can
be inspected via the read-only Replay path with their original layout.
No subscriptions, device controls, dynamic code or model calls in the editor.

## Contract

Key cards by owner and stable ID, never editable titles. Existing live slots
and the ten standard reports (ORC, DSN, SPC, VIS, MAN, EQP, ANL, KNW,
BO and GRD) participate. Transient alerts, pinned findings, conditional
recovery panels, nested details and legacy fallbacks stay native. Modules expose validated
slot metadata through the registry. A missing or unsupported renderer cannot
be commissioned by the editor. Do not duplicate renderer code. Preserve
default reports without an overlay. A malformed profile must never prevent a
run or suppress attention. Safety, decision, approval, recovery and operator
controls stay available; keep these fixed. A hidden optional card cannot
demand a stream. Do not remount unrelated charts or change native selection
keys, viewport scroll, input bindings or experiment data.

Use one server-local active profile with explicit Save for next run. Bound
profiles, history and request size, protect edits with optimistic concurrency
and atomic storage. Reject unknown fields and executable input. Bind the
projection only to installed owners and admitted slots after Setup selection.
Include it in the immutable run digest and validate on replay. Never recalculate
a running, resumed or historical view from today's profile. The builder owns
exact copy, file boundaries, layout metadata representation and test fixtures.

## Acceptance

Verify an actual edit, hide/restore, undo, conflict, mobile layout and read-only
preview. Exercise real admission projection and replay validation against
offline fixtures. No production server restart, hardware action, private data
export, changes to experimental decisions or new model calls are required.
