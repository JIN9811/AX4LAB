<!-- atr-doc
doc_type: evidence
subtype: test_report
status: active
authority: evidentiary
audience: [maintainer, operator, reviewer]
scope: [graph_execution, task_inspection, isolated_validation]
summary: Isolated software evidence for graph-owner scheduling, run inspection, provider compatibility and a simulated experiment.
evidence_date: 2026-12-08
method: Bounded offline pytest using private Linux namespaces, simulated device I/O and controlled provider responses; subsequent authorized server restart and read-only HTTP checks.
related_docs: [system/runtime/agent_harness.md, system/runtime/runtime_ide.md, system/plans/2026-12-08-owner-task-lifecycle.md]
supersedes: []
-->

# Owner task lifecycle validation — 2026-12-08

## Summary

The initial completed campaign tested `81c4755` on `codex/all-agent-native-kv`
(Task 1/2 baseline `f5d77a4`); final boundary fixes were tested at `f2abea5`.
Independent review accepted those fixes at `93743a8`. The offline campaign did
not change or test the operating checkout, live API, model deployment, KV
settings or hardware. The separately authorized application is recorded below.

## Main integration and operating application

On 2026-12-08, `main` was fast-forwarded to `115c348`. Its focused lifecycle,
projection, adapter, Equipment and documentation checks passed: **222 passed,
2 skipped, 59 warnings in 97.63 s**. This is a focused gate, not a claim that
all repository tests pass; the broader limits below still apply.

The operating checkout retained its existing pre-unit-cell baseline. Its prior
43 changed/new files were preserved in local commit `507f669`, with ignored
settings and run data left in place. The reviewed `3f3b129..115c348` runtime
delta was ported in isolation and applied as `36dbea7`. Across
`runtime/{agents,app,graphs,orchestrator}`, both patches have stable patch ID
`e2fb7bcb9060001487517e67f6427078b7248613`. Unrelated main-only features were
not deployed with this update.

The serving candidate's four-file gate passed: **178 passed, 2 skipped,
59 warnings in 51.79 s**. The existing serving integration fixtures remained
unchanged. The new unit tests use the shared simulated wire decoder; the queued
BO test checks explicit setting delivery and stale/typed input rejection
without requiring main-only LLAMBO behavior. Main retains the complete
simulated-cycle suite described below. These overlapping gate counts must not
be added as unique coverage.

Before the graceful restart, the current run was idle, no PLC handshake was
active, and D100/D101/D102 were zero. AX4LAB was stopped without forced killing,
updated, and started through its existing launcher. Normal service lifecycle
closed/reopened monitoring connections; this was not a device-motion test.
After startup:

- `/`, `/live` without auto-bootstrap, and `/design` returned HTTP 200.
- Current and archived run reads returned the new `task_snapshots` field.
- All ten module API responses reported `owner_task_lifecycle: true`.
- Guardian reported idle/allow; PLC monitoring was online/normal with no
  active handshake and its three handshake registers still zero.
- The existing vLLM process (PID 2148863) retained its original start time.
  No model load, model restart, KV change, experiment, robot action, printer
  job or UTM test was requested as part of this deployment.

These checks establish application startup and inspection wiring, not live
model interpretation, physical success or a completed experimental cycle.

## Evidence basis

The ten installed graph bindings, real coordinator, journal and independent LLM
lease are exercised through the [owner tests](../../../runtime/tests/unit/test_owner_task_lifecycle.py).
The [run-read suite](../../../runtime/tests/integration/test_runtime_refresh_contract.py)
uses the actual ASGI route without startup. The [adapter suite](../../../runtime/tests/unit/test_owner_adapter_contract.py)
uses real OpenAI/vLLM code with HTTP replaced, not provider accounts.

## Findings

- Task 1 final focused gate: 334 passed (72 warnings, 44.17 s). Task 2
  focused gate: 382 passed (74 warnings, 80.87 s); after the stale-envelope
  and redaction review fixes, 42 passed (22 warnings, 9.55 s). These suites
  overlap; counts must not be added as unique coverage.
