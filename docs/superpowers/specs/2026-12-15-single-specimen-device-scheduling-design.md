<!-- atr-doc
doc_type: design
subtype: architecture
status: active
authority: proposal
audience: [developer, operator]
scope: [runtime, device_bridges, module_contracts, live_gui]
summary: Route a single specimen through protocol-compatible, individually identified resources without changing the experiment graph.
decision_status: approved
related_docs: [system/modularity.md, system/standards/operator_interaction.md]
supersedes: []
-->

# Protocol-based device assignment for one specimen

## Summary

Select the installed adapter by protocol, bind an individual device by ID and keep that choice for a specimen's work on that device. Approved design; not a deployment record.

## Problem

The lab has two X2D printers. The inspected installation has one saved connection with a host and serial for this family. A machine in the room is not proof of a configured endpoint. Two installations of the same model must work even when given identical names. Keep the existing ORC/LangGraph route, one active experiment and **one specimen in flight**. Each stage gets its own resource; a second printer is not a second specimen slot. Do not start the next design early, change BO ordering, add a cycle stop or authorize physical work.

## Goals and Non-goals

The single-specimen constraint applies to the experiment. Do not create an extra specimen through an API or manual shortcut into that run. For unrelated operator jobs retain existing rules: no new global lock on other equipment and no relaxation of approval or station exclusion. This is a target design, not a statement that both printers are online. Qualification, connecting the second machine, moving equipment, changing the running installation and supporting new wire protocols are outside implementation verification.

## Current Context

The fleet selector in `runtime/device_bridges/printer_fleet/bridge.py` accepts a model hint and can take the first match. The controller can fill in a hard-coded profile ID. The registered tool uses a fleet-wide queue key. Feedback from the correct device must survive both a change of active profile and a process restart.

## Options Considered

## Approaches

- A fixed ID with a queue is predictable, but cannot use another approved, compatible idle device at the next assignment.
- Name/model matching can choose the first of two indistinguishable machines. A bare transport such as MQTT cannot identify a machine or define its command dialect.
- **Protocol adapter plus physical device ID** is the operator's requested direction. Keep explicit selection as the default; the proposed Auto policy can choose within an approved set before binding. Both use the same resolver and checks. This costs one registration per physical device but does not require code per printer or a new agent.

## Decision

Use the third approach. Fixed by default and opt-in Auto are selection policies, not implicit permission to dispatch.

## Architecture and Contracts

### Contract and setup

- A trusted registry maps a versioned protocol key to one installed adapter. The first printer adapter is `bambu_lan_v1`: the existing LAN command/report dialect over MQTT and its supported file-transfer mechanisms, including FTPS. Retain the existing per-operation checks for transfer, streaming and ejection. An arbitrary MQTT endpoint is not sufficient. The simulator has a separate non-actuating identity. Unknown keys cannot load arbitrary code or fall back to the first adapter.
- A printer instance has an immutable opaque ID (existing `printer_profile_id` for wire compatibility), protocol key, editable label, enabled state, priority, station, private connection reference and capability/preset references. A local verified hardware identity (serial for this adapter) prevents duplicate aliases or conflicting endpoint registrations. Neither display name, order, model substring, provider hint, host alone nor slicer preset selects a machine. Keep any existing supported opaque ID stable even if its string contains a model.
- Use the existing 3DP workspace and fleet API to add, edit, verify and disable instances, select Fixed or Auto and set eligible IDs. New entries start unavailable until independently configured and verified. Display the label plus distinguishing short ID and readiness; accept identical labels. Store credentials per instance in protected local storage. Return only redacted metadata. An in-use binding cannot be deleted or repointed. Creating a second instance never copies another machine's secrets, clearance or calibration.
- Model-specific slicer definitions remain manufacturing data. Validate build volume, nozzle, material, print/support requirements, process preset and any necessary transfer, ejection, camera and pickup-station compatibility independently of protocol. Require a verified route for a physical handoff; never assume two beds share the same robot or vision configuration. An installed or virtual test must not silently become a physical print.

### From plan to dispatch

1. ORC records a fixed ID or an explicit allowed set, required capabilities, station constraints and execution mode in the existing approved plan. The model can propose requirements, not invent a verified ID, credential or approval. An absent choice in an older unbound plan requires confirmation before physical dispatch. For a new fixed plan, snapshot the current explicit choice rather than reading the UI selection on every call.
2. At the existing stage boundary, check predecessor evidence and permissions. Resolve only registered enabled devices with matching, recent, authoritative readiness and no incompatible claim. Fixed waits for precisely that ID. Auto chooses the lowest configured priority number then stable ID among eligible instances. No eligible device means a visible reason in the existing waiting/retry path, not an alternative mode. Recheck the exact choice under the reservation. Do not use stale cache data or synthetic rehearsal receipts for real work.
3. Bind the printer before slicing. Carry the resolved ID and configuration revision through Design/SPC, experiment evaluation, tool registry, bridge, monitoring and artifact collection. Bind the slicer results, ejection checks, bed evidence and job telemetry to the same instance and specimen. Revalidate before side effects; conflicting nested payloads, a changed identity/configuration or a more restrictive Guardian decision prevent dispatch. Never redirect on UI change, timeout or reconnect.
4. At subsequent stages, use the installed, approved vision, robot and equipment bindings for the specimen's location. Preserve existing fixed targets and protocols when no interchangeable set has been qualified. Resolve shared physical resources, including aliases of a worker or robot, to the same queue key. Keep the physical station occupied until the corresponding pickup or clearance evidence; do not hold all downstream resources during printing.
5. Record the binding and reason in the existing digital thread, checkpoint, Live and replay evidence. Show requested vs assigned device and a concise wait/recovery reason. Read-only status, cancellation and emergency stop must not queue behind ordinary actions. Emergency and job controls must target the actual job, never a newly selected default.

