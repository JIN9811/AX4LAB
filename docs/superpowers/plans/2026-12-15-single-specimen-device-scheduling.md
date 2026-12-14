<!-- atr-doc
doc_type: plan
subtype: implementation
status: review
authority: execution
audience: [developer, maintainer]
scope: [runtime, device_bridges, live_gui, module_contracts]
summary: Integrate protocol-based device assignment with the existing single-specimen route and remove the retired adapter.
execution_status: planned
governing_design: docs/superpowers/specs/2026-12-15-single-specimen-device-scheduling-design.md
related_docs: [system/modularity.md, system/standards/operator_interaction.md]
supersedes: []
-->

# Protocol-based device assignment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bind one specimen to individually verified devices using protocol adapters, retire the unsupported printer family and preserve single-run recovery.

**Architecture:** A trusted adapter registry separates protocol, instance and manufacturing preset. The existing ORC → SPC → evaluation → tool → bridge path carries one immutable assignment. All ordinary live mutations use the same local durable claims; disconnected replay and the simulator stay isolated.

**Tech Stack:** Python, SQLite (stdlib), FastAPI, existing browser JS/templates, pytest with temporary roots and fake transport.

**Spec:** [Single-specimen device scheduling](../specs/2026-12-15-single-specimen-device-scheduling-design.md)

## Global Constraints

- Use the main checkout. Paths below are relative to `runtime/` unless prefixed with `../`. Run pytest from there with the existing environment. Stage only this work, splitting hunks in shared files.
- One active experiment, one specimen in flight. No change to BO order, approval, Guardian, physical action routines or experimental modes. No live testing, deployment, credentials in repo or rewriting user data.
- First live adapter: `bambu_lan_v1`. Fixed is default. Auto is opt-in within an approved set, by lowest priority number then stable ID, before slicing only. No fallback to a default after binding.

## Review Focus

1. Same labels, model and presets; reverse list order and still select the right device.
2. Two aliases or concurrently saved registrations must not create two claims on one serial.
3. An idle printer with a stale report or a different physical pickup station is ineligible.
4. An API request racing a restart cannot start a physical job twice.
5. A late browser response from another printer must not update this printer's view or saved settings.

---

### Task 1: Protocol registry and private instance state

**Files:** Create `device_bridges/printer_fleet/instances.py`, `tests/unit/test_printer_instances.py`. Modify `device_bridges/printer_fleet/{bridge,module}.py`, `configs/devices.yaml`, `utils/printer_profile.py`.

**Interfaces:** `InstanceStore(root: Path)` provides `register(record: dict) -> str`, `get(profile_id: str) -> dict` and `public_profiles() -> list[dict]`. `adapter_for(protocol: str) -> type` uses an installed allowlist. Use explicit IDs for local configuration and no guessing from labels.

- [ ] Write failing tests `test_instances`, `test_duplicate_serial`, `test_unknown_protocol`:
```python
assert store.get(second)["protocol"] == "bambu_lan_v1"
assert first != second and store.get(first)["label"] == store.get(second)["label"]
assert secret not in repr(store.public_profiles())
with pytest.raises(ValueError): store.register(alias)
with pytest.raises(ValueError): adapter_for("mqtt")
```
- [ ] Run `pytest -q tests/unit/test_printer_instances.py`; expect missing registry.
- [ ] Implement transactional uniqueness, immutable IDs, per-instance connection, settings, clearance and ejection paths. Preserve existing supported ID via explicit config. Register new devices unverified. Verify serial and capabilities before assignment; a name change is not a hardware change.
- [ ] Rerun the test file; require PASS including concurrent alias attempts. Commit only the registry and tests.

### Task 2: Eligibility, reservation and recovery primitives

**Files:** Create `experiments/device_assignment.py`, `experiments/resource_claims.py`, `tests/unit/test_device_assignment.py`. Integrate `experiments/job_queue.py`, `mcp_tools/tool_registry.py`.

**Interfaces:** `resolve(policy: dict, candidates: list[dict], needs: dict) -> dict` returns a binding or a waiting reason. `ClaimStore(root: Path)` provides `reserve(action: dict, binding: dict) -> dict`, `record(action: dict, receipt: dict) -> None`, `reconcile(action: dict, evidence: dict) -> dict`. The registry accepts a concrete device key or a trusted resolver.