- In the 10-wave pressure campaign, two distinct owners held both inference
  leases while the third owner was queued. Queued cancellation and stale
  admission sent nothing; active cancellation, timeout and provider failure
  did not publish a result. Observer failure did not replace the owner's
  typed result. The fresh disk reader classified in-flight rows as interrupted
  without another dispatch. This is recovery *inspection*, not a service kill.
- All ten waves drained to zero queued/running tasks and no inference leases,
  pending asyncio work or open journal handles. One observed run took 0.09 s
  with 37,389 journal bytes; /proc FD count was 12 throughout. Post-wave RSS
  ranged 76,024–76,048 KiB, with consecutive equal readings. These small
  process samples do not establish unlimited retention, exact memory reset,
  speedup, device reliability or a GPU memory result.
- The previous fixture used derived relative density and GUI example surface
  defaults that were incompatible with a reviewed cap-free Setup. The fixture
  now proposes cell size 7.0–8.0 mm, wall thickness 0.85–1.05 mm and matching fixed
  surface before confirmation; it does not relax Design/BO geometry validity.
  Skill packages are staged in the fixture's bound Equipment memory root.
- Eleven previously failing temporary-root/registered-endpoint cases passed
  after test-only repairs. The legacy Equipment formatter remains capped at
  96; its own JSON workflow and separately tested native selection retain a
  bounded larger output budget.
- On `f5d77a4`, after repairing the Skill registry fixture, Equipment's
  default native selection correctly failed closed before HTTP. The test
  measured 954 system + 49,810 user + 1,318 tool-schema UTF-8 bytes, no
  images, against 29,696 available (32,768 less the 2,048 output and 1,024
  fixed reserve). The incoming handoff accounted for 26,956 user bytes;
  shared values for 6,803. No Equipment program ran. The controller requested
  Guardian review. These are input-budget units, not provider-token counts.
- The registered native select then sent 25,822 text/schema bytes and no
  image; terminal sent 25,337 text/schema/label bytes plus a 4,096-unit
  image reserve (29,433/29,696). These are individual synthetic packets,
  not a general fit guarantee. The terminal request had its own current
  robot stop/interlock, UTM placement, constraints, execution, screenshot,
  and CSV evidence; it did not rely on model conversation memory. Previously
  selected Design source tables, printer preparation, and duplicate flow
  descriptions stayed in the original audit. Only an exactly matching
  accepted select from that same live invocation enabled historical reuse.
  A changed run, cycle, typed value, new workflow invocation or dictionary
  claiming a prior selection did not enable it. Three native checkpoint
  tests include zero-, one-, and two-image requests. A protected oversized
  current stop failed closed before HTTP. Without a matching live selection,
  including review-only recovery after restart, the fuller view may still
  exceed the cap and hold; no alternate provider or hidden budget is used.
- The first simulated CSV ended at 5 mm, short of the 15 mm half-strain
  point of the 30 mm specimen. Actual Analysis reported the target not
  reached and `ok_for_bo=false`; BO held before any model send with
  `BO_EXACT_OBJECTIVE_OBSERVATION_REQUIRED`. The synthetic recording worker
  now supplies eleven points covering 0–16 mm (unchanged 520 N peak); the
  production Analysis/BO gates and the synthetic provenance are unchanged.
  BO's effective budget uses the approved 15-cycle run rather than its
  standalone default of 8; the rest of its settings and reviewed domain
  are compared unchanged. The test stops at the next Design, not cycle 15.
- Three observed complete cycles each made 32 fake HTTP requests over all
  ten installed owners and read 27 completed unique tasks from both the
  existing run API and journal. Eight distinct registered virtual UTM
  programs executed once each. Analysis parsed the saved synthetic CSV
  (SHA-256 verified) and saw the 520 N peak; BO's selected coordinates
  and approved Setup binding reached the next Design. Each journal was
  49,550 bytes; in-test elapsed times were 92.97, 91.78 and 92.20 s
  (3 passed, 87 warnings in 278.50 s).