## Failure and Safety Design

Use one local durable claim store under the configured runtime data root with atomic uniqueness per physical resource and per logical action (run, cycle, specimen, stage, action and approved attempt). Resolve the concrete queue key before executing the handler; the existing in-process lock alone ends too early. All ordinary physical mutation paths including manual/API actions must respect the same claims. Keep readiness probes read-only. Persist intent before dispatch and store the device receipt or job identifier before advancing. Include the approved plan digest, device revision and timestamps; never persist access codes in receipts.

A losing claimant reevaluates before a binding exists. After binding there is no implicit substitution. A duplicate invocation returns the recorded outcome or follows the same active job. After restart reconcile the exact device/job; no matching proof means a visible reconciliation state, not a resend or automatic lease expiry. A known pre-dispatch cancellation can release an unused claim. An uncertain start, disconnect or cancellation needs positive terminal and relevant clearance evidence or explicit operator reconciliation. A new assignment after a retired binding requires renewed approval. Keep existing single-run gates, owner contracts and Guardian checks; disconnected schedule replay stays recording-only. Share only pure eligibility rules, not synthetic execution or offline authority.

For unresolved starts, only the existing authorized operator recovery path may reconcile a claim. Require separate evidence for terminal job state and station clearance where relevant, tied to the device, job or unresolved attempt, operator, time and reason. Neither a timeout nor a generic acknowledgement clears the bed. When evidence is missing keep the binding for investigation; no new override.

### Retirement and migration

Retire the physical printer family using the HTTP/REST provider in the baseline printer fleet at revision `4521a5d`, including its older model aliases, dedicated slicer and simulated provider. Remove it throughout tracked code, defaults, installers, adapters, fixtures, graph/package references, test data, user and system documentation, indexes and diagrams. Keep the generic simulator, LAN adapter's HTTP artifact transport, protocol-independent queue and shared printing functions. Replace retired examples with real supported test cases; regenerate affected manifests and check links. Do not rename an old approval into authority for another machine.

Preserve the existing supported printer ID and privately migrate its validated print settings to a neutral per-instance profile, including material, nozzle, placement and speed. On deployment use a one-time explicit local import from an operator-supplied source, without embedding a retired name or overwriting a destination, exposing credentials or changing original files. Bind previous device-specific evidence only where identity and validity can be verified. Report any unsupported saved selection as unconfigured. Leave historical experiment files, installed programs and unrelated local settings intact. The source checkout and running installation are separate.

## Acceptance Criteria

- Exercise two fake printers with the same protocol, name and preset, different IDs, serials and stations. Rename/reorder both and prove exact Fixed dispatch, Auto eligibility, stable tie-breaking, no cross-device telemetry or evidence, and no use of an unconfigured second machine. Unsupported protocols, duplicate identities, stale readiness and incompatible routes must not dispatch.
- Exercise the real application path with fake transports, not just the selector. Verify explicit target propagation, one-specimen ordering, single-resource contention with manual controls, retries, interrupted dispatch and restart recovery with zero duplicate starts. Check virtual execution, existing equipment profiles, urgent controls and offline replay regressions.
- Verify migration preserves the supported settings, leaves source data untouched and rejects ambiguous profiles. Check tracked paths and content, generated references, documentation links and architecture contracts. Do not contact hardware for these tests.

## Open Questions

The builder chooses storage internals, API spelling, view placement within existing workspaces and adapter-specific freshness limits using existing monitoring timeouts. Document these choices, registration, selection and reconciliation in the maintained guides before release.

## Related Evidence and Plan

The offline predecessor-receipt logic is described in [schedule replay](../../../runtime/experiments/disconnected_lab/SCHEDULE.md). See the [implementation plan](../plans/2026-12-15-single-specimen-device-scheduling.md).

## Limitations and Known Gaps

One configured connection does not validate the second printer's capabilities or placement. The local claim store only coordinates callers sharing the installation, not external printer clients.

## Verification

2026-12-15: read-only source and registration review, independent design review and operator approval of the design. Runtime tests and deployment are pending.

## Related Documents

[Modularity](../../../system/modularity.md) · [Operator interaction](../../../system/standards/operator_interaction.md)
