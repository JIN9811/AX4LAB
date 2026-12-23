# MTC execution readiness and recovery

The AX4LAB bridge exposes `GET /api/manipulation/mtc/recovery`. The same diagnosis is available under `backend.execution_recovery` in `GET /api/manipulation/status`. These reads do not change motor state. Follow the returned action on the same origin and execution target.

```json
{
  "state": "hold",
  "recoverable": true,
  "recovery_api": {
    "method": "POST",
    "path": "/api/manipulation/mtc/recover",
    "headers": {"X-AX4LAB-Target": "physical"},
    "body": {}
  }
}
```

The standalone console uses `/api/mtc/recovery` and `/api/mtc/recover`. Its POST requires the `X-Rebot-Token` from `GET /api/session`. The bridge obtains this token internally. Python clients can use `ConnectorClient().mtc_recovery_status()` and `ConnectorClient().recover_mtc()`.

| State | Operator action |
| --- | --- |
| `ready` | No action is needed. Repeated recovery is read-only. |
| `hold` | Recover in place when the controller and task services are ready. |
| `torque_off` | With both arms off, an interrupted task can be reconciled without enabling torque. Mixed torque states remain separate. |
| `fault` | Check feedback or motor details. A transient communication gap can report `link_phase` and `samples` while the owner confirms its retained HOLD. |
| `stale` | Restore fresh owner feedback and service connectivity. |
| `busy` | A task, stop, teaching or recovery is still active, or the outcome is unresolved. |

The same motor owner can retire a missing running-mode acknowledgement, a position or gripper speed read timeout, or an expired position sample after three consecutive complete, stationary HOLD cycles. It verifies the retained sessions, both banks of seven fresh status reports, zero fault flags, acknowledged commands and gravity feedback. An unrelated fault invalidates that recovery. This operation does not power-cycle motors, change encoder calibration, replay a trajectory or establish a new owner. Ambiguous gripper turns still require a confirmed reference and matching observations.

The recovery button uses the existing worker check, optional planning rearm, search reconciliation and native reconciliation. It preserves the current posture and specimen. A task interrupted during manual execution can retain the workcell reservation. The bridge matches the physical run ID against a terminal console result before borrowing that reservation. A rejected recovery retains the original run record and permits a retry. Equipment and graph reservations are independent.

Recovery does not restart a failed run, command HOME, change gripper position or reset a motor fault. A successful reconciliation and readiness for the next motion are separate states. The planning CLI retries a missing retained-target model read once without repeating a torque or rearm command.
