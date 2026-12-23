<!-- atr-doc
doc_type: reference
subtype: system
status: active
authority: descriptive
audience:
  - researcher
  - operator
  - developer
  - maintainer
scope:
  - modularity
  - packages
  - agent_modules
  - device_bridges
  - core_owner_plans
summary: Reader-facing map of the implemented module, package, bridge, configuration, and core-owner plan boundaries.
source_of_truth:
  - runtime/agents/core
  - runtime/agents/module_contract.py
  - runtime/agents/module_discovery.py
  - runtime/graphs/schema.py
  - runtime/graphs/module_store.py
  - runtime/packages
  - runtime/app/main.py
  - runtime/app/routes/runtime_modules.py
  - runtime/app/routes/graph_editing.py
  - runtime/app/control/contracts.py
  - runtime/orchestrator/langgraph_runtime.py
  - runtime/web/static/runtime_ide.js
  - runtime/web/static/experimental_packages.js
last_verified: 2026-09-29
verified_against: dd0d772472d5d44bfef690e6258fc62270192b96
related_docs:
  - runtime/packages/README.md
  - system/agents/README.md
  - system/device_bridges/README.md
  - system/runtime/runtime_ide.md
  - system/retained-history/superpowers/specs/2026-09-13-package-agent-bridge-modularization-design.md
  - system/retained-history/superpowers/plans/2026-09-14-core-plans-and-modularity-guide.md
supersedes: []
-->

# Modularity Reference

## Status at a Glance

| At a glance | Current implementation |
|---|---|
| Core | Orchestrator, Knowledge, and Guardian remain bootstrap-registered platform owners, not removable specialist packages |
| Specialist owners | Design, Specimen, Vision, Manipulation, Equipment, Analysis, and BO expose installed Agent Package metadata |
| Device integration | Device Bridges own provider connections, commands, status, and effect boundaries; packages only reference them |
| Package exchange | Experimental Package export/import carries a graph, package references, bindings, and detached module configurations |
| Core owner plans | Optional Knowledge/Guardian `module.owner_plan` declarations can be validated and explicitly applied for future runs |
| Runtime | The existing graph and LangGraph run loop select work; each new run pins its module configuration snapshot |
| Verification scope | Controlled model/equipment substitutes and browser/API checks cover the current contracts; no new hardware result is claimed |

## Summary

AX4LAB modularity separates four questions: who owns a capability, how it is
described, how an experiment composes it, and what actually executes it. This
keeps an agent's reasoning and UI close to its owner while leaving shared graph,
storage, policy, and device-control services in their established locations.

Modularity is a contract boundary, not a promise that every folder can be
hot-swapped. A Package describes composition. The active graph and registered
runtime still decide what runs, and a Device Bridge remains the only module that
can cross its declared provider or equipment effect boundary.

## Scope and Source of Truth

Executable code, checked-in graph/module configuration, registered handlers
and tools, and persisted run evidence are authoritative. Source inspection
and the controlled-runtime checks below do not certify hardware behavior. The
[archived architecture Design](retained-history/superpowers/specs/2026-09-13-package-agent-bridge-modularization-design.md)
records the preceding development decisions; it does not override the current
implementation described here.

## Terms and Relationships

| Term | Owns or describes | Relationship to execution |
|---|---|---|
| Core agent | Platform coordination, knowledge, or mandatory safety policy | Bootstrap-registered; not installed or removed as a specialist package |
| Agent module | One owner's backend, execution catalog, presentation, configuration, tests, and evidence contract | Registered handlers execute only when the active graph invokes them |
| Device Bridge | A provider/device protocol, tools, status, configuration, and effect boundary | Executes only through registered tool/bridge paths and existing gates |
| Agent Package | Installed metadata for an agent module, version, owned files, and bridge dependencies | Reference/composition only; it is not an executor or installer |
| Experimental Package | A portable experiment draft containing graph, Agent Package references, bindings, and `module_configurations` | Import is detached; later graph/module application remains explicit |
| Orchestration Plan | The existing orchestration graph | Selects participants, conditions, and handoffs through the existing runtime |
| Owner Plan | Optional strict declaration inside a Knowledge or Guardian module configuration | An owner interprets supported settings from the run-pinned module snapshot |

