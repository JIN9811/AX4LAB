# Autonomous Experiment Runtime

## Purpose

The Autonomous Experiment Runtime is the standard execution layer above the
existing agents and MCP tools.

It preserves the established execution path:

`Orchestrator/Live GUI -> Agent -> experiment.evaluate -> MCP Tool/Bridge -> Job Queue -> Result`

Existing tools such as `printer.prepare`, `lerobot.record.start`, and
`equipment.pyautogui.run` remain valid. The runtime adds a common
experiment contract, queue metadata, and benchmark entry points.

## Standard Interface

Core schema location:

`experiments/schemas.py`

Primary objects:

- `ExperimentObjective`: measurable goal, metric name, direction, constraints.
- `ExperimentCandidate`: concrete parameters and/or `experiment_spec`.
- `ExperimentExecution`: mode, bridge, dry-run flag, physical-action gate.
- `ExperimentEvaluationRequest`: full request passed from agents or GUI.
- `ExperimentEvaluationResult`: common result for test, virtual, and live runs.

Tool entry points:

- `experiment.evaluate`
- `experiment.benchmark`
- `experiment.queue.status`

Agent/UI entry points:

- `bo_agent`
- `/bo` BO Workspace

## Objective Compiler Runtime

The optional compiled-objective layer is implemented in `objectives/`. It
extends, rather than replaces, `ExperimentObjective` and the existing
`objective_score` contract.

Runtime sequence:

1. An LLM composes or revises one bounded `objective_spec.v1` from operator
   intent and the implemented Metric Registry.
2. Deterministic compilation validates allowlisted operators, metric ids,
   units, AST depth/node limits, finite literals, and division epsilon.
3. Preview evaluates only usable observations and reports rejected/missing
   rows, score distribution, feasibility, contributions, sensitivity,
   uncertainty stability, fidelity groups, and exact observation references.
4. Explicit operator approval records the validated preview hash.
5. Activation binds one objective id/version/hash immutably to one run.
6. Analysis evaluates measured metrics; Knowledge stores lineage; BO accepts
   only hash-matched traceable observations and emits the same identity in
   `next_design_request.v1`.

Persistence is inspectable under `memory/objectives/` and
`runs/<run_id>/objective/`. Mutable indexes use atomic replacement; decisions
and evaluations are append-only JSONL. Restarting the service reloads the run
binding and deterministically reproduces scores without an LLM.

Registered tools are `objective.metrics.list`, `objective.metrics.describe`,
`objective.compose`, `objective.validate`, `objective.preview`,
`objective.revise`, `objective.approve`, `objective.activate`,
`objective.evaluate`, `objective.compare`, and `objective.status`. The bounded
HTTP equivalents are under `/api/objectives/*`.

Objective failure blocks BO only. It does not command hardware, replace
Guardian authority, or authorize a physical action.

## Naming

Use system-native names in user-facing docs and GUI:

- Runtime layer: `Autonomous Experiment Runtime`
- Single execution: `Experiment Evaluation`
- Candidate proposal comparison: `Experiment Benchmark`
- Queue record: `Device Job`
- Physical/logical session: `Session ID`
- Research run: `Experiment ID`

Avoid importing external benchmark naming directly. External concepts such as
frugal twins, virtual runs, or optimization baselines should be described as
improvements to this project's runtime.

## Mode Contract

The public API is intentionally uniform:

| Mode | Bridge | Expected behavior |
|---|---|---|
| `test` | `virtual` | No hardware write. Deterministic objective calculation. |
| `test` | `printer` | Slice/upload/start boundary can be checked through configured test path. |
| `live` | `printer` | Uses the assigned Bambu LAN instance, current profile revision, connection memory, reviewed route and physical-start gates. |
| `virtual` | `virtual` | Pure evaluator path for benchmark and BO comparison. |
| `replay` | `analysis` | Reserved for replaying existing records without hardware writes. |

Device bridges still enforce their own gates, including the printer's start and finish requirements and the selected robot task's execution checks. See [Printer Fleet](../device_bridges/printer_fleet_bridge.md) for supported assignments and [Test Mode](test_mode.md) for the device boundaries of a test run.

