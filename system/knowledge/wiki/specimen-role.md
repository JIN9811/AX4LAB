---
{"topic_id":"specimen-role","owner":"specimen_agent","source_refs":["system/agents/specimen_agent.md","system/runtime/test_mode.md"],"source_revision":{"system/agents/specimen_agent.md":"ad549b6576786f3fc95c1b6c43834550952be97e1fe9c4f05883f4546d8d1fdf","system/runtime/test_mode.md":"8e5cab5b7bb239a506a7cdc90b2bbd75dd2fdc10b06d16dd6377d6e3dd629143"},"verified_at":"2026-12-22T23:34:21+09:00","applicability":"Public AX4LAB reference: specimen-role","status":"reviewed"}
---

# Specimen Making Agent — Fabrication

## Runtime decision reference

Specimen Making owns the configured fabrication task. Its current run-bound execution profile and registered workflow determine physical effects and required evidence. Descriptions of other printer modes are not instructions to skip, repeat or add work. Telemetry alone is not proof of this task's completion.

## Overview

Specimen Making (SPC) connects accepted Design specifications to fabrication. It owns geometry/manufacturing checks, bounded LLM decisions, registered printer-tool calls and result review—not merely printer status display.

## Why a valid STL can still need review

Specimen checks the locked request, source fingerprint and STL identity before reusing a Design result. If geometry evidence is corrupt, regeneration uses the same request. Mesh integrity and sampled wall thickness do not establish overhang, bridge or fixture suitability. A review-required result is not a dispatched print.

## Fabrication sequence

1. Receive the accepted specification and manufacturing conditions.
2. Check geometry, manufacturing constraints and path prerequisites.
3. After a permitted model decision, use the existing slicing/printer workflow.
4. Execute printing or ejection according to the selected mode.
5. Collect evidence for Vision and Manipulation handoff.

Printer Fleet owns connections, provider selection, telemetry and commands. Bambu LAN is a provider within that boundary. The agent package itself does not execute printer commands.

## Interpreting status

Printer running/done is device telemetry. SPC completion depends on the current run's intent, progress and required evidence. Another print's state or a polling result is not current-agent success.

Check **Test Mode Settings** and the admitted profile before comparing runs. The built-in **Physical Print** path includes the print body, cooling and configured ejection. **Installed Printer** slices normally and derives an ejection-only project. It skips the print body and cooling wait but can move hardware. Verify the job ID, selected station and handoff evidence for this specimen.

## Where to look

The Report shows fabrication conditions, readiness, Agentic Progress and handoff results. The 3D Printer Workspace exposes connection, camera, print defaults and G-code/autoejection settings. Previewing or saving settings does not authorize printing.

[Specimen reference](../../agents/specimen_agent.md), [test modes](test-modes.md), [packages and bridges](packages-and-plans.md).
