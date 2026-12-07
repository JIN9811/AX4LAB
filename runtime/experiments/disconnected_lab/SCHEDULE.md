# Replay a disconnected schedule

From the runtime directory, supply an existing disconnected-lab JSON export and a JSONL scenario.

```bash
python -m experiments.disconnected_lab.schedule_replay capture.json scenario.jsonl
```

The first scenario line declares integer simulation costs per route node and a total budget. Every following line represents one candidate wake-up. Use the run and node identifiers from the capture. A checkpoint contains the backend fields `digest`, `approved`, `status`, `inflight`, `order` and `completed`. The scenario supplies resource availability and event order. Preserve the distinction between recorded results and synthetic availability, costs or intermediate checkpoint projections.

| JSONL record | Required fields |
|---|---|
| Cost policy | `budget_units`, `cost_units` keyed by every node ID |
| Candidate event | `seq` starting at 1, `run_id`, `node_id`, `available_actions`, `checkpoint` |

One decision is printed per distinct event. `selected` reserves the candidate’s declared cost once. A successor needs a matching completion receipt for its predecessor. An empty availability list, missing approval, pending mass measurement, or exhausted budget holds the candidate. `reconciliation_required` stops selection for the rest of a trace with an unresolved claim. `recorded_cost_exceeds_budget` indicates that the recorded experiment completed work outside the scenario’s budget.

To reconnect, use the same capture and scenario prefix:

```bash
python -m experiments.disconnected_lab.schedule_replay capture.json scenario.jsonl --resume SAVED_CURSOR
```

The reader verifies the prefix before printing subsequent decisions. An altered prefix, conflicting duplicate, sequence gap, or missing cursor exits with status 2. An immediately repeated identical event is ignored. The cursor is a local replay position. Live execution, wall-clock scheduling and equipment reservations are outside this offline command.
