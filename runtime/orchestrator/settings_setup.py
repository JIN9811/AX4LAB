"""Server-reviewed settings use the same Setup ledger and admission as ORC."""

from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from uuid import uuid4

from orchestrator.approval_binding import fingerprint, graph_config_digest
from orchestrator.experimental_setup import SetupConflict
from orchestrator.setup_application import SetupApplication
from utils.runtime_paths import _resolve_reference
from workspaces.settings import Preview


MANIPULATION_IDENTITY = ("profile_id", "manipulation_strategy", "policy_type", "policy_backend",
                         "policy_path", "policy_checkpoint_path", "policy_repo_id")


def _policy_binding(profile, task):
    # Bind the task's policy, not the current editor mirror. Never persist private paths.
    row = profile.get("task_profiles", {}).get(task)
    if not row or not profile.get("profile_id"):
        raise ValueError("Missing reviewed robot or task")
    identity = {k: row[k] for k in MANIPULATION_IDENTITY if k != "profile_id"}
    if row.get("rollout_remote_endpoint_id"):
        identity["rollout_remote_endpoint_id"] = row["rollout_remote_endpoint_id"]
    return fingerprint([profile["profile_id"], task, identity])


def _field(key):
    return "settings." + key


def _binding(catalog, owner):
    rows = [r for r in catalog.bindings() if r["owner"] == owner]
    if not any(r["executable"] and r["contract_status"] == "known" for r in rows) or not catalog.registered(owner):
        raise ValueError("No active settings owner")
    agent = type(catalog.registry.get(owner))
    try:
        modules = {ref: sha256(_resolve_reference(f"{ref}/module.yaml", catalog.graph_root).read_bytes()).hexdigest()
                   for ref in {r["module_id"] for r in rows if r["module_id"]}}
    except OSError as exc:
        raise ValueError("Missing settings owner module") from exc
    return fingerprint([graph_config_digest(catalog.graph_config), agent.__module__, agent.__qualname__, modules])


def _record(group, preview, catalog, session):
    """Store only the projected options, not paths, private names or the full owner profile."""
    if preview.scope != "next_run" or preview.scope not in group.scopes or not session:
        raise ValueError("No experiment scope")
    if group.key == "lerobot.manipulation" and preview.warnings:
        raise ValueError("The selected experiment robot cannot use these editor settings")
    if group.key == "lerobot.manipulation" and preview.before.target != "transfer_to_utm":
        raise ValueError("Fixture clearance uses verified replay, not policy inference")
    projected = group.project(preview.values)
    editable = {f["key"] for f in group.fields_for(preview.values) if f["access"] == "review"}
    keys = preview.patch.keys() | preview.changes.keys()
    if group.key == "printer.autoejection" and projected["post_print_action"] == "auto_eject":
        keys |= {"post_print_action", "ejection_bed_c"}
    if group.key == "printer.autoejection" and "monitored_park" in keys:
        keys |= {"post_print_action"}
    record = {
        "owner": group.consumer, "binding": _binding(catalog, group.consumer), "session_id": session,
        "target": preview.before.target, "revision": preview.before.revision,
        "review_digest": fingerprint(asdict(preview)), "patch": preview.patch,
        "values": {k: projected[k] for k in keys},
        "profile": {k: projected[k] for k in editable},
    }
    if group.key == "lerobot.manipulation":
        record["policy_binding"] = _policy_binding(preview.values, record["target"])
    if group.key == "design.profile":
        from app.settings_lab import design_request
        from workspaces.design.agent_inputs import resolve_agent_inputs
        record["design_request"] = design_request(preview.values)
        # Manual-only or preview-only providers are not executable profiles.
        resolve_agent_inputs({"geometry_request": record["design_request"]})
    return record


