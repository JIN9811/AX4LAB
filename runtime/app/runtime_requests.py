"""HTTP request models for runtime operations."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from fastapi import HTTPException
from app.chat_attachment import AttachmentInput
from app.reviewed_run import ReviewedPlanRequest
from app import experiment_library

PRIMARY_RUNTIME_GRAPH_ID = "atr_closed_loop"


class IdeRevisionRequest(BaseModel):
    """Optional for legacy clients; IDE actions carry the entire reviewed baseline."""
    expected_graph_digest: str | None = None
    expected_module_digests: dict[str, str] | None = None


class StartRunRequest(IdeRevisionRequest):
    """Request body for run start endpoint."""

    # A caller-supplied approval or review scope must never be silently discarded.
    model_config = {"extra": "forbid"}

    reviewed_plan: ReviewedPlanRequest | None = None
    experiment: experiment_library.Reference | None = None

    mode: Literal["live", "test", "replay", "fault-injection"] = "test"
    goal: str | None = None
    backend: Literal["openai", "vllm"] | None = None
    fault: str = Field(default="none", description="Fault name for fault-injection mode")
    fault_stage: str = Field(default="", description="Stage where fault is injected")


class TestModeExecutionProfileSaveRequest(BaseModel):
    """Revision-bounded replacement of one complete execution profile."""

    model_config = {"extra": "forbid"}

    expected_revision: int = Field(..., ge=0)
    profile: dict[str, Any]
    total_cycles: int | None = Field(default=None, ge=1, strict=True)


class TestModeExecutionProfileResetRequest(BaseModel):
    """Revision-bounded reset of one profile or all profiles."""

    model_config = {"extra": "forbid"}

    expected_revision: int = Field(..., ge=0)
    profile_id: Literal["virtual_bridge", "installed_printer", "physical_print"] | None = None


class OperatorTeleopHandoffConfirmRequest(BaseModel):
    """Cycle-bound operator confirmation after a matching teleop stop."""

    model_config = {"extra": "forbid"}

    handoff_token: str = Field(..., min_length=20, max_length=256)
    teleop_session_id: str = Field(..., min_length=1, max_length=256)
    confirmed_by: str = Field(default="local_operator", min_length=1, max_length=120)


class CampaignReviewAction(BaseModel):
    model_config = {"extra": "forbid"}
    action: Literal["confirm", "cancel"]
    review_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class PlanningMessageRequest(BaseModel):
    """Request body for planning-workspace orchestrator messages."""

    experiment: experiment_library.Reference | None = None

    route_revision: str | None = Field(default=None, min_length=1, max_length=128)
    message: str = Field(..., min_length=1)
    attachment: AttachmentInput | None = None
    goal: str | None = None
    backend: Literal["openai", "vllm"] | None = None
    constraints: dict[str, object] = Field(default_factory=dict)
    session_id: str | None = None
    setup_context: dict | None = None
    expected_pending_id: str | None = Field(default=None, min_length=1, max_length=256)
    campaign_review_action: CampaignReviewAction | None = None


class PlanningSetupActionRequest(BaseModel):
    """Confirmation/discard is next-run scoped and never starts execution."""
    model_config = {"extra": "forbid"}
    action: Literal["confirm", "discard"]
    proposal_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=1, strict=True)
    request_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    target: Literal["next_run"]


class ReviewedSetupProposalRequest(BaseModel):
    model_config = {"extra": "forbid"}
    action: Literal["propose_reviewed"]
    session_id: str = Field(min_length=1, max_length=192)
    review_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class PlanningBootstrapRequest(BaseModel):
    """Request body for starting the Live GUI orchestrator before user input."""

    experiment: experiment_library.Reference | None = None

    goal: str | None = None
    backend: Literal["openai", "vllm"] | None = None
    constraints: dict[str, object] = Field(default_factory=dict)
    session_id: str | None = None


class KnowledgeRelationDecisionRequest(BaseModel):
    proposal_version: int = Field(..., ge=1)
    graph_context_hash: str = Field(..., min_length=1, max_length=128)
    operator: str = Field(default="local-operator", min_length=1, max_length=120)
    rationale: str = Field(default="", max_length=2000)


class KnowledgeRelationRevisionRequest(KnowledgeRelationDecisionRequest):
    target_id: str = Field(..., min_length=1, max_length=512)
    relation_type: str = Field(..., min_length=1, max_length=80)


class KnowledgeGraphEditRequest(BaseModel):
    graph_revision: str = Field(..., min_length=1, max_length=256)
    operator: str = Field(default="local-operator", min_length=1, max_length=120)
    draft_id: str = Field(default="", max_length=256)
    changes: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


class VisionSpecimenPlacementRetryRequest(BaseModel):
    """Operator retry for one run-scoped Vision specimen checkpoint."""

    checkpoint: Literal["active_cam_ejection", "utm_post_place", "existing_specimen"]
    placement_id: str = Field(default="", max_length=32)
    specimen_placed: bool = Field(default=False, strict=True)
    hands_clear: bool = Field(default=False, strict=True)


class BackendSwitchRequest(BaseModel):
    """Request body for one-click inference backend switching."""

    backend: Literal["openai", "vllm"]


class RuntimeGraphSaveRequest(IdeRevisionRequest):
    """Request body for saving a validated Runtime IDE graph config."""

    graph: dict[str, object] = Field(default_factory=dict)
    reason: str = "runtime_ide_save"
    author: str = "operator"
    activate: bool = True


class RuntimeGraphSaveVersionRequest(BaseModel):
    """Compatibility request body for package graph save-version calls."""

    graph: dict[str, object] = Field(default_factory=dict)
    reason: str = "package_save_version"
    author: str = "operator"
    activate: bool = False


class RuntimeGraphYamlImportRequest(BaseModel):
    """Request body for importing a graph YAML draft into the Runtime IDE."""

    yaml_text: str = Field(..., min_length=1)


class RuntimeModuleSaveRequest(BaseModel):
    """IDE sends the edit baseline. Legacy callers may omit it for unconditional saves."""

    expected_module_digest: str | None = None
    owner_plan_only: bool = False
    module: dict[str, object] = Field(default_factory=dict)
    reason: str = "runtime_module_save"
    author: str = "operator"
    activate: bool = True


class RuntimeModuleCreateRequest(BaseModel):
    """Request body for creating a cataloged Runtime IDE module."""

    module_id: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    category: str = ""
    handler: str = "runtime.step_complete"
    llm_role: str = ""
    tools: list[str] = Field(default_factory=list)
    source_filename: str = ""
    source_text: str = ""
    notes: str = ""
    transform_with_llm: bool = True
    transform_model: str = ""


class RuntimeModuleTemplateRequest(BaseModel):
    """Request body for creating an inactive draft module template."""

    module_id: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    category: str = "custom"
    notes: str = ""
    author: str = "runtime_ide"


class RuntimeModuleUiSaveRequest(BaseModel):
    """Request body for saving a module-local ui.yaml descriptor."""

    ui: dict[str, object] = Field(default_factory=dict)
    reason: str = "runtime_module_ui_save"
    author: str = "operator"


class RuntimeBridgeActionSaveRequest(BaseModel):
    """Request body for saving graph-backed bridge action descriptor metadata."""

    action: dict[str, object] = Field(default_factory=dict)
    reason: str = "runtime_bridge_action_save"
    author: str = "operator"
    graph_id: str = PRIMARY_RUNTIME_GRAPH_ID


class RuntimeGraphDryRunRequest(IdeRevisionRequest):
    """Request body for graph dry-run simulation options."""

    start_stage: str = "idle"
    max_steps: int = 24
    graph: dict[str, object] = Field(default_factory=dict)


class RuntimeModelRequest(BaseModel):
    """Request body for managed vLLM model load/unload controls."""

    endpoint_id: str | None = Field(default=None, pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')
    model: str | None = Field(default=None, min_length=1)

    def reference(self) -> str:
        if bool(self.endpoint_id) == bool(self.model):
            raise HTTPException(400, 'Specify one endpoint_id.')
        return f'endpoint:{self.endpoint_id}' if self.endpoint_id else str(self.model)


class LLMConnectionRequest(BaseModel):
    model_config = {"extra": "forbid"}
    provider: Literal['openai', 'vllm']
    connection: dict[str, Any]
    role: Literal['orchestrator', 'worker'] = 'worker'


class RuntimeApiKeyRequest(BaseModel):
    """Request body for local API key storage controls."""

    api_key: str = Field(..., min_length=1)
    enabled: bool = True
    expected_base_url: str | None = None


class LocalModelsRequest(BaseModel):
    base_url: str = Field(min_length=1, max_length=2048)
    access_token: str | None = Field(default=None, max_length=4096)
    models: list[str] = Field(default_factory=list, max_length=128)


class RuntimeApprovalCreateRequest(BaseModel):
    """Request body for creating a runtime human-approval request event."""

    title: str = Field(default="Human approval required", min_length=1)
    reason: str = ""
    stage: str = ""
    safety_class: str = "operator_review"
    requester: str = "runtime_ide"
    payload: dict[str, object] = Field(default_factory=dict)


class RuntimeApprovalResolveRequest(BaseModel):
    """Request body for resolving a runtime human-approval request."""

    decision: Literal["approved", "rejected", "cancelled"] = "approved"
    note: str = ""
    operator: str = "operator"


class RuntimeAgentMessageRequest(BaseModel):
    """Compatibility request body for context-aware agent messages."""

    message: str = Field(..., min_length=1)
    goal: str | None = None
    backend: Literal["openai", "vllm"] | None = None
    mode: Literal["ask", "command", "approval", "edit_report"] = "ask"
    constraints: dict[str, object] = Field(default_factory=dict)
    session_id: str | None = None


class RuntimeOperatorEventRequest(BaseModel):
    """Request body for recording an operator UI action into the runtime event stream."""

    event_type: str = Field(default="operator.event", min_length=1, max_length=160)
    message: str = ""
    action: str = ""
    agent_id: str = ""
    node_id: str = ""
    trace_id: str = ""
    event_key: str = ""
    level: Literal["INFO", "WARNING", "ERROR"] = "INFO"
    payload: dict[str, object] = Field(default_factory=dict)


class GuardianIncidentNoteRequest(BaseModel):
    """Request body for attaching an operator note to a Guardian incident."""

    note: str = Field(..., min_length=1, max_length=4000)
    operator: str = "operator"
    source: str = "live_gui"
