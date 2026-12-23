"""The red-region detector emits a scaled area in its historical confidence slot.

Only attribute a value to pixel coverage if it can be reproduced. This is
presentation metadata. It cannot establish presence or equipment readiness.
"""

DETECTOR = "high_chroma_red_hsv_largest_component"
SCHEMA = "vision_utm_specimen_presence.v1"
BASIS = "scaled_frame_area"


def segmentation(capture):
    return (
        isinstance(capture, dict)
        and capture.get("schema") == SCHEMA
        and capture.get("detector") == DETECTOR
    )


def _ratio(width, height, area):
    if (
        type(width) is not int
        or type(height) is not int
        or not (0 < width <= 65536 and 0 < height <= 65536)
        or type(area) not in (float, int)
        or not 0 < area <= width * height
    ):
        return None
    return round(min(0.99, max(0.05, area / (width * height) * 6.0)), 4)


def measurement(capture):
    """Only confirmed, bounded, whole-frame pixel counts with intact placement evidence."""
    if (
        not segmentation(capture)
        or capture.get("purpose") != "utm_placement_verification"
        or capture.get("tool") != "vision.utm_specimen_presence.capture"
        or capture.get("confidence_basis", BASIS) != BASIS
        or capture.get("status") != "confirmed"
        or capture.get("ok") is not True
        or capture.get("detected") is not True
        or capture.get("specimen_pose")
        or any(
            capture.get(k)
            for k in (
                "failure_code",
                "error",
                "capture_skipped",
                "anomaly",
                "occlusion",
                "human_or_obstacle_detected",
                "data_quality_low",
                "low_confidence",
            )
        )
    ):
        return None
    try:
        w, h, area = capture["width"], capture["height"], capture["contour_area_px"]
        score = _ratio(w, h, area)
        if (
            score is None
            or score != capture["confidence"]
            or capture.get("pose_confidence", score) != score
            or type(capture.get("min_area_px", 300.0)) not in (int, float)
            or not (0 < capture.get("min_area_px", 300.0) <= area)
        ):
            return None
        left, top, right, bottom = capture["roi_xyxy"]
        x0, y0, x1, y1 = capture["bbox_xyxy"]
        cx, cy = capture["center_px"]
        if (
            not all(type(n) is int for n in (left, top, right, bottom, x0, y0, x1, y1, cx, cy))
            or not 0 <= left <= x0 <= cx < x1 <= right <= w
            or not 0 <= top <= y0 <= cy < y1 <= bottom <= h
            or not 0 < area <= (x1 - x0) * (y1 - y0)
        ):
            return None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return {"width": w, "height": h, "pixels": area}


def attach(record, area):
    """Keep the legacy field and independently checkable units for derived records."""
    if not isinstance(area, dict) or not isinstance(record, dict):
        return
    value = _ratio(area.get("width"), area.get("height"), area.get("pixels"))
    if value is not None and record.get("confidence") in (value, round(value, 3)):
        record.update(confidence_basis=BASIS, frame_area=area)


def coverage(record):
    if is_area_projection(record):
        area = record.get("frame_area") or measurement(record)
        if area:
            return f"{100 * area['pixels'] / (area['width'] * area['height']):.2f}% of frame"
    return ""


def is_area_projection(record):
    if not isinstance(record, dict) or record.get("confidence_basis") != BASIS:
        return False
    if record.get("schema") == SCHEMA:
        return measurement(record) is not None
    data = record.get("frame_area")
    if not isinstance(data, dict):
        return False
    v = _ratio(data.get("width"), data.get("height"), data.get("pixels"))
    if v is None or record.get("confidence") not in (v, round(v, 3)):
        return False
    if record.get("schema") == "vision_signal_item.v1":
        return (
            record.get("zone_id") == "utm_platen"
            and record.get("value") is True
            and record.get("signal") in ("specimen_on_utm_platen", "fixture_alignment_ok")
        )
    return (
        record.get("schema")
        in ("utm_completion_run_artifact.v1", "vision_manipulation_completion.v1")
        or record.get("zone_id") == "utm_platen"
        or record.get("zone") == "utm_platen"
        or record.get("event_type") == "specimen_on_utm_platen"
        or record.get("state") == "loaded_and_aligned"
        or record.get("source") == "capture_fields"
        and record.get("pose_measured") is False
    )
