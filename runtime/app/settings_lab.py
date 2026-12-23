"""Passive, owner-backed views of the installed lab and Design settings."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import fields
from functools import cache
from threading import RLock

from workspaces.fields import _validate_field, _validate_visibility
from workspaces.settings import Observation, SettingGroup, settings_registry


SCOPES = ("workspace_default", "next_run")
CAMERA_LOCK = RLock()
TEST_MODE_LOCK = RLock()


def _option(key, label, kind, *, access="review", **metadata):
    return dict(key=key, label=label, type=kind, access=access, **metadata)


def _owner_paths(values, prefix=""):
    """Inventory the owner's own persisted defaults, independently of Chat policy."""
    for key, value in values.items():
        if isinstance(value, dict):
            yield from _owner_paths(value, f"{prefix}{key}.")
        else:
            yield prefix + key


def register_camera(app, services):
    from device_bridges.camera_vision.utm_runtime_bridge import UTMCameraProfile

    def current():
        from app.settings_fabrication import _check_existing, _record

        # Unlike the GUI payload, to_dict() without a repo_root
        # never creates a calibration file or resolves a hardware path.
        config = services._utm_runtime_bridge().config.camera_config
        if config is None or config.active_profile_id not in config.profiles:
            raise ValueError("No selected camera")
        if config.memory_path.exists():
            raw = _record(config.memory_path)
            # The GUI manager caches profiles. Never recreate missing profiles
            # or persist loader fallbacks over a malformed or externally edited file.
            cached = config.to_dict()
            _check_existing(raw, cached)
            _check_existing(cached, raw)
        elif config.updated_at:
            raise ValueError("Camera settings were removed")
        return config

    def targets():
        with CAMERA_LOCK:
            profile = current().active_profile()
            return [{"id": profile.profile_id, "label": profile.label}]

    def snapshot(target):
        from app.settings_fabrication import _observe

        with CAMERA_LOCK:
            config = current()
            if config.active_profile_id != target:
                raise ValueError("Selected camera changed")
            return _observe(target, config.memory_path, config.active_profile().to_dict(), config.to_dict())

    def validate(before, values):
        return UTMCameraProfile.from_dict(values).to_dict()

    def commit(before, values):
        services._utm_runtime_bridge().update_camera_config(values)

    settings_registry(app).register(SettingGroup(
        key="vision.camera", topic="vision", label="Vision · saved UTM camera",
        route="POST /api/equipment/utm-runtime/camera-config",
        schema={f.name for f in fields(UTMCameraProfile)},
        fields=(
            _option("fps", "Frame rate", "integer", min=1, max=240, unit="fps"),
            _option("brightness", "Brightness", "integer", min=-1, max=255),
            _option("gain", "Gain", "integer", min=-1, max=255),
        ),
        excluded=dict.fromkeys("""
            profile_id label device_path width height pixel_format ros_camera_name ros_image_topic
            ros_rect_topic ros_output_topic checkerboard_size checkerboard_square_m calibration_file
            platen_roi_xyxy notes
        """.split(), "Device identity, stream, calibration and operator metadata"),
        scopes=SCOPES, consumer="vision_agent", lock=CAMERA_LOCK, targets=targets,
        snapshot=snapshot, validate=validate, commit=commit, readback=snapshot,
    ))


def register_equipment(app, services):
    from app.equipment_requests import EquipmentProfileSettingsRequest
    from Pyautogui_server_for_window.bridge.computer_use_contract import normalize_settings
    from utils.equipment_profiles import EquipmentProfileStore

    def selected():
        # read() supplies the first-use default only when the file is absent.
        # The legacy registry also defaults malformed selections, which would
        # redirect a reviewed change to the wrong instrument.
        catalogue = EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).read()
        identity = catalogue.get("selected_profile_id")
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("Invalid equipment selection")
        registry = services._equipment_profile_registry()
        if identity != registry.selected_id:
            raise ValueError("Equipment selection changed")
        return registry.get(identity), catalogue

    def targets():
        profile, _ = selected()
        return [{"id": profile.profile_id, "label": profile.label}]

    def snapshot(target):
        from app.settings_fabrication import _observe

        profile, catalogue = selected()
        if profile.profile_id != target:
            raise ValueError("Equipment selection changed")
        root = services.RUNTIME_PATHS.memory_root
        settings = services._equipment_profile_workspace_settings(profile)
        return _observe(target, root / "equipment_workspace_settings.json", settings, catalogue)

    def validate(before, values):
        return {**values, **normalize_settings(values)}

    def commit(before, values):
        profile, _ = selected()
        if profile.profile_id != before.target:
            raise ValueError("Equipment selection changed")
        request = EquipmentProfileSettingsRequest(computer_use=values["computer_use"])
        services._write_equipment_profile_workspace_settings(profile, patch=request.model_dump(exclude_unset=True))

    settings_registry(app).register(SettingGroup(
        key="equipment.computer_use", topic="equipment", label="Equipment · computer use",
        route="POST /api/equipment/profiles/{profile_id}/settings", schema=EquipmentProfileSettingsRequest,
        nested={"computer_use": set(_owner_paths(normalize_settings({})["computer_use"]))},
        fields=(
            _option("max_turns", "Maximum turns", "integer", min=1, max=256, path="computer_use.max_turns"),
            _option("request_timeout_s", "Request timeout", "number", min=1, max=300,
                    unit="s", path="computer_use.request_timeout_s"),
        ),
        excluded={"execution_mode": "Execution authority", "vision_link_enabled": "Required checks",
                  "computer_use.frame_max_age_s": "Frame freshness policy"},
        scopes=SCOPES, consumer="equipment_agent", lock=services._EQUIPMENT_AGENTIC_RUN_GUARD,
        targets=targets, snapshot=snapshot, validate=validate, commit=commit, readback=snapshot,
    ))


