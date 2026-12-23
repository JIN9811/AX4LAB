"""Project scientific inputs for independent graph authoring, before template alignment."""
import math
from pathlib import Path
import re

from utils.yaml_cache import read_yaml


_IDENTIFIER = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,95}")
_UNIT = re.compile(r"[a-zA-Z0-9µμ°%][a-zA-Z0-9µμ°%·/^²³_-]{0,25}")
_STATES = {"busy", "ready", "blocked", "unavailable", "unknown"}


def _ids(items):
    items = [items] if isinstance(items, str) else items
    if not isinstance(items, list):
        return []
    return sorted({s for s in items if isinstance(s, str) and _IDENTIFIER.fullmatch(s)})


def _numbers(values, count):
    if (not isinstance(values, (list, tuple)) or len(values) != count or
            not all(type(v) in (float, int) and math.isfinite(v) for v in values)):
        raise ValueError("Expected a finite numeric scientific constraint")
    return list(values)


def scoped_setup(values, parameter_names=(), *, design_defaults=None, geometries=()):
    if not values:
        return {}
    if not isinstance(values, dict):
        raise ValueError("Unreviewable scientific Setup")
    result = {}
    dimensions = {"specimen_size_mm": 3, "max_specimen_size_mm": 3, "utm_fixture_limit_mm": 3,
                  "compression_window_mm": 2, "strain_interval": 2}
    design_defaults = design_defaults or {}
    scalar_names = {"gauge_length_mm", "specimen_mass_g", "max_cycles", "initial_design_size"}
    scalar_names.update(k for k, value in design_defaults.items()
                        if _ids(k) and type(value) in (float, int) and k != "relative_density")
    for name in parameter_names:
        if isinstance(name, str) and _IDENTIFIER.fullmatch(name):
            scalar_names.add(name)
            base, _, unit = name.rpartition("_")
            if base and unit:
                dimensions[f"{base}_bounds_{unit}"] = 2
    for source in (values, values.get("geometry_request") or {}):
        if not isinstance(source, dict):
            raise ValueError("Unreviewable scientific Setup")
        current = {}
        for key, size in dimensions.items():
            if source.get(key) is not None:
                vector = _numbers(source[key], size)
                if ((size == 3 and min(vector) <= 0)
                        or (size == 2 and vector[0] >= vector[1])
                        or (key in {"strain_interval", "compression_window_mm"} and vector[0] < 0)):
                    raise ValueError(f"Invalid scientific Setup field: {key}")
                current[key] = vector
        for key in sorted(scalar_names):
            if source.get(key) is not None:
                value = _numbers([source[key]], 1)[0]
                if ((key in {"gauge_length_mm", "specimen_mass_g", "max_cycles"} and value <= 0)
                        or (key == "max_cycles" and type(value) is not int)
                        or (key == "initial_design_size" and (type(value) is not int or value < 2))):
                    raise ValueError(f"Invalid scientific Setup field: {key}")
                current[key] = value
        for key, default in design_defaults.items():
            if type(default) is bool and key in source:
                if type(source[key]) is not bool:
                    raise ValueError(f"Invalid scientific Setup field: {key}")
                current[key] = source[key]
        for key, allowed in (("geometry_type", geometries),
                             ("objective_direction", {"minimize", "maximize"}),
                             ("mass_source", {"slicer", "cas", "measured", "modeled"})):
            if source.get(key) is not None:
                if not isinstance(source[key], str) or source[key] not in allowed:
                    raise ValueError(f"Unreviewable scientific Setup field: {key}")
                current[key] = source[key]
        for key, value in current.items():
            if key in result and result[key] != value:
                raise ValueError(f"Conflicting scientific Setup field: {key}")
            result[key] = value
    return result


def _availability(reports):
    result = {}
    for name in _ids(list(reports)):
        row = reports[name]
        if not isinstance(row, dict):
            continue
        state = row.get("status")
        entry = {"status": state if isinstance(state, str) and state in _STATES else "unknown"}
        quantity = _ids(row.get("quantity"))
        units = row.get("units")
        if quantity and isinstance(units, list) and units and all(isinstance(u, str) and _UNIT.fullmatch(u) for u in units):
            entry.update(quantity=quantity[0], units=sorted(set(units)))
        result[name] = entry
    return result