- The final exact-inventory and drained task/lease assertion run passed
  (1 passed, 75 warnings in 94.56 s; internal 93.05 s). Its select used
  25,822 units; terminal used 25,325 + 4,096 = **29,421/29,696** after
  retaining explicit empty historical gate values. The final focused
  Equipment/owner + synthetic curve suite had 203 passes and two optional
  archive skips; the named docs/distribution gate had 47 passes and one
  opt-in archive-build skip. No full-suite rerun was used to inflate coverage.
- Named simulated I/O per complete cycle: two `vision.utm_runtime.start`,
  one each `lerobot.active_robot_cam.capture`, `lerobot.rollout.start`,
  `lerobot.rollout.status`, `vision.utm_specimen_presence.capture`;
  eight `equipment.pyautogui.run`, two `vision.equipment_cross_check`,
  one `equipment.pyautogui.screenshot`, one `device.health`. No printer
  project publish, skipped owner or denied native capability was observed.
  This is the callback inventory for this virtual profile; other internal
  simulator steps are not additional physical callbacks.
- An earlier simulated Skill preflight rejection returned the original
  resource code in the Equipment handoff but the outer schema checker
  surfaced `CONTRACT_SCHEMA_INVALID`. This is not an authorization to retry,
  omit preflight or reinterpret the hold as successful fabrication.
- The broader focused union had 551 passes and one package-API failure
  (74 warnings, 87.24 s). The catalog test expected `cae` rather than
  `lab_equipment` and `serial_communication`; reproduced at baseline
  `3f3b129`. One bounded full-suite attempt stopped after 28 passes on the
  independently baseline-reproduced airless `straight` provider fingerprint
  mismatch (39 warnings, 23.63 s). The unit specimen golden's absent
  `geometry/model.stl` was also independently reproduced before this phase;
  geometry logic and goldens were not changed. The opt-in archive-build
  check was skipped: the frozen environment clears its opt-in variable.
- The broader layout/doc gate had 47 passes and one failure inspecting
  `runs/README.md`: the frozen runner intentionally masks all of
  `runtime/runs` with an empty private mount. It was not unmasked to
  satisfy a repository layout assertion.
- In the older initial-LHS selector (`test_confirmed_setup_enters_original_initial_lhs_and_real_design`,
  run with `-x`), virtual Design passed; the virtual Specimen case timed out
  at its existing 40 s bound (1 passed, 1 failed in 63.70 s). The remaining
  installed-printer/physical-print Specimen and virtual next-Design variants
  did not run in that invocation. Neither baseline nor regression attribution
  was established. The separately tested native virtual next-Design route is
  not evidence for those legacy profiles.

## Equipment review follow-up — 2026-12-08

The reviewed fixes are at `6c99bd8`. Four failing regressions on `c72126c`
exposed omitted passing mesh measurements
and explicit unchecked fields; terminal references to absent Skill/Vision
contracts; lost pickup confidence, stability duration and experiment identity;
and ambiguous literal/generated row tables. The corrected stateless native
request carries the independent mesh receipt's own facts, each block's deployed
binding and Vision gate, and each supplied pickup measurement (including
absent, null and differing scope). The historical label is not a robot-stop or
current placement claim. A separate decoder recovered literal/escaped tables
and generated records together, including on an actual registered adapter send.

Restoring this evidence initially stopped the simulated terminal before HTTP:
954 system + 23,051 user + 2,051 tool schema + 54 image-label bytes + 4,096
image reserve = 30,206 against 29,696. No limit, gate or retry was changed.
A large native request now includes a self-contained legend for repeated keys
and directories. Ordinary identifier keys may omit quotation marks; literal
strings, other keys and their escapes stay distinct. Both the source envelope
and exact provider function schemas retain their original representation. This
is a software admission/decoding result, not evidence that a live model will
follow the legend. The smaller legacy formatter is unchanged.

Using the isolated runner defined below:

```bash
bash "$I" -q --disable-warnings tests/unit/test_equipment_decision.py tests/unit/test_equipment_workflow_decision.py tests/unit/test_owner_native_decisions.py
AX4LAB_TEST_TIMEOUT=380 bash "$I" -q -s --disable-warnings -x 'tests/integration/test_orchestrator_setup_loop.py::test_native_wire_confirmed_cycle[0-native_fake_wire]'
```

The focused gate passed 209 cases, with 2 optional archive skips and 5 warnings
in 5.30 s. It includes missing/conflicting evidence, a supplied mandatory
Vision gate, escaped strings and lookalike keys, oversized evidence rejected
before HTTP, and zero/one/two-image native requests.

The final complete virtual route passed on `6c99bd8`: 1 passed, 75 warnings
in 96.97 s (95.39 s inside the cycle). The select used 23,228 units. The terminal
used 25,299 text/schema/label bytes plus 4,096 for one image: 29,395/29,696,
301 spare for this packet, not a universal guarantee. The independently
decoded select and terminal contracts matched all eight configured bindings
and Vision policies (two enabled, all nonblocking), independent quantitative
and unchecked mesh facts, and supplied pickup confidence/stability/experiment
fields. All ten owners made 32 requests, the journal and run API showed 27
completed tasks, and the 18 named callbacks and 49,550 journal bytes matched
the earlier campaign. The guard denied no call, the real CSV/Analysis and BO
lineage reached next Design, and the task and inference queues drained.

## Reproduction and isolation

Use an offline Linux validation environment with the repository's pinned
Python 3.12 dependencies and Matplotlib/fonts. The run used a read-only
validation overlay for the pinned ARM64 `mapbox-earcut==2.1.0` wheel (SHA-256
`3f6181c097afb5de2a7160424cdb0660510bf8689ed4585a3f61f3f52596c18b`).
Never use a live app lifespan or an operating hardware/model endpoint.

The exact runner commands below use `I=.superpowers/sdd/2026-12-08-owner-task-lifecycle/run-isolated-tests.sh`
from repository root; the runner changes cwd to `/snapshot/runtime`. To
recreate that private boundary without its scratch path, use the following
recipe. Bind a **clean source snapshot without runtime data** and an existing
read-only dependency environment, not the host home. Fill in `SRC`, `DEPS`
and `OVERLAY` as absolute paths; use a separate empty directory for `OVERLAY`
if all dependencies are in `DEPS`. Pass pytest selectors as positional args:

```bash
set -euo pipefail
ns=$(python3 -c 'import json,os; print(json.dumps({k:os.readlink("/proc/self/ns/"+k) for k in ("pid","net","mnt","ipc","user")}))')
bwrap --unshare-all --unshare-user --disable-userns --die-with-parent --new-session --cap-drop ALL --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib \
  --ro-bind /etc/ld.so.cache /etc/ld.so.cache --ro-bind /etc/fonts /etc/fonts \
  --ro-bind-data 4 /etc/passwd --ro-bind-data 5 /etc/nsswitch.conf \
  --ro-bind "$SRC" /snapshot --ro-bind "$DEPS" /deps --ro-bind "$OVERLAY" /validation-deps \
  --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --dir /tmp/cache --dir /tmp/ax4lab-user \
  --ro-bind-data 3 /tmp/bindings.json --setenv ATR_PATH_BINDINGS /tmp/bindings.json \
  --setenv PATH /deps/bin:/usr/bin:/bin --setenv PYTHONPATH /snapshot/runtime:/validation-deps:/deps/lib/python3.12/site-packages \
  --setenv ATR_SANDBOX_HOST_NAMESPACES "$ns" --setenv ATR_SANDBOX_HOST_PID "$$" --setenv ATR_SANDBOX_HOST_PATH "$SRC" \
  --setenv PYTHON_DOTENV_DISABLED 1 --setenv PYTHONDONTWRITEBYTECODE 1 --setenv PYTHONNOUSERSITE 1 \
  --setenv PYTEST_DISABLE_PLUGIN_AUTOLOAD 1 --setenv XDG_CACHE_HOME /tmp/cache --setenv MPLBACKEND Agg \
  --setenv OMP_NUM_THREADS 1 --setenv OPENBLAS_NUM_THREADS 1 --setenv MKL_NUM_THREADS 1 --setenv NUMEXPR_NUM_THREADS 1 \
  --setenv ATR_LAYOUT_SANDBOX 1 --setenv CUDA_VISIBLE_DEVICES '' --setenv NEMOCLAW_AUTO_START_PROXY 0 \
  --setenv ATR_CPU_WORKERS 0 --setenv ATR_MONITOR_WORKERS 0 --setenv AUTONOMOUS_BACKEND vllm \
  --setenv AUTONOMOUS_USE_REAL_LLM_IN_TEST 0 --setenv AUTONOMOUS_ALLOW_MOCK_FALLBACK 1 \
  --setenv VLLM_BASE_URL http://127.0.0.1:9/v1 --setenv OLLAMA_BASE_URL http://127.0.0.1:9 \
  --chdir /snapshot/runtime --remount-ro / -- \
  /usr/bin/timeout -k 5s "${AX4LAB_TEST_TIMEOUT:-180}s" /deps/bin/python3 -S -u -c \
  'import sys; from tools.repository_layout.sandbox import require_boundary; require_boundary(); import matplotlib.font_manager; import pytest; sys.exit(pytest.main(sys.argv[1:]))' \
  -p pytest_asyncio.plugin -p anyio.pytest_plugin -p no:cacheprovider --tb=short "$@" \
  3<<<'{"schema":"atr.path_bindings.v1","stores":{"run_root":"/tmp/atr/runs","memory_root":"/tmp/atr/memory","artifact_root":"/tmp/atr/artifacts","output_root":"/tmp/atr/outputs","source_inbox_root":"/tmp/atr/inbox","user_file_root":"/tmp/atr/user_files","log_root":"/tmp/atr/logs"}}' \
  4<<<"validation:x:$(id -u):$(id -g):Validation:/tmp/ax4lab-user:/bin/bash" \
  5<<<$'passwd: files\ngroup: files\nhosts: files'
```

```bash
bash "$I" -q -s --disable-warnings tests/integration/test_owner_lifecycle_pressure.py
bash "$I" -q --disable-warnings tests/integration/test_orchestrator_setup_loop.py::test_virtual_worker_curve_reaches_approved_30mm_specimen_half_strain
AX4LAB_TEST_TIMEOUT=410 bash "$I" -q -s --disable-warnings -x tests/integration/test_orchestrator_setup_loop.py::test_native_wire_confirmed_cycle
bash "$I" -q --disable-warnings tests/unit/test_owner_adapter_contract.py tests/unit/test_owner_task_projection.py tests/integration/test_runtime_refresh_contract.py
bash "$I" -q --disable-warnings tests/unit/test_equipment_decision.py -k reads_handoff
bash "$I" -q --disable-warnings tests/unit/test_equipment_decision.py tests/unit/test_equipment_workflow_decision.py tests/unit/test_owner_native_decisions.py
AX4LAB_TEST_TIMEOUT=90 bash "$I" -q --disable-warnings --maxfail=1
```

Exact broader focused selection (551 passed; baseline package catalog failure):