## Ownership and Composition

![Contract ownership and composition: package references are dashed while runtime execution is solid](../docs/assets/modularity/contracts.svg)

**Figure Modularity-1.** Agent and Experimental Packages describe references;
the existing graph, registered owners, tools, gates, and Device Bridges own the
runtime path. The figure's scope is current contract composition, and its
evidence boundary is repository inspection—not a live device or provider run.
[Editable DOT source](../docs/assets/modularity/contracts.dot).

Core and specialist owners share common base, registry, graph, API, and storage
contracts. They differ in lifecycle: specialist modules can appear in installed
Agent Package metadata, while Orchestrator, Knowledge, and Guardian remain
platform-owned. Applying a Knowledge or Guardian declaration changes supported
future-run inputs; it does not make that core owner removable or package-activated.

High, Middle, Low, Guardian/Safety, and Knowledge/Evidence are responsibility
areas inside owner documentation. They are not a mandatory five-step pipeline.
The explicit edges in the active Orchestration Plan remain the execution order.

## Code, Frontend, Configuration, and Storage

Ownership remains visible without moving every service into a new directory:

```text
agents/core/{orchestrator,knowledge,guardian}/  # core backend + owned frontend
agents/<specialist>/                            # specialist backend/module/frontend
device_bridges/<bridge>/                        # bridge, providers, tools, UI refs
packages/agents/<agent>/package.yaml            # installed composition metadata
graphs/modules/<owner>/{module.yaml,ui.yaml}    # active config + presentation
web/{templates,static}/                         # shared Runtime IDE / Live hosts
memory/module_versions/<owner>/                 # immutable module versions
runs/<run_id>/                                  # pinned runtime evidence/artifacts
```

Shared knowledge, learning, policy, API, and storage services stay in their
existing top-level packages and are referenced by their owners. A package does
not copy those services or take ownership of run artifacts. Experimental Package
import remains browser-memory draft state until an existing save/apply route is
used; credentials, local connection values, executable/file payloads, and live
runtime snapshots are outside the portable contract.

### Live card and layout contract

- Use the shared `renderDashboardCard` host. Give a native report card an
  owner-local `cardId`; a validated `liveSlot` is already an ID. Never use a
  translated label, list index or CSS selector as a persistence key.
- Declare built-in title, kind, width and protection in
  `runtime/app/live_card_registry.py`. An installed `ui.live` slot must pass
  `validate_live` and be registered in `app/live_slot_registry.py`. Slots
  without a specialized card definition appear as custom cards. A profile
  cannot add renderers, change inputs, create subscriptions or grant actions.
  Keep Guardian, recovery, approval and mandatory controls fixed.
- Use `live_cards.js` and `live_cards.css` for shell and layout. The desktop
  grid has 12 columns, 10 px gap, 10 px surface corners, 6 px control corners,
  1 px outlines, 12 px body inset (8 compact), 14 px title, 13 px values and
  11–12 px supporting labels. Keep plot, camera and chat internals native.
  Preserve selected sections, focus, scroll and mounted evidence on refresh.
- `GET /api/live-canvas` returns capabilities and profiles. POST a candidate to
  `/api/live-canvas/validate`; PUT it to `/api/live-canvas` to activate for the
  next run (revision conflict: 409). An ordered page contains editable rows
  only: `id`, `span`, `label`, `density` and `hidden`. Storage is server-local
  in the memory root, limited to 12 profiles and 12 previous revisions.
  After graph and Setup filtering, the optional canvas is part of the frozen
  presentation digest. An old run without a canvas retains its native report.

