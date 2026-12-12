<!-- atr-doc
doc_type: evidence
subtype: test_report
status: active
authority: evidentiary
audience: [developer, maintainer, reviewer]
scope: [native_tool_calling, design_decision]
summary: Native Design verification with isolated fixtures and real Gemma4 inference, without finalization or device operation.
evidence_date: 2026-12-07
method: Disconnected tests and historical isolated probes, followed by paired JSON/native measurements and a read-only harness check on the existing operating Gemma4 instance.
related_docs:
  - system/runtime/agent_harness.md
  - system/specs/2026-12-07-native-design-tools.md
  - system/plans/2026-12-07-native-design-tools.md
supersedes: []
-->

# Native Design tool verification

## Summary

The native protocol is implemented at `6766812`, with rejected-response audit
and response-policy fixes at `2fc94c8`. A real Gemma4 test accepted
the same synthetic candidate through both protocols: native used two model
responses and JSON used three. No specimen finalization, experiment run,
printer, robot or UTM action was invoked.

This source-checkout evidence was ported into the operating checkout on
2026-12-07 KST from documentation revision `2d1ad55`. The measurements below
belong to the dedicated 4096-context, 2 GiB KV-cache probe described here;
they are not measurements of the current full-capacity operating model or
proof that the operating service has loaded the native implementation.

## Question and scope

Can the existing Design owner use provider-native calls, batch independent
reads, preserve domain validation, and continue through matching tool results?

The installed Design declaration remains unchanged and disabled by default.
The initial sections below document the isolated development probe. The later
existing-instance section separately records operating-checkout code and
model verification. The external API adapter was tested against a local
compatible endpoint, not a paid external provider.

## Evidence basis and environment

- Cached NVIDIA Gemma-4-31B-IT-NVFP4, snapshot
  `4135a98a9b728a548947683219633b25682223ac`, served as `gemma4:31b`.
- Existing ARM64 vLLM image, source revision `f247de72b`, on GB10 unified memory.
- Dedicated loopback endpoint; no production endpoint registration changes.
  The stopped management cluster was not restarted.
- Context 4096, one sequence, eager execution, explicit 2 GiB KV cache,
  FlashInfer autotuning disabled, native parser `gemma4`, tool choice `auto`.
  This parser does not support forced `required` or named selection.
- Offline cached model loading with a read-only model-subtree mount. No model
  downloads. The probe container had a 56 GiB RAM limit and no container swap.
- Read-only source and private temporary stores for live probes; host networking
  was shared solely to reach the model endpoint. Device files, credentials,
  and a ToolRegistry were not supplied. This is not a claim of network isolation.

The first startup was stopped when swap exhausted and memory pressure rose.
Weights had loaded at 30.1 GiB, but automatic KV sizing selected 15.93 GiB and
kernel autotuning began. The bounded retry became ready in about 57 seconds
with a 2 GiB cache. At readiness, host available memory was about 44 GiB and
the container reported no OOM events. Existing physical processes and the
operating GUI remained running. These figures are startup observations, not
a general model-memory requirement.

## Method

1. Invoke the real `VLLMBackend` and `OpenAIBackend` with one read-only
   `read_marker` function. Validate the returned name, arguments and call ID.
2. Build a synthetic `OrchestratorState` and the existing
   `DesignAgent._prepare_design_payload`. Use the real `AgentContext`,
   `ModuleRuntimeContext`, vLLM adapter and `decide_design`; do not call
   `DesignAgent.run` or finalization.
3. For each protocol, use the same neutral module system guidance: inspect
   candidate and history first, batch them when native tools are available,
   then accept the valid authorized candidate. Keep the normal Design output
   and time budgets. The fixture has no measured performance or prior records.
4. Compare domain outcome, actual model responses, usage and elapsed time.
   The native run preceded JSON; each was measured once. There was no randomized
   order, repeated sampling or cache normalization.

## Findings

| Real-model check | Result |
|---|---|
| vLLM adapter | Correct native `read_marker` call; empty assistant text; 15 output tokens; 4.106 s |
| API adapter, local compatible endpoint | Correct native `read_marker` call; empty assistant text; 15 output tokens; 2.870 s |
| Native Design | Candidate + history reads in response 1; acceptance in response 2; `cand-1-01` accepted; 26.079 s |
| JSON Design | Candidate read, history read, then acceptance; same candidate accepted; 44.187 s |
| Native Design, default system prompt | Valid acceptance without a module prompt override; 1 response, 83 output tokens, 16.347 s |

Native consumed 3,145 aggregate prompt tokens and 132 completion tokens across
two responses. JSON consumed 4,416 prompt tokens and 226 completion tokens across
three responses. Both preserved the existing owner evaluation and did not
fabricate measured performance. The native transcript paired both read results
with their original call IDs before acceptance.

The observed times describe this single synthetic comparison, not a promised
speedup. Schemas, model behavior, cache state and output length also affect
latency; fewer round trips do not guarantee faster completion for every task.
The default-prompt check is separate: it did not require the two preliminary
reads and is not included in the paired latency comparison.
After the review fix at `2fc94c8`, the default-prompt real-model check was
repeated: the same candidate was accepted in one response, 99 output tokens,
18.614 seconds. No finalization followed.

## Reproduction commands

In a disconnected environment with the project's existing test dependencies:

```bash
cd runtime
python -m pytest -q tests/unit/test_native_tool_calls.py \
  tests/unit/test_design_native_tools.py tests/unit/test_agent_harness_integration.py \
  tests/unit/test_design_decision.py
```