- [ ] Add `test_auto_is_stable`, `test_fixed_is_exact`, `test_duplicate_intent`, `test_clearance_is_separate` with synthetic candidate records:
```python
assert resolve(auto, [b, a], needs)["printer_profile_id"] == a["profile_id"]
assert resolve(fixed_a, [stale_a, b], needs)["status"] == "waiting"
assert resolve(auto, [wrong_station], needs)["status"] == "waiting"
assert ClaimStore(root).reserve(action, binding)["dispatch"] is False  # prior unresolved intent
assert claims.reconcile(action, terminal_only)["station_released"] is False
```
- [ ] Run `pytest -q tests/unit/test_device_assignment.py`; expect unavailable imports.
- [ ] Filter by verified identity, enabled state, approved set, existing monitor freshness, unclaimed resource, matching preset, material, nozzle, support, volume and verified handoff. Recheck after taking the claim. Return a reason for empty eligibility.
- [ ] Use an atomic SQLite transaction to bind physical resource, station and action identity (run, cycle, specimen, stage, operation, approved attempt). Store digest, revision, intent and redacted receipts; distinguish pre-dispatch abort, active, unresolved, terminal and station clear. Permit neither expired-lease resend nor generic acknowledgement.
- [ ] Rerun with `pytest -q tests/unit/test_device_assignment.py tests/unit/test_offline_schedule_replay.py`; require PASS including concurrent contenders, recorded receipt reuse, no synthetic live authority. Commit assignment and queue changes.

### Task 3: Connect the experiment and manual operations

**Files:** Modify `app/{controller,main,printer_wait_recovery}.py`, `agents/{design,specimen,vision,manipulation,equipment}/agent.py`, `experiments/api.py`, `mcp_tools/printer_tools.py`, `device_bridges/{printer_fleet/bridge,lerobot/tools,windows_pyautogui/tools}.py` and `policies/guardian_gate.py`. Create `tests/integration/test_specimen_binding.py`.

**Interfaces:** Consume Tasks 1–2. Store `device_assignment` in the approved experiment context and run metadata; propagate exact `printer_profile_id`, protocol, station, job, revision and plan digest through evaluation and checkpoint. `PrinterDeviceBridgeManager._select_profile(payload: dict) -> tuple[PrinterProfile, str]` must not inspect name hints.

- [ ] Write `test_binding_survives_default_switch`, `test_nested_conflict`, `test_manual_race`, `test_recovery_does_not_republish` against fake adapters with real orchestration and queue:
```python
assert sliced_ids == dispatched_ids == monitored_ids == [second]
assert conflict["status"] == "blocked" and not conflicting_starts
assert len(starts_after_restart) == 1
assert other_device_same_task_id["status"] == "reconciliation_required"
assert emergency_received and unrelated_status_read
```
- [ ] Run `pytest -q tests/integration/test_specimen_binding.py`; expect missing or wrong ID.
- [ ] Snapshot the approved choice, bind before slicing, reject conflicting IDs, unconfirmed old requests and changed identity, and pin the evaluation payload, artifacts and readiness to that binding. Reject permission widening. Preserve simulator semantics.
- [ ] Gate normal manual and experiment mutations with the same claim, including upload/start and ejection paths. Preserve independent urgent controls. Resolve camera, robot and equipment from approved station references with canonical resource keys for aliases. Keep the controller's one-run guard and existing stage order.
- [ ] Restore exact device and job evidence in the wait checkpoint. Pass the bound ID to `_read_specimen_printer_completion_status` even when the GUI selection changes; compare the archived physical identity as well as the provider-local task ID in `validate_boundary` and `resume_printer_wait`. Keep the existing run's continuation policy. Distinguish unresolved starts from pre-dispatch failures and release claims with matching evidence only. Expose the redacted binding and reason in the specimen report and replay.
- [ ] Run `pytest -q tests/integration/test_specimen_binding.py tests/unit/test_printer_wait_recovery.py tests/integration/test_printer_workflow_modes.py`; expect PASS and no physical calls. Commit only task hunks.

### Task 4: Registration, policy and monitoring UX