def _check_pending(snapshot, name, record):
    for block in snapshot["blocks"]:
        if record["owner"] not in block["owners"]:
            continue
        if block.get("current_draft_proposal_id"):
            raise SetupConflict("Review the existing owner draft first")
        if not block.get("confirmed_proposal_id") or block["application_status"] == "applied":
            continue
        if block["topic_key"] == name and block.get("validation_status") == "stale":
            continue  # A blocked admission requires a fresh explicit review.
        for key, value in block["confirmed_values"].items():
            if (key == name or key.startswith("settings.") and value["target"] != record["target"]
                    or key == "bo.acquisition" and "acquisition" in record["values"]):
                raise SetupConflict("A conflicting next-run setting is already pending")


def review_settings(controller, preview: Preview) -> dict:
    """Private ticket input. Never send this structure to a model or a browser."""
    session = controller._planning_session_id
    state = controller._state
    if (not isinstance(preview, Preview) or not session
            or getattr(controller, "_experimental_setup_session", session) != session):
        raise ValueError("Expected a server review in the active planning session")
    catalog = controller._planning_setup_catalog()
    group = controller._settings_registry.get(preview.group)
    record = _record(group, preview, catalog, session)
    # Seed native owner blocks before pinning the revision and dependencies.
    # Opening Setup for the first time after Apply must not invalidate a review.
    snapshot = controller._planning_setup_projection()
    _check_pending(snapshot, _field(group.key), record)
    return {"preview": deepcopy(preview), "run_id": state.run_id, "session_id": session,
            "active_session_id": state.active_session_id,
            "setup_revision": snapshot["revision"], "digest": fingerprint(record)}


async def confirm_settings(controller, reviewed: dict) -> dict:
    """Confirm only a retained, revalidated Preview after local authorization."""
    preview = reviewed.get("preview") if isinstance(reviewed, dict) else None
    if not isinstance(preview, Preview):
        raise ValueError("Expected a server settings review")
    group = controller._settings_registry.get(preview.group)
    with group.lock, group.change_guard(preview.before.target):
        fresh = group.preview(preview.before.target, preview.patch, "next_run")
        if reviewed != review_settings(controller, fresh):
            raise SetupConflict("Settings review changed")
        store = controller._setup_store()
        catalog = controller._planning_setup_catalog()
        record = _record(group, fresh, catalog, controller._planning_session_id)
        if fingerprint(record) != reviewed["digest"] or store.revision() != reviewed["setup_revision"]:
            raise SetupConflict("Settings binding changed")
        name = _field(group.key)
        block = store.ensure_block(name, group.consumer, {})
        request = uuid4().hex
        proposal = store.propose(block["block_id"], block["block_revision"], {name: record}, request)
        result = await SetupApplication(store, catalog).confirm(
            proposal["proposal_id"], proposal["block_revision"], request + ":confirm", controller._state)
    return {"status": "pending", "proposal_id": result["proposal_id"], "revision": result["revision"]}


def settings_catalog(controller, catalog):
    """Compose only installed experiment groups with registered graph owners."""
    registry = getattr(controller, "_settings_registry", None)
    if registry is None:
        return catalog
    active = {r["owner"] for r in catalog.bindings() if r["executable"] and r["contract_status"] == "known"}
    groups = {}
    for group in registry.experiment_groups():
        if group.consumer in active:
            groups.setdefault(group.consumer, {})[_field(group.key)] = group

    def adapter(owner, agent, native):
        base = agent if native else None
        if owner not in groups:
            return base
        return _SettingsOwner(base, groups[owner], catalog, controller._planning_session_id)

    return catalog.extend_setup(adapter)


