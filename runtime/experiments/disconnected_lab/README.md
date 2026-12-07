# Inspect a disconnected specimen run

Use the existing disconnected lab router in the verification namespace. Rehearsal records describe virtual printer readiness, two recorded arm commands and synthetic scale and compression samples.

## Review the final STL from Live

After Design publishes the specimen, open **Review virtual route** in Live. Check the specimen, Workspace revision, linked STL, SHA-256 and four registered rehearsal steps. Choose **Submit virtual route for review**. The route now awaits a separate decision. **Approve this virtual route** changes its status to **ready**. Both actions leave ordinary fabrication at its own gate.

If a submission loses its response, reload the review to read its persisted state. A changed design, competing review, safety hold or unknown stage outcome blocks the handoff. Use **View rehearsal trace** to inspect recorded effects when available.

## Inspect evidence through the API

1. To bind a saved Design Workspace revision, set `use_planning_design` to `true` in the existing review request. Its run and specimen must already have a final planning archive. The backend checks the design receipt and hashes the archived STL.
2. To include a precomputed FEM result in the review, supply its run-relative JSON path in `fem_result`. Approval binds the result digest. Changing those bytes or a referenced output invalidates verification.
3. Read `GET /api/runs/{run_id}/disconnected-lab/provenance`. Each completed stage lists its receipt digest, artifact path, attempt and original queue jobs. Use the existing run artifact-file route to open a relative path. In the transfer receipt, each arm's recorded goal carries the queue job ID and the serialized owner's command ID.

The CAS receipt holds the submitted tare and gross samples. Its net mass uses kg. The UTM receipt contains the derived curve and refers to the original synthetic CSV. A missing CAS raw file, FEM record or historical job list appears as `null`. A recorded arm command has no physical transmission. Queue job references are scoped to their run, stage and attempt.

FEM comparison reads the native `fea_result.v1` with its existing `sim_id`, `job_id` and `specimen_id`. Its `provenance` must identify the same run and exact `design` returned during review, specify `fidelity: fem` and declare `synthetic_fem` or `recorded_fem`. Set `artifact_sha256` to a mapping from populated FEA URI field names to their SHA-256 values. Include at least one output. All URIs are run-relative files. A synthetic result declares solver kind `synthetic`. A recorded solver result declares kind `solver`, solver name and version. This verifies recorded files and declared lineage; solver execution and physical measurements require independent evidence.

For an existing completed route without a prebound FEM record, the same GET accepts `fem_result` as a read-only comparison parameter. It leaves the approval and checkpoint intact. A mismatched design, scope or file returns HTTP 409.

## Admit a loading-work observation

Activate a validated, previewed and approved Objective Registry expression for the single metric `specific_energy_absorption_j_per_g` with direction `maximize`. The disconnected reader supports this versioned entry in the objective's metadata. Select the loading axis in the archived STL frame.

```json
{"sea_protocol":{"method":"loading_work_per_source_mass.v1","axis":"z","strain_interval":[0,0.5],"geometry_reference":"final_stl_bounds_mm"}}
```

Live virtual review displays the objective hash and travel interval when this protocol is active. A submitted API route opts in with `use_planning_design: true` and `sea_objective_hash`. Review checks the final STL span on the selected axis and binds its half-height travel to the route. Approve the resulting digest separately.

After completion, read `GET /api/runs/{run_id}/disconnected-lab/sea-observations/utm?digest={approved_digest}`. The result links the original synthetic QM CSV, the same specimen's CAS receipt, the design and the objective evaluation. It gives work in J and mass-normalized work in J/g. A loading curve alone cannot establish irreversible dissipation.

For a synthetic FEM comparison, pin the native FEA result with `fem_result` before route approval. Its `loadcase` must declare the reviewed `axis`, `geometry_reference` and `interval_mm`. In `provenance.sea_context_sha256`, store the hash of the reviewed `plan.sea` using `experiments.disconnected_lab.contracts.digest`. Include a `provenance.modeled_mass` object with `source: modeled_design_mass`, positive `mass_g`, a named `method` and the exact `stl_sha256`. Supply the hash-verified `curve_asset_uri` as a two-column CSV with displacement in mm and force in N. Read the same endpoint using `fem` in the final path segment. The current registry excludes solver/simulation fidelity for this metric.

Both curves must begin at zero travel and zero force and cover the complete approved interval on one increasing-displacement branch. The reader interpolates between supplied points and rejects short curves. Its limits are 16,384 samples and 2 MiB per input CSV. Results are read-only. The objective service rejects scalar-only submissions to a source-bound SEA objective, including legacy Analysis scores derived from slicer mass.

## Propose the next SEA observation

In the isolated test runtime, open **BO Workspace**, select **multi_fidelity_bo**, paste the SEA study JSON and choose **Run Benchmark**. The API is `POST /api/bo/benchmark` with `strategy: multi_fidelity_bo`, `mode: test`, `bo_backend: botorch` and the study in `multi_fidelity_study`. Use the existing active objective hash. The current test run must be among the references.

