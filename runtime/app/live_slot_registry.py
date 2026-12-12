"""Installed presentation capabilities. A descriptor cannot grant device access."""

RENDERERS = {
    "design": {"design_space", "candidate_comparison"},
    "bo": {"posterior", "initial_design"},
    "specimen": {"print_monitor", "printer_status", "print_connection"},
    "manipulation": {"robot_pose", "tracking"},
    "vision": {"observation", "active_cam", "verification"},
    "equipment": {"execution_evidence"},
    "analysis": {"measured_response"},
    "knowledge": {"learned_patterns"},
}
INPUTS = {
    "design": {"design.coordinates", "design.candidates"},
    "bo": {"bo.coordinates", "bo.observations"},
    "specimen": {"specimen.job"},
    "manipulation": {"manipulation.joints", "manipulation.targets"},
    "vision": {"vision.frame", "vision.verification"},
    "equipment": {"equipment.execution"},
    "analysis": {"analysis.force", "analysis.displacement"},
    "knowledge": {"knowledge.patterns"},
}
ATTENTION = {
    "design": {("handoff", "report")},
    "bo": {("handoff", "report")},
    "specimen": {("print_started", "printer_video")},
    "manipulation": {("inference_started", "report")},
    "vision": {("active_cam", "active_cam"), ("placement_home", "verification_1"), ("replay_complete", "verification_2")},
    "equipment": {("handoff", "report")},
    "analysis": {("handoff", "report")},
    "knowledge": {("handoff", "report")},
}
ACTIONS = {"open_artifacts", "open_timeline"}
SUBSCRIPTIONS = {
    "specimen": {"printer.monitor"},
    "vision": {"vision.camera"},
    "manipulation": {"robot.telemetry"},
}
FACTS = {
    "design.enabled": ("immutable", bool),
    "printer.physical": ("immutable", bool),
    "printer.available": ("dynamic", bool),
    "vision.available": ("dynamic", bool),
    "motion.available": ("dynamic", bool),
    "motion.policy": ("immutable", bool),
}
