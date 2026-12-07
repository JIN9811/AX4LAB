<!-- atr-doc
doc_type: evidence
subtype: test_report
status: active
authority: evidentiary
audience: [developer, operator, reviewer]
scope: [native_agent_decisions, local_inference_memory]
summary: Validation record for owner-native decision expansion and single-deployment KV cache sizing.
evidence_date: 2026-12-07
method: Isolated owner-contract regressions, reviewed code, and synthetic concurrent requests to the existing local model; no device actions.
related_docs:
  - system/runtime/agent_harness.md
  - system/specs/2026-12-07-all-agent-native-decisions.md
  - system/plans/2026-12-07-all-agent-native-kv.md
supersedes: []
-->

# Native Owner Decisions and KV Cache Validation

## Scope and evidence basis

Source baseline: `ca29391`. Operating baseline: `52a9103`.
Both checkouts already have a shared two-call LLM lease and a separate two-task
coordinator. This work does not add a second model or parallel experiment stages.

## Cache sizing

The existing Gemma deployment uses NVFP4 weights, FP8 KV cache, a 32768-token
window and MTP with four speculative tokens. Baseline KV reservation was
28.44 GiB and sampled GPU allocation was 65,580 MiB (64.04 GiB). These figures
are not additive with host memory on the unified-memory GB10 machine.

Immediately before this change the host reported 124,608 MiB total,
103,785 MiB used, 20,823 MiB available and 14,939 MiB swap used. Other desktop
processes remain running, so differences in host memory are not an isolated
model-only measurement.

