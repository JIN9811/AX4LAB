<!-- atr-doc
doc_type: plan
subtype: implementation
status: review
authority: execution
audience: [developer, maintainer, reviewer]
scope: [native_tool_calling, design_decision]
summary: Implement and verify native Design tools without changing operating experiment behavior.
execution_status: completed
governing_design: system/specs/2026-12-07-native-design-tools.md
related_docs:
  - system/specs/2026-12-07-native-design-tools.md
  - system/runtime/agent_harness.md
supersedes: []
-->

# Native Design tools implementation plan

This is the completed source-checkout execution record, ported from `2d1ad55`
on 2026-12-07 KST. Its constraints and measurements describe that original
task, not authorization to restart services or repeat live tests in this
checkout. Current runtime behavior belongs to the
[runtime reference](../runtime/agent_harness.md).

**Goal:** Native Design tool calling on existing API/vLLM paths, followed by a
real Gemma4 read-only test.

**Architecture:** Preserve the existing owner dispatcher. A typed native
request carries schemas and assistant/tool history through both context entry
points; a normalized response carries tool calls. Only independent reads can
share a model response. The existing text-JSON path remains selectable.

**Tech Stack:** Python, existing HTTPX Chat Completions adapters, Pydantic,
pytest and the existing module/package contracts.

**Spec:** `system/specs/2026-12-07-native-design-tools.md`.

## Global constraints

- Work only in the existing isolated `codex/agent-harness-runtime` checkout.
- Preserve pre-existing documentation edits. No main merge, push, operating
  server restart, run launch, physical actions or new automatic stop policy.
- User approved native implementation and real Gemma4 startup/testing. A
  stopped cluster must not be started blindly; unrelated workloads stay intact.
- Enabled native sessions remain registered-endpoint pinned and do not fall
  back to JSON or another provider. Disabled/text behavior remains unchanged.
- Keep existing round limits and owner acceptance; tool batching is reads only.
- Follow the current documentation Standard; do not replace existing layouts.

## Review focus

- Null assistant content with valid calls must not trigger fallback.
- Truncated/malformed/duplicate/mixed calls must not partially dispatch.
- Every call ID must be paired exactly once; model-round budget is not a
  tool-count budget, and schema/history bytes must not bypass context limits.
- Request/input mutation while queued, sending or accepting must retain the
  existing live revision checks and private endpoint pin.
- Actual Design invocation and package settings must select native behavior;
  a raw HTTP demonstration alone does not prove AX4LAB integration.

### Task 1: Native protocol and Design integration

**Files:** Modify `runtime/backends/llm_backend.py`, API/vLLM clients,
`runtime/agents/base_agent.py`, `runtime/orchestrator/langgraph_runtime.py`,
`runtime/agents/harness/context.py`, `runtime/agents/harness/integration.py`,
`runtime/graphs/schema.py`, `runtime/agents/design/decision.py`,
`runtime/agents/design/execution.py`. Add focused backend-neutral helpers in
`runtime/backends/tool_calling.py` if needed. Add
`runtime/tests/unit/test_native_tool_calls.py` and
`runtime/tests/unit/test_design_native_tools.py`; extend existing harness
integration tests for real context/graph/package paths. Update positive
distribution inventory for new source/tests, but leave current-identity
manifest refresh to the controller after all edits settle.

**Interfaces:** Introduce `NativeToolRequest` with `tools`, `messages`
(assistant/tool suffix only), `tool_choice` (default `auto`) and
`parallel_tool_calls` (default true). Add optional keyword
`tool_request: NativeToolRequest | None = None` to completion entry points and
supported adapters; only pass it when present. Add normalized `LLMToolCall`
(`id`, `name`, `arguments`) and `LLMResponse.tool_calls`; maintain old response
construction. Expose a shared schema/history validation and serialization
helper rather than duplicate adapter parsing. Implement strict rejection of
malformed native responses, with enough finish-reason handling to reject
truncation. Choose the minimal representation for arguments consistently.
The installed Gemma4 parser supports automatic calls but not forced
`required`/named calls. Design uses `auto` with ordinary JSON schemas (no
unverified strict-grammar claim) and still requires valid tool proposals in
host validation. Native mode never treats plain prose as a successful decision.

- [x] Write RED behavioral tests for both adapter payloads/results, context
  forwarding/empty-text acceptance, full-request budgeting, old-path parity,
  and no fallback on unsupported/malformed native calls.
- [x] Run focused RED in the disconnected runner and record the failure.
- [x] Implement the native protocol and `tool_protocol` typed setting.
- [x] Write/run Design RED: candidate+history read batch then accept (two
  responses), JSON equivalent (three), correct assistant/tool continuation,
  single terminal only, full-batch rejection without partial dispatch,
  malformed/duplicate/stale/forged proposals and same timeout/cancellation.
- [x] Implement via shared owner validation/dispatch, not a copied domain
  decision implementation. Preserve default behavior and current artifacts.
- [x] Run focused GREEN and existing harness/Design/backend/schema/package
  regression selections. Run the project suite once with `--maxfail=1` in
  the disconnected environment; report environmental or unrelated failures.
- [x] Self-review and commit only this task's code/tests/distribution edits.
  Do not stage earlier documentation changes or credentials.

### Task 2: Real Gemma4 verification and documentation

**Files:** Current harness reference and EN/KO concepts, scoped test evidence,
governed document inventory and current source-maintenance identities. Keep
machine-specific launch/probe scripts and raw data in this plan's ignored
workspace; publish only sanitized method/results.

- [x] Inspect runtime status, memory, registered endpoint and cached serving
  image/parser. Start only Gemma4 using the verified safe path.
- [x] Run an actual adapter native-call probe and the actual Design decision
  loop against a fixed synthetic candidate/history fixture, with no device
  tools or finalization. Compare JSON/native outcome, requests, usage and
  elapsed time; do not claim a speedup from a single noncomparable run.
- [x] Record results and exact remaining limits in the existing docs style.
  Update current identities without rewriting historical receipts.
- [x] Run whole docs validator, relevant tests, syntax and whitespace checks.
  Obtain focused and final review; fix concrete regressions, then report the
  implementation and model-test status without deploying the experiment.

## Execution record

Implementation `6766812` passed 295 focused/regression tests. The full-suite
attempt stopped on the existing missing `mapbox_earcut` dependency after 28
passes; no geometry or dependency changes were made. Real Gemma4 accepted the
same synthetic candidate in two native responses (26.079 s) and three JSON
responses (44.187 s). This is one comparison, not a general speedup claim.
Both adapter probes and the native default-prompt check passed. Documentation
validation and 46 documentation/identity tests passed before final review.

The task review identified missing receipts for rejected native replies;
`2fc94c8` adds sanitized receipts and response-policy checks. The focused
post-fix selection passed 127 tests. Final audit fix `798a319` covers oversized
replies; its covering selection passed 129 tests. The scoped final re-review
found both findings addressed and no new breakage. Current identities and
documentation are revalidated before handoff; deployment and full-suite
dependency repair remain outside this completed implementation plan. See the
[test evidence](../runtime/evidence/native_design_tools_validation.md) for scope,
resource conditions and deployment limitations.
