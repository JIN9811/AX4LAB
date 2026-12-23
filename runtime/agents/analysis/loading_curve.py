"""Analysis loading-curve clipping and trapezoidal work in N mm (mJ)."""
from itertools import pairwise


def travel_direction(points: list[dict[str, float]], eps: float = 1e-9) -> int:
    """Keep acquisition order. A reversal is not a single compression branch."""
    direction = 0
    for left, right in pairwise(points):
        step = right["displacement_mm"] - left["displacement_mm"]
        if abs(step) <= eps:
            continue
        sign = 1 if step > 0 else -1
        if direction and direction != sign:
            return 0
        direction = sign
    return direction


def integrate_loading_work_mj(points: list[dict[str, float]]) -> float:
    energy = 0.0
    for left, right in pairwise(points):
        dx = max(0.0, right["displacement_mm"] - left["displacement_mm"])
        energy += 0.5 * (left["force_N"] + right["force_N"]) * dx
    return max(0.0, energy)


def curve_through_displacement(
    points: list[dict[str, float]],
    limit_mm: float,
    *, endpoint_tolerance_mm: float = 1e-9,
) -> tuple[list[dict[str, float]], bool]:
    """Clip a monotonic curve at a measured boundary, interpolating but never extrapolating."""
    if not points or limit_mm < 0.0:
        return [], False
    ordered = points
    eps = endpoint_tolerance_mm
    if float(ordered[-1]["displacement_mm"]) + eps < limit_mm:
        return [], False
    clipped = [dict(point) for point in ordered if float(point["displacement_mm"]) <= limit_mm + eps]
    if clipped and abs(float(clipped[-1]["displacement_mm"]) - limit_mm) <= eps:
        clipped[-1]["displacement_mm"] = float(limit_mm)
        return clipped, True
    for left, right in pairwise(ordered):
        left_x = float(left["displacement_mm"])
        right_x = float(right["displacement_mm"])
        if left_x < limit_mm < right_x and right_x - left_x > eps:
            ratio = (limit_mm - left_x) / (right_x - left_x)
            boundary = {
                "displacement_mm": float(limit_mm),
                "force_N": float(left["force_N"]) + ratio * (float(right["force_N"]) - float(left["force_N"])),
            }
            if left.get("time_s") is not None and right.get("time_s") is not None:
                boundary["time_s"] = float(left["time_s"]) + ratio * (float(right["time_s"]) - float(left["time_s"]))
            clipped.append(boundary)
            return clipped, True
    return [], False