## Device Job Queue

`mcp_tools.tool_registry.ToolRegistry` now supports optional device assignment.
When a tool is registered with a device name, the call is serialized through
`experiments.job_queue.DeviceJobQueue`.

Queued hardware-facing tools:

- `printer.prepare` -> `printer:fleet` (the selected provider remains bridge-owned)
- `equipment.pyautogui.run` -> `equipment:windows_pyautogui`
- `lerobot.teleoperate.start` -> `robot:lerobot`
- `lerobot.record.start` -> `robot:lerobot`
- `lerobot.train.start` -> `robot:lerobot`
- `lerobot.rollout.start` -> `robot:lerobot`
- `lerobot.visualize.start` -> `robot:lerobot`

Each queued result receives:

- `job_id`
- `job.device`
- `job.tool`
- `job.experiment_id`
- `job.session_id`
- `job.queued_at`
- `job.started_at`
- `job.finished_at`
- `job.queue_wait_sec`
- `job.status`

Queue diagnostics:

```python
ctx.tools.call("experiment.queue.status", {})
```

## Specimen Making Integration

`SpecimenMakingAgent` now evaluates printer preparation through:

`experiment.evaluate -> printer.prepare`

The existing `printer.prepare` response is still exposed as
`specimen_result.tool_result`, and the standard runtime result is attached as:

`specimen_result.experiment_evaluation`

This preserves the previous GUI and bridge behavior while adding a common
Experiment Evaluation record for logs, benchmark comparison, and future report
generation.

## Benchmark Mode

`experiment.benchmark` compares proposal strategies over the same objective:

- `random`
- `grid`
- `bo`

`bo_agent` wraps this benchmark tool with system-specific settings:

- strategy: `random`, `grid`, `bo`, `mbo`
- acquisition: `expected_improvement`, `upper_confidence_bound`,
  `probability_of_improvement`, `uncertainty_sampling`, `exploitation`,
  `exploration`
- recommendation: candidate parameter payload that can later be merged into
  Design Agent constraints.

The benchmark output includes per-strategy:

- raw evaluation results
- best score
- best candidate ID
- best-so-far curve

Default benchmark execution should use `virtual` mode unless the operator
explicitly requests live hardware evaluation.

## Extension Rules

When adding a new hardware bridge:

1. Keep the bridge-specific MCP tool intact.
2. Register write/start actions with a device name.
3. Add a route in `ExperimentRuntime` only if the bridge needs a specialized
   objective interpretation.
4. Preserve `ExperimentEvaluationResult` field names.
5. Add at least one virtual/test unit test before live testing.

### 2026-05-29 Specimen Fabrication Report Contract

`SpecimenMakingAgent` still calls `experiment.evaluate -> printer.prepare`, but it now wraps the result in:

- `fabrication_report.v1`: fabrication intent, digital thread, process plan, quality gates, printer runtime evidence, monitoring handoff, outcome, and feedback to Design/Knowledge/BO.
- `specimen_fabricated.v1`: handoff packet consumed by Vision, Manipulation, Knowledge, and BO. It references the full `fabrication_report` and includes only a compact fabrication summary plus evidence refs.

The runtime merge layer stores these records under:

- `state.run_metadata.fabrication_report`
- `state.run_metadata.specimen_fabricated`
- `state.run_metadata.specimen_handoff_packet`
- `state.run_metadata.specimen_decision_register`
- `state.run_metadata.specimen_metrics`

The generic `handoff_packets` registry also receives the specimen packet.

This keeps the printer bridge deterministic while making the manufacturing stage auditable as a digital-thread node.

### 2026-05-29 Vision Perception Signal Contract

`VisionAgent` now preserves the legacy `observation` contract while adding a
structured lab perception layer:

- `vision_report.v1`: scene task, camera source, zone state, detections, visual
  events, signal board, artifacts, dataset ledger, Knowledge payload, and safety
  anomaly summary.
- `vision_signal.v1`: downstream handoff packet for Manipulation, Knowledge,
  Guardian, and future Equipment cross-checks. It includes freshness fields
  (`timestamp`, `expires_at`, `stable_for_ms`) and evidence refs.

