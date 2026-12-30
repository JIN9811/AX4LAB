"""HTTP request models for printer operations."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from utils.specimen_placement import SpecimenPlacement


class PrinterProfileRequest(BaseModel):
    """Request body for operator-controlled printer defaults."""

    material: str = "PLA"
    printer_model: str = "Bambu Lab X2D"
    printer_profile: str = "bambulab_x2d_pla_0p4_nozzle"
    slicer_profile_hint: str = "0.2mm_quality"
    specimen_placement: SpecimenPlacement = Field(default_factory=SpecimenPlacement)
    nozzle_diameter_mm: float = 0.4
    layer_height_mm: float = 0.2
    first_layer_height_mm: float = 0.2
    slow_first_layer_enabled: bool = True
    first_layer_speed_mm_s: float = 10.0
    xy_speed_scale_percent: float = Field(default=100.0, ge=1, le=100, allow_inf_nan=False)
    start_point_prime_mm: float = Field(default=0.1, ge=0, allow_inf_nan=False)
    preserve_purge_line: bool = False
    start_point_prime_enabled: bool = True
    early_layer_speed_limit_enabled: bool = True
    early_layer_z_speed_limit_enabled: bool = True
    early_layer_speed_mm_s: float = Field(default=50.0, ge=0.1, le=1000, allow_inf_nan=False)
    early_layer_z_speed_mm_s: float = Field(default=5.0, ge=0.1, le=20, allow_inf_nan=False)
    bed_temperature_c: float = 60.0
    first_layer_bed_temperature_c: float = 60.0
    bed_leveling_enabled: bool = True
    flow_calibration_enabled: bool = True
    storage: str = "usb"
    overwrite: bool = True
    start_immediately_live: bool = True
    allow_ejection: bool = False
    skirt_enabled: bool = False
    top_cap_enabled: bool = False
    bottom_cap_enabled: bool = True
    top_bottom_cap: bool = True
    skin_thickness_mm: float = 0.8
    require_flat_compression_faces: bool = False
    test_specimen_size_mm: list[float] = Field(default_factory=lambda: [30.0, 30.0, 30.0])
    test_unit_cell_size_mm: float = 10.0
    notes: str = ""


class PrinterConnectionRequest(BaseModel):
    """Request body for editable printer bridge connection memory."""

    host: str = Field(default="", min_length=0)
    serial: str = ""
    printer_name: str = ""
    model: str = "Bambu Lab X2D"
    access_code: str = ""
    lan_mode_confirmed: bool = False
    developer_mode_confirmed: bool = False


class FleetInstanceRequest(PrinterConnectionRequest):
    read_only: bool = False
    profile_id: str = ""
    protocol: Literal["bambu_lan_v1"] = "bambu_lan_v1"
    label: str = Field(default="", max_length=100)
    priority: int = Field(default=10, ge=0, le=999)
    station: str = Field(default="", max_length=96)
    route_confirmed: bool = False
    camera_key: str = Field(default="wrist", min_length=1, max_length=96)
    enabled: bool = True
    revision: int | None = None


class PrinterFleetSelectionRequest(BaseModel):
    """Request body for explicit selected-printer profile changes."""

    profile_id: str = Field(..., min_length=1)
    policy: Literal["fixed", "auto"] = "fixed"
    allowed_profile_ids: list[str] = Field(default_factory=list)


class PrinterAutoejectionTestRequest(BaseModel):
    """Request body for standalone 3DP autoejection test programs."""

    position: Literal["left", "center", "right"] = "center"
    mode: Literal["live", "test"] = "live"
    object_size_mm: list[float] = Field(default_factory=lambda: [30.0, 30.0, 20.0])
    start_immediately: bool = True
    public_base_url: str = ""
    plate_id: int = Field(default=1, ge=1, le=32)
    use_ams: bool = False
    ams_mapping: list[int] | None = None
    timelapse: bool = False
    bed_leveling: bool = False
    flow_cali: bool = False
    vibration_cali: bool = False
    layer_inspect: bool = False
    verify_fetch: bool = True
    fetch_timeout_sec: float = Field(default=3.0, ge=0.5, le=15.0)
    operator_confirmed: bool = False
    guardian_approved: bool = False
    dry_run: bool = True
    door_or_front_path_clear: bool = False
    ejection_ramp_or_bin_ready: bool = False
    toolhead_cover_secured: bool = False
    release_surface_confirmed: bool = False
    release_surface_profile: str = ""
    first_ejection_supervised: bool = False


class PrinterAutoejectionConfigRequest(BaseModel):
    """Request body for operator-verified Bambu autoejection gate settings."""

    post_print_action: Literal["auto_eject", "lower_bed", "default"] | None = None
    ejection_bed_c: Literal[40, 100] = 40
    monitored_park: bool = False
    enabled: bool = False
    provider: str = "bambu_gcode_patch"
    verified_routine_id: str = ""
    pre_eject_vision_profile: str = ""
    post_eject_vision_profile: str = ""
    require_verified_routine: bool = True
    require_pre_eject_vision: bool = True
    require_post_eject_vision: bool = True
    recovery_to_robot_pickoff: bool = False
    fallback_to_robot_pickoff: bool | None = None
    push_direction: Literal["left", "center", "right"] = "center"
    z_push_offset_mm: float = Field(default=15.0, ge=0.0, le=200.0)
    push_lane_offset_mm: float = Field(default=30.0, ge=0.0, le=120.0)
    push_speed_mm_min: int = Field(default=6000, ge=100, le=12000)
    enable_full_bed_sweep: bool = False
    sweep_z_mm: float = Field(default=1.0, ge=0.5, le=50.0)
    sweep_speed_mm_min: int = Field(default=6000, ge=100, le=12000)


class PrinterBambuAutoejectionPatchRequest(BaseModel):
    """Request body for deterministic Bambu G-code autoejection artifact patching."""

    artifact_path: str = ""
    specimen_id: str = ""
    position: Literal["left", "center", "right"] = "center"
    plate_id: int = Field(default=1, ge=1, le=32)
    loop_index: int = Field(default=1, ge=1, le=10000)
    run_id: str = ""
    validate_only: bool = False


class PrinterBedClearRequest(BaseModel):
    """Request body for Bambu post-ejection bed-clear evidence."""

    bed_clear_required: bool = False
    bed_clear_verified: bool = False
    verification_method: str = "operator"
    remote_path: str = ""
    subtask_name: str = ""
    source_artifact_path: str = ""
    source_artifact_sha256: str = ""
    patched_artifact_path: str = ""
    patched_artifact_sha256: str = ""
    manifest_path: str = ""
    publish_sequence_id: str = ""
    publish_topic: str = ""
    post_publish_status: str = ""
    camera_snapshot_path: str = ""


class PrinterBambuAutoejectionProofTemplateRequest(BaseModel):
    """Request body for writing a fail-closed Bambu physical proof scaffold."""

    proof_package_path: str = ""
    printer_profile_id: str = ""
    provider: str = "bambulab"


class PrinterBambuAutoejectionCompletionAuditRequest(BaseModel):
    """Request body for auditing Bambu physical autoejection proof evidence."""

    proof_package_path: str = ""
    latest: bool = False


class PrinterUploadPathProbeRequest(BaseModel):
    """Request body for safe Bambu FTPS marker write/delete path probing."""

    candidate_dirs: list[str] = Field(default_factory=lambda: ["", "cache", "sdcard", "Metadata", "data/Metadata"])
    timeout_sec: float = Field(default=8.0, ge=1.0, le=60.0)


class PrinterStartCommandDraftRequest(BaseModel):
    """Request body for draft-only Bambu project_file command inspection."""

    remote_path: str = ""
    material: str = ""
    subtask_name: str = ""
    plate_id: int = Field(default=1, ge=1, le=32)
    use_ams: bool = False
    ams_mapping: list[int] | None = None
    timelapse: bool = False
    bed_leveling: bool = False
    flow_cali: bool = False
    vibration_cali: bool = False
    layer_inspect: bool = False


class PrinterStartGateRequest(PrinterStartCommandDraftRequest):
    """Request body for guarded Bambu project_file start preflight."""

    operator_confirmed: bool = False
    guardian_approved: bool = False
    dry_run: bool = True
    door_or_front_path_clear: bool = False
    ejection_ramp_or_bin_ready: bool = False
    toolhead_cover_secured: bool = False
    release_surface_confirmed: bool = False
    release_surface_profile: str = ""
    first_ejection_supervised: bool = False


class PrinterSpcReadinessRequest(PrinterStartGateRequest):
    """Request body for Specimen Making Agent printer-readiness aggregation."""

    mode: Literal["live", "test"] = "live"


class PrinterBambuSliceArtifactRequest(BaseModel):
    """Request body for creating a real Bambu sliced artifact from an STL/3MF source."""

    source_path: str = ""
    specimen_placement: SpecimenPlacement | None = None
    specimen_id: str = ""
    load_settings: str = ""
    load_filaments: str = ""
    extra_args: list[str] = Field(default_factory=list)
    timeout_sec: float | None = Field(default=None, ge=1.0, le=3600.0)


class PrinterHttpArtifactRouteRequest(BaseModel):
    """Request body for exposing a sliced Bambu artifact over a printer-reachable HTTP route."""

    artifact_path: str = ""
    material: str = ""
    public_base_url: str = ""
    subtask_name: str = ""
    plate_id: int = Field(default=1, ge=1, le=32)
    use_ams: bool = False
    ams_mapping: list[int] | None = None
    timelapse: bool = False
    bed_leveling: bool = False
    flow_cali: bool = False
    vibration_cali: bool = False
    layer_inspect: bool = False
    verify_fetch: bool = True
    fetch_timeout_sec: float = Field(default=3.0, ge=0.5, le=15.0)


class PrinterBambuPrestartCheckRequest(BaseModel):
    """Request body for the user-facing Bambu pre-start checklist."""

    source_path: str = ""
    material: str = ""
    specimen_placement: SpecimenPlacement | None = None
    artifact_path: str = ""
    specimen_id: str = ""
    run_id: str = ""
    load_settings: str = ""
    load_filaments: str = ""
    extra_args: list[str] = Field(default_factory=list)
    timeout_sec: float | None = Field(default=None, ge=1.0, le=3600.0)
    public_base_url: str = ""
    subtask_name: str = ""
    plate_id: int = Field(default=1, ge=1, le=32)
    use_ams: bool = False
    ams_mapping: list[int] | None = None
    timelapse: bool = False
    bed_leveling: bool = False
    flow_cali: bool = False
    vibration_cali: bool = False
    layer_inspect: bool = False
    verify_fetch: bool = True
    fetch_timeout_sec: float = Field(default=3.0, ge=0.5, le=15.0)
    operator_confirmed: bool = False
    guardian_approved: bool = False
    dry_run: bool = True
    door_or_front_path_clear: bool = False
    ejection_ramp_or_bin_ready: bool = False
    toolhead_cover_secured: bool = False
    release_surface_confirmed: bool = False
    release_surface_profile: str = ""
    first_ejection_supervised: bool = False
    mode: Literal["live", "test"] = "live"
