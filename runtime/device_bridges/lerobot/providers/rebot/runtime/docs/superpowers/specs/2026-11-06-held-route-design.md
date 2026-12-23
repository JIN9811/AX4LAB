# Held specimen complete placement routes

User asks to plan the whole route so numbered face placement succeeds, including bimanual regrasp when direct placement cannot. Preserve the old ordinary Place menu. The currently held right-arm Spinodoid must not be replaced by the old virtual pickup fixture.

Use the existing collision-checked bimanual planner, seeded with the live robot description, planning scene, held target joints and actual attachment. Plan in isolated domain 177 with trajectory execution disabled and no motor mount. Try direct placement, one transfer, then two transfers. Snapshot/restore speculative states between candidates; retain other obstacles. Return a complete route including release, retreat and home, or a specific failure without motion. Six-face planning is read-only and checks each face from the same current attachment.

Execute only through existing physical MoveIt execution/gripper services. Require a complete checked route, same scene/model/attachment/point/face, healthy owner and matching retained starting target. Check each actual stage. Receiver contact must be freshly confirmed before changing attachment and opening donor; loss/failure retains both grippers. Preserve no-auto-torque-OFF behavior. Physical endpoint deviations must be checked against the remaining planned route, never replay virtual finger trajectories as proof of contact.

Approaches: direct-only was insufficient; new IK/unchecked angle replay would discard proven checks. Reuse isolated existing planner plus explicit execution bridge. User explicitly directed implementation; proceed inline without a new approval loop. No unrelated controls, damping, reset or threshold changes.
