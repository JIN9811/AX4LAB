<!-- atr-doc
doc_type: reference
subtype: runtime
status: active
provider_status: retired
authority: descriptive
audience:
  - researcher
  - operator
  - developer
  - integrator
scope:
  - prusa_mk4s
  - printer_provider
  - prusalink
summary: Current availability of the retired Prusa MK4S adapter and interpretation of its historical transport and validation records.
source_of_truth:
  - runtime/device_bridges/printer_fleet/instances.py
  - runtime/device_bridges/printer_fleet/README.md
  - runtime/configs/devices.yaml
  - runtime/mcp_tools/printer_tools.py
  - runtime/app/main.py
last_verified: 2026-12-22
verified_against: d6df050 for availability and dd0d772 for the historical reference
related_docs:
  - system/device_bridges/printer_fleet_bridge.md
  - system/hardware/printer_agent_prusabridge_phase1_runtime_guideline.txt
  - system/hardware/evidence/prusa_mk4s_live_validation_20260506.md
  - system/agents/specimen_agent.md
supersedes: []
-->

Verification scope: full-document read and static source/configuration inspection
at `dd0d772`; no hardware, model-provider or service execution. Dated test and
physical-evidence entries below retain their original scope and are not rerun claims.

# Prusa MK4S Bridge Reference

## Status at a Glance

**The current fleet does not include a Prusa MK4S or PrusaLink adapter.** The [protocol registry](../../runtime/device_bridges/printer_fleet/instances.py) accepts `bambu_lan_v1`. Use the [Printer Fleet guide](printer_fleet_bridge.md) and [current registration tutorial](../../docs/tutorials/device_workspace_3dp_usage.en.md) to check a supported instance. Do not select a Bambu adapter for a Prusa device.

