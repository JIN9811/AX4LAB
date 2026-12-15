<!-- atr-doc
doc_type: reference
subtype: runtime
status: active
authority: descriptive
audience: [operator, researcher, developer]
scope: [experiment_recipes, live_gui, module_contracts]
summary: Rehearse a compression route and reproduce a result without equipment.
source_of_truth:
  - runtime/app/experiment_recipes.py
  - runtime/graphs/recipe_bindings.py
  - runtime/agents/analysis/compression_rehearsal.py
  - runtime/web/static/experiment_recipes.js
  - runtime/tests/unit/test_experiment_recipes.py
last_verified: 2026-12-14
verified_against: isolated numerical rehearsal and Live browser fixture
related_docs:
  - runtime/install/README.md
  - docs/tutorials/experiment_recipes.en.md
supersedes: []
-->

# Experiment recipes: scope and extension

[Walkthrough](../../docs/tutorials/experiment_recipes.en.md) · [한국어](../../docs/tutorials/experiment_recipes.ko.md) · [Runtime IDE](runtime_ide.md)

A recipe describes a deterministic calculation and the minimum owner handoffs needed to reach it. It is not an executable package. Rehearsal neither replays a prior run nor enters the running graph. The sole supported specimen family in v1 is compression of a prepared specimen.

## Boundaries

1. **Discovery.** The offline CLI reads installed declarations and the bundled graph. Live reads its applied graph, active owners and scoped reports. A binding must match the unique dispatch node, owner, module, handler, capability and orchestration contract version. Selection metadata and deployed skill counts do not certify a worker, calibration, fixture or sensor.
2. **Resolution.** The starting evidence selects the chain: specimen → target → transfer → placement → curve → measurement → review. A placed specimen starts at placement; curve-only starts at curve. Each step consumes the previous step's output. The two Vision operations serve different purposes. A missing owner blocks the rehearsal; missing physical evidence does not block an example.
3. **Computation.** A separate in-memory LangGraph invokes only local rehearsal functions. Only Analysis computes a measurement; receipt handoffs and Guardian review are simulated. The loading branch must start at zero and cover half the entered gauge length. Use linear interpolation at that boundary and the first maximum for ties. N·mm equals mJ. SEA divides work in J by specimen mass in g. The rehearsal registry adds peak position, peak strain and work without changing Run admission.
4. **Handoff.** A compatible reviewed itinerary can seed route and metric. The user must check example dimensions, direction and mass. Reverse transfer copies conditions, not results, into the editable brief. No route submission, activation or approval occurs on transfer. A new physical review must independently resolve its measurement sources, current setup, graph, owner reports and safety gates.

## Read-only API

| Request | Response |
|---|---|
| GET `/api/planning/recipes` | Installed bindings, graph fingerprint, aggregate equipment metadata, protocols and templates. |
| POST `/api/planning/recipes/rehearse` | Supply a `recipe` from `examples`; optionally include `points` for analysis. Returns issues, a physical checklist, and, on success, trace, value, source and result digest. |
| POST `/api/planning/recipes/import` | Send the exported document directly. Parse and check its checksum, then call rehearsal against the destination graph. |

The portable schema is `ax4lab.experiment-recipe.v1`. It excludes equipment identities, credentials, files, measurements and approvals. SHA-256 detects changes, not authorship. Compare the result digest only for the same configuration, registry bindings, graph, inputs and source category. Keep the original data separately. CLI exit codes: 0 rehearsed, 1 missing prerequisites, 2 invalid arguments or input.

## Adding support

- Declare the operation on its installed owner and the dispatch module. Add the rehearsal input/output claim and workspace link to `graphs/recipe_bindings.py`. Do not import user-provided Python or dispatch hardware handlers. Branching contracts need a new resolver; v1 rejects ambiguity.
- Add a metric with canonical units and requirements to Analysis, a calculator, and coverage tests for the window boundary and invalid data. Qualifying execution is separate work. Do not add a simulated producer to the approved Run registry.
- New Qmesys profiles opt into the installed `qm100t` module at creation. Their unique local IDs scope skills, workers, evidence and retries. Existing generic names never opt in implicitly. Commission the worker, skill versions and RAW collection independently.
- The registry key is (skill ID, version), **not** (profile, skill ID, version). Two profiles cannot simultaneously deploy the same required QM versions in one registry. Preflight includes both recovery stops. The active run binds a single worker for measurement, skill dispatch, RAW retrieval and cancellation; a deployment change cannot redirect a step.
- A rehearsal resolves the YAML identity, handler and phase I/O from the same local declarations as its dispatch rows. The placement, transfer and compression phase contracts enter the binding digest. Missing or incompatible handoffs block the route before calculation.
- System's five eligible frontend targets run their own suites in temporary copies. Review does not authorize edits. Only the restricted BO presentation subset is eligible for one-time local application after a fresh check. Remote providers receive only explicitly public questions.
- Update the positive distribution manifest, include browser resources and verify the extracted wheel plus its bound resources. Use the isolated Live tests and the run-binding tests before deployment. No test in this walkthrough qualifies physical operation.
