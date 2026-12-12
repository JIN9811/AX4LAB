---
doc_type: design
subtype: feature
status: active
authority: proposal
audience: [developer, operator]
scope: [live_gui, operator_interaction]
summary: Separate casual conversation, orchestration and reviewed code changes in Live.
decision_status: approved
related_docs: [system/standards/operator_interaction.md, docs/gui/gui.md]
supersedes: []
---

# Live conversation and orchestration

Keep the Live header, emergency controls, agent navigation and dock in place. Show the cycle position only when the runtime reports a total. Separate selection from running status in the agent list. The central pane switches between the existing ORC dashboard and a full conversation. The latter has three modes:

- Chat is a bounded, read-only conversation on the selected endpoint. It never enters the planning message classifier.
- ORC uses the existing runtime conversation and its own controls, setup, approvals and attachments. It is the only mode that can submit planning commands.
- System reads selected tracked UI sources and Guardian evidence locally. A model can propose one exact change, tested in a disposable isolated copy. Only a reviewed, still-current BO chart style change can be applied on idle main. No command input, secret files, device actions, server restart or automatic commit.

Mode changes must preserve drafts and scroll without sending anything. Session, run or endpoint changes invalidate private conversation context. Replay stays read-only. See the [interaction rules](../../../system/standards/operator_interaction.md).

## Shared destination and Chat memory

The operator can submit all three lanes independently. One selected text endpoint, no silent failover, and the existing two-slot scheduler serve those requests. System source and Guardian context stay local; off main only reading is allowed. A reviewed Wiki is public context, not an action. Chat memory starts off and needs explicit browser opt-in and confirmed saves. It never grants setup access or shares the planning principal. Turning it off retains saved items while dropping recall from subsequent prompts.

System can send individual public questions with public Wiki context to an API after confirmation, without code or prior turns. Chat can opt into a separate memory for each secure API destination. Local records are never copied to the API. Neither ORC nor System uses this Chat profile.
