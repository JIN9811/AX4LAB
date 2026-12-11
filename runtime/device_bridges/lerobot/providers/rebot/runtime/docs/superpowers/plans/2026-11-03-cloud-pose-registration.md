# Fused cloud scale pose registration — implementation record

Approved scope: keep the existing detector for initialization; compute final scale X/Y/yaw from fused multiview measured geometry. No physical motion, torque/controller/IK/calibration changes or stale scene publication during implementation. Existing worktree reused.

## Final design

Physical runs use a fixed measured reference from the prior successful job f20f6d30721d4985a2fdc7abe7e1f368. The approximate display CAD was not a suitable physical registration target: an offline experiment slid toward shape/extrinsics discrepancies. No experimental table-plane correction shipped. Original camera transforms are preserved. CAD nearest-triangle registration remains only for CAD-rendered synthetic tests.

Reuse specimen fuse_clouds → detector medoid seed → bounded X/Y/yaw point-to-plane ICP (SciPy soft-L1) → shared quality validator → TSDF from all captures → existing fresh-evidence/healthy-idle/scene acknowledgment contract. Never fall back to a detector-only final result. Legacy explicit single-capture localization remains separate.

## Completed checks

- [x] Known CAD transforms/noise/outliers, known movement of measured reference, missing/degenerate/nonfinite input, invalid result contracts.
- [x] Offline tools for reference generation and fused-cloud registration; provenance and diagnostic outputs.
- [x] Saved seven-frame failed scan and two-view subset pass registration; full set reconstructs 64,116 TSDF points.
- [x] Worker preserves unrecognized clouds but continues perception fallback, and reconstructs all accumulated captures.
- [x] Scene consumer shares validation, preserves legacy method and supports restoring its exact existing pose during scoped reload.
- [x] Virtual paths and capabilities use the new method.
- [x] Independent read-only review: measured-flat-patch false accept and missing-seed fallback fixed with failing then passing regressions.
- [x] 31 perception and 36 lifecycle/policy tests passed; no hardware action calls.
- [x] Method, thresholds, reference provenance, limitations, evidence and official sources documented in object-localization-research.md.
- [x] Verify LIVE/distribution synchronization and scoped consumer reload with original scene/motor process preserved.

No commit or push requested. Fit residuals are not absolute metrology; reference inherits nominal camera extrinsics and its original detector placement. Physical end-to-end accuracy and new viewpoints remain unverified in this turn.
