"""Report a numerical study proposal without granting device execution authority."""
from agents.base_agent import AgentResult
from experiments.multi_fidelity_strategy import STRATEGY, is_sea_study
from orchestrator.state import Mode


def propose_study(state, ctx, settings, active_binding):
    if is_sea_study(settings.get("multi_fidelity_study")):
        return AgentResult(success=False, summary="Use the offline BO Workspace benchmark for a referenced SEA proposal",
                           data={"bo_result": {"ok": False, "failure_code": "SEA_STUDY_HOLD"}})
    if state.mode == Mode.LIVE or active_binding or settings.get("objective"):
        return AgentResult(success=False, summary="A standalone synthetic strength study is required",
                           data={"bo_result": {"ok": False, "failure_code": "MF_STUDY_SCOPE_MISMATCH"}})
    result = ctx.tools.call("experiment.benchmark", {
        "strategies": [STRATEGY], "bo_backend": settings.get("bo_backend", "botorch"),
        "multi_fidelity_study": settings.get("multi_fidelity_study")})
    trace = result.get("strategies", {}).get(STRATEGY)
    if not trace:
        return AgentResult(success=False, summary="Multi-fidelity proposal blocked",
                           data={"bo_result": {"ok": False, **result.get("failure", {})}})
    return AgentResult(success=True, summary="Synthetic UTM target recommendation ready",
                       data={"bo_result": {"ok": True, "strategy": STRATEGY, "decision": trace}})