def _review_predicates(signals, destination_values):
    """Describe testable result fields without a field-value to successor mapping."""
    if not isinstance(signals, dict) or len(signals) > 8:
        raise ValueError("Malformed owner planning signals")
    predicates = []
    for field, domain in signals.items():
        if not _ids(field):
            raise ValueError("Invalid owner signal identifier")
        if domain == "stage":
            values = destination_values
        elif isinstance(domain, list) and len(domain) <= 16 and len(_ids(domain)) == len(domain):
            values = _ids(domain)
        else:
            raise ValueError(f"Unsupported planning signal domain: {field}")
        predicates.extend(f"{field}:{value}" for value in values)
    return sorted(predicates)


def _phase_contracts(phases, operations):
    """Expose only local operation/evidence identifiers, never routing or readiness."""
    if not isinstance(phases, dict) or len(phases) > 8:
        raise ValueError("Invalid owner phase catalog")
    if any(not isinstance(name, str) or not _IDENTIFIER.fullmatch(name) for name in phases):
        raise ValueError("Invalid owner phase identifier")
    result = {}
    for name in sorted(phases):
        row = phases[name]
        if (not isinstance(row, dict) or not {"operation", "purpose", "requires", "produces"} <= set(row)
                or set(row) - {"operation", "purpose", "requires", "produces", "invocation"}):
            raise ValueError(f"Malformed operation phase: {name}")
        if (row["operation"] not in operations or not isinstance(row["purpose"], str)
                or not _IDENTIFIER.fullmatch(row["purpose"])):
            raise ValueError(f"Invalid operation or purpose for phase: {name}")
        projected = {"operation": row["operation"], "purpose": row["purpose"]}
        if "invocation" in row:
            invocation = row["invocation"]
            if (not isinstance(invocation, dict) or set(invocation) != {"kind", "stage"}
                    or invocation["kind"] != "stage_preparation" or not isinstance(invocation["stage"], str)
                    or not _IDENTIFIER.fullmatch(invocation["stage"])):
                raise ValueError(f"Invalid invocation boundary for phase: {name}")
            projected["invocation"] = dict(invocation)
        for field in ("requires", "produces"):
            values = row[field]
            if (not isinstance(values, list) or len(values) > 8 or len(_ids(values)) != len(values)
                    or (field == "produces" and not values)):
                raise ValueError(f"Invalid {field} for phase: {name}")
            projected[field] = sorted(values)
        result[name] = projected
    return result


