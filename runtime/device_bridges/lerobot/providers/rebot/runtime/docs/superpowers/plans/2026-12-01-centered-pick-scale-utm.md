# Centered grasp and scale-to-UTM implementation plan

Goal: preserve the successful table and printer execution paths while aligning printer jaws to specimen faces, centering contact, and adding separately saved left/right printer–scale–UTM programs.

Architecture: share only grasp geometry; each arm has an explicit task, camera and printer goal. Reuse current table placement_targets, 0.5 mm release clearance, open/retreat execution and RViz scaling. After printer pickup returns home holding, plan the complete scale place/withdraw/read/regrasp/UTM/home continuation before moving. The measured bed and registered scale/UTM models remain authoritative.

Approved scope: user requested implementation and physical trial, then clarified separate programs and reuse of table placement. No further design gate is required. Brainstorming/writing-plans workflow used within that authorization.

- [x] Geometry: test actual hard-finger contact centroid against specimen center; share face-aligned candidates without fixed45°; preserve prior pitch ordering and use per-arm IK references.
- [x] MTC adapter: held-start profile, explicit MoveTo/scene/sensor stages, settled scale world object and regrasp attachment, full-open goals separate from held start.
- [x] Runtime: existing CasScale fresh readings only after withdrawal; planned regrasp and UTM placement, preserve grasp if observation fails, home on empty recoverable failure.
- [x] Common GUI/API: every stage visible/editable, independent explicit left/right saved tasks; retain all unrelated task envelopes.
- [x] Verification: focused geometry/schema/runtime tests; native plan; apply to live workspace and deployment mirror; both-arm virtual scale/UTM routes and RViz replay, as requested by the final user instruction. No physical trial in this implementation turn.

Review focus: negative/multiturn gripper readings; start attached with closed jaws; no accidental old attachment at scale regrasp; weight sampled only when gripper is clear; independent left-arm IK and no mirrored unvalidated right-arm joint goals.

Final scope: user requested completion followed by the scale-side virtual route. Both actual-model native continuation plans completed; see `docs/scale-weigh-transfer.md` for exact evidence and limits.
