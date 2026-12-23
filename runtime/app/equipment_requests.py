"""HTTP request models for equipment operations."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.research_branch_readiness import CandidateSelection
from app.scientific_preflight import MeasurementScope
from agents.equipment.qm100t_cycle import TrialParameters as QMTrialParameters
from agents.equipment.qm100t_retry import RetryRequest as QMRetryRequest


class WindowsBridgeDiscoverRequest(BaseModel):
    """Request body for discovering Windows PyAutoGUI bridge hosts."""

    subnet: str = ""
    port: int = 8765
    token: str = ""
    timeout_sec: float | None = None
    max_hosts: int = 256


class WindowsBridgeConnectRequest(BaseModel):
    """Request body for saving a selected Windows PyAutoGUI bridge candidate."""

    candidate_alias: str = ""
    name: str = Field(default="", min_length=0)
    host: str = ""
    bridge_url: str = ""
    port: int = 8765
    token: str = ""
    token_header: str = "X-Bridge-Token"


class WindowsBridgePairRequest(BaseModel):
    """Request body for pairing a discovered bridge with its short-lived local code."""

    candidate_alias: str = Field(..., min_length=1)
    host: str = ""
    bridge_url: str = ""
    port: int = 8765
    pairing_code: str = Field(..., pattern=r"^\d{4}$")


class WindowsBridgeCandidateRequest(BaseModel):
    """Request body for selecting/deleting a saved Windows PyAutoGUI candidate."""

    candidate_alias: str = Field(..., min_length=1)


class WindowsBridgeRunProgramRequest(BaseModel):
    """Request body for setup-GUI macro execution tests."""

    program_id: str = Field(default="program1", min_length=1)
    command: str = ""
    confirm_execute: bool = False
    require_screen_assertions: bool = False
    simulate_utm_protocol: bool = False
    export_glob: str = ""
    artifact_timeout_s: float | None = None
    stable_for_sec: float | None = None
    expected_export_path: str = ""
    require_window_focus: bool = False
    manual_save_required_if_no_artifact: bool = True
    target_window: str = ""
    target_window_regex: str = ""
    locators: dict[str, object] = Field(default_factory=dict)
    sequence: list[dict[str, object]] = Field(default_factory=list)


class EquipmentProfileActionRequest(BaseModel):
    """Bounded action request for a registered common equipment profile."""

    confirm_execute: bool = False
    program_id: str = ""
    include_screenshot: bool = True
    vision_link_enabled: bool | None = None


class EquipmentPreflightRequest(EquipmentProfileActionRequest):
    measurement_scope: MeasurementScope | None = None
    candidate_selection: CandidateSelection | None = None


class EquipmentAgenticRunRequest(BaseModel):
    """Explicit operator confirmation for one server-authoritative live Skill Flow."""

    runtime_mode: Literal["live"] = "live"
    confirm_execute: bool = False
    qm100t_trial: QMTrialParameters | None = None
    flow_digest: str | None = None
    qm100t_retry: QMRetryRequest | None = None


class EquipmentProfileSettingsRequest(BaseModel):
    """Persist operator preferences for one registered equipment Profile."""

    model_config = ConfigDict(extra="forbid")
    vision_link_enabled: bool | None = None
    execution_mode: str | None = None
    computer_use: dict[str, Any] | None = None


class EquipmentProfileCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    equipment_module: str = Field(default="", pattern="^(qm100t)?$")
    manufacturer: str = Field(default="", max_length=80)
    model: str = Field(default="", max_length=80)


class EquipmentProfileApplyRequest(BaseModel):
    worker_id: str = ""
    revision: int | None = Field(default=None, strict=True, ge=0)
    confirmed: bool = Field(default=False, strict=True)


class EquipmentProfileDeleteRequest(BaseModel):
    confirmed: bool = False


class EquipmentSkillFlowSaveRequest(BaseModel):
    """Save one Profile-bound middle/low-level Equipment Skill Flow."""

    flow: dict[str, Any] = Field(default_factory=dict)
    expected_flow_digest: str | None = None


class EquipmentSkillDraftRequest(BaseModel):
    """Create one exact Skill draft from a saved operator demonstration."""

    recording: dict[str, Any]
    skill_id: str = Field(..., min_length=1, max_length=96)
    version: str = Field(default="1.0.0", min_length=5, max_length=64)
    target_profile: str = Field(..., min_length=1, max_length=96)


class EquipmentRecordingImportRequest(BaseModel):
    """Pull one saved worker recording into the Linux-owned Skill registry."""

    skill_id: str = Field(..., min_length=1, max_length=96)
    version: str = Field(default="1.0.0", min_length=5, max_length=64)
    target_profile: str = Field(..., min_length=1, max_length=96)
    bridge_id: str = Field(..., min_length=1, max_length=96)


class EquipmentSkillAnnotationRequest(BaseModel):
    """Run selected-model annotation or persist reviewed annotations."""

    annotations: dict[str, Any] = Field(default_factory=dict)
    use_model: bool = True
    teaching_session_id: str | None = None
    teaching_revision: int | None = None

    @model_validator(mode='after')
    def validate_teaching_binding(self):
        if (self.teaching_session_id is None) != (self.teaching_revision is None):
            raise ValueError('teaching session and revision must be provided together')
        if self.teaching_session_id and (not self.use_model or self.teaching_revision < 1):
            raise ValueError('teaching requires model annotation and a positive revision')
        return self


class EquipmentSkillSplitRequest(BaseModel):
    expected_workflow_sha256: str = Field(..., min_length=64, max_length=64)


class EquipmentSkillSplitConfirmRequest(BaseModel):
    confirm_create: bool = False


class EquipmentSkillDeploymentRequest(BaseModel):
    """Bind one validated Skill version to an exact bridge deployment."""

    bridge_id: str = Field(..., min_length=1, max_length=96)
    deployment_sha256: str = Field(default="", min_length=0, max_length=64)


class EquipmentSkillWorkflowUpdateRequest(BaseModel):
    """Atomically replace one exact editable Skill workflow revision."""

    expected_workflow_sha256: str = Field(..., min_length=64, max_length=64)
    workflow: dict[str, Any]


class EquipmentSkillWorkflowCheckRequest(BaseModel):
    """Check a draft workflow without persisting or compiling it."""

    workflow: dict[str, Any]


class EquipmentSkillWorkflowStepTestRequest(BaseModel):
    """Run exactly one selected workflow step against one worker."""

    bridge_id: str = Field(..., min_length=1, max_length=96)
    confirm_execute: bool = False


class EquipmentSkillEnabledRequest(BaseModel):
    """Enable or disable one exact deployed Skill version."""

    enabled: bool


class EquipmentRawCsvExportContext(BaseModel):
    """Structured identifiers used by the Windows worker to derive one Raw CSV path."""

    mode: Literal["dry_run", "test", "live"]
    session_id: str = Field(..., min_length=1, max_length=96)
    specimen_id: str = Field(..., min_length=1, max_length=96)
    loop_index: int = Field(..., ge=1, le=9999)
    repeat_index: int = Field(..., ge=1, le=9999)


class EquipmentSkillTestRequest(BaseModel):
    """Execute an exact deployed Skill version through the configured bridge."""

    runtime_mode: Literal["dry_run", "test", "live"] = "dry_run"
    confirm_execute: bool = False
    export_context: EquipmentRawCsvExportContext | None = None
    runtime_context: dict[str, str | int | float | bool] = Field(default_factory=dict)


class WindowsBridgeScreenshotRequest(BaseModel):
    """Request body for manual Windows bridge screenshot capture."""

    checkpoint: str = "manual"
    run_id: str = "locator-calibration"
    confirm_capture: bool = False


class WindowsBridgeUtmProfileRequest(BaseModel):
    """Request body for persisting UTM protocol GUI calibration into autonomous runs."""

    program_id: str = Field(default="utm_compression_start_v1", min_length=1)
    export_glob: str = "*.csv"
    artifact_timeout_s: float | None = None
    stable_for_sec: float | None = None
    robot_entry_clearance_mm: float | None = Field(default=None, gt=0, le=1000)
    expected_export_path: str = ""
    require_window_focus: bool = False
    manual_save_required_if_no_artifact: bool = True
    target_window: str = ""
    target_window_regex: str = ""
    require_screen_assertions: bool = False
    simulate_utm_protocol: bool = False
    locators: dict[str, object] = Field(default_factory=dict)
    sequence: list[dict[str, object]] = Field(default_factory=list)


class WindowsBridgeLocatorCaptureRequest(BaseModel):
    """Request body for Windows bridge image-locator calibration."""

    program_id: str = Field(default="utm_compression_start_v1", min_length=1)
    name: str = Field(default="ready_state", min_length=1)
    region: list[float] = Field(default_factory=list)
    confidence: float = 0.8
    confirm_capture: bool = False


class WindowsBridgeLivePreflightRequest(BaseModel):
    """Request body for non-actuating live UTM bridge preflight."""

    confirm_preflight: bool = False
    include_locators: bool = True
    include_screenshot: bool = False
    include_request_log: bool = True


class WindowsBridgeLiveValidationRequest(BaseModel):
    """Request body for live UTM validation report generation."""

    confirm_non_actuating: bool = False
    confirm_live_execute: bool = False
    confirm_physical_setup_safe: bool = False
    run_id: str = ""
    sequence_id: str = ""
    specimen_id: str = "specimen-live-validation"
    program_id: str = "utm_compression_start_v1"
    command: str = "Run UTM compression protocol and export CSV"
    include_screenshot: bool = False
    require_screen_assertions: bool = False
    require_window_focus: bool = False
    manual_save_required_if_no_artifact: bool = True
    export_glob: str = ""
    artifact_timeout_s: float | None = None
    stable_for_sec: float | None = None
    expected_export_path: str = ""
    target_window: str = ""
    target_window_regex: str = ""
    locators: dict[str, object] = Field(default_factory=dict)
    sequence: list[dict[str, object]] = Field(default_factory=list)
    vision_proof: dict[str, object] = Field(default_factory=dict)


class WindowsBridgeRequestLogRequest(BaseModel):
    """Request body for retrieving Windows bridge request-audit events."""

    runtime_mode: Literal["test", "live"] = "live"
    confirm_live: bool = False


class WindowsBridgeProofPackageVerifyRequest(BaseModel):
    """Request body for verifying a persisted Windows UTM proof package."""

    path: str = ""
    use_current: bool = True


class WindowsBridgeCompletionAuditRequest(BaseModel):
    """Request body for strict Improvement 05 completion audit."""

    path: str = ""
    use_current: bool = True
    latest: bool = False


class WindowsBridgeVisionProofDraftRequest(BaseModel):
    """Request body for building a non-actuating Vision proof draft."""

    run_id: str = ""
    specimen_id: str = ""
