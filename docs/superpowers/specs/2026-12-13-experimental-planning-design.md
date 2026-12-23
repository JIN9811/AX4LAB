<!-- atr-doc
doc_type: design
subtype: architecture
status: active
authority: proposal
audience: [developer, operator]
scope: [runtime, live_gui, module_contracts]
summary: Carry an explicit research brief through the existing ORC route author, scientific review and installed graph checks.
decision_status: approved
related_docs: [system/modularity.md, docs/gui/gui.md, system/runtime/runtime_ide.md]
supersedes: []
-->

# Experimental planning in ORC

## Intent and choices

A researcher should be able to take a question discussed in Chat to an
inspectable experimental route without starting a run. Use the existing ORC
author, package contracts, Setup owners and LangGraph compiler. A second
planner would duplicate approval state. Turning Chat into an executor would
give casual messages unintended authority. The chosen approach keeps Chat
read-only and treats every authored route as a proposal.

## Workflow and contracts

1. **Brief.** Plan with ORC lets the user select, edit and confirm the exact
   research question, conditions, evidence references and unknowns to hand
   over. Only selected text crosses; never copy the conversation, implicit
   memory, attachments, System context or credentials. Keep drafts intact on
   failure. Invalidate the handoff on a changed session, run or destination.
   An explicit planning request is not consent, even if it contains "start".
2. **Discovery.** Use registered agents, operations, module packages, bridge
   and skill capabilities. Distinguish available data from an executable
   handler. Never infer equipment readiness from a connection. Expose inputs,
   outputs, constraints and missing bindings without executable model code.
3. **Author and review.** Keep the current intent, clarification, scoped edit,
   versioned evidence and deterministic scientific checks. Show user values
   separately from proposed protocol and verified owner settings. Check units,
   data ownership, adaptive feedback and measurement requirements. A scientific
   summary or past study is not a table of admitted observations.
4. **Presentation.** In ORC, show the active brief, version, phase, changes,
   blocking reasons and next action alongside Setup. Keep graph and read-only
   IDE review linked to the same revision. Recheck against current context.
   An elapsed timestamp is not a new design; a changed owner, binding, safety
   condition or stale reading must still invalidate readiness. No UI receipt
   grants execution. Keep Replay passive.
5. **Execution.** Keep separate explicit execution approval, versioned graph,
   exact applied Setup, Objective, evidence and module receipts. Existing live
   workflows stay unchanged. Agent-authored admission remains disconnected
   test only until each operation has an independently validated physical
   execution contract. Do not deploy by overwriting an operator checkout.
6. **Recovery and evaluation.** Reuse existing checkpoints and exclusive claims.
   A failed edit must not lose the previous plan. Never replay an uncertain
   physical action. Support review comparisons, export of non-authorizing
   evidence, bounded model calls and reporting of latency, revisions, holds
   and validation outcomes. Measure only results actually observed.

## First release decisions

The builder's defaults are to start a new brief only with no pending request,
keep clarification and edits in ORC, and treat typed references as unverified
researcher statements, never as resolved evidence. The active checkpoint and
its existing revision lineage survive reload. Comparison uses that lineage
and the current Setup, not parallel mutable sessions. Preserve the last good
draft on error. A missing required measurement or capability remains a hold.

The expanded release includes explicitly saved alternative reviews, editable
brief files and an offline comparative RPT. It distinguishes matched initial
questions and planning inputs from different conditions and unverified
imports. It does not install RPT in the experiment loop, infer missing
measurements, or imply a live success rate.

## Delivery order

First reconcile installed features and expose gaps, then connect brief,
capabilities, Setup, validation and IDE to one review revision. Next address
recovery and cost visibility; follow with opt-in alternatives, compatible
package reuse and comparative RPT benchmarks. Never migrate an older draft
silently. A release must be checked with isolated mock endpoints and no
equipment. The builder owns exact UI copy, module boundaries, field names
and regression fixture choice. Changes to physical device authority, running
a hardware test, replacing independent work in another checkout or sending
private data externally are outside this design.
