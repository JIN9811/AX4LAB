"""Report only the platen visible to the UTM camera. Do not decide whether a test can start."""

from utils.utm_area_score import attach, measurement, segmentation


def project(capture, ready, zones, detections, events, signals, artifact):
    for name in list(zones):
        if name != "utm_platen":
            zones[name] = {"state": "unknown", "observed": False}
    # Upstream failures and user-provided events must remain visible.
    if not isinstance(capture.get("events"), list):
        events[:] = [e for e in events if e.get("blocking")]
        if capture.get("ok") and capture.get("detected") is True:
            events.append(
                dict(
                    event_type="specimen_on_utm_platen",
                    status="observed",
                    evidence_frame_id=capture.get("frame_id"),
                    blocking=False,
                )
            )
    if not isinstance(capture.get("detections"), list):
        if not capture.get("detected"):
            detections.clear()
        for row in detections:
            row["zone"] = "utm_platen"
    # A platen view does not observe the robot workspace. Retain negative or
    # blocked reports, without creating a positive clearance from frame availability.
    signals[:] = [
        s for s in signals if not (s["signal"] == "robot_workspace_clear" and s["value"] is True)
    ]
    for row in signals:
        if (
            row["signal"] == "anomaly_detected"
            and row["status"] == "clear"
            and row["value"] is False
        ):
            # This legacy constant represented the positive event, not the confidence of a clear view.
            row.pop("confidence", None)
    area = measurement(capture) if ready and artifact.get("status") == "stored" else None
    if area:
        capture["confidence_basis"] = "scaled_frame_area"
        for item in (artifact, capture.get("utm_completion_run_artifact"), zones["utm_platen"]):
            attach(item, area)
        if not isinstance(capture.get("detections"), list):
            for row in detections:
                attach(row, area)
        signals[:] = [s for s in signals if s["signal"] != "data_quality_low"]
        for row in signals:
            if row["signal"] in {
                "specimen_on_utm_platen",
                "fixture_alignment_ok",
                "vision_manipulation_completion",
            }:
                attach(row, area)
    return area


def describe(report, pose, capture, area):
    if not capture.get("specimen_pose"):
        pose["pose_measured"] = False
        attach(pose, area)
    if segmentation(capture):
        report["model_backend"].update(
            mode="color_segmentation",
            degraded_to="none",
            dino_model_id="",
            pose_backend="pixel_region",
        )
    report["cross_agent_contract"].pop("manipulation_precondition", None)


def describe_agent(snapshot, area):
    attach(snapshot.get("handoff_recommendations"), area)
    unused = snapshot.get("active_cam_ejection_check") or {}
    if unused.get("status") == "not_configured" and not unused.get("camera_key"):
        unused.pop("confidence", None)
