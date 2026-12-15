<!-- atr-doc
doc_type: design
subtype: architecture
status: active
authority: proposal
audience: [developer, operator]
scope: [runtime, live_gui]
summary: Select a versioned experiment across Run Control, Runtime IDE and Live.
decision_status: approved
related_docs: [system/modularity.md]
supersedes: []
-->

# One experiment selection

Keep installed graphs intact. A browser-only graph switch leaves Setup and Run on a different contract; overwriting the default also destroys reproducibility. Instead, add an operator-local library of immutable Experimental Packages. Run Control lists installed graphs and revisions, opens a new Chat/ORC plan or the IDE, and previews the actual selected graph. Save as a new revision from the IDE or the currently sealed ORC review. Never synthesize missing edges. Unbound proposals remain review-only with reasons. The supported boundary is the existing compiler and installed handlers, not arbitrary generated Python.

Reuse PackageService and module revisions, device and skill inventory, Setup ownership, Objective/BO evidence and graph dry-run. An explicit local, idle selection pins identity across Live, Setup and Run. Do not switch under an active, paused or approved run or silently transplant a previous session's receipts. New packages capture references, not credentials or approvals. Recheck changed inputs before dispatch. Existing installed flows remain available; a review does not grant live or test execution. Preserve the disconnected reviewed-run boundary. An operator-authored graph uses the existing graph contract and gate policy; missing prerequisites are visible before launch. Selection and dry-run never move devices. Replay is independent.

ORC revisions and descendants remain sealed for disconnected review; the existing reviewed-run action must recheck the current review. Installed/IDE revisions with changed dependencies require a new explicit version, never a silent rebase. Selection is controller-scoped until restart. Switching creates a fresh idle planning context and preserves previous evidence; selecting the same revision is idempotent. Explicitly confirm before switching. Never auto-restore authority.

Verify isolated saving, selection, changed dependencies, non-default execution handoff, rejection cases and the operator path from main to IDE to Live. No hardware or live experiment during verification.
