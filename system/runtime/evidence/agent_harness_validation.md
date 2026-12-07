<!-- atr-doc
doc_type: evidence
subtype: test_report
status: active
authority: evidentiary
audience: [developer, maintainer, reviewer]
scope: [module_local_agent_runtime, design_handoff, documentation]
summary: Disconnected verification of the opt-in agent harness and its existing Design and LangGraph boundaries.
evidence_date: 2026-12-07
method: Barrier-controlled endpoint fixtures, actual Design and LangGraph owner tests, isolated package builds, and source inspection.
related_docs:
  - system/runtime/agent_harness.md
  - system/agents/design_agent.md
  - system/runtime/langgraph_runtime.md
  - system/runtime/runtime_ide.md
  - system/standards/documentation_standard.md
supersedes: []
-->

# Agent Harness Validation

## Summary

The opt-in harness was checked against runtime commit
`31a2183a8f941f99106525b20988324ce3c4f18a` and its documentation-only successor
`fd4619f4c440f9023ccf4be6e7a8718b8e2b6166` on 2026-12-07.
The selected Python checks passed in three non-overlapping groups: 382 runtime
checks, 36 additional owner/archive checks, and two package checks. The Runtime
IDE JavaScript suite passed 33 tests. These results do not constitute a full
repository test pass or a deployed-system benchmark.

This source-checkout evidence was ported into the operating checkout on
2026-12-07 KST from documentation revision `2d1ad55`. Porting the record does
not rerun its tests, activate a module, or verify the operating service.
The results below retain their original revisions and isolated environment.

## Question and scope

Can two independent tasks use the shared runtime without changing disabled
Design behavior, mixing their inputs or evidence, or bypassing the existing
owner's result-acceptance boundary?

The checks cover the internal runtime and existing Design integration. They do
not cover real model quality, GPU memory, device operation, or production load.
Installed module settings remained disabled; no service restart or experiment
was performed.

## Evidence basis and environment

- Python 3.12 and pytest 9 with the repository's existing application dependencies.
- A read-only checkout in separate network, process, mount and user namespaces;
  private temporary stores and no host devices, GPU or credentials.
- Actual Design graph operations and the LangGraph owner, with controlled model
  responses and intercepted HTTP rather than a live model endpoint.
- Existing task, session, integration, Design, package, archive and runtime tests;
  no runtime acceptance criteria were relaxed.
- Package checks used a tracked Git export with canonical file modes, an offline
  wheel build and extraction. The source checkout's permissions were not changed.

The original machine-specific namespace launcher is a local verification aid,
not a distributed product command. Use an equivalently disconnected test
environment for the commands below. Environment flags alone are not a network
or device isolation boundary.

## Findings

| Boundary | Observed result |
|---|---|
| Task and inference capacity | Two independent tasks reached controlled endpoints together; a third waited. Task permits and inference leases remained separate. |
| Parent/child lifetime | Waiting parents released task capacity; cancellation settled owned callbacks without orphaning work. |
| Design compatibility | Disabled and enabled fixtures preserved proposal validation and graph routing; disabled archive identity remained unchanged apart from invocation IDs. |
| Input freshness | Queued, pre-send, post-response, finalization and post-registration changes rejected obsolete work before another request or owner state merge. |
| Result publication | A stable accepted result published readiness once after the real owner merge. A superseded result did not overwrite the newer spec or publish success. |
| Endpoint changes | Pre-send and terminal checks rejected changed bindings. An initially missing endpoint returned the existing Design review outcome without a model call or invented task receipt. |
| Knowledge evidence | A previously authorized delivery remained recorded; a superseded response could not count as current use or trigger a new delivery. |
| Journal | Events contained metadata rather than prompts or credentials. Directory replacement did not redirect writes; failed reads released file descriptors. Restart inspection did not re-execute tasks. |
| Package and IDE | Typed settings survived package round trips; installed imports and extracted Design resources worked. Existing IDE node state remained graph-owned. |

## Reproduction commands

From the repository root, use a Python environment containing the project's
test dependencies. Run the following inside the disconnected environment:

