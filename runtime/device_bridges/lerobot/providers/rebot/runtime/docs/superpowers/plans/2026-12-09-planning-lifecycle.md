# Planning startup and teardown

User-authorized maintenance: all configured planning components start reliably and owned processes close on stop. Existing torque/HOLD semantics, algorithms, saved tasks, speeds and camera/model disabled/auto policies are retained. User has repeatedly requested direct implementation; no further design approval is needed.

## Design

Keep existing Python CLI, ROS graph, console and camera/model owners. Add explicit readiness and aggregate failures at the lifecycle boundary rather than a new daemon. Reuse healthy components, upgrade stale stopped console binaries through the existing console lifecycle, and never replace a running unrelated session. Record which shared scene/gateway services this planning session started so stop can preserve independent AX4LAB services. On stop first request and confirm motor HOLD, shut down auxiliary writers while ROS/CAN remain available, then close owner and graph with the existing procedure. Partial cleanup remains visible and retryable.

## Work

- [x] Console/editor: current-image stopped-container startup preserving mode/data; gateway/browser start/stop readiness; tests.
- [x] Search: wait for fresh worker, selected models, resident planner, configured cameras; preserve D555 enable preference across stop; deterministic child cleanup; tests.
- [x] Orchestration: start/reuse share full service readiness, structured status and failure report; ownership-aware reverse teardown; tests.
- [x] RViz: wait for an actual ready process, surface immediate exit; avoid duplicate windows; investigate saved resource crash without hiding it by blind restart.
- [x] Integration: relevant tests and no-hardware process integration, fresh review, actual/mirror source sync, stopped-container current native identity verification.

## Verification boundary

No live planning start/torque/reset/camera capture is performed during coding. Integration uses temporary services/isolated containers without hardware. User requested code lifecycle correction; this is not evidence a physical full start has completed. Preserve current stopped hardware state unless explicitly steered to launch.

Completed: 426 focused/integrated offline tests passed; isolated network-none ROS readiness smoke passed. Actual hardware remains stopped. Previous RViz Ogre crash was inspected but not reproduced/fixed. See docs/planning-lifecycle-2026-12-09.md.
