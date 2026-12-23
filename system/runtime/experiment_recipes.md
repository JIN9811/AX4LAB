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
  - runtime/agents/analysis/research_protocols.py
  - runtime/experiments/disconnected_lab/sea.py
  - runtime/web/templates/planning.html
last_verified: 2026-12-22
verified_against: d6df050 and isolated local rehearsal
related_docs:
  - runtime/install/README.md
  - docs/tutorials/experiment_recipes.en.md
supersedes: []
-->

# Experiment recipes: scope and extension

[Walkthrough](../../docs/tutorials/experiment_recipes.en.md) · [한국어](../../docs/tutorials/experiment_recipes.ko.md) · [Runtime IDE](runtime_ide.md)

A recipe describes a deterministic calculation and the minimum owner handoffs needed to reach it. It is not an executable package. Rehearsal neither replays a prior run nor enters the running graph. The sole supported specimen family in v1 is compression of a prepared specimen.

## Boundaries

1. **Discovery.** The CLI reads installed declarations and the bundled graph. Live uses the applied graph, active owners and scoped reports. A binding must match a unique dispatch node, owner, module, handler, capability and contract version. A deployed skill count alone cannot qualify a worker, fixture or sensor.
2. **Resolution.** The **Before transfer** path simulates pickup detection, transfer, placement verification, compression, analysis and Guardian review. **Placed specimen** begins at compression and has three steps. **Loading curve** begins at analysis and has two. Only the last accepts custom points. Missing bindings block the rehearsal.
3. **Computation.** An in-memory LangGraph calls local rehearsal functions. Analysis calculates a value from 2–16,384 finite points on the loading branch. The first displacement and force must both be zero. Displacement increases strictly and force stays nonnegative. The curve must cover half the entered height. The endpoint is linearly interpolated, and the first tied peak determines peak position. N·mm equals mJ. SEA divides loading work in J by mass in g.
4. **Handoff.** A compatible reviewed itinerary can seed the route and metric. Check dimensions, objective and mass again. **Use in brief** copies settings into an editable question and conditions. **Create draft** submits that brief. [Experiment setups](../../docs/gui/gui.md#save-and-load-an-experiment-setup) record research inputs against a graph version. [Saved runs](../../docs/gui/run_resume.md#saved-runs) handles interrupted executions.

### Numerical scope

For the 20 mm z-axis example, the synthetic curve reaches 200 N at 10 mm. The five checks yield 200 N, 10 mm, 0.5 strain, 1,000 mJ and, with 10 g, 0.1 J/g. Peak force and SEA have planning protocols here. The three additional checks exercise numerical calculations only.

[The illustrated exercise](../../docs/tutorials/experiment_recipes.en.md#2-change-the-measurement-in-live) uses the rehearsal API. `physical_ready` and `execution_enabled` remain false. Keep the recipe checksum separate from the result digest. The latter also covers graph, bindings, source, points, measurement and trace. Reloading a recipe clears custom points. Select the original curve to reproduce an `unverified_input` result.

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