```bash
cd runtime
python -m pytest -q \
  tests/unit/test_agent_harness_tasks.py tests/unit/test_agent_harness_session.py \
  tests/unit/test_agent_harness_integration.py tests/unit/test_experiment_runtime.py \
  tests/unit/test_model_router.py tests/unit/test_llm_connections.py \
  tests/unit/test_llm_lease.py tests/unit/test_backend_model_config.py \
  tests/unit/test_vllm_startup_performance.py tests/unit/test_module_multimodal.py \
  tests/unit/test_printer_tools.py tests/unit/test_printer_profile.py \
  tests/unit/test_guardian_agent.py tests/unit/test_plc_installation.py \
  tests/unit/test_distribution_layout.py tests/unit/test_design_decision.py \
  tests/unit/test_agent_execution_graph.py tests/unit/test_package_contracts.py

python -m pytest -q \
  tests/unit/test_design_agent.py tests/unit/test_agent_artifact_archive.py \
  tests/unit/test_langgraph_runtime.py::test_langgraph_runtime_executes_custom_agent_stage_from_graph_config \
  tests/unit/test_langgraph_runtime.py::test_module_pre_execution_runs_orchestrator_before_design_from_config

ATR_DISTRIBUTION_BUILD=1 python -m pytest -q \
  tests/unit/test_distribution_layout.py::test_built_archives_match_positive_manifest_and_reject_injected_files \
  tests/unit/test_design_workspace_distribution.py::test_extracted_wheel_discovers_sources_and_serves_gui_api

node --test tests/js/module_execution_editor.test.cjs
```

| Recorded selection | Result |
|---|---|
| Runtime, harness and package regression selection | 382 passed, 3 skipped; 7 existing warnings |
| Additional Design owner/archive selection | 36 passed; 22 existing warnings |
| Explicit canonical archive/extracted-resource selection | 2 passed |
| Runtime IDE JavaScript selection | 33 passed |

The explicit archive selection exercised the build gate skipped in the first
selection. Warnings included Pydantic name shadowing and dependency deprecations;
they were not suppressed. Counts describe these pinned revisions, not a promise
that later revisions will collect the same number of tests.

## Documentation maintenance check

On 2026-12-07, the documentation working tree based on `fd4619f` passed the
whole governed-document validator and `git diff --check`. The disconnected
selection below passed 46 tests: 44 documentation-validator checks and two
source-maintenance receipt checks. Validator syntax compilation also passed.

```bash
# From runtime/, inside the disconnected environment described above:
python -m pytest -q tests/unit/test_documentation_validation.py \
  tests/unit/test_distribution_layout.py::test_source_maintenance_receipts_are_separate_and_validated \
  tests/unit/test_distribution_layout.py::test_runtime_move_targets_match_exact_phase_identities
```

The validator now reads the latest source-maintenance receipts and recognizes
the Windows bridge's existing loop-based tool registration. Negative tests
still reject mismatched bytes, omitted sources, missing `run`, and the wrong
tool namespace. Historical receipts were unchanged. These are documentation
checks, not a new runtime or hardware test result.

## Uncertainty and limitations

- A separate full-suite attempt collected 9,467 tests and stopped after 28
  passes at the airless `straight` generation integration test because the
  validation environment lacked `mapbox_earcut`. It is an incomplete result.
- The historical whole-document check reported 11 supersession-identity
  mismatches. That observation is separate from the runtime results and from
  subsequent documentation-validator maintenance.
- Concurrency was demonstrated with controlled responses, not measured as a
  live local/API throughput or memory improvement.
- Cancellation is cooperative; callback cleanup can outlast the acceptance
  deadline. The harness is not an operating-system sandbox.
- Task events reach the run event bus; reports carry task receipts and journal
  references, not the event stream. The current Runtime IDE scoped node event
  list does not display task events. Public task APIs, native provider tool calls and
  automatic model-assisted summarization were not delivered in this milestone.

## Related documents

- [Runtime contracts and configuration](../agent_harness.md)
- [Design Agent](../../agents/design_agent.md)
- [LangGraph runtime](../langgraph_runtime.md)
- [Runtime IDE](../runtime_ide.md)
- [Documentation standard](../../standards/documentation_standard.md)