| Study field | Required input |
|---|---|
| `schema`, `objective_hash` | `ax4lab.sea_study.v1` and the common approved objective hash |
| `references` | Two to eight distinct completed submitted-fixture runs. Copy each `run_id`, `specimen_id`, `route_digest` and complete unsealed `design` from the admitted SEA response. Both source observations must exist for each run. |
| `candidate_spoke_thickness_mm` | Three to sixteen distinct thicknesses for the same straight-spoke tire, including every anchor and at least one unobserved candidate. |
| `synthetic_costs`, `remaining_budget` | Positive FEM, UTM and fabrication stage costs (`fem`, `utm`, `fabrication`) and remaining budget in a common synthetic unit. UTM incurs fabrication plus test cost. |
| `noise_sd_j_per_g`, `prior_scale_j_per_g` | Explicit positive synthetic observation standard deviations for `utm` and `fem` and an outcome scale for the GP prior, all in J/g. |

For example, the test declares noise SDs of 0.005 J/g for UTM and 0.012 J/g for FEM, with prior scale 0.1 J/g. These are fixture assumptions. The backend recomputes both values from the approved raw curves and source-specific masses, then checks the common material, loading interval, design provider and geometry parameters. It ranks prospective measurements by expected improvement in the best predicted UTM response per synthetic cost, using finite knowledge gradient.

On success, `benchmark.strategies.multi_fidelity_bo.next` contains the proposed source, spoke thickness, expected gain, cost and normalized Workspace geometry request with its hash. The proposed request has no generated STL or execution approval. `best_predicted_spoke_thickness_mm` reports the current UTM posterior best. A hold returns `ok: false`, `failure.failure_code: SEA_STUDY_HOLD` inside `benchmark`, and a reason. Correct the cited evidence or assumptions before requesting another proposal. Solver and measured observations, field calibration and automatic execution are outside this disconnected contract.

### Review a proposed geometry

After a successful SEA benchmark, choose **Create Design review draft** to open its pinned revision in Design Workspace. Expand **Synthetic SEA proposal** to inspect the recommended source, spoke thickness, objective hash and archived design revisions and STL hashes. The draft has no candidate STL, test result or execution approval.

The selection endpoint is `POST /api/design/profiles/from-sea-proposal`. Send only `proposal_sha256` from the current benchmark result. It rechecks the archived observations and the active test run before saving a single native profile. A repeated selection returns the same pending revision. A changed proposal, active safety hold, edited draft or deleted draft requires operator review. If the current proposal is unavailable, rerun the benchmark with verified inputs.

Choose **Save reviewed profile** after checking the geometry. The saved revision can enter the existing Live planning and approval flow. Saving does not submit a Design job or schedule an experiment.

### Admit the next observation

In the isolated test runtime, start a new follow-up run with the saved, reviewed SEA profile. Obtain the approved Design publication for that revision in the same run. The approved objective, material, loading interval, fabrication settings and unchanged geometry parameters must match the seed study.

1. Submit the existing disconnected-lab review for that run with `use_planning_design: true`, `sea_objective_hash` and the parent `sea_proposal_sha256`. For FEM, supply the run-relative native synthetic FEA result in `fem_result` and one step with `action: fem.review_result`, a unique `id` and `after: []`. This is a review of existing output. For UTM, use the registered device route with the specimen's CAS measurement and original QMESYS CSV.
2. Inspect the returned plan, final Design revision, STL and selected source. Explicitly approve its digest through the existing run-scoped `/approve` endpoint. The FEM-only plan has no dispatch operation. UTM observation admission requires a completed recorded route.
3. In BO Workspace select `multi_fidelity_bo`, enter a study with `schema: ax4lab.sea_followup.v1`, the parent `proposal_sha256` and the approved `route_digest`, then choose **Run Benchmark**. The equivalent API is `POST /api/bo/benchmark` in test mode. The backend reads the selected source and its mass from the frozen evidence. Two paired seed geometries are still required.

Read `additional_observation`, `charged_cost`, `remaining_budget` and `next` in the strategy response. A stop returns its reason and an empty next choice. A repeat submission holds. After a lost response, read `sea_observation` from the native Design profile to recover the accepted observation and budget summary. When `next` is present, choose **Create Design review draft** for the returned `proposal_sha256`. Review the new draft, save it, and start a new follow-up run. Each proposed observation needs its own published Design revision and route approval. The backend verifies the original paired seeds and the accepted source results before it spends the remaining budget. A missing receipt, changed artifact or unknown outcome puts the study on hold.

For a previously accepted receipt without a selection key, repeat the same follow-up request with `recover_next: true`. Recovery compares the original observation, debit and recommended pair to the replay before returning the key. Its reported charge is zero.

A stopped study has no selectable proposal. `budget` means the remaining budget cannot fund either source. `no_eligible_action` means no permitted, unobserved geometry/source pair fits the remaining budget.
