# Placement point face selection

Goal: User requested right-click numeric face input, stored on placement point and used at placement, not immediate movement. Retain XYZ and face through dragging/restart.
Architecture: Shared validated target file and nonblocking desktop number dialog. Virtual point queues selected-face replay; physical held placement uses explicit CAD face through existing MoveIt execution. No changes to torque or controller paths. Physical MoveIt is connected; startup latched Stale hold loop/feedback. Recovery awaits current arm-support confirmation for existing OFF/reset/ON procedure. No pick/place trajectory sent.
Execution: inline in existing worktree; user explicitly directed implementation. No additional design approval needed.
- [x] Tests: persistence/migration, cancellation/invalid input/busy, all six requested normals and offset grasp placement.
- [x] Shared numeric dialog and point persistence; virtual and existing physical marker integration.
- [x] Propagate chosen CAD face to held placement, rejecting unknown CAD axes.
- [x] UI interaction and focused regression checks; mirror scoped files/docs. No physical motion without live hardware.
