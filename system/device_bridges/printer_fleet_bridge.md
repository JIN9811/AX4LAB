<!-- atr-doc
doc_type: reference
subtype: runtime
status: active
authority: descriptive
audience:
  - researcher
  - operator
  - developer
  - integrator
scope:
  - printer_fleet
  - provider_routing
  - specimen_fabrication
summary: Current contract for selecting, configuring, and routing AX4LAB printer providers without silent fallback.
source_of_truth:
  - runtime/device_bridges/printer_fleet/module.py
  - runtime/device_bridges/printer_fleet/bridge.py
  - runtime/mcp_tools/printer_tools.py
  - runtime/configs/devices.yaml
  - runtime/app/main.py
  - runtime/app/routes/printer_fleet.py
  - runtime/app/routes/printer_status.py
last_verified: 2026-09-29
verified_against: dd0d772
related_docs:
  - system/device_bridges/README.md
  - system/device_bridges/bambu_x2d_bridge.md
  - system/agents/specimen_agent.md
supersedes: []
-->

Verification scope: full-document read and static source/configuration inspection
at `dd0d772`; no hardware, model-provider or service execution. Dated test and
physical-evidence entries below retain their original scope and are not rerun claims.

# Printer Fleet Bridge Reference

<img src="../../runtime/web/static/workspace_icons/printer.webp" width="96" alt="3D Printer Workspace icon">

Main GUI: **3D Printer · Workspace** opens the printer workspace in a separate window.

## Status at a Glance