## IDE, Package, and Owner-Plan Lifecycle

![Module Management with Analysis selected](../docs/gui/assets/screenshots/2026-12-22/module-management.png)

The 22 December 2026 workspace shows the selected Analysis module. Open **Runtime IDE → Modules → Module Management** to inspect its descriptor, steps, evidence and configuration. Loading a module here leaves the active experiment unchanged. Compare graph attachment, package membership and activation separately.

![Live Canvas with card library and Orchestrator layout](../docs/gui/assets/screenshots/2026-12-22/ide-live-canvas.png)

Use **Modules → Live Canvas** for report layouts. To version the workflow, use **File → Save as experiment…** on the IDE's main graph tab. Review the saved package in Run Control, then save research inputs separately in Live. See the [GUI structure guide](runtime/gui/visual_structure.md) and [versioned setup walkthrough](../docs/tutorials/user_manual.en.md#setup-versions).

![Owner plan lifecycle from detached draft through validation and explicit apply to a pinned future run](../docs/assets/modularity/lifecycle.svg)

**Figure Modularity-2.** Import or editing creates a detached draft; validation
does not write, explicit apply uses the current module store, and only a new run
pins and consumes the result. The figure covers configuration lifecycle by
inspection and controlled tests; it does not show a run or device starting.
[Editable DOT source](../docs/assets/modularity/lifecycle.dot).

The Package Manager shows the current Orchestration graph as a reference, plus
Default/Configured controls for Knowledge and Guardian. `Validate Draft` calls
the existing module validator without persistence. `Apply for Future Runs`
uses the current module save/version path; applying does not start a run, active
run mutation is rejected, and an imported package never applies itself.

Knowledge supports its declared scope, corpora, source scope, applicability,
decision timeout, and step budget. Guardian supports only reference-only
advisory evidence context. Its operator-stop inputs, deterministic checks,
thresholds, gate precedence, and device interlocks remain outside configurable
owner-plan authority. With no declaration, both owners retain their legacy
behavior and do not emit synthetic plan evidence.

## Extension Example

Suppose a future `spectroscopy` specialist owner needs a vendor instrument. Its
agent module would register the existing-style handler and own its decision,
presentation, tests, and evidence contract. A separate spectroscopy Device
Bridge would own the vendor protocol and gated tool calls. The Agent Package
would reference that bridge dependency, while an Experimental Package could
reference the agent and a detached module configuration. The operator would
still attach and validate the agent in the existing graph, configure the bridge
locally, dry-run, and explicitly save the version before a later run could use
it. The package reference itself would never call the instrument.

## Compatibility and Current Limits

- Existing archives and packages without `owner_plan` remain readable and use
  the legacy owner path.
- The first declaration contract is v1-only and limited to Knowledge and
  Guardian settings validated by those owners.
- Remote installers, a public marketplace, hot code replacement, and concurrent
  execution of conflicting module versions are not implemented.
- Module management selection, package membership, graph attachment, module
  application, and run execution are distinct states.
- Static and controlled-runtime verification establishes interface behavior,
  not physical reliability, safety effectiveness, or scientific validity.

## Verification

Owner/module/package/API and browser checks cover invalid input, validation
without writes, explicit Knowledge-only application, default restore, export
and detached import. They use controlled model/equipment I/O and make no
physical calls. Recorded results, commands and boundaries are in the
[implementation and verification record](retained-history/superpowers/plans/2026-09-14-core-plans-and-modularity-guide.md).

## Related Documents

- [Agent and Experimental Packages](../runtime/packages/README.md)
- [Agent Reference Index](agents/README.md)
- [Device Bridge Reference Index](device_bridges/README.md)
- [Runtime IDE Reference](runtime/runtime_ide.md)
- [Package, Agent, and Device Bridge Design](retained-history/superpowers/specs/2026-09-13-package-agent-bridge-modularization-design.md)