| Question | Answer |
|---|---|
| Where is the current implementation list? | [Installed printer providers](../../runtime/device_bridges/printer_fleet/README.md) |
| What did the earlier integration cover? | Slicing, PrusaLink transfer, start, status and optional ejection |
| What device effects were possible? | Remote storage, heating and motion through enabled actions |
| Which records are retained? | [Recorded scope and evidence](#current-verification) · 2026-08-09 and [dated live validation](../hardware/evidence/prusa_mk4s_live_validation_20260506.md) |

## Summary

The following sections describe the earlier MK4S integration for interpreting archived records. Its provider source and requirements file are absent from the current installation. The legacy routes, flags, client names and diagrams below apply to that earlier implementation only.

## Scope

Included: configuration and memory resolution, virtual/live PrusaLink client,
slicing, print/ejection G-code validation, upload/start/status polling,
autoejection test, and workflow results. Excluded: firmware internals and
unqualified live behavior beyond recorded evidence.

## Source of Truth

`PrinterAgenticWorkflow` owns preparation and health, `PrusaLinkClient` owns
HTTP operations, `PrusaSlicerRunner` owns local slicing, and the validator/
bounds/ejection classes own deterministic G-code checks.

## Actual Role

The provider prepares an exact artifact for an explicitly selected Prusa
profile, validates it, probes or simulates PrusaLink, and may upload/start only
when mode and live gates permit. It does not treat upload as print completion or
perform uncalibrated ejection.

## System Position and Agent Handoffs

![Prusa MK4S system position](assets/figures/prusa_mk4s_01_system_handoffs.svg)

**Figure Prusa MK4S-1.** Printer Fleet sends an explicit Prusa selection to the
workflow; job/status and artifact evidence return to Specimen, Guardian, and
the operator. Live and ejection branches are conditional inspection paths.

| Upstream | Input | Output/consumer |
|---|---|---|
| Specimen/Printer Fleet | exact profile, STL/G-code and print intent | prepared artifact and provider result |
| Operator | connection/profile/ejection calibration | redacted readiness and test result |
| Guardian | device health and failure context | status/job/storage evidence |

## Inputs, Commands, and Outputs

Inputs include runtime mode, source/model path, slicer profile, printer profile,
storage/remote path, connection/auth memory, and optional ejection calibration.
Outputs include sliced G-code, validation/bounds report, transfer/start response,
job/status snapshots, hashes, and structured failure codes.

## Internal Execution

![Prusa MK4S execution boundary](assets/figures/prusa_mk4s_02_execution_effect_boundary.svg)

**Figure Prusa MK4S-2.** Local slicing and G-code checks precede PrusaLink
upload/start; ejection is a separately configured physical branch with its own
cooldown, envelope, calibration, and evidence gates. Figure evidence is
inspection only.

| Phase | Check/transformation | Effect |
|---|---|---|
| Resolve | devices config plus connection/profile memory | local state |
| Slice | executable/template/output/timeout | local subprocess and file |
| Validate | print commands, bounds, safe envelope, optional ejection tail | read/local artifact |
| Preflight | version/status/storage/job/transfer and ready-wait budget | network reads |
| Upload/start | live flags, payload identity, idle/finished readiness | physical possible |
| Observe | poll job/status and retain responses | evidence |

## API Surface

Prusa uses shared `/api/printer/status`, `/fleet`, `/connection`, `/profile`,
`/autoejection-status`, `/autoejection-config`, and `/autoejection-test`
families. Bambu-named endpoints reject non-Bambu selection rather than being
reused as Prusa commands.

## Tools and Registry Integration

`register_printer_tools` constructs `PrusaBridgeConfig` and
`PrinterAgenticWorkflow`. `printer.prepare` dispatches here only when the fleet
selector returns `prusa_mk4s`; `device.health` follows the same selection.
`PrusaBridge.execute` is a compatibility wrapper, not the primary registry
entry.

## Connections and Protocols

![Prusa MK4S API and connections](assets/figures/prusa_mk4s_03_api_connection_architecture.svg)

**Figure Prusa MK4S-3.** Tool/API entries reach PrusaSlicer and PrusaLink only
through the selected workflow, with authentication, live flags, validation,
and status evidence between local intent and physical action. No UI/model
bypass is allowed.

PrusaSlicer runs through the configured wrapper/template. PrusaLink uses HTTP
with digest, API-key, basic, or none authentication as configured; status,
storage, job, transfer, metadata, upload, and start are separate operations.

## Configuration and Secrets

`devices.printer.live`, `slicer`, `virtual_prusalink`,
`test_printer_live_promotion`, and `ejection` define behavior. Mutable
connection/profile data lives under `memory/`. Credential names are
`PRUSA_USERNAME`, `PRUSA_PASSWORD`, and `PRUSA_API_KEY`; values MUST remain out
of documents, figures, events, and normal responses.

## State, Events, Artifacts, and Evidence

Evidence includes source/G-code identity, validation/bounds, slicer command and
output, selected storage/remote path, PrusaLink responses, job transitions,
timeouts, and ejection calibration/result. A successful upload is not a
successful start, and a successful start is not completion.

## Runtime Modes and Fallbacks

Test mode uses virtual PrusaLink by default and validates payloads without
network effects. Deliberate test-to-real promotion requires `transport=real`
and `allow_real_network_in_test=true`. Live mode has independent status,
upload, start, ejection, and cancel/pause flags. There is no automatic Bambu
fallback.

## Safety, Approval, and Effect Boundary

Local slicing/validation is non-physical. Upload changes remote storage; start
can initiate motion and heat. The recorded configuration allowed live status, upload and start, and disabled ejection and cancel/pause. Ejection additionally requires
cooldown, calibrated geometry, envelope/feedrate validation, and configured
vision conditions.

## Errors, Timeouts, and Recovery

Missing executable, invalid G-code, unavailable storage, busy job, auth/network
failure, or disabled action blocks its phase. After upload/start timeout,
inspect remote file metadata, transfer, job, and printer status before retry.
Never assume no effect from a lost HTTP response.

## Operator and GUI Surfaces

The earlier `/printer` view distinguished virtual transport, upload, start and completion. Today's [printer workspace](../../docs/tutorials/device_workspace_3dp_usage.en.md) lists Bambu LAN instances. A saved Prusa report cannot be used to assign or verify a current job.

## Current Verification

The historical inspection covered bridge/workflow/client/slicer/validator classes, the configuration and route integration of that revision, unit tests, and the dated MK4S live
validation record. The dated record is evidence for that setup, not a universal
current guarantee.

## Limitations and Known Gaps

The earlier graph named Prusa while its fleet default was Bambu. Ejection was disabled with incomplete calibration values. The historical work did not cover every firmware, authentication or storage variation. No current MK4S dispatch path is available.

## Related Documents

- [Printer Fleet](printer_fleet_bridge.md)
- [Prusa Phase-One Guide](../hardware/printer_agent_prusabridge_phase1_runtime_guideline.txt)
- [Prusa Live Validation Record](../hardware/evidence/prusa_mk4s_live_validation_20260506.md)
- [Specimen Agent](../agents/specimen_agent.md)