def register_test_mode(app, store):
    from app.runtime_requests import TestModeExecutionProfileSaveRequest
    from utils.test_mode_execution_profiles import BUILTIN_PROFILES, PROFILE_IDS, validate_profile, validate_total_cycles

    def snapshot(target):
        document = store().snapshot()
        if document.get("warnings") or target not in document["profiles"]:
            raise ValueError("Test profile unavailable")
        return Observation(target, document["revision"], {
            "profile": document["profiles"][target], "total_cycles": document["total_cycles"],
        })

    def request(before, values):
        return TestModeExecutionProfileSaveRequest.model_validate(
            {"expected_revision": before.revision, **values}, strict=True)

    def validate(before, values):
        body = request(before, values)
        return {"profile": validate_profile(body.profile), "total_cycles": validate_total_cycles(body.total_cycles)}

    def commit(before, values):
        body = request(before, values)
        store().save_profile(before.target, body.profile, expected_revision=body.expected_revision,
                             total_cycles=body.total_cycles)

    options = (
        _option("total_cycles", "Shared total cycles", "integer", min=1, max=2**53 - 1, unit="cycles",
                description="Shared across all Test Mode execution profiles."),
        *(_option(f"{agent}_device_mode", f"{agent.replace('_', ' ').title()} mode", "enum",
                 access="read_only", options=["virtual", "real"], path=f"profile.agents.{agent}.device_mode")
          for agent in ("specimen", "vision", "manipulation", "lab_equipment")),
        *(_option(key, label, "enum", access="read_only", options=["skip", "execute"],
                  path=f"profile.printer_flow.{key}")
          for key, label in (("print_body", "Print body"), ("cooling_wait", "Cooling wait"))),
        _option("auto_ejection", "Auto ejection", "boolean", access="read_only",
                path="profile.printer_flow.auto_ejection"),
        _option("handoff", "Handoff", "enum", access="read_only",
                options=["operator_teleop"], path="profile.handoff.strategy"),
    )
    settings_registry(app).register(SettingGroup(
        key="test_mode", topic="test_mode", label="Test Mode · shared cycles",
        route="PUT /api/test-mode-execution-profiles/{profile_id}", schema=TestModeExecutionProfileSaveRequest,
        fields=options, nested={"profile": {
            path for profile in BUILTIN_PROFILES.values() for path in _owner_paths(profile)
        }},
        excluded={"expected_revision": "Owner revision"}, scopes=SCOPES, consumer="orchestrator_agent",
        lock=TEST_MODE_LOCK, targets=lambda: [{"id": p, "label": p.replace("_", " ").title()} for p in PROFILE_IDS],
        snapshot=snapshot, validate=validate, commit=commit, readback=snapshot,
    ))


# A provider manifest alone cannot grant a new control write access. Even for
# these known controls, require an active, scalar "design" role for this profile.
_DESIGN_OPTIONS = set("""
    angle_deg arc_count assembly_mode axial_band_gradient axial_bays axial_cell_size_mm axial_cells
    axial_phase_deg bow_asymmetry bow_mm cell_angle_deg cell_height_mm cell_radial_phase cell_radial_scale
    cell_radius_mm cell_size_mm cell_tilt_deg cell_twist_deg circumferential_cell_size_mm
    circumferential_repeats connection_offset density_mode endpoint_offset_deg inclined_length_mm
    inner_diameter_mm inner_ring inner_ring_thickness_mm iso_half_band iso_level joining_band_mm
    joint_blend_mm level_offset ligament_width_mm node_radius_mm node_wall_width_mm outer_diameter_mm
    outer_ring outer_ring_thickness_mm phase_deg placement_mode radial_band_gradient radial_cell_bias
    radial_cell_size_mm radial_cells radial_phase_deg radial_pitch_mm rhombus_angle_deg site_count
    solid_fraction split_fraction spoke_count spoke_thickness_mm strut_diameter_mm tangential_wall_ratio
    target_volume_fraction twist_bias twist_deg vertical_length_mm wall_length_ratio wall_radial_gradient
    wall_thickness_mm wave_amplitude_gradient wave_amplitude_mm wave_count wave_phase_deg wavelength_mm
    width_mm zone_a_family zone_a_wall_mm zone_b_family zone_b_phase_deg zone_b_wall_mm
""".split())


def design_option_ids():
    """Public vocabulary only; visibility, types and limits depend on the local target."""
    return sorted(_DESIGN_OPTIONS)


