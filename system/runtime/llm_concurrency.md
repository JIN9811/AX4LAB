# Shared LLM inference capacity

AX4LAB admits up to **two concurrent requests** through the shared
`LLMLeaseCoordinator`. Agent and module calls reuse their configured backends;
this does not start another model, duplicate its weights, or parallelize the
experiment graph. Requests beyond the limit wait for a free slot.

The two runnable graph-owner task slots are independent of these two inference
leases. An owner need not call a model. A sanctioned join, Specimen evaluation
wait or Equipment recovery timer may release a task slot; ordinary awaits do not.
Neither a free slot nor task cancellation proves a device is idle or stopped.

## Admission and lifecycle

- Ordinary queued calls retain priority ordering: Guardian, workflow, operator
  chat, then background reconciliation; equal priorities use arrival order.
- A priority does not interrupt an already running request.
- A nonblocking caller receives `LLMLeaseBusy` when capacity is full or work is
  already queued. With a free slot and no queued work, it may start immediately.
- Model load/unload and probes through `LLMConnections` request **exclusive**
  access. They cannot overlap leased inference even if only one slot is occupied.
  A queued exclusive request drains existing calls before further leased
  inference is admitted. This does not change existing direct backend or
  controller-owned model lifecycle paths outside the coordinator.
- Completion, backend errors and cancellation release only the corresponding
  request's slot. Two requests may have the same descriptive owner label.

The constructor accepts `max_concurrency=1` for explicitly serialized consumers;
the shared runtime uses the default of two. Existing background curation may
still defer while workflow inference is active. This change does not remove
owner-specific scheduling or run/phase constraints.

## Status and compatibility

Existing fields retain their types: `active`, `active_owner`, `active_priority`,
`last_owner`, `last_priority`, and `waiting`. The singular active fields describe
the oldest active request. They remain populated until all active work finishes.
New fields are `active_count`, `max_concurrency`, `exclusive`, and
`active_requests` (owner, priority, unique ticket, exclusive flag per request).

Inference concurrency is distinct from endpoint provisioning and hardware
ownership. Device queues and physical interlocks are unchanged. The existing
per-call backend timeout also retains its meaning; it is not a queue deadline.

## Memory and deployment

Two requests share model weights, but compete for compute and per-request KV
cache. Server-side capacity can still serialize them. Increasing application
capacity alone does not promise lower latency or a particular memory increase.
Reserve memory for VLA and measure local serving before increasing capacity
further. No model startup arguments or memory allocations are changed here.

Python runtime changes take effect after the normal server restart. Tests use
controlled backends and no GPU, external model endpoint or physical equipment.
