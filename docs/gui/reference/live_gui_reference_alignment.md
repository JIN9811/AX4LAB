# Live GUI Runtime Contracts

This reference describes what a Live action can change in the 22 December 2026 interface. For a walkthrough see [planning in ORC](../gui.md#orc-chat-route), [saved setups](../gui.md#save-and-load-an-experiment-setup) and [Saved runs](../run_resume.md#saved-runs).

| Surface | Persists | Separate decision |
|---|---|---|
| Chat history | A conversation thread or temporary draft | Transfer a reviewed brief to ORC |
| ORC | Planning session, reviewed inputs and active-run follow-up notes | Approve the specific proposal or resolve a hold |
| Experimental Setup | Owner-validated proposals, confirmations and readback | Apply at admission to a new run |
| Experiment setups | Named input set and exact saved graph reference | Load a new editable draft |
| Saved runs | Eligible recovery boundary and original identities | Restore paused, then use the matching recovery |
| Replay and Virtual Lab Progress | Retained observations | Read-only inspection |

## Current Sources

Paths below are relative to `runtime/`.

- `web/static/research_setups.js`, `web/static/saved_runs.js`, `app/setup_inputs.py`, `app/research_setups.py`, `app/saved_runs.py`
- `web/static/live_cards.js`, `web/static/tool_evidence.js`, `app/tool_evidence.py`, `app/virtual_lab_progress.py`
- `web/templates/planning.html`, `web/static/planning.js`, `web/static/styles.css`
- `app/main.py`, `app/routes/live_planning.py`, `app/control/setup.py`, `app/planning_setup.py`
- [Agent References](../../../system/agents/README.md)
- [Runtime IDE](../../../system/runtime/runtime_ide.md)

## Current Experimental Setup and Chat Boundary

Chat supports up to three expanded message/loop bubbles. Opening a fourth closes
the earliest opened bubble; explicit Hide closes only its own bubble. Refreshes
preserve expansion. When a completed loop is compressed, its replaced detailed
bubbles close and the new summary starts closed; unrelated bubbles stay open.
A manually reopened summary follows the same three-bubble rule and remains open
on subsequent refreshes.

Knowledge cards retain activity, memory and retrieval evidence. The
[Wiki and Memory](../../../system/knowledge/wiki_memory.md) integration adds the shared
Wiki, scoped private-memory actions and delivery receipts. The [current screen guide](../../../system/runtime/gui/visual_structure.md) illustrates the interface using isolated data. A browser capture alone cannot establish that a private retrieval, delivery or write succeeded. The existing Knowledge Workspace keeps Source Library,
execution Markdown and ontology alongside the new views. Knowledge-bound Chat
HTML is excluded from persistent browser snapshots, while the server transcript
and existing three-expanded-message interaction remain intact. Retired graph
relation summaries are not polled, and relation review cards/links are absent.
Operator Attention covers approvals, agent questions and runtime faults, not
retired relation queues. See the [Knowledge Agent](../../../system/agents/knowledge_agent.md)
for the current workspace and API boundaries.

New run/session identifiers use [date, KST time, and the known purpose](../../../system/runtime/logging.md#readable-run-and-session-names).
An already-created planning session or run keeps its identity when the operator
later selects a mode; this naming change does not replace the canonical Setup store.

The Setup dock renders the current planning session's server-canonical
Experimental Setup blocks. Long content scrolls within the dock; it does not
move or resize Chat.

`Edit` opens the existing Orchestrator Chat with the selected
`block_id` and revision as context. The click does not send a message, propose
or confirm a value, or start a run. Chat-originated edits and Setup-originated
edits use the same canonical server state, rather than a selected historical
report. Draft, confirmed, effective, validation, application, and availability
are separate displayed facts. An unknown owner availability must remain
`unknown`; a descriptor or an editable field is not a readiness badge.

The supported portable owner proposals include `research.goal`, `bo.parameter_space` and `bo.acquisition`. Their availability depends on the registered fields of the selected graph. The chat proposal can also include schedule, printer and QM100T inputs. A device setting that needs its own review is not silently copied as an owner approval.

1. The owner validates a draft before storage.
2. Explicit confirmation schedules it for the next new run, without changing the current run.
3. New-run admission validates all confirmed settings from one snapshot.
4. Same-owner values are combined before owner effects; readback completes before the affected runtime path.

Other owners require the matching adapter, validation and readback. Settings-specific proposals retain their separate review path. Confirm and Discard never start a run.

Rejected, failed, unknown, or partial receipts remain visible holds. An ordinary
retry preserves the original failed-run inputs and does not repeat a successful
owner; only an explicit replacement confirmation may supersede the hold.

## Named setup versions

The [setup snapshot](../../../runtime/app/setup_inputs.py) records the resolved graph ID, name, version, digest, node and edge counts and stages. The selected experiment revision owns the exact graph. The editable values come from explicit drafts or confirmations. Read-only fields and device review tickets are excluded from automatic restoration.

**Load as draft** checks the graph ID and digest, validates the destination owners, then opens a fresh planning session. A changed graph must be reselected at its saved version. **Use current settings** is for a matching graph with changed equipment or experiment settings. The chat shortcut requires an exact saved name and hands changed settings back to the library for review.

Loading a named setup never claims an earlier run checkpoint. It creates fresh proposals. The **Planning · not started** card can already show the goal, material, geometry, schedule, printer count and UTM parameters. Check **Draft inputs** and the visible review actions separately from approval totals.

## Report and Backend Boundary

Operator reports show decisions, measured results, artifacts, warnings and next
actions. Raw prompts, tool payloads and technical traces belong to Backend Trace.
Missing measurements remain missing; synthetic chart values are not a substitute.
Device configuration stays in its existing workspace rather than being moved
into the Live GUI report surface.

## Verification Scope

The isolated 22 December browser check saved graph versions 1.0.0 and 1.0.1 and reloaded the first after a process restart. Its digest matched and the graph retained 19 nodes and 73 edges. The filtered map showed 49 visible links. The three editable proposals returned for review with the run idle. The counts apply to this fixture.

For changes, check the [setup API tests](../../../runtime/tests/integration/test_research_setups.py), the [browser controls](../../../runtime/web/static/research_setups.js), and [Live evidence](../gui.md#live-cards-and-tool-evidence). Compare run, cycle and agent when an event arrives late. Preserve scroll position, keyboard access and the separation between stored inputs, report data and device effects. The [September verification](../../../system/runtime/evidence/2026-09-12-orchestrator-dynamic-setup-verification.md) records earlier owner contracts.
