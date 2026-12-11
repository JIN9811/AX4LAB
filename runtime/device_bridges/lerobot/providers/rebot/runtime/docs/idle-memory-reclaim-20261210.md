# Idle memory reclamation — 2026-12-10

User scope: reduce memory without changing robot operation.

## Change

- `bt_console`, the preloaded `graspnet_pick_plan` worker, and RViz's HomePanel return already-free glibc heap pages with `malloc_trim(0)` after 10 seconds idle.
- At least 128 MiB of allocator-free space is required. Attempt once per activity cycle; do not repeatedly trim an idle process. Native code uses a request/task mutex; RViz waits for fresh idle search status and completion of the entire MTC run, including paused runs.
- Live model/planner allocations, planning scene caches, saved tasks, plan-only previews, failure previews and RViz displays remain intact. No allocator tuning or forced model unloading was added.
- Planning algorithms, target poses, calibration, candidate selection, camera modes, trajectory timing, task order and motor control are unchanged.

## Application

Applied to the actual `/workspace` runtime and mirrored source in `rebot-b601-rs-setup/vr-moveit`. Rebuilt the native runtime image and live native executables. Reloaded only idle task/search processes and RViz; saved the user's live RViz view before reload.

Motor owner PID 2342188 and MoveGroup PID 2342483 retained their original process start identities. Torque stayed OFF; all three camera modes stayed disabled as selected by the user. GraspNet and the native planner were preloaded again and are ready. No robot motion was requested.

## Evidence and limits

- Allocator test: approximately 255 MiB returned while every live allocation retained its contents; busy/cooldown/one-attempt-per-cycle assertions pass.
- Isolated native MTC regression suite: 17 tests passed. Qt tests verify whole-task/search busy gating and retention of planned/paused previews.
- All 7 saved task definitions and revisions compare equal before/after.
- New native/source build identity: `e6a9c6a1ac42a37936837c2665f5f770a9916f4f99cbbcb9f8801fc8eef93a87`; API reports connected, plan-ready and native-plan-ready.
- RViz's first actual idle trim took 7 ms. RSS immediately around this call went from 3543.81 to 3475.57 MiB (about 68 MiB returned); reported allocator-free space was 139.8 MiB, which is **not** the amount of physical RAM returned.
- The larger observed drop in the three reloaded processes (about 16.1 → 5.4 GiB total RSS) includes restart cleanup of prior work. It must not be attributed entirely to the new trim hook or promised for every cycle. A new physical cycle was not executed for this memory-only change.

Runtime records: `.runtime/memory-reclaim-20261210/` contains before/after process memory, subsecond samples, task snapshots, build/test logs and protected process identities. No commit or push was performed for this change.
