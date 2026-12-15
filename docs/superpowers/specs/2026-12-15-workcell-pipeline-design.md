<!-- atr-doc
doc_type: design
subtype: architecture
status: active
authority: proposal
audience: [developer, operator]
scope: [runtime, device_bridges, module_contracts, live_gui]
summary: Overlap fabrication, serialize shared equipment and bind each physical SEA observation to a verified CAS mass.
decision_status: approved
related_docs: [docs/concepts/workcell.md]
supersedes: []
-->

# Multi-specimen scheduling and measured mass

**Intent.** In one approved experiment, keep the available printers productive while a single RS, CAS and press handle one specimen at a time. Respect the experiment protocol, not a model name or a hard-coded size. This extends the [single-specimen assignment design](2026-12-15-single-specimen-device-scheduling-design.md). It is not evidence of deployment or device qualification.

## Approaches

- Serial whole cycles preserve current order, but leave independent printers idle. Retain this for old packages.
- Batch BO can print together, but waits for every result before proposing more work.
- **Selected: asynchronous BO with a durable specimen queue.** Keep one experiment and one LangGraph stage executor. Physical prints overlap; the shared controller never runs two mutable agent states concurrently. React to the first verified print completion. Recompute proposals after each accepted result with the other pending designs represented, without fabricating observations.

## Contract

- ORC confirms a bounded specimen budget, approved physical routes and protocol. Fixed means one exact device; Auto chooses among reviewed, healthy, unclaimed routes using protocol, capabilities, device ID, station, camera and RS task revision. A read-only device does not participate. Do not infer pickup sides from printer names.
- Treat dispatch order, print completion order and accepted result count separately. Pin run, experiment, cycle, specimen, printer job, route and artifacts. Hold intent before side effects; reconcile interrupted jobs by identity. Do not replay physical starts, change assignments in flight or share mutable specimen state. Preserve Guardian, operator approval, pause, stop and emergency controls.
- The physical weighing route is printer → vision → RS → CAS → RS → UTM. Capture the empty scale and loaded samples while fresh in the same session. Seal tare-corrected grams and original reading identities at transfer, before the long compression test. No missing, foreign, stale, unstable or simulated reading authorizes a physical SEA result. Slicer mass remains manufacturing metadata. The corresponding UTM record and verified net mass must belong to the same specimen. Keep approved source-specific evidence checks intact.
- The second transfer waits for confirmed removal and a fresh matching empty-platen verification. Never infer removal from successful compression, elapsed time, restart or operator acknowledgement alone. Absent a qualified clearance task, indicate that unattended repetition is unavailable before dispatch. Do not create robot motions, change printer permissions, or run hardware during verification.
- Show assigned printer, scale, queue order, pending designs and hold reasons in existing Run Control / Live surfaces. Keep virtual results distinct from physical evidence. Test two different pickup stations, reversed completion, ambiguous starts, stale evidence, missing removal and budget exhaustion with disconnected transports.
