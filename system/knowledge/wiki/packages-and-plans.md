---
{"topic_id":"packages-and-plans","owner":"documentation","source_refs":["system/modularity.md","docs/gui/gui.md"],"source_revision":{"system/modularity.md":"f966788a2e181401f347c2699b6b6dc8d4b2d0d96082824bfce6cbe56520eb01","docs/gui/gui.md":"57704da36802c3397df2e668ef6a5c9d467fdcb209849586416a412ff6943955"},"verified_at":"2026-12-22T23:17:41+09:00","applicability":"Public AX4LAB reference: packages-and-plans","status":"reviewed"}
---

# Packages and Plans — Configuration and Ownership

Modularity separates configuration from execution ownership. Importing a package does not install, connect or run equipment.

| Concept | Responsibility |
|---|---|
| Agent Module | Agent backend, settings, execution definition and Report |
| Agent Package | Module version, owned files and bridge dependencies |
| Device Bridge | Provider connection, protocols, tools, state and effects |
| Experimental Package | Graph/agent references, attachments and detached setting drafts |
| Orchestration Plan | Graph participants, conditions and handoffs |
| Owner Plan | Supported Knowledge/Guardian configuration declarations |

## Which version ran?

The editable graph is a draft. Compare its module membership, package identities and applied configuration with the experiment record. The owner plan describes the allowed decision structure; an invocation records what happened within it. Editing a package draft is not evidence of a change to a running invocation.

In **Experiment setups → All inputs**, compare the LangGraph version, digest and experiment revision with the run record. A named setup can open a new planning session. For progress and results, return to the original run ID. See [versioned setups](experimental-setup.md).

## Connections

Experimental packages reference agent packages and attachments; agent packages reference required bridges. Registered agents and tools invoke bridges through the active graph.

ORC, KNW and GRD remain core platform owners with a different lifecycle from removable specialist packages. A bridge is neither another agent nor a decorative package element.

## Import and application

Import creates a detached draft. Validate only checks it. Explicit Apply uses existing versioned persistence. New runs bind the resulting snapshot; importing a package does not replace an active run's settings.

Knowledge plans configure supported scopes, sources and budgets. Guardian declarations supply advisory context, not changed stop rules, thresholds or interlocks. Absent declarations retain existing defaults.

![Package references and execution ownership](../../../docs/assets/modularity/contracts.svg)

Dashed lines denote configuration references; solid lines denote execution relationships. This does not imply a remote installer, marketplace or arbitrary code hot swap.

[Modularity reference](../../modularity.md), [run contracts and Setup](experimental-setup.md).
