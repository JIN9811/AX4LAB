"""Prepare policy settings or compile a pinned local MTC behavior tree, without starting a session."""
import json

from utils.printing_requirements import digest
from utils.workcell_prediction import current
from .saved_task import binding


def policy_plan(agent, state, spec, strategy, physical, workspace):
    data = current()
    if "policy" in data:
        try:
            inputs = {**spec, "__explicit_keys": sorted(spec.get("__explicit_keys", ()))}
            key = digest([state.mode.value, inputs, strategy, physical, workspace])
            if key in data["policy"]:
                data["report"]["motion_reused"] = True
                return data["policy"][key]
            if data.get("recording"):
                plan = agent._policy_plan(state, spec, strategy, physical, workspace)
                data["policy"][key] = plan
                return plan
        except (ValueError, TypeError):
            pass
    return agent._policy_plan(state, spec, strategy, physical, workspace)


def prepare_motion(state, ctx):
    task = binding(state.current_experiment_spec)
    if task is not None:
        from device_bridges.lerobot.saved_runs import Binding, _pickup_key, _pickup_xml, task_model
        from device_bridges.lerobot.providers.rebot.runtime.console.rebot_tasks.cli import DATA
        target = Binding.model_validate(task)
        source = DATA / "tasks" / (task_model().valid_id(target.task_id) + ".json")
        if not source.is_file():
            return "requires_console"
        doc = json.loads(source.read_text())
        key = _pickup_key(target, doc)
        current()["pickup"] = (key, _pickup_xml(target, doc))
        return "mtc_behavior_tree"

    from agents.manipulation.agent import ManipulationAgent
    agent = ManipulationAgent()
    paths = getattr(ctx, "paths", None)
    spec = agent._spec(state, paths=paths)
    strategy = agent._strategy(state, paths=paths)
    current()["policy"] = {}
    workspace = state.run_metadata.get("source") == "lerobot_gui_manipulation_bridge"
    policy_plan(agent, state, spec, strategy, False, workspace)
    if strategy == "fixed_kinematic":
        # A later printer receipt can resolve the default to a learned policy.
        policy_plan(agent, state, spec, "pi05_lerobot_policy", False, workspace)
    return "rollout_policy"
