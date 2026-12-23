# Resume routing and recovery evidence

Resume continues an existing paused task or selects a matching, proven recovery
boundary. It does not start a new run or silently report success when no task
exists. Running tasks are idempotent: repeated clicks never dispatch a second
stage. Safety flags, active safety sources and the PLC latch remain authoritative.

Prepared ROS, image review, printer-wait, Equipment selection and Guardian
review checkpoints retain their existing handlers. Routing checks the run,
cycle and specimen identity first; old recovery markers remain audit history.
Equipment terminal review still uses its completed-execution evidence.

## Saved runs

**Live → Chat → Saved runs** lists eligible, unused checkpoints. The experiment title also opens **Saved runs**. For a read-only record, use **View run ↗** or [Replay](run_replay.md). To reuse a plan in a new session, use [Setups](gui.md#save-and-load-an-experiment-setup).

1. Choose the original run ID. Match **Mode**, **Cycle**, **Specimen**, **Test** and **Robot task** where present. Read the saved step and the next action. The list is selective. Finished runs and invalid or claimed checkpoints may be absent.
2. If **Live is occupied**, preserve the current session. Restore is available when Live is idle. Check the optional **Load missing support programs after restore** choice. It can start support services. It leaves robot power and motion unchanged.
3. Select **Restore paused** to load the saved state. For a reconnected scale confirm an empty pan only after checking it. After reload verify the run ID, saved graph, cycle count and outstanding work. For a suspended queue, review the workcell again.
4. Inspect the model, camera, PLC and robot service status. **Load missing programs** can prepare available services. **Refresh** rechecks readiness. A failed preparation can leave the experiment restored and paused. Read the message before acting.
5. Follow the control for the recorded step. **Resume** can continue physical work. A specialized hold can offer review or recovery instead.

| Last confirmed effect | Matching response |
|---|---|
| A print was dispatched | [Monitor the existing job](printer_wait_recovery.md). Match the task ID and station. |
| The empty bed reached the supplied-specimen stop | Follow the Vision placement and hands-clear prompt. Ordinary Resume cannot supply this confirmation. |
| Camera review failed before pickup | Inspect [Vision eligibility](vision_review_recovery.md) and the archived capture. |
| Transfer completed, workflow selection failed before any device action | Check [Equipment selection recovery](equipment_selection_recovery.md). |
| Compression finished, export or review is incomplete | Verify the test number and original CSV. **Review completed test** checks existing data and screen evidence while compression and robot motion remain held. |
| The tested specimen is on the platen | **Review disposal** opens checks for the route, fixture, collection area and operator authorization. **Start pickup & disposal** and **Start disposal & finish results** request actual robot work. The latter can continue results after verified clearance. |
| Analysis, Knowledge, BO or final results remain | Follow the saved step so earlier effects are preserved. Check completion and any next-design preview separately. |

The latest valid recovery boundary takes precedence. A changed execution, missing receipt or used checkpoint must be investigated against the original owner records. Do not remove claim files or repeat a measured compression to repair a missing report. See [checkpoint selection](../../runtime/app/saved_runs.py) and [Resume routing](../../runtime/app/resume_routing.py).

## SPC retry before device execution

An inactive failed SPC stage can retry the same specimen without repeating
Design only when:

- Every attempt in the cycle has a complete failed archive.
- Calls are limited to geometry, validation and handoff-file work.
- No unknown tool, in-flight call, printer operation, missing archive,
  successful attempt or downstream execution is present.

An ambiguous printer request requires job-bound recovery, not a blind reprint.

The standard SPC stage runs again, including all manufacturing checks. On success,
the existing cycle series continues from that cycle. A second failure retains the
cycle and pauses at the error. No error record, specimen history or measurement
is deleted, and no permanent cycle limit is introduced.

## Guardian after recovery

Failure memory is historical reference, not a current design interlock. Current
design constraints, device health, safety controls and unresolved gate evidence
still block as before.

A manufacturing rejection is resolved only by a later passing SPC attempt for
the same run, experiment, cycle and specimen. Both attempts must have explicit
execution identities. The new evidence must include passing geometry, mesh and
wall checks, plus the measured STL hash. Other hazards and unbound legacy records
remain unresolved. The original decision is retained and linked to the resolving
gate, with matching incidents marked resolved rather than deleted.

Deployment does not migrate or hot-patch an active loop. Changes take effect at
the next controlled server deployment; existing jobs must be preserved and
restored using their corresponding recovery boundary.

## Completed-loop chat history

All completed loops remain listed independently of the bounded live-message
cache. A browser loads older transcript pages once per run and retains only
message text and identity, not large agent payloads. Refreshing reconstructs
the list; changing runs clears the prior run's history. Replay stays isolated.
At most three chat groups, including Loop Complete groups, may be expanded.
