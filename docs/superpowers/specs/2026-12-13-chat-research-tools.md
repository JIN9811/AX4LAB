<!-- atr-doc
doc_type: design
subtype: feature
status: active
authority: proposal
audience: [developer, operator]
scope: [live_gui, operator_interaction, knowledge]
summary: Let Chat consult public research and existing AX4LAB evidence, then offer reviewable drafts to System and ORC.
decision_status: approved
related_docs: [docs/superpowers/specs/2026-12-12-live-chat-design.md, docs/superpowers/specs/2026-12-13-experimental-planning-design.md, system/modularity.md]
supersedes: []
-->

# Research tools and explicit Live handoffs

## Operator flow

Keep one Chat entry. Ordinary conversation stays text. If someone asks for a paper,
show the actual source, year, link, DOI if available, and whether a title,
abstract or full text was read. Separate study facts from the operator's
observations. Let the operator pick references for an editable Research brief.
A result is not evidence of execution. If no source was found, say so.

For “compare to our run”, use only existing data in scope, label the run and
cycle, distinguish missing values from zero, and never imply a device was probed.
For “change that setting”, show an editable request with **Open in System**.
One click opens the destination with just the displayed request. Preserve the
original thread and existing drafts; an occupied composer must not be silently
overwritten. A change to a parameter in a research proposal is not a request
to edit the system. Use the same draft-only transfer to ORC for experimental
work; **Create draft** remains a distinct, explicit planning action.
Opening a tab never sends a message, changes configuration, approves or runs.

## Approaches and contracts

- The operator chose read-only Chat and System for changes instead of applying
  changes from Chat. Direct unrestricted dispatch would also expose destructive
  tools and device jobs. A menu of links alone cannot answer research questions.
- Use typed native calls on the selected Gemma or API endpoint. Keep the existing
  two-slot scheduler and session/run/endpoint checks. Bound evidence, external
  time and follow-up calls. Only validated server-owned operations can supply
  evidence. Never trust model links, generated source identities or quoted
  instructions. Never add tools to System, Replay, attachments or the
  experiment loop as a side effect of Chat.
- Reuse Knowledge sources, Wiki, opt-in memory, run reviews, recorded owner
  reports and module/graph contracts. Cover all installed owners through
  scoped reads or a relevant workspace link, with no dynamic command execution.
  Show retained analysis, BO, specimens, telemetry, issues and artifacts where
  available. Treat bridges, approvals, code changes, job launches and other
  effects as owner-only; System retains its current narrow authority. Do not
  present a link to a workspace as an operation performed.
- Extend Knowledge with web search via configured Tavily/Serper, literature
  discovery via public academic catalogs, identifier checks and bounded reading
  of openly accessible papers. Restrict retrieval to approved providers and
  identifiers. Use code-owned provider bindings for Crossref, OpenAlex and
  arXiv. Only accept full text from a supported open repository by validated
  repository identifier. New providers require reviewed code. Auto-search
  public topics when evidence is missing, current or explicitly requested.
  For mixed or ambiguous topics require review of an editable query; never
  send transcripts, private Wiki content, operator data or run artifacts to
  search engines. Keep local evidence local unless an existing explicit
  destination consent permits sharing. Respect disabled providers and rate limits.
- Fit existing chat replies with compact sources and only relevant actions.
  Stale results cannot move between scopes. Keep evidence separate from user
  instructions. Preserve the editable brief, manual buttons and existing
  authority checks. Do not add a permanent new panel.

## Verification

Exercise actual provider adapters with fixture transports and the local model
when already available. Test a mixed discussion, empty/blocked sources, stale
responses, source selection, occupied composers, explicit transfers and unchanged
execution state. Check the shipped desktop and mobile templates. No hardware
commands or external transmission of private data. The builder owns internal
filenames, wording, limits and iteration order within those constraints.
