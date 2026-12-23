/* Operator-facing evidence only. No command authority or polling here. */
(function (root) {
  "use strict";
  const terminal = new Set(["run_complete", "run_error", "run_stop", "replay_complete"]);
  function runState(snapshot) {
    const state = snapshot?.state || {};
    if (state.emergency_stop_requested) return "E-STOP";
    if (state.stage === "error") return "ERROR";
    if (state.stop_requested || state.safe_stop_requested)
      return snapshot.is_running ? "STOPPING" : "STOPPED";
    if (state.is_paused) return "PAUSED";
    if (typeof snapshot?.is_running !== "boolean") return "UNKNOWN";
    return snapshot.is_running ? "RUNNING" : "IDLE";
  }

  function canRequestResume(snapshot) {
    const state = snapshot?.state || {};
    if (state.emergency_stop_requested || state.stop_requested || state.safe_stop_requested) return false;
    if (state.is_paused) return true;
    // The compact UI payload omits recovery records. Only the controller can
    // match an inactive checkpoint, even after a completed cycle.
    return snapshot?.is_running === false && Boolean(state.run_id && state.stage && state.stage !== "idle");
  }

  function afterEvent(snapshot, event) {
    const state = event.state;
    if (!state || event.event_type === "replay_event") return snapshot;
    const type = event.event_type;
    const changed = state.run_id && state.run_id !== snapshot.state?.run_id;
    if (changed && type !== "run.created") return snapshot;
    const running = terminal.has(type) ? false
      : type === "run.created" || type === "run_resume" ? true
      : snapshot.is_running;
    return {...snapshot, is_running: running,
      state: changed ? state : {...snapshot.state, ...state}};
  }

  function actionError(response, result) {
    if (response.ok && result?.ok === true &&
        !["busy","blocked","failed","error","rejected"].includes(result.status)) return "";
    const detail = result?.detail;
    const reason = detail?.message || result?.message || (typeof detail === "string" ? detail : "")
      || result?.failure_code || detail?.code || result?.status;
    if (typeof reason === "string" && reason.trim() && !/[\r\n]|traceback|token|secret|password|api[_ -]?key/i.test(reason))
      return reason.slice(0, 200);
    return response.ok ? "Request not confirmed. Check runtime status."
      : "Request failed (HTTP " + response.status + "). Check runtime status.";
  }

  async function submit(send) {
    try {
      const response = await send();
      const result = await response.json();
      return {result, error: actionError(response, result)};
    } catch {
      return {error: "Result unconfirmed. Check runtime status before retrying."};
    }
  }

  function profileSummary(profile) {
    const names = {specimen:"printer", vision:"vision", manipulation:"robot", lab_equipment:"UTM"};
    const flow = profile?.printer_flow;
    const modes = Object.keys(names).map(key => profile?.agents?.[key]?.device_mode);
    if (modes.some(mode => !["virtual","real"].includes(mode))) return "Unknown device scope";
    const real = Object.values(names).filter((_, i) => modes[i] === "real");
    if (!real.length) return "Virtual only";
    let summary = "Real: " + real.join(", ");
    if (modes[0] === "real") {
      const print = {skip:"skipped", execute:"on"}[flow?.print_body] || "unknown";
      const eject = typeof flow?.auto_ejection === "boolean" ? (flow.auto_ejection ? "on" : "off") : "unknown";
      summary += " · print " + print + " · ejection " + eject;
    }
    return summary;
  }

  const ui = Object.freeze({runState, canRequestResume, afterEvent, actionError, submit, profileSummary});
  if (typeof module !== "undefined" && module.exports) module.exports = ui;
  else root.AX4LABOperator = ui;
})(globalThis);
