# Local MoveIt trajectory implementation plan

Goal: remove sampled-state relay from the physical planning command path. Accept complete q/v/(a) trajectories once, then sample q and analytic dq/dt on the motor owner's monotonic clock immediately before each MIT write.

Approved direction: user's “그럼 그렇게 해봐” after the proposed offline verification and local sampling approach. Implementation stays opt-in; live restored controller is not restarted until offline verification and comparison are complete.

- [x] Pure sampler: cubic q/v or quintic q/v/a, matching ROS2 Jazzy spline semantics. Validate names, arrays, finite values, time ordering, endpoints, velocity and position extrema; reject unsupported incomplete paths.
- [x] Owner: staged ID-tagged trajectory, explicit matching heartbeat authorization, first tick q_hold/v0, no nested position interpolation. Cancel/expired heartbeat/HOLD ends the generation permanently, preserves support, v0. Gripper unchanged.
- [x] Action proxy: opt-in local path, buffer acknowledgement before activation, cancellation and actual-endpoint result retained. Default JTC path unchanged.
- [x] Tests: derivative agreement, irregular output intervals, packet gaps after buffer transfer, cancellation/no replay, fake-CAN q/v/gains/torque, isolated ROS full action path.
- [x] Offline replay CSV: scheduled vs actual output times and sample compute cost; no motor traffic. Document what is and is not physically validated. Mirror changed files only; no commit requested.