The runtime merge layer stores these under `state.run_metadata.vision_report`,
`state.run_metadata.vision_signal`, `state.run_metadata.vision_handoff_packet`,
`state.run_metadata.vision_decision_register`, and `state.run_metadata.vision_metrics`.
The generic `handoff_packets` registry also receives the Vision signal packet.

Manipulation rejects expired Vision signals before issuing robot commands. Vision
owns observation/review, but is not purely passive: registered LeRobot tools may
perform Active Cam capture and stop the identity-bound rollout after verification.
Those effects remain in the owning bridge, with camera-return/stop evidence;
Vision does not introduce an independent robot driver. See [the Vision owner](../../runtime/agents/vision/agent.py).

### 2026-05-29 Manipulation Report and Robot Task Result Contract

`ManipulationAgent` now preserves the `manipulation` output but
also emits:

- `manipulation_report.v1`: bounded task, policy plan, preflight, Vision context,
  rollout runtime, stage machine, decision, Knowledge payload,
  and handoff packet.
- `robot_task_result.v1`: compact downstream packet with task/skill/episode IDs,
  terminal pose, handoff status, completion status, preflight, decisions,
  warnings, and evidence refs.

The runtime merge layer stores these under:

- `state.run_metadata.manipulation_report`
- `state.run_metadata.robot_task_result`
- `state.run_metadata.manipulation_handoff_packet`
- `state.run_metadata.manipulation_decision_register`
- `state.run_metadata.manipulation_metrics`

The generic `handoff_packets` registry also receives `robot_task_result.v1`.
Physical handoff remains Vision-gated: successful LeRobot rollout can produce
`reported_complete`, but final downstream progression should wait for the
appropriate identity-bound Vision verification required by the configured handoff;
missing evidence must not be interpreted as successful placement or clearance.

### 2026-05-30 Knowledge Memory and Improvement Evidence Contract

`KnowledgeAgent` now preserves legacy `MemoryRecord` writes while adding file-backed typed research memory:

- `knowledge_context.v1`: hot/episodic/semantic/evolution/archival memory summary for downstream agents.
- `knowledge_report.v1`: Live GUI report payload with memory ledger, retrieval panel, failure/success library, agent performance memory, data quality map, and improvement-evidence board.
- `experiment_knowledge_v1`: experiment-level memory with parameters, metrics, quality flags, artifact refs, and provenance.
- `agent_performance_v1`: per-agent ledger with missing fields, warnings, retry count, artifact completeness, and evolution hint.
- `failure_pattern_v1` / `success_pattern_v1`: reusable pattern memory.
- `evolution_evidence_pack_v1`: stable Knowledge improvement-evidence contract retained for compatibility and historical analysis.

Per-run artifacts are written to `runs/<run_id>/knowledge/`, and long-term JSONL memory is written to `memory/knowledge/`. The runtime merge layer stores the Knowledge payload under `state.run_metadata.knowledge`, so Live GUI reports and downstream evidence consumers can read the same evidence.

The schema name remains stable, but no task-prefill, candidate executor, activation, rollback, or Self-Evolution workspace is active. Knowledge only accumulates reviewable improvement evidence and historical outcome attribution.


### Historical 2026-05-31 Orchestration Supervisor Follow-up Contract

This dated section records the deterministic supervisor contract introduced on
2026-05-31. It does not by itself describe the current dynamic Experimental
Setup admission behavior. The current bounded contract, including canonical
Setup/Chat state and next-new-run admission, is in the
[Orchestrator Agent Reference](../agents/orchestrator_agent.md).

`OrchestratorAgent` is no longer treated as a keyword-only router. The runtime now records a deterministic supervisor layer around the existing graph execution without replacing the agent-specific packets.

New runtime records:

- `operator_intent.v1`: deterministic Live GUI intent extraction used before LLM fallback. It separates `ask_question`, `set_constraint`, `start_dry_run`, `start_live_run`, `select_option`, `request_status`, `pause`, `resume`, and `stop` instead of relying only on raw keyword matching.
- `experiment_contract.v1`: mission contract compiled from runtime state, operator intent, current specimen context, objective, constraints, and Guardian safety budget assumptions.
- `orchestration_plan.v1`: executable supervisor plan with ordered route steps, per-stage required outputs, read-only parallel checks, serial physical actions, expected artifacts, and control-plane ownership.
- `orchestrator_parallel_checks.v1`: async read-only supervisor check batch executed with `asyncio.gather`/thread offload for prior failure memory, Guardian device health, BO/design constraints, artifact lookup, and previous-loop comparison. These checks must never actuate hardware.
- `orchestrator_followup.v1`: stage-level supervisor opinion with `opinion`, `confidence`, `concerns`, `recommendation`, optional operator choices, evidence refs, and response requirement.
- `decision_register.v1`: Orchestrator-owned routing/branch decision record with selected next stage, alternatives, reason, authority, and evidence refs.
- `handoff_packet.v1` under `state.run_metadata.orchestrator_handoff_packets`: compact Orchestrator handoff broker packet for the next stage. This does not overwrite agent-produced packets in `state.run_metadata.handoff_packets`.
- `loop_reflection.v1`: loop-level reflection created after Guardian review and stored under `state.run_metadata.loop_reflections` for Knowledge improvement analysis.

Runtime storage keys:

- `state.run_metadata.mission_contract` / `state.run_metadata.latest_mission_contract`
- `state.run_metadata.orchestration_plans` / `state.run_metadata.latest_orchestration_plan`
- `state.run_metadata.orchestrator_parallel_checks` / `state.run_metadata.latest_orchestrator_parallel_checks`
- `state.run_metadata.orchestrator_followups`
- `state.run_metadata.latest_orchestrator_followup`
- `state.run_metadata.orchestrator_decision_register`
- `state.run_metadata.latest_orchestrator_decision`
- `state.run_metadata.orchestrator_handoff_packets`
- `state.run_metadata.latest_orchestrator_handoff`
- `state.run_metadata.loop_reflections`
- `state.run_metadata.latest_loop_reflection`

Event stream additions:

- `orchestrator.followup`: emitted after stage results, Guardian blocks, retry/fatal paths, and streamed into Live GUI planning chat when the Live GUI handoff tail is active.
- `orchestrator.decision`: emitted when the supervisor selects the next graph transition and prepares the Orchestrator handoff packet.
- `orchestrator.parallel_checks`: emitted after the supervisor executes read-only parallel planning checks for a compiled plan.
- `orchestrator.loop_reflection`: emitted after Guardian loop review.

Authority split remains strict:

- Guardian owns safety decisions, block/safe-stop/approval authority, and incident policy.
- Orchestrator owns workflow narrative, context packing, operator-facing follow-up, route decisions, and loop reflection.

## Live device recovery and calibration

Open **Live → Workspaces → Saved runs** to see device recovery for the current
run. The panel refreshes while it displays observations. The local endpoint
`GET /api/runtime/device-recovery` reads the controller's cached state. Opening
it never starts a device poll. It includes printer progress after restart,
connection retries, robot task observation, calibration evidence and the
latest known workcell readiness.

- During a print, a transient communication loss on the confirmed task uses
  read-only retries with backoff from 2 to 30 seconds within the configured
  deadline. The robot task monitor also retries lost status reads using the
  original task ID and its existing retry budget. Neither path resends a job.
- During single or parallel printer waits, the runtime records a versioned
  checkpoint for the active run. After Live restarts, it reads only this
  checkpoint and checks the assigned printers, jobs and fresh telemetry.
  It restores a matching run paused and follows the printers every 10 seconds.
  Review the run and use **Resume** for subsequent physical steps. A changed
  job requires review. Pausing or stopping withdraws automatic reattachment.
  Older manual checkpoints remain available in Saved runs.
- The printer ETA uses matching equipment history and omits completion times
  first seen after a communication gap. The scale records gross mass and
  subtracts the median of three stable empty-pan samples within ±0.1 g of zero.
  The UTM reports load relative to the median of the last three verified zero
  readings from the same stream. A stream change clears the displayed offset.
  The controller and trial CSV retain the original UTM readings.
