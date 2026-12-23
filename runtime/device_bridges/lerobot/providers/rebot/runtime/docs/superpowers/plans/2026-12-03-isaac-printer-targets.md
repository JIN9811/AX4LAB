# Shared execution targets and printer specimen

Goal: spawn the existing 50 mm gyroid STL on the simulated printer bed, exercise simulated motion, and offer physical/Isaac execution and independent connection/reconnect controls for every task in the common editor.
Authorization: user requested implementation; prior instruction opts out of extra design questions. Physical motion is not needed for UI work. Keep existing algorithms/task revisions and ROS73 control running. Only ROS75 motion tests.
Architecture: a loopback gateway serves the existing editor; canonical definitions remain in the physical task API. Execution/resource requests target one fixed local backend. Isaac execution gets an immutable snapshot of the selected canonical revision, with source revision retained in results. No cross-target retry/fallback. Both targets expose independent status/reconnect. No motor recovery on reconnect. Native MTC/BT format remains unchanged.
Scope: every task receives the target controls; missing target services produce explicit failure, never mock success. Printer validation uses the real STL in PhysX and actual measured object/joint poses.

## Review focus
- Never dispatch Isaac-selected actions to physical ROS73.
- Run cancellation/results remain bound to their original target after UI changes.
- Draft/task/revision unchanged by target switch; snapshot must match requested saved revision.
- Failed/restarted simulator reports disconnected and can reconnect without physical restart.
- Mesh dimensions exactly 50 mm and bed placement derived from live scene, no floating/fall-through or forced grasp attachment.

## Tasks
- [x] 1. Convert source STL to a reusable runtime mesh; derive bed surface; spawn dynamic body and planner geometry, verify settled height and a simulated printer approach/pick.
- [x] 2. Add loopback execution gateway + immutable revision routing and independent status/reconnect; focused API tests including no fallback/cancel ownership.
- [x] 3. Add shared target controls, status/reconnect and run target attribution; test generic task behavior and preserve stored tasks.
- [x] 4. Apply UI/gateway, verify browser + native MTC execution, review changes, sync deployment and document commands/limits. No commit/push requested.
- [x] 5. User follow-up: validate the complete saved printer→scale→UTM route in PhysX, including scale release/regrasp and final empty HOME. Known-pose simulation validation remains explicitly separate from perception and real weighing.
- [x] 6. User follow-up: upper-side chamber LED emitters at existing diffuser geometry; persist a 1mm near plane for the overview camera (default 1m caused wheel zoom clipping).

Ruling: current runtime contains live untracked source absent at Git HEAD; preserve branch and all unrelated edits. Existing local service launches persist; gateway adds no physical controller restart.

## Execution record
- Canonical tasks: 7/7 hashes unchanged (work/isaac-printer-targets-20261203/tasks-after.json).
- Gateway unit/snapshot/lifecycle: 24 passed. Console core: 190 passed, ROS-specific status polling: 1 passed in isolated ROS75 container. Web: 181 passed; production build passed.
- Fresh read-only review found four issues: lost-run reconnect deadlock, lost console with live physics, cross-target shared locking, history target label. Reproduced failures first; fixed with target-specific operation locks, explicit owned Isaac restart and verified-stop history reconciliation, reconnect UI availability and recorded target precedence. Regression tests passed.
- Ruling: retain current runtime checkout because live implementation is untracked at HEAD; no branch reset/commit/push requested. Synchronize only scope files to deployment.
- Ruling: known STL position is the first simulation contact check; existing vision workers remain explicit unsupported services in Isaac, never simulated success or physical fallback.
- Root cause during live approach: PhysX link3/link5 convex approximation made contacts absent in original MoveIt mesh; 64-hull shrink-wrapped decomposition permits pregrasp and grasp approach with measured feedback. Physical model/control unchanged.
- Actual printer contact check passed: 50mm gyroid, 60.642mm measured lift, about 86.2mm transfer and release on the original bed; 828 samples, no forced physical attachment.
- Live lost-console check: stopped only the labeled Isaac console while a Wait task was active. Gateway displayed UNKNOWN, browser reconnect restored the owned Isaac stack. The console had recorded CANCELED during shutdown; that terminal outcome was preserved rather than overwritten.
- Restart exposed PhysX aggregate-pair capacity exhaustion; increased that specific small buffer to 16,384. Also retained Isaac environment identity while reconnecting, with failing-then-passing regression coverage.
- Full-route extension uses the existing native graspnet_pick_plan MTC graph and scale_transfer_candidates placement helper, not a second planning algorithm. Split the same composed collision meshes into native bed/pan/platen semantic IDs without dropping geometry. Native planning of all 5 printer and 14 scale/UTM arm segments passed with a 10-degree pickup inclination; physical contact execution is being checked.
- Four chamber RectLights (two per printer) share the original 3×140mm diffuser placement. Emission/intensity are visual simulation settings, not calibrated photometry. No added render products or frame histories.

- Full contact route passed twice: segmented diagnostic first, then the native continuous paths after review correction. Final measured placement error 1.620mm and orientation error 0.007 degrees. Scale support/regrasp, UTM support and empty arm home verified; no physical attachment or real weight measurement.
- Runtime/deployment scope synchronized; canonical 7 task hashes unchanged. 17 Isaac tests passed. Both gateway target connections healthy; clipping range persisted after restart.
