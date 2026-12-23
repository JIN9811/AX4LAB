---
{"topic_id":"test-modes","owner":"documentation","source_refs":["system/runtime/test_mode.md","system/agents/specimen_agent.md"],"source_revision":{"system/runtime/test_mode.md":"8e5cab5b7bb239a506a7cdc90b2bbd75dd2fdc10b06d16dd6377d6e3dd629143","system/agents/specimen_agent.md":"ad549b6576786f3fc95c1b6c43834550952be97e1fe9c4f05883f4546d8d1fdf"},"verified_at":"2026-12-22T23:34:21+09:00","applicability":"Public AX4LAB reference: test-modes","status":"reviewed"}
---

# Test Modes — Scenarios and Physical Effects

Test scenarios use the normal Orchestrator conversation, Setup updates and execution-approval path. An automatic participant answers instead of the researcher. Test mode does not inherently mean no hardware actuation.

Open **Main → Run Control → Test Mode Settings**. Inspect the saved boundaries for Specimen Making, Vision, Manipulation and Lab Equipment individually. For a virtual exercise, select **Virtual Bridge · Virtual Lab** and verify **Preflight only** on all four paths. Saved overrides can mix physical and virtual stages. The table describes the built-in selections.

| Mode | Printer path | Other equipment |
|---|---|---|
| Virtual Bridge · Virtual Lab | Existing slicing preparation and virtual printer | Virtual policy; no physical actuation |
| Installed Printer | Slicing followed by ejection-only project | Physical by default; inspect saved profiles |
| Physical Print | Full print, cooling and autoejection | Physical by default; inspect saved profiles |

Installed-printer mode omits the print body and cooling wait, but ejection commands can still actuate hardware. Mixed profiles retain existing boundaries such as separate transfer confirmation.

## What to check before comparing trials

Read the saved device modes as well as the scenario label. A virtual printer or a skipped print body says nothing about whether the remaining transfer and test stages are physical. In results, distinguish supplied measurements from synthetic test data before comparing objectives.

**Total Cycles** is shared by all three profiles. Existing runs keep their admitted settings. A virtual ORC request can specify its own schedule. Compare the completed count to the accepted total for this run. Guardian uses the configured fallback only when no cycle contract is present. **Start test** submits a test request. For a conversation, open **Live → Chat → ORC** and state the intended scenario once.

## Example requests

- Test mode, virtual bridge.
- Test mode, installed printer.
- Test mode, physical print.

These illustrate requests; reading the Wiki does not send them. An unspecified test mode must not select an arbitrary physical profile.

## Automatic-input limits

The automatic participant provides only requested scenario facts in natural language. It cannot directly dispatch agents or invent physical transfers, readiness or completion evidence. Safety recovery, physical transfer confirmation and owner-setting approvals remain human responsibilities. User intervention, stop and reset obey existing input-control boundaries.

Scenario automation does not replace the LLM with a mock. Controlled-model development tests and validation with the registered model are distinct. Synthetic TEST data must not become real measurement evidence.

[Test-mode reference](../../runtime/test_mode.md), [fabrication workflow](specimen-role.md).