- The D555 tracker accepts a persistent shift above 2 mm and up to 4 mm after
  three consistent table fits within 1 mm. It records the update count and
  latest shift in `tracking-surfaces.json`. The D405 pickup pipeline checks
  the visible support plane in the existing wrist frame to correct tilt even
  when its center is near zero. These corrections do not change saved camera
  extrinsics or require a second capture.

## Research reports and experiment reproduction

Open **Live → Evidence → Research report** and select a run, or open
**Replay → Cycle results → Run report**. Live includes headless runs that
recorded an analysis attempt without a Replay recording. Print the report
to PDF or download its data. Each request reads the archived attempts at
that time. Export again after more cycles finish. The report inside the ZIP
and its inputs belong to the same snapshot.

The reporting endpoints read archived evidence on demand. They never
poll a controller, call a model or add a stage to the experiment loop.

| GET endpoint | Contents |
| --- | --- |
| `/api/review/reports` | Available run IDs |
| `/api/review/{run_id}/report` | Printable HTML with compression curves, scores and trial evidence |
| `/api/review/{run_id}/report.json` | Per-cycle comparisons, exclusions and grouped statistics |
| `/api/review/{run_id}/reproduction.zip` | Offline report, inputs and analysis code |
| `/api/review/{run_id}/reproduction.zip?meshes=true` | Same package plus available archived STL files |

### Offline workflow

For an archive from another lab, the [workshop](../../docs/tutorials/harness_workshop.en.md) can replay it with the installed analysis code. From the extracted **Offline kit**, run the following command with a path to the study ZIP.

```sh
python start.py replay /path/to/reproduction.zip --room ./class --mass-factor 1.10
```

The reader checks the manifest, stages the raw and canonical inputs and compares regenerated outputs by digest. It never imports scripts from the received ZIP. Each comparison creates a folder under `class/results/` with `comparison.json` and the rebuilt report. When eligible measurements exist, `mass-sensitivity.csv` compares original and adjusted SEA at fixed compression work. This comparison does not change the archived measurements, the original optimization decisions or the Knowledge store.

In the AX4LAB environment, run the following from `runtime/`. Add
`--meshes` to include geometry. Use a new output path outside the run.

```sh
python -m reporting.research /path/to/runs/RUN_ID result.zip
```

Extract the ZIP to a fresh directory. Open `report.html` directly, or
run `python reproduce.py` there with Python 3.11 or newer. The included
scripts use only the standard library. They check the SHA-256 entries in
`manifest.json`, rebuild the analysis and compare outputs before writing
`rebuilt/`. Digests detect changes. They do not establish who published
the archive. Check the original instrument CSVs before sharing the ZIP.

- `study.json` links design settings, agent attempts, measurement sources,
  parser mappings and available optimization decisions to each trial.
  A reference STL describes the intended design. It cannot establish
  the dimensions of a manufactured specimen.
- `inputs/` stores identical files once per role and digest. The analysis
  prefers raw data and records any use of a canonical curve. It recomputes
  full peak force from the original load channel and integrates corrected
  loading work to 50% strain when available. Mass and specimen geometry
  enable specific energy and energy density calculations. Custom objective
  scores remain archived values.
- `report.json`, `cycles.csv`, `report.html` and `figures/*.svg` expose
  the results. Charts use reduced samples for display. Metric calculations
  use the full available curve. Reproduction covers the recorded analysis.
  It does not rerun design generation, fabrication or equipment commands.

### Interpretation

The report separates measured, simulated and unverified sources, distinguishes
objectives and units, and identifies incomplete or inconsistent trials.
Design previews fall outside the trial count. Shared raw files remain visible
but never count as independent repeats. Simulated scores alone cannot
establish a physical performance gain.

Measured trials with distinct raw files and matching settings support sample
standard deviation and standard error. Groups of at least five also show
1.5 × IQR flags without discarding the flagged values. For two complete
replicated design groups with the same operating conditions, the report
includes an exploratory two-sided permutation test when there are at most
100,000 allocations. These summaries describe the archived trials only.
