"""Use explicit Workcell camera consent through the ordinary module approval resolver."""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from orchestrator.cycle_progress import planned_cycles
from orchestrator.state import Mode, Stage
from utils.vision_cycle_runtime import APPROVAL_REASON, current_request, plan_cycle_vision_runtime


@dataclass
class CameraReview:
    state: object
    run_id: str
    experiment_id: str
    boundary: str
    revision: str
    target: str
    cycles: int
    used: set[int] = field(default_factory=set)


def choice(owner):
    """Describe the currently configured camera without starting it."""
    request = plan_cycle_vision_runtime(owner._state, owner._deps.agent_context, 1)
    if request:
        return {key: request[key] for key in ("operation", "target_digest")}


def defer(peer, request):
    """A speculative printer lane has no permission to restart a shared camera."""
    permit = getattr(peer, "_workcell_camera", None)
    if (not permit or permit.state is peer._state or permit.run_id != peer._state.run_id
            or permit.experiment_id != peer._state.experiment_id or permit.target != request["target_digest"]
            or request["cycle"] in permit.used):
        raise ValueError("Return camera preparation to the foreground controller.")
    peer._queued_camera = request


async def prepare_queued(owner, request):
    """Resolve the original camera gate in the foreground before pickup."""
    from orchestrator.state import AgentRuntimeStatus
    from utils.vision_cycle_runtime import REQUEST, VisionPreparationHold, prepare_cycle_vision_runtime

    state = owner._state
    ctx = owner._deps.agent_context
    cycle = state.loop_count + 1
    if request != plan_cycle_vision_runtime(state, ctx, cycle):
        raise VisionPreparationHold("The queued UTM camera target changed.")
    previous = state.stage
    state.stage = Stage.DESIGN
    state.run_metadata[REQUEST] = request
    loop = owner._new_execution_run_loop(interval_seconds=0, on_event=owner._broadcast_event)
    ready = await loop._module_approval_ready(
        stage=Stage.DESIGN, agent_name=loop._agent_name_for_stage(Stage.DESIGN),
        module_runtime=loop._module_runtime_payload(Stage.DESIGN), status=AgentRuntimeStatus(),
    )
    if not ready and not await apply(owner, loop):
        raise VisionPreparationHold("Review the queued UTM camera before pickup.")
    await prepare_cycle_vision_runtime(state, ctx, cycle, run_dir=loop._run_dir(),
                                       authorize=loop._vision_preparation_approval)
    state.stage = previous


def bind(owner, boundary, revision, inputs):
    state = owner._state
    review = inputs.pop("vision_review")
    if (
        state.mode != Mode.LIVE
        or review.get("operation") != "utm_vision.restart.v1"
        or not review.get("target_digest")
        or not revision
    ):
        raise ValueError("Review the UTM camera target for this run.")
    # Deliberately absent from transcripts, queue snapshots and recovered controllers.
    owner._workcell_camera = CameraReview(
        state,
        state.run_id,
        state.experiment_id,
        boundary["key"],
        revision,
        review["target_digest"],
        inputs["schedule"]["limit"],
    )


async def apply(owner, loop):
    permit = getattr(owner, "_workcell_camera", None)
    if not permit:
        return False
    s = owner._state
    m = s.run_metadata
    request = current_request(s)
    boundary = m.get("orchestrator_planning_boundary") or {}
    if (
        s is not loop._state
        or s is not permit.state
        or s.mode != Mode.LIVE
        or s.stage != Stage.DESIGN
        or not s.is_paused
        or s.run_id != permit.run_id
        or s.experiment_id != permit.experiment_id
        or boundary.get("key") != permit.boundary
        or not boundary.get("workcell_review_required")
        or s.stop_requested
        or s.safe_stop_requested
        or s.emergency_stop_requested
        or m.get("active_safety_sources")
        or owner._active_safety_sources()
        or planned_cycles(s) != permit.cycles
        or not request
    ):
        return False
    cycle = request.get("cycle")
    if (
        type(cycle) is not int
        or not 1 <= cycle <= permit.cycles
        or cycle in permit.used
        or cycle != s.loop_count + 1
        or request
        != dict(
            operation="utm_vision.restart.v1",
            run_id=permit.run_id,
            target_digest=permit.target,
            loop=s.loop_count,
            cycle=cycle,
        )
    ):
        return False
    block = m.get("approval_blocked_stage") or {}
    approvals = m.get("runtime_approvals") or {}
    gate = approvals.get(block.get("gate_key")) or {}
    binding = gate.get("binding") or {}
    if (
        gate.get("source") != "module_gate"
        or gate.get("status") != "pending"
        or gate.get("approval_id") != block.get("approval_id")
        or not gate.get("approval_id")
        or gate.get("stage") != "design"
        or gate.get("agent") != "design_agent"
        or gate.get("reason") != APPROVAL_REASON
        or "generated_adapter" in binding
        or (gate.get("safety") or {}).get("requires_human_approval") is not False
        or any(v is not gate and v.get("status") == "pending" for v in approvals.values())
        or binding.get("vision_preparation") != request
        or binding != loop.approval_binding(Stage.DESIGN)
        or not loop.vision_preparation_is_current(request)
    ):
        return False
    fields = dict(
        approval_id=gate["approval_id"],
        decision="approved",
        operator="workcell_review",
        note=f"UTM camera only · reviewed setup {permit.revision} · cycle {cycle}/{permit.cycles}",
    )
    resolved = owner.apply_runtime_approval_resolution(**fields)
    if not resolved.get("matched"):
        return False
    permit.used.add(cycle)
    await owner.emit_runtime_event(
        event_type="approval.resolved",
        message="Applied operator's UTM camera review",
        run_id=s.run_id,
        level="INFO",
        payload=dict(
            fields,
            status="resolved",
            runtime_gate=resolved,
            resolved_at=datetime.now(timezone.utc).isoformat(),
        ),
    )
    return owner._state is s and not s.is_paused and gate.get("status") == "approved"
