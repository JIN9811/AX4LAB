"""Build the request shared by the setup GUI and offline rehearsal."""


def program_payload(req, run_id, specimen_id, *, recording_only=False):
    payload: dict[str, object] = {
        "runtime_mode": "test" if recording_only else "live",
        "force_live_bridge": not recording_only,
        "confirm_setup_gui_execute": not recording_only,
        "sequence_id": f"setup-{req.program_id}",
        "run_id": run_id,
        "specimen_id": specimen_id,
        "program_id": req.program_id,
        "command": req.command or f"{req.program_id} 실행",
        "require_screen_assertions": req.require_screen_assertions,
        "simulate_utm_protocol": recording_only or req.simulate_utm_protocol,
    }
    if req.export_glob.strip():
        payload["export_glob"] = req.export_glob.strip()
    if req.artifact_timeout_s is not None:
        payload["artifact_timeout_s"] = req.artifact_timeout_s
    if req.stable_for_sec is not None:
        payload["stable_for_sec"] = req.stable_for_sec
    if req.expected_export_path.strip():
        payload["expected_export_path"] = req.expected_export_path.strip()
    if req.target_window.strip():
        payload["target_window"] = req.target_window.strip()
    if req.target_window_regex.strip():
        payload["target_window_regex"] = req.target_window_regex.strip()
    payload["require_window_focus"] = req.require_window_focus
    payload["manual_save_required_if_no_artifact"] = req.manual_save_required_if_no_artifact
    if req.locators:
        payload["locators"] = req.locators
    if req.sequence:
        payload["sequence"] = req.sequence
    return payload
