<!-- atr-doc
doc_type: design
subtype: feature
status: active
authority: proposal
audience: [developer, operator]
scope: [live_gui, operator_interaction]
summary: Single-operator continuity for Live research and reviewed plans.
decision_status: approved
related_docs: [docs/superpowers/specs/2026-12-13-chat-research-tools.md]
supersedes: []
-->

# Continue Live research across browsers

## Outcome and boundaries

One operator can resume a research conversation after reload, in another
browser on the same PC, or after a server restart. No account screen. This is
not an identity system. Assume one trusted user of the local workstation.
Use a private directory under the server memory root, never a public asset.
Direct loopback clients on loopback origins only; other clients retain temporary
chat. No change to Knowledge identity, Memory opt-in, execution, approvals,
machine access, experiment routing, or public System and external search restrictions.
The runtime remains the sole authority for the shared ORC transcript and active
draft. Switching chats must not replace an active run or restore approvals.

## Approaches

The operator chose server persistence over browser-only history or manual
exports, then specified a single user. A single local workspace with named
threads avoids new account or sharing mechanisms. Browser storage cannot
cover two browsers. Per-user authentication is a prerequisite for future LAN
sharing, not part of this change. Prefer extractive compression over an extra
model request: predictable time, no additional credentials or model services.
Prior context is untrusted background, never evidence of approval.

## Flow and gates

1. Live Chat opens the latest saved conversation with a compact history
   control for new, resume, delete and temporary conversations. Persist text,
   drafts and plain replies; do not store files, secrets, cookies, actionable
   tools, executable diffs or approval tokens. Keep Chat and System separate.
   Restore original text, including math. Use revision checks to prevent stale
   browser writes; failed saves remain visible and recoverable. Keep model
   context scoped by destination, memory revision and conversation. A restored
   history is never automatically sent to a different endpoint.
2. Keep recent questions and answers within the existing four-pair and field
   limits. For longer threads include a bounded extract of earlier goals,
   measurements, corrections and current-query matches. Do not discard original
   turns. Keep the context budget independent of conversation length. Do not
   forward compressed history to public System requests, direct searches or ORC.
   Restore Chat text only. System source, drafts, search results, tool actions,
   attachment turns and credential-like turns remain temporary. Show omissions.
   On session, run, destination or Memory-revision changes, older text is
   display-only. Do not retarget pending work or auto-submit a recovered brief.
   Treat a new conversation as a new context, not a runtime reset.
3. Auto-save the four research fields, pending suggestions and comparison
   rows (six maximum) with the thread. Restored comparisons are descriptive;
   verify again against the current setup before trusting. Do not auto-submit
   the brief. Use visible steps from draft through recheck and preview to
   review readiness. Distinguish a compiled route from a matching installed
   graph. Explain holds and link to fixing them in the current ORC, setup or
   IDE, retaining the affected stage/operation when known. Mobile must keep
   next actions reachable without covering the composer.
4. Live Canvas stays read-only for a proposed route. Distinguish proposal
   revision and layout revision. Show hold reasons and return to ORC. Use
   real checked stage, binding, setup and metric evidence and clearly labelled
   recorded data where available, never fabricated results. Compare proposed
   stages, conditions and metrics with saved alternatives, without copying
   approvals. Show missing data explicitly.
5. In System distinguish source checks, application to disk and what is
   verified loaded. No automatic activation, restart, commit or new write
   authority. Add an offline deployment check comparing expected source,
   template links, static dependencies, registered routes and digests against
   a selected deployment root, without exporting private state or modifying
   operators' worktrees. Run it on a staged copy first.

## Verification

Use isolated test stores, browser reload and a second browser context, route
and memory changes, simultaneous edits, connection failures, long Korean
and English threads and mobile layouts. Check direct external calls do not
include history. Test stale ORC, Canvas evidence and return navigation,
System no-restart behavior and drift detection. Keep equipment idle. The
builder chooses internal storage format, limits, field layout and tests.