```bash
bash "$I" -q --disable-warnings \
  tests/unit/test_owner_task_projection.py \
  tests/unit/test_owner_adapter_contract.py \
  tests/integration/test_runtime_refresh_contract.py \
  tests/integration/test_agent_execution_graph_api.py \
  tests/unit/test_owner_task_lifecycle.py \
  tests/unit/test_agent_harness_tasks.py \
  tests/unit/test_agent_harness_session.py \
  tests/unit/test_agent_harness_integration.py \
  tests/unit/test_agent_execution_graph.py \
  tests/unit/test_owner_native_decisions.py \
  tests/unit/test_design_native_tools.py \
  tests/unit/test_native_tool_calls.py \
  tests/unit/test_llm_connections.py \
  tests/unit/test_package_contracts.py \
  tests/integration/test_packages_api.py \
  tests/unit/test_equipment_workflow_decision.py \
  tests/unit/test_guardian_agent.py \
  tests/unit/test_llm_lease.py \
  tests/integration/test_owner_lifecycle_pressure.py \
  tests/unit/test_layout_validation_sandbox.py::test_os_boundary_denies_host_resources \
  tests/unit/test_vision_decision.py::test_clearance_model_disagreement_prevents_analysis_after_completed_replay \
  tests/unit/test_vision_decision.py::test_model_acceptance_does_not_override_clearance_detector_gate \
  tests/unit/test_manipulation_decision.py::test_clearance_handoff_requires_manipulation_after_vision \
  tests/unit/test_analysis_agent.py::test_analysis_agent_reads_utm_csv_file \
  tests/unit/test_equipment_decision.py::test_equipment_route_preserves_model_but_has_own_complete_json_output_budget \
  tests/unit/test_equipment_decision.py::test_registered_native_equipment_selection_preserves_schema_and_budget
```

## Limitations

An intentionally cancelled test barrier is not the production stop procedure.
Mock HTTP compatibility is not proof of model judgment, native support on an
arbitrary server, rate limits, throughput or deployment. Live-model and
supervised physical validation were not authorized. Hardware settlement,
physical stability and scientific validity cannot be inferred from this suite.

## 2026-12-08 — final review boundary checks

On `bd02fbc`, controlled regressions first
reproduced the prepare-observer intent swap, integer-to-Boolean mutation
after evaluation, changed queued specimen/UTM records, stale queued and
in-flight manual bridge routes, lost camera contradiction, premature terminal
instructions and retired graph failures entering a replacement run.

At `f2abea5`, replacing the prepared spec dispatched no evaluation; changing
the seed type after one simulated callback did not finalize or replay it.
Changing a consumed Equipment handoff prevented graph admission, while a
preview-only update did not. With the controller idle, switching providers
before bridge admission selected the new fake HTTP route; switching during
HTTP rejected the old response without another send. The independent negative
camera record and positive completion signal were decoded from both Equipment
requests. Screen/execution/CSV result review was required at terminal review,
not before selecting the configured workflow. Retired direct graph failures
were absent from the replacement logger, recent events and subscriber.

One isolated native virtual cycle reached next Design: **32 native HTTP
sends, 27 tasks, 18 simulated device-boundary callbacks**, 49,550 journal
bytes (92.74 s internally). Equipment select used 23,098 input units;
terminal used 25,297 plus a 4,096 image reserve, or **29,393/29,696**.
No provider/model/device service was contacted. This packet fit does not
establish universal fit or real model quality. Sequential journal reopens
still scan prior rows; production latency and unbounded run length were
not tested.

Affected lifecycle, Equipment, Specimen, Manipulation, native adapter and
graph/API regression union: 410 passed, two optional historical archive
checks skipped (112.23 s). No repository-wide campaign was repeated.

## Review acceptance and remaining boundaries

The task reviews and final whole-increment review, followed by one scoped
final fix review, found no remaining Critical or Important issue in the
reviewed changes. This does not turn the recorded baseline failures, optional
skips, or unrun model/hardware checks into passes. The source branch remains
separate from operating deployment.

The Specimen regression establishes typed intent protection **from completed
preparation onward**. Earlier asynchronous geometry preparation still writes
its local spec back to state in the pre-existing preparation path. Whether an
operator route can replace that spec concurrently was not established. The
tests do not prove that such a hypothetical edit survives the writeback;
investigating this earlier boundary is separate from the reviewed fix.

Repeated synchronous journal scans and the older Equipment preflight error
being obscured by `CONTRACT_SCHEMA_INVALID` remain recorded follow-ups. The
latter was not normalized because changing its result type can change
existing retry versus Guardian routing. No new recovery policy was introduced.