class _SettingsOwner:
    def __init__(self, native, groups, catalog, session):
        self.native, self.groups, self.catalog, self.session = native, groups, catalog, session

    def setup_descriptor(self):
        base = self.native.setup_descriptor() if self.native else {"write_enabled": True, "fields": []}
        return {**base, "fields": [*base["fields"], *(
            {"id": name, "field": name, "type": "object", "review_only": True}
            for name in self.groups)]}

    def _checked(self, name, record):
        group = self.groups[name]
        try:
            preview = group.preview(record["target"], record["patch"], "next_run")
            current = _record(group, preview, self.catalog, self.session)
        except Exception as exc:
            raise ValueError("Settings owner unavailable or changed") from exc
        if fingerprint(current) != fingerprint(record):
            raise ValueError("Settings owner changed")
        return current

    def validate_setup(self, changes, state):
        native = {k: v for k, v in changes.items() if k not in self.groups}
        result = self.native.validate_setup(native, state) if native else {"values": {}}
        targets = set()
        for name in changes.keys() & self.groups.keys():
            record = self._checked(name, changes[name])
            targets.add(record["target"])
            if len(targets) > 1 or "acquisition" in native and "acquisition" in record["values"]:
                raise ValueError("Conflicting next-run settings")
            result["values"][name] = record
        return result

    def apply_setup(self, changes, state, request_id):
        if not changes.keys() & self.groups.keys():
            return self.native.apply_setup(changes, state, request_id)
        if len(changes) != 1:
            raise ValueError("One settings review per proposal")
        name, record = next(iter(changes.items()))
        source = state.run_metadata["experimental_setup_source"]
        if (source["session_id"] != self.session or state.stage.value != "idle"
                or state.loop_count or state.experiment_evaluations):
            raise ValueError("Settings require a fresh run in the original session")
        with self.groups[name].lock:
            source.setdefault("settings", {})[name] = self._checked(name, record)

    def read_setup(self, state):
        values = self.native.read_setup(state) if self.native else {}
        source = state.run_metadata.get("experimental_setup_source", {})
        return {**values, **{k: v for k, v in source.get("settings", {}).items() if k in self.groups}}


def _admitted(state, group):
    name = _field(group)
    source = state.run_metadata.get("experimental_setup_source", {})
    record = source.get("settings", {}).get(name)
    if not record:
        return {}
    snapshot = state.run_metadata.get("experimental_setup_snapshot", {})
    admission = snapshot.get("admission", {})
    ids = admission.get("proposal_ids") or []
    blocks = [b for b in snapshot.get("blocks", []) if b.get("topic_key") == name]
    if (len(blocks) != 1 or snapshot.get("run_id") != state.run_id
            or admission.get("status") != "admitted" or admission.get("blockers") != []
            or ids != source.get("proposal_ids") or len(set(ids)) != len(ids)
            or not record.get("session_id") or source.get("session_id") != record["session_id"]):
        return {}
    block = blocks[0]
    proposal = block.get("confirmed_proposal_id")
    owner = record.get("owner")
    receipt = block.get("receipts", {}).get(owner, {})
    expected = fingerprint({name: record})
    if (proposal not in ids or block.get("owners") != [owner] or block.get("application_status") != "applied"
            or block.get("agreement_status") != "confirmed" or block.get("validation_status") != "valid"
            or receipt.get("owner") != owner or receipt.get("run_id") != state.run_id
            or receipt.get("request_id") != f"{proposal}:{owner}:{state.run_id}" or receipt.get("status") != "applied"
            or any(fingerprint(value) != expected for value in (
                block.get("confirmed_values"), block.get("effective_values"),
                receipt.get("expected"), receipt.get("readback")))):
        return {}
    return record


def run_target(state, group: str) -> str | None:
    return _admitted(state, group).get("target")


def run_settings(state, group: str, target: str) -> dict:
    """Only explicit and derived changes for this exact run and target."""
    record = _admitted(state, group)
    return deepcopy(record["values"]) if record and record["target"] == target else {}


def run_profile(state, group: str, target: str, *, manipulation_profile=None) -> dict:
    """Editable public values pinned together for consumers of dependent controls."""
    record = _admitted(state, group)
    if not record or record["target"] != target:
        return {}
    if group == "lerobot.manipulation":
        if not manipulation_profile or record.get("policy_binding") != _policy_binding(manipulation_profile, target):
            raise ValueError("Reviewed robot or task policy changed")
    return deepcopy(record["profile"])


def run_design_request(state, *, profile_id=None, revision=None) -> dict:
    record = _admitted(state, "design.profile")
    if record and ((profile_id is not None and profile_id != record["target"])
                   or (revision is not None and (type(revision) is not int or revision != record["revision"]))):
        raise ValueError("Reviewed design differs from the pinned profile")
    return deepcopy(record.get("design_request", {}))
