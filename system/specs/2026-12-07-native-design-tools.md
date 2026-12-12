<!-- atr-doc
doc_type: design
subtype: feature
status: review
authority: proposal
audience: [developer, maintainer, reviewer]
scope: [native_tool_calling, design_decision]
summary: Native Design tool calls through existing model routes, with independent read batches and unchanged owner acceptance.
decision_status: approved
related_docs:
  - system/runtime/agent_harness.md
  - system/plans/2026-12-07-native-design-tools.md
supersedes: []
-->

# Native Design tool calls

## Summary and approval

This records the original source-checkout decision and was ported from
`2d1ad55` on 2026-12-07 KST. The approval and exclusions below refer to that
original task, not additional operational authority in this checkout.

The owner requested implementation after reviewing the native-tool proposal on
2026-12-07, then explicitly requested a real Gemma4 startup and test. Native
calls use the existing registered model routes and Design operations. They do
not expose device tools or change the experiment graph. No production server
deployment, restart, merge or push is included in this request.

## Approaches

- Keep the text-JSON protocol: compatible, but still lacks standard call IDs
  and multiple tool proposals in one model response.
- Add native calls to existing adapters and the existing Design dispatcher:
  selected in the preceding conversation; preserve domain validation and
  expose only independent reads as batches.
- Replace the runtime with another agent engine: outside the approved scope.

## Contract

1. Add a backend-neutral typed native request and normalized tool calls to
   `LLMResponse`. Preserve existing text-only caller signatures and behavior
   when no native request is supplied. OpenAI-compatible vLLM and API adapters
   send real `tools`, `tool_choice` and assistant/tool history. A tools-only
   response with null content is valid; malformed/truncated calls are not.
2. Both AgentContext and ModuleRuntimeContext forward native requests through
   the existing inference lease, endpoint pin, final request-budget check and
   pre-send/response revision checks. Count tool definitions and history in
   the enabled budget. No silent fallback to text or another endpoint for a
   native request. Unsupported backends fail explicitly before invocation.
3. Extend module harness settings with `tool_protocol: json | native`, default
   `json`. Installed module declarations remain disabled/unchanged. Native
   Design is selected only by an enabled harness with the explicit protocol.
4. Reuse the four Design proposals and their validation, locked parameters,
   evidence rules, finalization and error/review routes. Native schemas carry
   candidate ID where applicable, brief reason and evidence references.
   A response contains either one terminal proposal (`accept_candidate` or
   `return_to_owner`), or a batch of independent reads (`inspect_candidate`,
   `inspect_history`). Validate the entire batch before any dispatch. Reject
   unknown tools, bad/duplicate IDs, malformed arguments, forged evidence,
   multiple terminal proposals and mixed read/terminal batches.
5. Append actual assistant calls and corresponding tool-result messages using
   call IDs. Do not duplicate the entire trace in every user prompt. Preserve
   owner artifacts and the existing decision result shape; batch size does
   not change existing model-round/deadline policy. Returned task completion
   still does not authorize a candidate handoff.
6. Verify sequential JSON and batched native fixture paths produce equivalent
   domain decisions; an independent candidate/history lookup can use two model
   responses rather than three. This is a round-count test, not a claimed
   real-world speedup. Measure real Gemma4 latency separately.

## Real-model test boundary

Inspect the registered Gemma4 endpoint and serving configuration. Use the
existing managed path when it can start only the requested model. If its
cluster is stopped and could revive unrelated services, use a dedicated,
loopback-only test instance from an already cached image/model without changing
production bindings. Respect memory headroom and leave active robot/device
processes untouched. Use actual AX4LAB adapters and Design decision code with
synthetic inputs and only in-memory read handlers; do not call finalization,
start a run or invoke a device registry. Record model/version, protocol,
tool-call correctness, model rounds, usage and latency. Unsupported parser or
resource limits are findings, not authorization to stop other workloads.

## Verification and limitations

This document specifies the design, not test evidence. Implementation and the
scoped final review are complete through `798a319`; the
[validation record](../runtime/evidence/native_design_tools_validation.md)
separates offline checks, real Gemma4 tests and remaining limits.
Native tool calling does
not eliminate model inference, schema tokens, domain validation, or the need
to measure performance. General delegation, context compression, task HTTP
APIs and process isolation remain separate work.

## Related documents

- [Implementation plan](../plans/2026-12-07-native-design-tools.md)
- [Existing harness](../runtime/agent_harness.md)