**Files:** Modify `app/main.py`, `web/templates/printer.html`, `web/static/{printer,planning,printer_video_visibility,app}.js`, `agents/specimen/presentation.py`. Test `tests/integration/test_printer_gui_api.py` and new `tests/integration/test_printer_fleet_ui.py`.

**Interfaces:** Extend `GET/POST /api/printer/fleet` with `policy` (fixed/auto), `allowed_profile_ids` and redacted assignment state. Add `POST /api/printer/fleet/instances` for register/edit/disable and `POST /api/printer/fleet/verify` for read-only identity verification. Send explicit instance ID and expected revision on edits. Use Task 1 store, Task 2 claims and Task 3 bindings.

- [ ] Write `test_public_fleet`, `test_bound_edit_refused`, `test_late_response_discarded`:
```python
assert fleet["policy"] == "fixed" and code not in repr(fleet)
assert edit_in_use.status_code == 409
assert visible_profile_after_delayed_a == b_id
```
- [ ] Run `pytest -q tests/integration/test_printer_fleet_ui.py`; expect missing controls.
- [ ] Integrate controls into the existing 3DP section. Show label and ID, connection/verification state, eligible set, assigned ID and wait reason. Keep selected editor and active job independent. Bind video, profile, clearance and ejection to the exact target; reject stale responses after selection changes.
- [ ] Run `pytest -q tests/integration/test_printer_{fleet_ui,gui_api}.py` and exercise co-named devices in an isolated browser with stub transport. Require no secrets, no misdirected save or video and no hardware calls. Commit only task hunks.

### Task 5: Neutral migration and retirement across code and documentation

**Files:** Create `scripts/import_printer_profile.py`, `tests/unit/test_printer_retirement.py`. Update `utils/{printer_profile,printing_requirements,installation_profile,specimen_execution}.py`, `workspaces/design/print_checks.py`, `device_bridges/{printer_fleet/print_checks,simulator/printer_sim}.py`, `mcp_tools/mock_tools.py`, `scripts/{doctor,validate_documentation}.py`, `tools/repository_layout/checks.py` and affected tracked consumers. The deletion set is defined by the spec's retirement section at baseline `4521a5d`: dedicated provider, standalone package and shim, dedicated installer, tests, dedicated bridge documentation and figures. Reconcile mixed references in `../README.md`, `../docs/`, `../system/`, test fixtures, installation, graph and package contracts, `../system/document_manifest.yaml` and `../system/maintenance/repository_layout_manifest.json`.

**Interfaces:** `import_profile(source: Path, destination: Path) -> None` is a one-time explicit local operator utility, not startup code. `normalize_print_profile(raw: dict | None) -> dict`, `load_print_profile(path: Path) -> dict` and `save_print_profile(payload: dict, path: Path) -> dict` replace the old cross-provider helper names.

- [ ] Add `test_preserve_supported_profile`, `test_reject_unknown_or_existing`, `test_no_legacy_adapter` using synthetic settings:
```python
assert source.read_bytes() == before
assert migrated["xy_speed_scale_percent"] == 65
assert destination.stat().st_mode & 0o077 == 0
with pytest.raises(FileExistsError): import_profile(source, destination)
```
- [ ] Run `pytest -q tests/unit/test_printer_retirement.py`; expect missing importer.
- [ ] Implement explicit validated import into private instance storage; do not run it on user files. Remove old active branches, provider-specific virtual mocks and dedicated files. Convert shared data, gates, tests, graph and UI consumers to the supported protocol or generic simulator. Verify unsupported saved selections never dispatch.
- [ ] Update bilingual instructions, diagrams and indexes for setup, approved Auto, manual operation, waiting and reconciliation. Regenerate scoped identities; do not weaken contract checks or alter experiment archives.
- [ ] Run `pytest -q tests/unit/test_printer*.py tests/unit/test_bambu*.py tests/unit/test_device_assignment.py tests/integration/test_printer*.py tests/integration/test_specimen_binding.py tests/unit/test_offline_schedule_replay.py tests/unit/test_documentation_validation.py`, `python scripts/validate_documentation.py` and `git diff --check`. Require green affected tests, no broken references or legacy tokens in tracked paths/content. Recheck the retirement inventory before committing only scoped changes. Report pre-existing, unrelated failures separately.