def _capabilities(runtime_root, registry, context):
    # Read the union of stage/owner bindings, never template membership, edges or module layout.
    owners = {}
    for graph in context["graphs"]:
        for stage, row in graph["stages"].items():
            if stage in owners and owners[stage] != row["owner"]:
                raise ValueError(f"Ambiguous installed stage owner: {stage}")
            owners[stage] = row["owner"]
    enabled = set(registry.active_names())
    descriptions = {m.agent_name: m.describe() for m in registry.modules() if m.agent_name in enabled}
    capabilities, owner_signals = {}, {}
    for stage in _ids(list(owners)):
        owner = owners[stage]
        if owner not in enabled:
            continue
        description = descriptions.get(owner, {})
        module_id = description.get("id", stage)
        if not isinstance(module_id, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", module_id):
            continue
        path = Path(runtime_root) / "graphs" / "modules" / module_id / "module.yaml"
        if not path.is_file():
            continue
        module = read_yaml(path).get("module", {})
        if module.get("id") != module_id or module.get("handler") != f"agent.{owner}":
            continue
        io = module.get("io_contract") or {}
        contract = module.get("orchestration_contract") or {}
        planning = io.get("planning", {})
        config = description.get("configuration") or {}
        # Free-form descriptions may refer to other stages. Only local data-contract identifiers
        # and registered operations can be used as evidence of capability.
        inputs = _ids(config.get("inputs")) + _ids(io.get("input"))
        outputs = (_ids(io.get("output")) + _ids(io.get("produces")) + _ids(io.get("preserves"))
                   + _ids((contract.get("result") or {}).get("required"))
                   + _ids(module.get("output_contracts")) + _ids(description.get("contract_version")))
        capabilities[stage] = {
            "operations": _ids(description.get("capabilities")),
            "declared_tools": _ids(module.get("tools")),
            "inputs": sorted(set(inputs)), "outputs": sorted(set(outputs)),
            "availability": _availability(context.get("owner_reports", {}).get(owner, {})),
            "evidence_inputs": _ids(planning.get("reads", [])),
            "evidence_outputs": _ids(planning.get("writes", [])),
        }
        phases = _phase_contracts(io.get("phase_contracts", {}), capabilities[stage]["operations"])
        for phase in phases.values():
            invocation = phase.get("invocation")
            if invocation and (invocation['stage'] not in owners or owners[invocation['stage']] not in enabled):
                raise ValueError("A preparation helper references an unavailable installed stage.")
        if phases:
            capabilities[stage]["phase_contracts"] = phases
        owner_signals[stage] = planning.get("signals", {})
    roles = {role: stage for role, stage in (("entry", "idle"), ("guard", "guardian"),
                                             ("success", "complete"), ("failure", "error"))
             if stage in owners and (not owners[stage] or stage in capabilities)}
    # A stage-valued field has a type domain, not a suggested successor list. Its
    # vocabulary is invariant to graph order, edge changes and historical examples.
    values = (set(capabilities) | set(roles.values())) - {roles.get("entry")}
    for stage, row in capabilities.items():
        row["predicates"] = _review_predicates(owner_signals[stage], values)
    return capabilities, roles


def _studies(references):
    result = {}
    for key in _ids(list(references)):
        reference = references[key]
        history = reference["history"]
        observation = history["historical_observation"]
        scope = {"metric": observation["metric_id"].lower(), "unit": observation["unit"], "method": reference["method"]}
        if not all(_ids(scope[k]) for k in ("metric", "method")) or not _UNIT.fullmatch(scope["unit"]):
            raise ValueError("Unreviewable study endpoint")
        if _ids(history.get("case")):
            scope["geometry"] = history["case"]
        if "specimen_dimensions_mm" in history:
            scope["specimen_dimensions_mm"] = _numbers(history["specimen_dimensions_mm"], 3)
        bounds = history.get("parameter_bounds_mm", {})
        scope["parameter_bounds_mm"] = {k: _numbers(bounds[k], 2) for k in _ids(list(bounds))}
        if "compression_window_mm" in observation:
            scope["compression_window_mm"] = _numbers(observation["compression_window_mm"], 2)
        if _ids(observation.get("mass_source")):
            scope["mass_source"] = observation["mass_source"]
        result[key] = scope
    return result


def _metric_contracts(context):
    registered = {}
    for key in _ids(list(context.get("metric_protocols", {}))):
        row = context["metric_protocols"][key]
        if _ids(row.get("method")) and isinstance(row.get("unit"), str) and _UNIT.fullmatch(row["unit"]):
            registered[key] = {"method": row["method"], "unit": row["unit"], "requires": _ids(row.get("requires"))}
            if row.get("requires_objective_parameters"):
                registered[key]["requires_objective_parameters"] = True
    metrics = []
    for row in (context.get("objective") or {}).get("metrics", []):
        metric, unit = row.get("metric"), row.get("unit")
        if not _ids(metric) or not isinstance(unit, str) or not _UNIT.fullmatch(unit):
            raise ValueError("Unreviewable objective metric")
        item = {"metric": metric, "unit": unit}
        parameters = row.get("protocol") or {}
        if _ids(parameters.get("method")):
            item["method"] = parameters["method"]
        for key in ("strain_interval", "compression_window_mm"):
            if key in parameters:
                item[key] = _numbers(parameters[key], 2)
        metrics.append(item)
    return registered, {"metrics": sorted(metrics, key=lambda row: row["metric"])}


def blind_context(runtime_root, registry, context, *, setup=None):
    capabilities, roles = _capabilities(runtime_root, registry, context)
    protocols, objective = _metric_contracts(context)
    studies = _studies(context.get("study_references", {}))
    parameters = {name for study in studies.values() for name in study["parameter_bounds_mm"]}
    design = registry.get_installed("design_agent") if "design_agent" in registry.names() else None
    if context.get("independent_setup_parameters"):
        # The Setup supplies the values. The Design owner supplies the legal dimension names.
        from agents.design.decision import PARAMETERS
        defaults = getattr(design, "DEFAULT_CONSTRAINTS", {})
        parameters = {key for key in PARAMETERS if key.endswith("_mm") and type(defaults.get(key)) in (int, float)}
    return {
        "capabilities": capabilities, "roles": roles,
        "constraints": [
            "Unknown or absent readiness cannot authorize execution. Device health is not operation readiness.",
            "Use fixed guard and terminal roles when required. Existing safety and stop conditions remain authoritative.",
            "A graph edit is a proposal. Authorization and execution are separate.",
        ],
        "studies": studies,
        "metric_protocols": protocols, "objective": objective, "setup": scoped_setup(
            setup, parameters, design_defaults=getattr(design, "DEFAULT_CONSTRAINTS", {}),
            geometries=getattr(design, "SUPPORTED_GEOMETRIES", ())),
    }