| At a glance | Details |
|---|---|
| Purpose | Select a printer profile and route preparation/status requests |
| Connects | Specimen / 3D workspace ↔ selected Bambu LAN provider |
| Effect | Delegated upload and motion are possible; no silent provider fallback |
| Implementation | [Printer tools](../../runtime/mcp_tools/printer_tools.py) |
| Verification | [Recorded scope and evidence](#current-verification) · 2026-08-09 |

## Instance identity and monitoring

The API separates `device_name` (connection field `printer_name`), local registration name `label`, and immutable `profile_id`. The ID, not either name, selects a profile. Register with `read_only: true` to exclude an instance from dispatch and verification. Its only editable field is the local alias. `GET /api/printer/fleet/{profile_id}/observe` subscribes to reports without MQTT publishing and returns only a status summary. This is an application boundary, not a firmware permission.

### Choose and verify assignment

In [3D Printer](../../docs/tutorials/device_workspace_3dp_usage.en.md), choose **New printer → Save details** to register a supported LAN instance or select an existing ID. **Apply** changes the active printer. Check the station and camera with **Verify**, then review the assignment and settings for each printer.

| Assignment | Guard |
|---|---|
| **Fixed** | Select the intended instance. A later wait or uncertain acknowledgement remains tied to it. |
| **Auto · approved printers** with a shared station | Include the selected printer and only enabled, verified LAN instances using the same station and ActiveCam. |
| **Auto · approved printers** with two stations | Use one instance at `printer_left` and one at `printer_right`. Each dispatch requires a reviewed route matching that printer, station, camera and physical pickup task revision. |

The [dispatch policy](../../runtime/device_bridges/printer_fleet/dispatch.py) rechecks the selection snapshot and profile revisions. Resolve changed inputs through review. Station, readiness, existing claims, volume, material, nozzle, preset and support requirements can exclude a candidate. The fleet priority orders eligible printers. **AMS / Material Slots** separately orders compatible trays on the assigned printer.

The [current registry](../../runtime/device_bridges/printer_fleet/instances.py) supports Bambu LAN. Earlier Prusa observations are historical. A published job with an uncertain outcome must be reconciled on its original instance. Follow [printer wait recovery](../../docs/gui/printer_wait_recovery.md).

## Summary

The Printer Fleet boundary chooses one configured printer profile and routes
`printer.prepare` and health work to the matching Bambu LAN
implementation. It owns selection and normalized fleet state; provider
implementations own their network commands and device-specific proof.

## Package Composition

The installed [Fleet descriptor](../../runtime/device_bridges/printer_fleet/module.py)
publishes `printer_fleet@1.0.0`. The [Specimen Agent Package](../../runtime/packages/agents/specimen/package.yaml)
references it; Design has no bridge dependency. Package membership is available
through `GET /api/packages` without opening transports or reading connection
memory. A shared bridge remains one installed module across package references.

| Owner | Folder and requirements | Runtime boundary |
|---|---|---|
| Printer Fleet | [Fleet](../../runtime/device_bridges/printer_fleet/README.md) · [Requirements](../../runtime/device_bridges/printer_fleet/requirements.txt) | Existing manager and tool registration |
| Bambu provider | [Bambu](../../runtime/device_bridges/printer_fleet/README.md) · [Requirements](../../runtime/device_bridges/printer_fleet/providers/bambu-requirements.txt) | Provider clients and autoejection transformer |

The original flat imports remain identity-preserving compatibility adapters.
Provider commands, selection, configuration and artifact locations are unchanged.
External slicers are documented separately from Python requirements. Experimental
Package import/export carries declarations and editable drafts, not credentials,
equipment readiness or installation actions; see the [package contract](../../runtime/packages/README.md).

The 2026-09-13 folder migration was checked with 150 original provider/tool/
autoejection tests and 57 overlapping workflow/completion checks. These used
virtual or intercepted transports; they are not additional live-printer evidence.

## Scope

Included: profile inventory, default/explicit selection, connection-memory
paths, shared status/config APIs, provider dispatch, and fallback policy.
Excluded: detailed MQTT/FTPS behavior, slicer internals, and physical
operating procedures, which belong to provider References and Guides.

## Source of Truth

`PrinterDeviceBridgeManager` and `register_printer_tools` define current
routing. `configs/devices.yaml` declares `bambulab_x2d_lab_01` as the default,
with automatic fallback disabled. Register additional serials through the workspace.

## Actual Role

The manager resolves a profile from payload and fleet memory, returns a
redacted selection record, and dispatches by the registered protocol. It does not autonomously move a printer, reinterpret
provider failures as success, or switch providers after a failure.

## System Position and Agent Handoffs

![Printer Fleet system position](assets/figures/printer_fleet_01_system_handoffs.svg)

**Figure Printer Fleet-1.** Specimen and operator requests enter one selection
boundary and return a provider-qualified result and evidence; the dashed
provider choice is explicit configuration, not automatic fallback. This is an
`inspection` projection, not live-print evidence.

| Producer | Input | Consumer/output |
|---|---|---|
| Specimen Agent | fabrication payload and optional profile/provider selector | provider workflow result and specimen digital thread |
| Operator `/printer` workspace | fleet, connection, profile changes | persisted redacted selection/configuration |
| Guardian/device health | requested profile context | normalized provider health and mode |

## Inputs, Commands, and Outputs

| Category | Current contract |
|---|---|
| Selection input | profile ID, provider/model hints, persisted active profile, configured default |
| Tool command | `printer.prepare`; shared `device.health` |
| Configuration output | enabled profiles, capabilities, active/default IDs, fallback flag |
| Execution output | selected-printer record, selection reason, provider, mode, result/artifact fields |

Selection remains locked for the request. A result cannot silently represent a
different provider than the selected profile.

## Internal Execution

![Printer Fleet execution boundary](assets/figures/printer_fleet_02_execution_effect_boundary.svg)

**Figure Printer Fleet-2.** Profile resolution precedes provider dispatch;
provider gates own the first external effect, while manager memory and
selection evidence remain local. Inspection establishes structure only.

| Phase | Read | Decision/write | Failure rule |
|---|---|---|---|
| Resolve | payload hints, fleet memory, enabled profiles | exact active profile and reason | unknown/disabled profile blocks |
| Normalize | capabilities and provider ID | redacted selected-printer record | do not expose credentials |
| Dispatch | provider | protocol adapter | no cross-provider retry |
| Return | provider result | normalized provider/mode/fallback fields | preserve provider failure |

## API Surface

| Family | Methods | Purpose/effect |
|---|---|---|
| `/api/printer/fleet` | GET, POST | inspect or select fleet profile; local configuration |
| `/api/printer/connection` | GET, POST | provider-qualified connection memory |
| `/api/printer/profile` | GET, POST | shared print profile defaults |
| `/api/printer/status` | GET | selected provider health/readiness |
| `/api/printer/*` provider actions | mixed | delegated slicing, probe, start, proof, or ejection behavior |

OpenAPI is exhaustive; this table is a functional ownership view.

## Tools and Registry Integration

`register_printer_tools` registers `printer.prepare` and `device.health`. Admission resolves a device before queueing. Physical jobs use a serial-derived resource key, not a label. A claim persists across restarts until its outcome and handoff are verified.

## Connections and Protocols

![Printer Fleet API and connections](assets/figures/printer_fleet_03_api_connection_architecture.svg)

**Figure Printer Fleet-3.** API and tool entries converge on the selector,
then cross a provider-owned protocol boundary. No model, UI, or graph
descriptor bypasses provider validation and live gates. Evidence state is
inspection-backed.

The `bambu_lan_v1` adapter owns the MQTT, transfer and video clients. A printer model selects manufacturing settings, not a transport.

## Configuration and Secrets

`configs/devices.yaml` owns default profile, enabled providers, priorities,
capabilities, connection-memory paths, and `allow_automatic_fallback`.
`memory/printer_fleet.json` owns mutable selection. API responses use redacted
profiles; credentials remain in provider memory/environment and MUST NOT be
written to this Reference or figures.

## State, Events, Artifacts, and Evidence

Fleet state includes active/default profile, provider capabilities, selection
reason, and fallback policy. Provider output carries hashes, G-code, telemetry,
job status, or proof. The manager does not convert those artifacts into proof
of physical completion.

## Runtime Modes and Fallbacks

Virtual preparation issues no commands. Physical preparation requires the approved instance set, compatible settings, current evidence and live gates. Auto selects only before dispatch. Waiting or ambiguous results do not authorize switching devices.

## Safety, Approval, and Effect Boundary

Profile selection and memory writes have local effects. Physical possibility
begins only inside a provider upload/start/control/ejection path after mode,
capability, artifact, approval, and proof gates. The fleet manager cannot make
a provider safe merely by marking it active.

## Errors, Timeouts, and Recovery

Unknown or disabled profiles block before dispatch. Provider errors and
timeouts retain the selected identity. Before retry, inspect fleet selection,
provider connection, job/telemetry state, and artifact identity. Never switch
providers to recover an unknown physical effect.

## Operator and GUI Surfaces

The `/printer` workspace and fleet/connection/profile/status APIs expose
selection, capability, readiness, and provider-specific controls. UI state is
descriptive; it does not arm a live action outside the API/provider gates.

## Current Verification

The 2026-09-13 consolidation passed 164 fleet/provider/tool tests and 19
Specimen linkage, mode-prefix and module/API tests. The registered-model
virtual-device cycle completed through the next Design handoff: 34 successful
API model calls across 10 owners, zero physical calls, 393.809 s cycle time.
Slicer/device boundaries and measurement data were simulated; this is not new
hardware validation. See the [commands and scope record](../retained-history/superpowers/plans/2026-09-13-specimen-agent-packages.md#printer-fleet-consolidation-and-ide-separation--2026-09-13).

Inspection covered the manager/config classes, `register_printer_tools`,
printer route handlers, configured profiles, and focused printer fleet tests at
baseline `188a1d6`. No multi-printer live failover campaign was run.

## Limitations and Known Gaps

The graph exposes one logical `printer_fleet` bridge. Multiple registered devices do not imply multiple active experiments.

## Related Documents

- [Bambu X2D Bridge](bambu_x2d_bridge.md)
- [Specimen Agent](../agents/specimen_agent.md)
- [Bridge Matrix](bridge_api_connection_matrix.md)
