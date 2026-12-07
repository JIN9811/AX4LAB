<!-- atr-doc
doc_type: design
subtype: feature
status: active
authority: proposal
audience: [developer, maintainer]
scope: [agent_decisions, llm_memory]
summary: Extend native decision transport without changing experiment authority, and right-size the existing model cache.
decision_status: approved
related_docs: [system/runtime/agent_harness.md]
supersedes: []
-->

# Native Agent Decisions and Bounded Model Memory

## Summary and scope

The requested extension keeps AX4LAB's module ownership and experiment graph.
Native provider tool calls carry decisions into the existing owner validators;
they do not expose arbitrary device, shell, filesystem or network execution.
One existing Gemma deployment serves up to two admitted LLM requests.

## Contracts

- Extend actual decision tools in Orchestrator, Specimen, Vision, Manipulation,
  Equipment, Analysis, Knowledge (including source curation), and BO. Retain
  the existing Design path. Guardian advisory text, fixed planning/authoring
  schemas and numerical/report rendering remain their existing formats.
- A single response selects one currently admitted owner action. Preserve
  exact argument, evidence, proposal, scope, freshness and effect validation.
  Native failure must not silently retry through another protocol/provider.
- Existing text mode and TEST/virtual behavior remain supported. Activation
  is explicit and visible in the installed module configuration; no model-name
  inference, secret-bearing state or provider-priority changes.
- Shared concurrency, context admission and endpoint handling must work for
  both registered API and local routes. Do not nest task permits or hold a
  decision timeout across an actual fabrication, workflow or robot action.
- Out-of-graph authoring and cross-owner reviews need their own explicit
  scope. Do not inherit another owner's allowlist or claim they are covered
  by a graph task when they are not.
- Bounded images remain attached in original order with the existing hash
  and freshness checks. Do not drop them to pass a text-only context budget.
- Retain compact existing evidence and complete local audit records; never
  truncate mandatory contracts to fit memory or invent missing observations.

## Model memory

Start with an explicit 8 GiB KV cache on the existing Gemma deployment while
retaining its 32768 context, NVFP4 weights, FP8 cache and MTP configuration.
Validate two overlapping near-32K text requests, native tools and memory
headroom. Increase the cap or restore the previous setting if validation
fails. Distinguish KV reservation, actual token occupancy, GPU allocation and
host available memory on unified-memory hardware.

## Verification boundaries

Offline owner-contract regressions precede deployment. No experiment or
equipment action is part of validation. Near-32K text success does not prove
worst-case multimodal/VLA co-residency. Report excluded response formats and
unverified hardware paths explicitly.