def _design_view(request, annular):
    request = deepcopy(request)
    size = request.pop("specimen_size_mm")
    if not annular:
        request["specimen_size_mm"] = dict(zip("xyz", size, strict=True))
    return request


def design_request(values):
    """Restore a validated profile's owner shape for save or next-run admission."""
    from workspaces.design.dimensions import normalize_size

    request = deepcopy(values["request"])
    if "specimen_size_mm" in request:
        request["specimen_size_mm"] = [request["specimen_size_mm"][axis] for axis in "xyz"]
    else:
        request["specimen_size_mm"] = normalize_size({"dimension_mode": "annular"}, request["parameters"])
    return request


class _DesignGroup(SettingGroup):
    def fields_for(self, values):
        from workspaces.design.engine import active_design_fields

        request = values["request"]
        dimensions = self.fields if "specimen_size_mm" in request else ()
        active = active_design_fields(values["parameter_contract"], request["representation"],
                                      request["parameters"])
        return dimensions + tuple(
            {**field, "path": f"request.parameters.{field['key']}", "access": "review"}
            for field in active if field["key"] in _DESIGN_OPTIONS
        )


def _parameter_contract(contract, request):
    specs = {}
    roles = {}
    for field in contract["parameters"]:
        spec = _validate_field({k: v for k, v in field.items() if k not in ("default", "role")})
        key = spec["key"]
        if key in specs or field["role"] not in ("design", "fixed", "numerical"):
            raise ValueError("Invalid geometry contract")
        if key in _DESIGN_OPTIONS and spec["type"] not in ("boolean", "enum", "number", "integer"):
            raise ValueError("Unsupported Design control")
        specs[key] = spec
        roles[key] = field["role"]
    if specs.keys() != request["parameters"].keys() or contract["provider_version"] != request["provider_version"]:
        raise ValueError("Geometry contract does not match the saved profile")
    for spec in specs.values():
        _validate_visibility(spec, specs)
    return {"fields": list(specs.values()), "parameter_roles": roles}


def register_design(app, service):
    from workspaces.design.api import UpdateProfile, save_profile

    # The host constructs DesignService lazily. Even obtaining its RLock at
    # installation would start the job coordinator and load numerical code.
    owner = cache(service)

    class OwnerLock:
        def __enter__(self):
            return owner().lock.__enter__()

        def __exit__(self, *exc):
            return owner().lock.__exit__(*exc)

    def available(profile):
        return (profile["available"] and "sea_proposal" not in profile
                and profile["request"]["module_id"] in (
                    "metamaterial_unit_cell_designer", "airless_tire_designer"))

    def targets():
        return [{"id": p["id"], "label": p["name"]} for p in owner().profiles() if available(p)]

    def snapshot(target):
        service = owner()
        with service.lock:
            service.store.require_current()
            profile = service.profile(target)
            if not available(profile):
                raise ValueError("Unavailable Design profile")
            request = profile["request"]
            contract = service.contract(request["module_id"], request["geometry_id"], request["representation"])
            validated = service.validate(request)
            return Observation(target, profile["revision"], {
                "name": profile["name"], "source_fingerprint": validated["source_fingerprint"],
                "module_revision": service.module_state(request["module_id"])["revision"],
                "parameter_contract": _parameter_contract(contract, request),
                "request": _design_view(request, contract.get("dimension_mode") == "annular"),
            })

    def validate(before, values):
        validated = owner().validate(design_request(values))
        params = set(before.requested) & values["request"]["parameters"].keys()
        if params - set(validated["active_parameter_keys"]):
            raise ValueError("Hidden geometry parameter")
        annular = "specimen_size_mm" not in values["request"]
        return {**values, "request": _design_view(validated["request"], annular)}

    def commit(before, values):
        body = UpdateProfile(name=values["name"], request=design_request(values), revision=before.revision)
        save_profile(owner(), before.target, body)

    settings_registry(app).register(_DesignGroup(
        key="design.profile", topic="design", label="Design · named geometry profile",
        route="PUT /api/design/profiles/{profile_id}", schema=UpdateProfile,
        fields=tuple(_option(f"specimen_{axis}_mm", f"Specimen {axis.upper()}", "number",
                             min=0.001, max=1000, unit="mm", path=f"request.specimen_size_mm.{axis}")
                     for axis in "xyz"),
        nested={"request": set("""
            schema module_id geometry_id provider_version representation parameters
            specimen_size_mm.x specimen_size_mm.y specimen_size_mm.z orientation_deg quality
            resolution seed boundary_cleanup
        """.split())},
        excluded={
            **dict.fromkeys("""
                name revision request.schema request.module_id request.geometry_id request.provider_version
                request.representation request.orientation_deg request.quality request.resolution
                request.seed request.boundary_cleanup
            """.split(), "Profile identity, representation and advanced editor inputs"),
            "request.parameters": "No raw dictionary updates; only classified, visible geometry fields",
        },
        scopes=SCOPES, consumer="design_agent", lock=OwnerLock(), targets=targets,
        snapshot=snapshot, validate=validate, commit=commit, readback=snapshot,
    ))
