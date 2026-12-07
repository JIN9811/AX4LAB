<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [developer, researcher]
scope: [offline_contract_verification, research_review]
summary: Check research contracts locally and understand the boundary between review and execution.
source_of_truth:
  - runtime/graphs/schema.py
  - runtime/app/planning_dialogue.py
  - runtime/orchestrator/setup_application.py
  - runtime/objectives/service.py
  - runtime/tests/unit/test_multifidelity_contracts.py
  - runtime/experiments/multi_fidelity_strategy.py
  - runtime/learning/discrete_source_kg.py
  - runtime/tools/verify_offline_dispatch.py
last_verified: 2026-11-19
verified_against: opt-in offline airless cycle and approval guards
related_docs:
  - runtime/install/README.md
  - docs/tutorials/first_autonomous_run.en.md
  - system/runtime/runtime_ide.md
supersedes: []
-->

# Check research contracts offline

Inspect the configured route and test setup, objective units and multi-fidelity
record contracts without starting the application. These checks do not require
an LLM, GPU, ROS domain or connected laboratory equipment.

## Prerequisites

Use Python 3.12 with the project's runtime and test dependencies already
installed. See [installation](../../runtime/install/README.md) for environment
setup. Run the following commands from the repository root with that environment
active. Dependency installation requires network access; the checks below do not.

## 1. Inspect the configured route

```bash
cd runtime
PYTHONDONTWRITEBYTECODE=1 python - <<'PY'
from graphs.schema import load_graph_config

graph = load_graph_config("graphs/configs/atr_closed_loop.yaml")
print(f"Graph: {graph.id}; entry: {graph.entry_node}")
for source, target in graph.transitions.items():
    print(f"{source} -> {target}")
print("Terminal stages:", ", ".join(graph.terminal_stages))
PY
```

**Expected:** the graph identity, default stage transitions and terminal stages.
This reads a schema-validated configuration. It does not compile handlers,
evaluate conditional branches or execute a research run.

## 2. Run the offline contract checks

From the same `runtime` directory:

```bash
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
python -m pytest -p no:cacheprovider -q \
  tests/unit/test_experimental_setup.py \
  tests/unit/test_objective_compiler.py \
  tests/unit/test_multifidelity_contracts.py
```

**Expected:** all selected tests pass.
Fixtures write temporary records; they do not start a solver, train a PINN or
operate equipment. A missing PINN model is expected to return `unavailable`.
Passing these tests establishes contract behavior, not a calibrated FEM model
or a completed physical experiment.

## Review, approval and execution

| Action | Current boundary |
|---|---|
| Confirm an experimental setup block | Confirms a revision for `next_run`; does not start a run. Owner validation and activation occur at fresh-run admission. |
| Approve a research conversation | Consent must match the reviewed research input values. If those values change, request a new review before execution. |
| Approve and activate an objective | Activation checks the approved objective hash. A run keeps its objective binding. |
| Save or dry-run a graph | Version saving, activation and execution are separate actions. A graph dry-run checks transitions without executing device handlers. |
| Resolve a module approval | Applies to that runtime gate; it is not approval of an immutable, complete research plan. |


## Run a synthetic multi-fidelity study

In the device-free verification namespace, opt in with `AX4LAB_DISCONNECTED_LAB=1`. In the planning chat, request `Maximize airless tire compression strength to at least 4 MPa` and confirm the goal in Experimental Setup. In **Airless tire rehearsal**, review the multi-fidelity plan, approve its digest, then run it while the session is in Test mode. The approved plan includes the five eligible spoke widths, material, load case, source costs, UTM target, budget and rehearsal graph. A changed setup or route requires another review. The panel and API are disabled in the normal runtime.

From the repository root, run the bounded integration checks with an existing Python 3.12 environment:

```bash
python3 runtime/tools/verify_offline_dispatch.py --dependencies "$VIRTUAL_ENV"
```

The runner exports tracked source into a disposable namespace and exercises the route, approval digest, serialized recording payload, synthetic observations, and recommendation. The UTM sample uses a test-mode serialization of the shipped program; there is no transport or runtime worker lookup. FEM ends at the tool registry and synthetic responder.

In the BO Workspace, select `multi_fidelity_bo` to propose a source and width without dispatching an experiment. Paste the linked [study JSON](../../runtime/web/static/airless_study_example.json). `POST /api/bo/benchmark` and `POST /api/bo/run` accept the same object in `multi_fidelity_study` with `strategy="multi_fidelity_bo"` and `mode="test"`. A request must declare the eligible widths, a common material/load condition, source-labeled MPa observations, FEM and fabrication-plus-UTM costs, and remaining budget. Numerical proposals grant no equipment authority. Plain `bo` remains the default.

The offline model uses separate FEM and UTM source labels. It models FEM as the UTM response plus a paired offset and smooth discrepancy. One-step knowledge gradient ranks affordable source/geometry pairs by the expected increase in the best UTM posterior mean per cost. Fewer than two paired designs disable FEM transfer. Three or more pairs with non-positive measured correlation also disable transfer. Length scales and noise levels are fixture assumptions; experiment calibration needs independent evidence. The finite domain is capped at 64 widths and prospective outcomes use 48 quadrature points. See the [BoTorch discrete-fidelity tutorial](https://botorch.org/docs/tutorials/discrete_multi_fidelity_bo) and [Poloczek, Wang and Frazier](https://proceedings.neurips.cc/paper/2017/hash/df1f1d20ee86704251795841e6a9405a-Abstract.html).
