from pathlib import Path
import subprocess


SOURCE_PATH = Path("web/frontend/omx_telemetry_viewer/src/index.js")
PLANNING_PATH = Path("web/static/planning.js")


def test_viewer_initialization_is_single_flight_across_report_remounts() -> None:
    source = SOURCE_PATH.read_text(encoding="utf-8")

    assert "viewerPromise: null" in source
    assert "async function ensureViewer()" in source
    assert "runtime.viewerPromise = createViewer()" in source
    assert "const viewer = await ensureViewer();" in source
    assert "runtime.viewer = await createViewer()" not in source


def test_live_report_updates_in_place_and_preserves_telemetry_surfaces() -> None:
    source = PLANNING_PATH.read_text(encoding="utf-8")
    source += Path("agents/manipulation/frontend/live_report.js").read_text(encoding="utf-8")

    assert "function patchLiveReportNode(" in source
    assert "function updateLiveReportPanel(" in source
    assert "updateLiveReportPanel(reportHtml, reportContextKey)" in source
    assert '"live-preserve": "manipulation-pose"' in source
    assert '"live-preserve": "manipulation-policy"' in source
    assert '"live-preserve": "manipulation-motion"' in source
    assert '"live-preserve":"manipulation-completion-summary"' in source
    for name in ['metrics', 'execution', 'interlocks']:
        assert f'"live-preserve":"manipulation-{name}"' in source
    for selector in ['data-atr-runtime-execution', 'data-atr-runtime-interlocks',
                     'data-atr-runtime-completion', 'data-atr-runtime-result', 'data-atr-runtime-metrics']:
        assert selector in source
    assert "liveReportPanel.innerHTML = reportHtml" not in source


def test_runtime_view_patches_fixed_cards_and_css_donuts_in_place() -> None:
    source = SOURCE_PATH.read_text(encoding="utf-8")

    assert "runtimeView: {}" in source
    assert "function applyRuntimeView(view)" in source
    assert "function applyRuntimeExecution(execution)" in source
    assert "function applyRuntimeInterlocks(interlocks)" in source
    assert "function applyCompletionVerification(completion)" in source
    assert "function applyRunResult(result)" in source
    assert "function applyRunMetrics(metrics)" in source
    assert 'setProperty("--rate", `${rate * 100}%`)' in source
    assert "applyRuntimeView(packet.runtime_view);" in source
    assert "applyRuntimeView(payload.runtime_view);" in source


def test_terminal_grasp_artifact_hydration_does_not_rewrite_unchanged_dom_text() -> None:
    source = SOURCE_PATH.read_text(encoding="utf-8")

    assert "function setNodeTextIfChanged(node, value)" in source
    assert "if (node.textContent === text) return false;" in source
    assert "setNodeTextIfChanged(statusNode, status);" in source
    assert "setNodeTextIfChanged(reasonNode, reason);" in source
    assert "setNodeTextIfChanged(measuredNode, formatNativeValue(value.measured_gripper));" in source
    assert "setNodeTextIfChanged(targetNode, formatNativeValue(value.policy_target_gripper));" in source
    assert "setNodeTextIfChanged(gapNode, `${gap} / ${threshold}`);" in source
    assert 'setNodeTextIfChanged(overlapNode, value.transport_overlap ? "yes" : "no");' in source


def test_held_specimen_follows_gripper_with_world_yaw_only() -> None:
    source = SOURCE_PATH.read_text(encoding="utf-8")

    assert "function syncHeldSpecimenPose(viewer = runtime.viewer)" in source
    assert 'setFromQuaternion(anchorWorldQuaternion, "ZYX").z' in source
    assert "desiredWorldQuaternion.setFromAxisAngle(WORLD_UP_AXIS, yaw);" in source
    assert "viewer.environmentGroup.worldToLocal(anchorWorldPosition);" in source
    assert "syncHeldSpecimenPose();" in source


def test_grasp_visualization_uses_confirmed_outcomes_for_each_attempt() -> None:
    source = SOURCE_PATH.read_text(encoding="utf-8")
    start = source.index("function applySpecimenGraspVisualization(")
    end = source.index("function applyRecordingSpecimenPose(", start)
    script = """
const assert = require("node:assert/strict");
const GRASP_OUTCOME_STATES = ["idle", "pending", "success", "failed"];
const state = {attemptIndex: null, releasedAttemptIndex: null, held: false};
const viewer = {specimenGraspState: state};
const specimenObject = () => ({});
const events = [];
const captureSpecimenOrigin = () => events.push("origin");
const restoreSpecimenOrigin = () => { events.push("restore"); state.held = false; };
const attachSpecimenToGripper = () => { events.push("attach"); state.held = true; };
const releaseSpecimenFromGripper = () => {
  events.push("release");
  state.held = false;
  state.releasedAttemptIndex = state.attemptIndex;
};
const setGripperOutcomeGlow = value => { viewer.glow = value; };
""" + source[start:end] + """
function observe(status, attempt_index, gripper_state = "idle") {
  return applySpecimenGraspVisualization({status, attempt_index}, {gripper_state}, viewer);
}
observe("pending", 1); observe("pending", 1);
assert.deepEqual(events, ["origin"]);
assert.equal(state.poseLocked, true);
assert.equal(state.held, false);
observe("success", 1); observe("success", 1);
assert.equal(state.held, true);
assert.equal(viewer.glow, "success");
observe("success", 1, "ungrasping"); observe("success", 1);
assert.deepEqual(events, ["origin", "attach", "release"]);
assert.equal(state.held, false);
assert.equal(viewer.glow, "idle");
observe("pending", 2);
assert.equal(state.releasedAttemptIndex, null);
assert.equal(state.held, false);
observe("failed", 2);
assert.equal(viewer.glow, "failed");
observe("pending", 3);
assert.equal(state.held, false);
observe("success", 3);
assert.deepEqual(events, ["origin", "attach", "release", "origin", "restore", "origin", "attach"]);
assert.equal(state.held, true);
"""
    subprocess.run(["node", "-e", script], check=True)
