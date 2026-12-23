"""Review one ordered set of final catalog requests with a common physical envelope."""

from copy import deepcopy
from math import isfinite

from orchestrator.approval_binding import fingerprint

from .agent_inputs import resolve_agent_inputs
from .catalog import DesignCatalog
from .engine import request_sha256
from .profile_reference import profile_reference


KEY = "specimen_series"
DIGEST = "specimen_series_sha256"
_PROFILE = {"design_profile_id", "design_profile_revision"}
_SHAPE = {
    "geometry_type",
    "geometry_parameters",
    "design_module_id",
    "representation",
    "orientation_deg",
    "seed",
    "resolution",
}
_CONFLICTS = (
    _PROFILE
    | _SHAPE
    | {
        "geometry_request",
        "geometry_candidates",
        "preferred_geometry_type",
        "bo_setup_binding",
        "cell_size_mm",
        "wall_thickness_mm",
        "cell_size_bounds_mm",
        "wall_thickness_bounds_mm",
        "initial_design_size",
        "design_optimization",
        "parameter_space",
        "tpms_thickness",
        "top_cap_enabled",
        "bottom_cap_enabled",
        "top_bottom_cap",
        "skin_thickness_mm",
    }
)


def _entry(item, size, memory_root, catalog):
    if not isinstance(item, dict) or not item:
        raise ValueError("Each specimen must specify one catalog design.")
    if "design_profile_id" in item and set(item) <= _PROFILE:
        entry = deepcopy(item)
    elif set(item) == {"geometry_request"}:
        if (
            not isinstance(item["geometry_request"], dict)
            or item["geometry_request"].get("quality", "final") != "final"
        ):
            raise ValueError("Select a final catalog request.")
        entry = deepcopy(item)
        entry["geometry_request"].setdefault("specimen_size_mm", size)
    elif "geometry_type" in item and set(item) <= _SHAPE:
        entry = deepcopy(item)
        # Within a fixed series even a Gyroid is an explicit design, not a BO domain.
        entry.setdefault("geometry_parameters", {})
    else:
        raise ValueError("Use one design profile, geometry_request or catalog geometry per specimen.")
    if "geometry_type" in entry and (
        not isinstance(entry["geometry_type"], str) or not entry["geometry_type"].strip()
    ):
        raise ValueError("Select a catalog geometry for each specimen.")
    resolved = resolve_agent_inputs(
        dict(entry, specimen_size_mm=size),
        catalog=catalog,
        memory_root=memory_root,
        require_saved_final=True,
    )
    request = resolved["geometry_request"]
    if request.get("specimen_size_mm") != size:
        raise ValueError("All specimens must match the reviewed fixture dimensions.")
    reference = profile_reference(resolved)
    descriptor = catalog.resolve(request["module_id"], request["geometry_id"], request["provider_version"])
    summary = dict(
        geometry_id=request["geometry_id"],
        representation=request["representation"],
        parameters=deepcopy(request["parameters"]),
        request_sha256=request_sha256(request),
        source_fingerprint=descriptor["source_fingerprint"],
        **reference,
    )
    return reference or {"geometry_request": request}, summary


def _resolve(values, memory_root):
    items = values.get(KEY)
    if not isinstance(items, list) or not 2 <= len(items) <= 100:
        raise ValueError("Specify the complete ordered list of 2 to 100 catalog specimens.")
    if (
        values.get("existing_specimen")
        or _CONFLICTS.intersection(values)
        or (_CONFLICTS | {KEY}).intersection(values.get("constraints") or {})
    ):
        raise ValueError(
            "A fixed specimen series cannot also select one geometry, supplied material or BO domain."
        )
    size = values.get("specimen_size_mm")
    if (
        not isinstance(size, list)
        or len(size) != 3
        or any(type(v) not in {int, float} or not isfinite(v) or v <= 0 for v in size)
    ):
        raise ValueError("Review the common specimen dimensions.")
    catalog = DesignCatalog()
    selections, summaries = [], []
    # Repeated designs are distinct specimens. Resolve each distinct input once per review.
    cache = {}
    for index, item in enumerate(items, 1):
        key = fingerprint(item)
        if key not in cache:
            cache[key] = _entry(item, size, memory_root, catalog)
        selection, summary = cache[key]
        selections.append(deepcopy(selection))
        summaries.append(dict(ordinal=index, **deepcopy(summary)))
    digest = fingerprint(summaries)
    if DIGEST in values and values[DIGEST] != digest:
        raise ValueError(
            "Catalog sequence, profile revision or geometry provider changed. Review the series again."
        )
    return selections, dict(items=summaries, sha256=digest)


def pin(values, memory_root):
    selections, review = _resolve(values, memory_root)
    return {**values, KEY: selections, DIGEST: review["sha256"]}


def preview(values, memory_root):
    return _resolve(values, memory_root)[1]


def select(values, memory_root, ordinal, count):
    """A slot is addressed by publication order. Completion order can differ."""
    if not values.get(DIGEST):
        raise ValueError("Review the catalog sequence before Design.")
    selections, review = _resolve(values, memory_root)
    if (
        type(count) is not int
        or len(selections) != count
        or type(ordinal) is not int
        or not 1 <= ordinal <= count
    ):
        raise ValueError("The series must match the reviewed specimen count and ordinal.")
    other = {k: v for k, v in values.items() if k not in {KEY, DIGEST}}
    return {**other, **selections[ordinal - 1]}, {DIGEST: review["sha256"]}
