# MTC Stored State Repeat

User interface: the existing Motion Planning Tasks panel and its Exec button.
Native MTC plans an approach to stored state 0000, then 0001, then 0000.
An execution wrapper forwards this native solution to the official MoveIt MTC
capability. The approach executes only once; the two-state cycle repeats until
600 seconds after Exec. Every cycle waits for the official action result. At
the deadline/cancellation, cancel the active action and wait for termination.
No torque, motor mode, gains, resets, or CAN writes are introduced.

The wrapper accepts only the complete published repeat solution. Other task
solutions are rejected. A changed start is rejected by the existing physical
execution proxy. DB targets are loaded when preparing the task; re-prepare to
pick up changed saved states. Gripper targets are excluded (both_arms only).
Motion is never started on launch or during validation.

Implementation:
1. Native MTC preparation executable: SQLite state loading, planning scene and
   retained-command start, OMPL MoveTo stages, native introspection.
2. Bounded execution wrapper: complete-solution validation, serialized native
   action forwarding, deadline/stop/fault cancellation, result propagation.
3. Launch official capability on a private action endpoint and wrapper on the
   MTC panel's standard endpoint; start preparation without executing.
4. Tests with fake actions/time; native compile and plan-only smoke checks.
5. Mirror runtime changes to distribution and document panel usage.