For live inference, supply a tool-capable endpoint to the actual adapters and
repeat the method above using only synthetic in-memory inputs. The local probe
launcher and machine-specific cached-model paths are verification aids, not
deployment defaults. Do not use the operating experiment controller to run
this read-only test.

## Existing AX4LAB instance: deployment and memory check

A second verification used the operating checkout on 2026-12-07 (KST), after
porting the native/harness runtime without unrelated branch changes. This
supersedes the earlier non-deployment limitation only for this scoped check.

- Reused the existing one-replica Gemma Deployment, with Recreate strategy.
  Added only `--enable-auto-tool-choice --tool-call-parser gemma4`; no duplicate
  server, new weights, endpoint-registration change or device operation.
- vLLM 0.21.0, NVIDIA Gemma-4-31B-IT-NVFP4, 32768 context, GPU utilization
  0.55 and four-token MTP remained unchanged. The same post-restart EngineCore
  served every trial. The new KV reservation was 28.44 GiB; pre-restart
  allocation is not used as a protocol comparison.
- Warmed JSON and native once each, then measured JSON/native/native/JSON
  serially using the same synthetic candidate, guidance and 256-token per-call
  output cap. Runtime imports completed before sampling.
- Sampled process GPU-context memory every 200 ms and vLLM cache occupancy,
  request counters and host MemAvailable every 250 ms. The counter deltas
  matched all probe requests; no extra request or PID/config change was seen.

| Protocol | Measured times (s) | Mean time (s) | Model responses | Mean total tokens | Sampled GPU-context peak |
|---|---|---:|---:|---:|---:|
| JSON | 14.62, 12.34 | 13.48 | 3 | 4649 | 65580 MiB |
| Native | 8.40, 8.83 | 8.62 | 2 | 3278 | 65580 MiB |

Both protocols read the candidate and history, then accepted `cand-1-01`.
Native reduced mean elapsed time by 36.1% and aggregate tokens by 29.5% in
this small warm-cache comparison. The two independent reads shared one native
response; this was not two parallel model requests.

No additional process-memory allocation was detectable at this sampling
resolution: idle and sampled peaks were 65580 MiB (64.04 GiB). This is GB10
shared-memory GPU-context allocation, **not separate dedicated VRAM**, and it
already includes reserved KV capacity. Native does not shrink model weights or
the preallocated cache. Measured cache-occupancy peaks were 1.71–2.74% for JSON
and 2.69–2.73% for native; prefix caching and request lengths prevent interpreting
these as a general cache-memory saving. Native's largest request was
2019–2021 tokens versus JSON's 1940 despite fewer aggregate tokens.
Host MemAvailable stayed above 8.15 GiB during the warmups and comparison;
host memory is not added to the GPU-context figure.

A separate real-model, enabled-harness check used the existing
`design.prepare` and `design.decide` handlers, shared two-slot coordinator,
32768 conservative context budget, registered endpoint binding and task
journal. It accepted the same candidate in two responses (8.73 s, 3277 tokens)
and produced an `execution.task.completed` receipt. Its graph ended at
`design.decide`: finalization, specimen publication and all device handlers
were excluded. The installed default remains JSON/harness-disabled; the
explicit native module configuration was exercised in the read-only fixture,
without changing the operator's API/local-model priority.

The first sampler attempt was invalid before any LLM request because cold
Python imports blocked its freshness timer. It is excluded, not counted as
model failure. The fixed sampler's five offline checks passed. Production
focused regressions passed 348 tests, with a separate 204-test rerun; source
identity/load checks passed 52 tests. Full-suite verification remains incomplete:
it stopped after 28 passes at the existing airless integration dependency
failure `No module named 'mapbox_earcut'`. This is not a full experiment or
repository-wide reliability result.

Local raw samples, summaries and the reproducible probe are preserved under
the ignored `runtime/runs/native-toolcall-verification-20261207/` directory
of the operating checkout. They are not packaged or published with this report.

## Historical probe limitations

- Live tests exercised Design decision code and context forwarding, not owner
  finalization, publication, concurrent live agents or device operation.
- The live probe called the decision directly with its existing round/time
  bounds; coordinator admission, endpoint pin reconciliation and conservative
  byte-budget enforcement were checked with isolated fixtures, not this
  4096-token model instance. The trial is not a full live harness deployment.
- Real external API credentials, quotas and provider-specific behavior were
  not tested. Both adapter probes reached the same local Gemma4 endpoint.
- The broad disconnected selection passed 295 tests, with one optional build
  check skipped and the controller-owned identity check deferred. Five existing
  schema warnings remained.
- After review fixes, a fresh focused selection passed 127 tests, including
  sanitized rejection receipts and response tool-choice/parallel constraints.
  Stale replies, pre-send errors and HTTP failures do not gain false receipts.
- Final audit fix `798a319` also records a bounded receipt for oversized native
  replies without preserving their content or dispatching tools. Its two new
  cases and the covering regression selection passed: 129 tests, five existing
  schema warnings. Documentation and current-identity checks passed separately
  in a 46-test selection.
- The full-suite attempt stopped after 28 passes at an unrelated airless
  geometry integration test: the validation environment lacked `mapbox_earcut`.
  This is not a full repository test pass.
- These results do not establish deployment to the operating server. Native
  mode remains an explicit opt-in; default JSON and experiment order remain.

## Related documents

- [Current runtime contract](../agent_harness.md)
- [Approved design](../../specs/2026-12-07-native-design-tools.md)
- [Implementation plan](../../plans/2026-12-07-native-design-tools.md)