The applied setting is `--kv-cache-memory-bytes 8589934592` (8 GiB); all other
model flags remain unchanged. The explicit cap controls KV reservation instead
of automatic utilization-based sizing. The vLLM startup free-memory guard still
uses the utilization setting. See the
[vLLM 0.21.0 argument reference](https://docs.vllm.ai/en/v0.21.0/configuration/engine_args/#kv-cache-memory-bytes).

The launch-contract regression failed before the flag was added, then all
22 tests in `tests/unit/test_vllm_startup_performance.py` passed. Existing
Pydantic field-shadow warnings remain. The single Recreate rollout loaded
successfully; the server reported 81,676 KV tokens and 2.49x maximum 32K
request concurrency. The model weights still occupied 32.06 GiB.

## Concurrent request acceptance

The temporary probe tokenizes two distinct synthetic prompts near the 32K
window and requests 128 bounded output tokens each. Acceptance requires:

- successful, distinct responses with matching actual token usage;
- overlapping token streams and server-reported two running requests;
- no prefix-cache hit, preemption, unexpected traffic or engine replacement;
- sampled GPU allocation and host available memory throughout the pair.

Seven offline probe checks passed. The real two-request probe also passed:

| Measurement | Observed result |
|---|---|
| Prompt tokens | 32,611 and 32,609 |
| Output tokens | 128 each; totals 32,739 and 32,737 |
| Both output streams active | 5.57 seconds, corroborated by server running count 2 |
| HTTP/counter outcome | Two successes; 65,220 prompt and 256 generated tokens |
| Prefix-cache hits / preemptions | 0 / 0 |
| Idle GPU allocation | 44,558 MiB (43.51 GiB), down from 65,580 MiB |
| Sampled peak GPU allocation | 44,894 MiB; 336 MiB above idle |
| Sampled peak active KV fraction | 59.31% of the reserved cache |
| Minimum host available memory | 42,257,560 KiB (40.30 GiB) |

The allocation decrease was 21,022 MiB (20.53 GiB); this is not a promise of
the same host-RAM change in every workload. Swap remained allocated rather
than being forcibly cleared. First-token latency was 97.15 and 179.99 seconds,
and total request time 185.56 and 187.38 seconds. This deliberately large,
cold-input capacity test encountered inference-time kernel compilation; it is
not a normal agent-latency benchmark or proof that parallelism is faster.

Local raw evidence: `/tmp/ax4lab-kv-pair-20261207/{summary.json,samples.jsonl}`.
EngineCore PID remained 2152142 throughout the pair. No second server was
started; the previous instance was replaced through the existing deployment.
After the additional native/image probes, a separate spot check showed
45,290 MiB for the same EngineCore and 41,591 MiB host available memory.
Allocations can grow with warmed execution paths; the approximately 20 GiB
reduction is not a fixed ceiling on total model allocation.

## Owner-native validation

The installed Design configuration and eight additional owner configurations
explicitly select native tool calls. The same existing Gemma endpoint was
tested with real owner decision functions, synthetic current-run evidence,
temporary stores and no device/tool registry. These were decision probes, not
complete experimental agent runs.

| Owner | Real-model result |
|---|---|
| Design | Accepted after two calls |
| Orchestrator | Prepared the synthetic handoff; handler was an in-memory receipt |
| Specimen | Accepted fabrication proposal; executor was an in-memory receipt |
| Vision | Accepted preflight; separate two-image synthetic evidence review also passed |
| Manipulation | Accepted the configured proposal; no robot execution |
| Equipment | Accepted the saved-workflow proposal; no workflow execution |
| Analysis | Selected analysis; no live measurement or result publication |
| Knowledge | Accepted after inspect/publish; original schema failure fixed and retested |
| BO | Inspected diagnostics and returned to owner; no optimizer execution |

The first nine-owner run passed eight checks. Knowledge's existing validator
correctly rejected a missing `no_knowledge_reason`: the new native schema had
incorrectly advertised that argument as optional. The schema now requires it,
with a nonempty value before any note receipt. The validator was not relaxed;
the real-model retry passed in two calls (8.12 seconds).

A separate application-level concurrency probe used independent Analysis and
Vision contexts sharing the real two-slot LLM lease. Both returned validated
native decisions with HTTP 200 and reported token usage. Their requests
overlapped for 3.93 seconds; both active lease owners were observed at HTTP
delivery/settlement, and the lease was idle afterward. Total probe time was
4.00 seconds. This verifies admission and overlapping requests, not a measured
speedup versus sequential execution.

Local probe receipts:

- `/tmp/ax4lab_owner_native_probe_20261207_okj5rbnj/results.jsonl`
- `/tmp/ax4lab_owner_native_probe_20261207_oh0qgboh/results.jsonl`
- `/tmp/ax4lab_owner_native_probe_20261207_p9aelshj/results.jsonl`
- `/tmp/ax4lab_owner_app_concurrency_20261207_2mamiyby/results.json`

Copies of these receipts, capacity samples and probe scripts are retained in
the operating checkout's ignored `runtime/runs/all-agent-native-kv-20261207/`
directory. They contain synthetic probe results, not a physical run.

## Review and regression checks

The independent review reproduced stale live-input use in Knowledge, BO and
Analysis, and an Orchestrator optional-Wiki budget mismatch. All four were
fixed and re-reviewed. A fifth compatibility check confirmed standalone
Equipment no longer attaches legacy JSON response formatting to a native
request. The scoped re-review found no new important/critical issues.

The final focused suite passed **273 tests** in the source checkout (5.36 s)
and the operating checkout (5.18 s), with five existing Pydantic field-shadow
warnings. The test wrapper isolates network, PID namespace and devices and
mounts the source read-only. Coverage command after that isolation setup:

```sh
python -m pytest -q \
  tests/unit/test_owner_native_decisions.py \
  tests/unit/test_native_tool_calls.py \
  tests/unit/test_agent_harness_integration.py \
  tests/unit/test_agent_harness_session.py \
  tests/unit/test_agent_harness_tasks.py \
  tests/unit/test_llm_lease.py \
  tests/unit/test_vllm_startup_performance.py \
  tests/integration/test_orchestrator_handoff_projection.py \
  tests/unit/test_distribution_layout.py::test_harness_package_import_closure_has_positive_distribution_selection
```

The broader owner regression run had 633 passes, two skips and ten failures;
the same ten failures reproduced on baseline `ca29391` under the same
isolation. Eight fixtures write to the read-only run tree; two Equipment
fixtures expect an obsolete, unregistered model route. After review fixes,
another selected regression run had 96 passes and one baseline-reproduced
read-only Analysis fixture failure. The bounded full-suite attempt stopped
at the existing airless integration test's missing optional `mapbox_earcut`
dependency (28 tests had passed). **The full suite is not reported as green.**

## Operating application

Only this task's reviewed changes were ported to `/home/jin/Desktop/AX4LAB`;
unrelated main-branch features were not merged. The older operating Analysis
objective-service interface and base-context prompt signature were preserved.
The idle AX4LAB service reloaded successfully (child PID 2368520); `/api/state`
remained idle. Each of the nine `/api/modules/{owner}` responses reported
enabled native transport and a 32768-token window. Existing API-first routing
was not changed. The single Gemma EngineCore PID remained 2152142.

The final real-model smoke using operating-checkout imports passed all nine
requested owner checks, with zero failures or holds. It used the same existing
Gemma endpoint, no device registry and no real executor. Results are retained
at `/tmp/ax4lab_owner_native_probe_20261207_kewwf1ve/results.jsonl` and copied to
`runtime/runs/all-agent-native-kv-20261207/operating-owners/results.jsonl`.
Neither this check nor the operating reload started an experiment.

## Documentation checks

The source documentation validator passed after named source-maintenance
identities were refreshed without changing historical receipts. Operating
validation still reports 17 pre-existing identity mismatches in older docs,
none in this task's six updated/new Markdown documents. The operating
validator and unrelated older documents were not replaced to hide those
baseline failures. Both worktrees' patch whitespace checks passed.

## Limitations

Synthetic text capacity is not evidence of worst-case simultaneous image
encoding, VLA co-residency, device motion or a complete physical experiment.
API transport tests do not establish compatibility with every external model.
