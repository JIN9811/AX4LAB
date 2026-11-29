# CAS mass API

The existing Serial workspace exposes a local-only CAS adapter. API registration
does not connect a scale. The configured `cas_mwii_plus` / `print_text` decoder
accepts mass, units and the device clock; it does not provide specimen identity
or a device stability flag. Confirm the physical model/protocol separately.

## Validate received mass

`POST /api/serial/profiles/{profile_id}/mass-window`

Select already-received event sequences from the same connection. This operation
does not send `P`, connect, poll, tare, record files, create a device job, or
authorize a Run. It uses the same `SerialService.mass_window` calculation as
Analysis; no second measurement store is created.

Example body (synthetic sequence numbers; use the actual session and revision):

```json
{
  "session_id": "current-connection-id",
  "revision": 1,
  "tare": [2, 3, 4],
  "gross": [5, 6, 7],
  "tolerance_kg": 0.000001
}
```

Each window must contain 3–12 consecutive received measurements, in order.
Gross must follow tare. Every reading must still be fresh according to the saved
profile, use `kg`, `g` or `mg`, and lie within the requested stability tolerance.
The saved profile revision and connection ID must match the active owner.

With synthetic tare readings of 2 g and gross readings of 14.5 g, the response
contains:

```json
{
  "schema": "ax4lab.cas_mass_window.v1",
  "unit": "kg",
  "net_kg": 0.0125,
  "tare_kg": 0.002,
  "gross_kg": 0.0145,
  "stability": "observed_range_not_device_stability_flag",
  "source": "synthetic",
  "attribution": {"status": "not_provided_by_protocol"}
}
```

The full response also includes `selection`, host `captured_at` and the selected
`samples`. Real received bytes use `source: received`; this alone does not prove
which specimen was weighed. Repeating the request performs another read-only
validation and may fail if the frames have expired or the connection changed.

| Response | Meaning |
| --- | --- |
| 200 | Selected received window is valid; no specimen attribution implied |
| 403 | Existing local/same-origin access policy rejected the request |
| 404 | Unknown profile or unavailable module |
| 409 | Disconnected, changed revision/session, missing/stale/unstable/invalid mass |
| 422 | Invalid request shape, types, bounds, or unknown fields |

An invalid measurement window returns `detail.code: mass_evidence_unavailable`.
Existing serial lifecycle errors retain their existing error codes. Caller-supplied
`run_id`, `specimen_id`, `profile_id` or approval fields are rejected in the body.

## Existing operations

`GET /api/serial/profiles/{profile_id}/status`, `/latest` and `/events?after=...`
inspect host-owned state. `/events` supplies sequence numbers and reports a history
gap when its bounded buffer has expired. An empty or stale reading is not readiness.

Existing `POST .../connect`, `.../disconnect`, `.../read` and `.../polling` are
physical lifecycle/measurement operations. They are unchanged by this addition
and were not used against hardware during verification.

## SEA handoff boundary

Mass-window validity is not a same-specimen receipt. The current print-text
protocol cannot establish Run/specimen identity. Automated SEA admission still
needs an independently validated, approved acquisition association and the
matching UTM curve/design revision. No association, approval or execution is
created by this endpoint. Keep that handoff held until its evidence is available.
