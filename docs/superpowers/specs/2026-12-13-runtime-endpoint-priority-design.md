<!-- atr-doc
doc_type: design
subtype: architecture
status: active
authority: proposal
audience: [developer, operator]
scope: [runtime, live_gui]
summary: One local-first routing decision for AX4LAB inference.
decision_status: approved
related_docs: [docs/gui/gui.md]
supersedes: []
-->

# Runtime endpoint priority

Use one runtime decision for Live Chat, ORC, System, inherited agent requests,
the harness, and the model displayed by the GUI. When both providers are
enabled, use the configured local role if its model is actually served; use
the enabled API when that model is offline. Never switch a submitted request,
send local history to a new destination, or overwrite operator-selected routes.

## Approaches

Independent decisions in each screen drift from the agent runner. Disabling the
API when loading a model changes saved credentials and breaks automatic recovery.
Instead the runtime owns readiness and selects a destination before dispatch.
Consumers display or enforce that decision. Do not depend on a specific model
name, run hardware, load another model, or change experiment admission.
