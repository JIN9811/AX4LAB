# AX4LAB: extend the installed harness, keep the experiment loop

A laboratory should be able to add a trusted, installed specialist with its own
inputs, action schema, result checks and bridge without editing a central
owner-name list. Prove this with a synthetic module, not a new instrument.
Keep the existing LangGraph executor, checkpoint and evidence formats, Live
UI, route names, operator approvals, physical interlocks and device bindings.

## Approaches

- **Extend installed contracts (chosen).** Keep identity and executable code in
  Python modules. A graph or package selects a registered capability and can
  narrow its scope. This preserves existing installations and device ownership.
- A parallel plugin runtime would duplicate approval, recovery and scheduling.
  Loading Python from imported YAML would let a document grant execution.
  Neither is part of this change.

## Boundaries

1. Installed agent declarations provide owner-specific admission dependencies,
   native argument schemas and optional result validation. The runtime still
   checks shared scope, state and the current module. New owner names must work
   in the graph and in installed standalone contexts. Editable configuration
   cannot waive a required validation. Existing registered owners retain checks.
2. Installed bridges can register named tools through an explicit code hook.
   Reject duplicate or undeclared bindings without a partial registry update.
   Declare effects, approval, required resources and evidence for extensions.
   An unclassified extension must not be treated as a harmless query. Preserve
   existing Guardian checks; shared claims must precede dispatch and uncertain
   results must not release a device or cause an automatic second dispatch.
   Keep independent hardware safety outside software. Standalone vendor
   consoles outside AX4LAB are not controlled here.
3. Keep one app and controller. Extract cohesive domain routes, data projection
   and owner policy from the largest files, retaining API names, shared state
   and execution order. Avoid a second controller, dynamic source execution or
   blindly splitting files by line number.
4. Reproduce repo-root CI, review the flagged tutorial image, and add
   regression coverage for the extension path, workcell and recovery.
   Update distribution receipts and user/developer guidance.
5. Verify offline in isolation. Deploy reviewed source files only, with
   rollback backup, to the existing AX4LAB service while idle. Verify HTTP
   readiness and version parity before pushing main. Do not edit credentials,
   start a run, call hardware, start another model or publish private data.

The implementer chooses service boundaries and test fixtures. This is not
arbitrary package installation, distributed locking across labs, an ultrasound
integration, or certification of unattended hardware.

## Operating boundary

Use one SQLite memory root across the graph and AX4LAB manual dispatch.
Persistent ownership outlives the process; a timeout, device disconnect or
restart cannot release it. Use the existing evidence-based recovery for known
devices; do not invent a generic unlock. Emergency stops remain available.
For this rollout the service is ax4lab-live-20261215-fleet on port 7861;
check controller state, pending work and device operations before restart.
The publication check flagged the binary rehearsal-1920.png; inspect the
actual pixels and metadata before recording an exact digest, never a wildcard.
