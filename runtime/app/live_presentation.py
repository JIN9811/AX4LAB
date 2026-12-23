"""Read-only, graph-bound Live presentation; never resolves device or model inputs."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import logging
import math
import re
import time

import yaml

from agents.core.orchestrator.capabilities import availability_view
from app.live_slot_registry import ACTIONS, ATTENTION, FACTS, INPUTS, RENDERERS, SUBSCRIPTIONS
from app import live_canvas
from orchestrator.approval_binding import fingerprint
from utils.gyroid_contract import BOUNDS
from utils.yaml_cache import read_yaml


SCHEMA = "live.presentation.v1"
_ID = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,127}")
_PRIVATE = re.compile(
    r"secret|credential|password|token|api.?key|private.?key|access.?code|authorization|cookie|script|asset"
    r"|(?:^|_)(?:url|uri|path|endpoint|ip|host|serial_number|timestamp|created_at|updated_at)$", re.I)
_UNSAFE_TEXT = re.compile(
    r"://|(?:^|\s)[/.~]*[/\\]|[<>\\]|\b(?:javascript|data|file|vbscript):|\.(?:m?js|html?|css)\b"
    r"|\bBearer\s|(?:password|secret|token|api.?key|access.?code)\s*[:=]|sk-[\w-]{12,}", re.I)
_UNIT = re.compile(r"[a-zA-Z0-9°µμ²³%·⁻¹^_ -]{1,16}(?:/[a-zA-Z0-9²³]{1,8})?")
_MAX_BYTES = 65536
_LOG = logging.getLogger(__name__)


def _ident(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _strings(values, allowed):
    return (isinstance(values, list) and len(values) <= len(allowed)
            and all(isinstance(v, str) and v in allowed for v in values)
            and len(set(values)) == len(values))


def validate_live(owner: str, raw: dict) -> dict:
    """Validate untrusted ui.yaml without rewriting optional keys in the IDE."""
    if (not isinstance(raw, dict) or set(raw) - {"version", "slots", "attention"}
            or type(raw.get("version")) is not int or raw["version"] != 1):
        raise ValueError(f"{owner}: expected ui.live version 1 with slots and optional attention")
    slots = raw.get("slots")
    if not isinstance(slots, list) or not 1 <= len(slots) <= 32:
        raise ValueError(f"{owner}: expected 1–32 ordered slots")
    seen = set()
    for index, slot in enumerate(slots):
        key = _mapping(slot).get("id")
        where = f"{owner} slot {key if _ident(key) else index + 1}"
        if not _ident(key) or key in seen:
            raise ValueError(f"{where}: missing, duplicate or invalid id")
        seen.add(key)
        if set(slot) - {"id", "renderer", "inputs", "span", "actions", "when", "subscriptions"}:
            raise ValueError(f"{where}: unsupported slot field")
        if slot.get("renderer") != key or key not in RENDERERS.get(owner, ()):
            raise ValueError(f"{where}: unregistered owner renderer")
        if type(slot.get("span")) is not int or not 1 <= slot["span"] <= 12:
            raise ValueError(f"{where}: span must be an integer from 1 to 12")
        for name, allowed in (("inputs", INPUTS.get(owner, ())), ("actions", ACTIONS),
                              ("subscriptions", SUBSCRIPTIONS.get(owner, ()))):
            values = slot.get(name, [])
            if not _strings(values, allowed) or (name == "inputs" and not values):
                raise ValueError(f"{where}: missing, duplicate or unregistered {name}")
        if "when" in slot:
            when = _mapping(slot["when"])
            fact = when.get("fact")
            if (set(when) != {"fact", "equals"} or not _ident(fact) or fact not in FACTS
                    or type(when["equals"]) is not FACTS[fact][1]):
                raise ValueError(f"{where}: expected typed equality against a registered fact")
    attention = raw.get("attention", [])
    allowed = ATTENTION.get(owner, ())
    if not isinstance(attention, list) or len(attention) > len(allowed):
        raise ValueError(f"{owner}: invalid attention list")
    pairs = set()
    for item in attention:
        pair = (_mapping(item).get("checkpoint"), _mapping(item).get("view"))
        if (not all(map(_ident, pair)) or set(item) != {"checkpoint", "view"}
                or pair not in allowed or pair in pairs):
            raise ValueError(f"{owner}: invalid or duplicate attention checkpoint/view")
        pairs.add(pair)
    return deepcopy(raw)


def _installed_live(root, owner):
    path = root / "modules" / owner / "ui.yaml"
    try:
        if not path.resolve().is_relative_to(root) or path.stat().st_size > 262144:
            return {}
        ui = _mapping(read_yaml(path))
        ui = _mapping(ui.get("ui", ui))
        return validate_live(owner, ui["live"]) if "live" in ui else {}
    except (OSError, ValueError, TypeError, yaml.YAMLError, RecursionError):
        return {}  # A malformed declaration disables only its own v1 view.


def _owners(catalog):
    """Resolve module ownership from installed code, not a containing pre-step node."""
    owners, definitions = {}, {}
    for row in catalog.bindings():
        agent = row["owner"]
        if not _ident(agent) or not _ident(row["node_id"]):
            continue
        installed = catalog.registry.module_for_agent(agent)
        if installed is None and agent in ("guardian_agent", "knowledge_agent"):
            try:
                installed = catalog.registry.get_installed(agent).core_module()
            except (KeyError, AttributeError):
                pass
        module_id = installed.module_id if installed else agent.removesuffix("_agent")
        if not _ident(module_id):
            continue
        if agent not in owners:
            live = _installed_live(catalog.graph_root, module_id) if installed else {}
            owners[agent] = {"id": module_id, "module_id": module_id,
                             "version": installed.version if installed else None,
                             "bindings": [], "live_version": live.get("version"),
                             "slots": live.get("slots", []), "attention": live.get("attention", [])}
            try:
                owner = catalog.registry.get_installed(agent)
                describe = getattr(owner, "setup_descriptor", None)
                for field in describe()["fields"] if callable(describe) else ():
                    definitions[agent, field["field"]] = field
            except (KeyError, TypeError, ValueError):
                pass  # Legacy owner with no usable Setup declarations.
        owners[agent]["bindings"].append({
            "owner": agent, "node_id": row["node_id"], "role": row["role"],
            "step_id": row["step_id"] if _ident(row["step_id"]) else None,
        })
    return owners, definitions


def _setup_values(controller, preview, owners, definitions):
    """Never create a store or call an owner readback for display."""
    state = controller._state
    values = {}
    if preview:
        store = getattr(controller, "_experimental_setup_store", None)
        if store is None or controller._experimental_setup_session != controller._planning_session_id:
            return None, {}
        snapshot = store.preview_snapshot()
        for block in snapshot["blocks"]:
            if block.get("current_draft_proposal_id"):
                proposed, source = block["draft_values"], "draft"
            elif block.get("confirmed_proposal_id") and block.get("application_status") != "applied":
                proposed, source = block["confirmed_values"], "next_run"
            else:
                continue
            for pair, field in definitions.items():
                if pair[0] in block["owners"] and field["id"] in proposed:
                    values[pair] = (proposed[field["id"]], source)
        return snapshot["revision"], values

    snapshot = _mapping(state.run_metadata.get("experimental_setup_snapshot"))
    if snapshot.get("run_id") != state.run_id:
        return None, {}
    for block in snapshot.get("blocks", []):
        for agent, receipt in _mapping(block.get("receipts")).items():
            if (agent in owners and receipt.get("owner") == agent and receipt.get("run_id") == state.run_id
                    and receipt.get("status") == "applied"):
                for key, value in _mapping(receipt.get("readback")).items():
                    values[agent, key] = (value, "applied")
    return snapshot.get("revision") if values else None, values


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _public_value(value):
    if type(value) is bool or _number(value):
        return value
    if isinstance(value, str) and len(value) <= 512 and not _UNSAFE_TEXT.search(value):
        return value
    if isinstance(value, list) and len(value) <= 32 and all(type(v) in (bool, int, float, str) for v in value):
        items = [_public_value(v) for v in value]
        return items if None not in items else None
    return None


def observation_axes(layout, run_id):
    """Compact snapshots retain the pinned dimensions, never arbitrary metrics."""
    if isinstance(layout, dict) and layout.get("run_id") == run_id:
        axes = layout.get("coordinates")
        if isinstance(axes, list):
            keys = tuple(key for axis in axes[:128] if _ident(key := _mapping(axis).get("key"))
                         and not _PRIVATE.search(key))
            if keys:
                return keys
    return ("cell_size_mm", "wall_thickness_mm")


def observation_parameters(row, axes):
    sources = (_mapping(row.get("geometry_request")).get("parameters"), row.get("parameters"),
               row.get("metrics"), row)
    values = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in axes:
            value = source.get(key)
            if key not in values and value is not None and not isinstance(value, list):
                public = _public_value(value)
                if public is not None:
                    values[key] = public
    return values


def _resolved(controller, owners):
    """Only explicit execution inputs, never a speculative profile or a device probe."""
    state = controller._state
    metadata = state.run_metadata
    boundary = _mapping(metadata.get("orchestrator_planning_boundary"))
    spec = _mapping(boundary.get("constraints")) if boundary else _mapping(state.current_experiment_spec)
    # A new planning series can reuse the state object. Its previous objective
    # is not evidence for the constraints at this handoff.
    requested = _mapping(_mapping(spec.get("design_optimization")).get("objective"))
    objective = requested if boundary else _mapping(state.current_experiment_objective) or requested
    bo = _mapping(metadata.get("bo_settings"))
    resolved = {("bo_agent", key): bo[key] for key in ("parameter_space", "acquisition", "strategy") if key in bo}
    if state.active_goal:
        resolved["orchestrator_agent", "active_goal"] = state.active_goal
    for key in ("metric_name", "objective_type", "objective_direction", "direction", "material",
                "geometry_type", "specimen_size_mm", "fdm_min_wall_thickness_mm", "constraints"):
        if key in objective or key in spec:
            resolved["design_agent", key] = objective.get(key, spec.get(key))
    if "metric" in objective:
        resolved["design_agent", "metric_name"] = objective["metric"]
    bounds = {key: spec[name] for name, key in BOUNDS.items() if name in spec}
    if bounds:
        resolved["bo_agent", "parameter_space"] = {**_mapping(bo.get("parameter_space")), **bounds}

    path, physical, strategy, motion = _device_selection(spec, metadata)
    if path and physical is not None:
        resolved["specimen_agent", "printer_test_path"] = path
    if strategy:
        resolved["manipulation_agent", "motion_source"] = strategy
    facts = {"design.enabled": "design_agent" in owners,
             "motion.policy": motion if "manipulation_agent" in owners else None,
             "printer.physical": physical if "specimen_agent" in owners else None}
    return facts, {pair: value for pair, value in resolved.items() if pair[0] in owners}, objective.get("unit")


def _device_selection(spec, metadata):
    from agents.manipulation.saved_task import binding

    profile = _mapping(spec.get("test_mode_profile") or metadata.get("test_mode_profile"))
    path = str(spec.get("printer_test_path") or spec.get("test_printer_path") or spec.get("printer_bridge_mode")
               or spec.get("printer_test_mode") or profile.get("profile_id") or "").strip()
    physical = {"virtual_bridge": False, "installed_printer": True, "physical_print": True}.get(path)
    policy = _mapping(spec.get("execution_policy") or profile.get("execution_policy") or metadata.get("execution_policy"))
    if policy.get("printer") not in (None, "execute"):
        physical = False
    strategy = "saved_mtc" if binding(spec) is not None else str(
        spec.get("manipulation_strategy") or spec.get("robot_strategy") or spec.get("motion_source")
        or spec.get("lerobot_policy_type") or spec.get("policy_type") or "").lower()
    motion = None
    if strategy in ("saved_mtc", "mtc", "fixed", "fixed_kinematic", "kinematic"):
        motion = False
    elif strategy in ("pi05", "pi05_lerobot_policy", "vla", "smolvla", "lerobot_policy", "generic_lerobot_policy"):
        motion = True
    return path, physical, strategy, motion


def _fields(owners, definitions, values, resolved):
    fields, coordinates = [], []

    def add(key, value, unit="", *, variable=False):
        if not _ident(key) or (_PRIVATE.search(key) and key != "printer_test_path") or len(fields) >= 128:
            return
        value = _public_value(value)
        if not isinstance(unit, str) or not _UNIT.fullmatch(unit):
            unit = ""
        role = "unknown" if value is None else "variable" if variable else "fixed"
        row = {"key": key, "owner": owners[agent]["id"], "role": role,
               "unit": unit, "value": value, "source": source}
        if mismatch:
            row["mismatch"] = True
        fields.append(row)
        if variable and value:
            coordinates.append({"key": key, "bounds": value, "unit": unit})

    for pair in dict.fromkeys([*definitions, *values, *resolved]):
        agent, key = pair
        definition = definitions.get(pair, {})
        value, source = values.get(pair, (None, "unknown"))
        mismatch = False
        if pair in resolved and source not in ("draft", "next_run"):
            mismatch = source == "applied" and resolved[pair] != value
            if mismatch or source != "applied":
                value, source = resolved[pair], "resolved"
        if key == "parameter_space" and isinstance(value, dict):
            if value.get("schema") == "ax4lab.catalog_domain.v1":
                add(value.get("parameter"), value.get("bounds"), value.get("unit"), variable=True)
                for name, fixed in _mapping(value.get("fixed_parameters")).items():
                    add(name, fixed)
            else:
                units = _mapping(definition.get("units"))
                for name, domain in value.items():
                    variable = (isinstance(domain, list) and len(domain) == 2 and all(map(_number, domain))
                                and domain[0] < domain[1])
                    fixed = domain[0] if isinstance(domain, list) and len(domain) == 1 else domain
                    add(name, fixed, units.get(name, ""), variable=variable)
        elif isinstance(value, dict):
            for name, entry in value.items():
                add(name, entry, _mapping(definition.get("units")).get(name))
        else:
            add(key, value, definition.get("unit", ""))
    return fields, coordinates


def build_presentation(controller, catalog, *, preview=False):
    state = controller._state
    graph = catalog.graph_config
    owners, definitions = _owners(catalog)
    revision, values = _setup_values(controller, preview, owners, definitions)
    facts, resolved, metric_unit = _resolved(controller, owners)
    metric = ("design_agent", "metric_name")
    if metric in resolved and metric_unit:
        definitions[metric] = {**definitions.get(metric, {}), "unit": metric_unit}
    fields, coordinates = _fields(owners, definitions, values, resolved)
    for owner in owners.values():
        slots = []
        for slot in owner["slots"]:
            if when := slot.get("when"):
                fact = when["fact"]
                lifetime = FACTS[fact][0]
                if lifetime == "immutable" and facts.get(fact) is not None and facts[fact] != when["equals"]:
                    continue
                when["lifetime"] = lifetime
            slots.append({"actions": [], "subscriptions": [], **slot})
        owner["slots"] = slots
    evidence = _mapping(state.run_metadata.get("runtime_graph")) if not preview else {}
    layout = {
        "schema": SCHEMA, "source": "preview" if preview else "run", "run_id": state.run_id,
        "session_id": controller._planning_session_id or state.active_session_id,
        "graph_id": graph.id, "graph_hash": evidence.get("graph_hash") or fingerprint(graph.model_dump(mode="json")),
        "setup_revision": revision, "owners": list(owners.values()),
        "coordinates": coordinates, "fields": fields, "facts": facts,
    }
    canvas = live_canvas.projection(controller._paths.memory_root, layout["owners"])
    if canvas and len(json.dumps({**layout, "canvas": canvas, "layout_digest": "0" * 64})) <= _MAX_BYTES:
        layout["canvas"] = canvas
    layout["layout_digest"] = fingerprint(layout)
    return layout


def _current_vision_signal(signal):
    try:
        expiry = datetime.fromisoformat(signal.get("expires_at"))
        observed = datetime.fromisoformat(signal["timestamp"]) if signal.get("timestamp") else None
    except (TypeError, ValueError):
        return False
    now = datetime.now(timezone.utc)
    return (expiry.tzinfo is not None and now < expiry
            and (observed is None or observed.tzinfo is not None and observed <= now))


def current_facts(state):
    """Read existing scoped reports only. Missing or retired evidence is unknown."""
    state = state if isinstance(state, dict) else vars(state)
    metadata = _mapping(state.get("run_metadata"))
    spec = _mapping(state.get("current_experiment_spec"))
    layout = _mapping(metadata.get("live_presentation"))
    run, cycle, specimen = state.get("run_id"), state.get("loop_count"), spec.get("specimen_id")
    if not run or layout.get("run_id") != run:
        return {}
    owners = layout.get("owners")
    if not isinstance(owners, list) or any(not _ident(_mapping(row).get("id")) for row in owners):
        return {}  # A damaged snapshot cannot provide current display facts.
    reports = _mapping(metadata.get("availability_reports"))
    facts = dict(_mapping(layout.get("facts")))
    policy = _mapping(spec.get("execution_policy") or metadata.get("execution_policy"))

    def scoped(row):
        return (specimen and row.get("run_id") == run and row.get("specimen_id") == specimen
                and row.get("loop_id") in (cycle, f"loop-{cycle}"))

    def available(owner, capability, fallback):
        reports_for_owner = _mapping(reports.get(owner))
        if capability not in reports_for_owner:
            return fallback
        row = _mapping(reports_for_owner[capability])
        if (row.get("owner") != owner or row.get("run_id") != run or row.get("capability") != capability
                or row.get("cycle", cycle) != cycle or row.get("specimen_id", specimen) != specimen
                or row.get("source") == "recording_only"):
            return None
        status = availability_view(row, time.time()).get("status")
        return {"ready": True, "unavailable": False, "blocked": False, "busy": False}.get(status)

    # An operator may select a path after design. Resolve reserved slots from
    # this specimen only; never rewrite the layout or resurrect omitted slots.
    boundary = _mapping(metadata.get("orchestrator_planning_boundary"))
    previous = _mapping(boundary.get("previous_spec"))
    if (specimen and specimen != previous.get("specimen_id") and spec.get("run_id", run) == run
            and spec.get("loop_id", cycle) in (cycle, f"loop-{cycle}")):
        _, physical, _, selected_policy = _device_selection(spec, {})
        registered = {row["id"] for row in owners}
        if facts.get("printer.physical") is None and "specimen" in registered:
            facts["printer.physical"] = physical
        if facts.get("motion.policy") is None and "manipulation" in registered:
            facts["motion.policy"] = selected_policy

    printer = _mapping(metadata.get("specimen_execution"))
    motion = _mapping(metadata.get("manipulation_execution"))
    signal = _mapping(metadata.get("vision_signal"))
    vision = _mapping(metadata.get("latest_vision_agent_report"))
    camera = _mapping(vision.get("camera_health"))
    captured = None
    if (scoped(signal) and vision.get("run_id") == run and vision.get("loop_index") == cycle + 1
            and _current_vision_signal(signal)):
        captured = camera.get("capture_ok") is True and camera.get("status") == "ready"
    facts["printer.available"] = available("specimen_agent", "printer.monitor",
        printer.get("state") == "running" if scoped(printer) and facts.get("printer.physical") is True else None)
    facts["motion.available"] = available("manipulation_agent", "robot.telemetry",
        motion.get("state") == "running" if scoped(motion) and motion.get("session_id") else None)
    facts["vision.available"] = available("vision_agent", "vision.camera", captured)
    for device, fact in (("printer", "printer.available"), ("manipulation", "motion.available"),
                         ("vision", "vision.available")):
        if policy.get(device) == "preflight_only":
            facts[fact] = False
    return facts


def valid_layout(value, run_id):
    """Reject foreign, corrupt or executable records, even on read-only Replay."""
    try:
        if (not isinstance(value, dict) or value.get("schema") != SCHEMA or value.get("source") != "run"
                or not run_id or value.get("run_id") != run_id
                or set(value) - {"canvas"} != {"schema", "source", "run_id", "session_id", "graph_id", "graph_hash",
                                  "layout_digest", "setup_revision", "owners", "fields", "coordinates", "facts"}
                or any(not _ident(value[key]) for key in ("run_id", "session_id", "graph_id", "graph_hash"))
                or not all(isinstance(value[key], list) for key in ("owners", "fields", "coordinates"))
                or len(json.dumps(value, allow_nan=False)) > _MAX_BYTES
                or value["layout_digest"] != fingerprint({k: v for k, v in value.items() if k != "layout_digest"})):
            return False
        if value["setup_revision"] is not None and type(value["setup_revision"]) is not int:
            return False
        for name, data in value["facts"].items():
            if name not in FACTS or (data is not None and type(data) is not FACTS[name][1]):
                return False
        for item in value["fields"] + value["coordinates"]:
            if (not _ident(item["key"]) or (item["unit"] and not _UNIT.fullmatch(item["unit"]))
                    or set(item) - {"key", "unit", "bounds", "owner", "source", "role", "value", "mismatch"}
                    or any(_public_value(data) != data for data in item.values())):
                return False
        for owner in value["owners"]:
            if (set(owner) != {"id", "module_id", "version", "bindings", "live_version", "slots", "attention"}
                    or not _ident(owner["id"]) or owner["module_id"] != owner["id"]
                    or owner["version"] is not None and not _ident(owner["version"])
                    or owner["live_version"] not in (None, 1)
                    or not owner["bindings"] or not isinstance(owner["slots"], list)):
                return False
            for row in owner["bindings"]:
                if (set(row) != {"owner", "node_id", "role", "step_id"}
                        or any(v is not None and not _ident(v) for v in row.values())):
                    return False
            raw = deepcopy(owner["slots"])
            for slot in raw:
                if "when" in slot:
                    when = slot["when"]
                    if when.pop("lifetime") != FACTS[when["fact"]][0]:
                        return False
            if raw:
                validate_live(owner["id"], {"version": owner["live_version"], "slots": raw, "attention": owner["attention"]})
            elif any((a["checkpoint"], a["view"]) not in ATTENTION.get(owner["id"], ())
                     or len(a) != 2 for a in owner["attention"]):
                return False
        if "canvas" in value:
            live_canvas.validate_snapshot(value["canvas"], value["owners"])
        return True
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, RecursionError):
        return False


def pin_presentation(controller):
    """Called only on admission, after the run's graph and Setup values are bound."""
    metadata = controller._state.run_metadata
    if "live_presentation" in metadata:
        return
    try:
        layout = build_presentation(controller, controller._run_owner_catalog())
        if not valid_layout(layout, controller._state.run_id):
            raise ValueError("Invalid display projection")
        metadata["live_presentation"] = layout
        metadata["live_presentation_id"] = layout["layout_digest"]
    except Exception:
        _LOG.warning("Live presentation unavailable; retaining the legacy view.")


def manifest_presentation(controller, catalog, *, preview=False):
    state = controller._state
    metadata = state.run_metadata
    fallback = {"source": "legacy", "run_id": state.run_id}
    if not preview:
        if "live_presentation" in metadata:
            layout = metadata["live_presentation"]
            if valid_layout(layout, state.run_id) and layout["layout_digest"] == metadata.get("live_presentation_id"):
                return deepcopy(layout)
            return fallback
        if state.loop_count or state.stage.value != "idle" or any(
                key in metadata for key in ("runtime_graph", "run_clock", "orchestrator_planning_boundary")):
            return fallback
    try:
        return build_presentation(controller, catalog, preview=True)
    except Exception:
        _LOG.warning("Live preview unavailable; retaining the legacy view.")
        return fallback
