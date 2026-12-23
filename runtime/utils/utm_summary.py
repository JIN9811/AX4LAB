"""Window qualification for UI summaries. The Analysis owner retains all raw measurements."""


def windowed_metrics(values):
    shown = dict(values) if isinstance(values, dict) else {}
    # Analysis may keep a partial peak when acquisition finishes early.
    # The public "through X mm" field must not silently inherit it.
    if shown.get("peak_force_limit_reached") is False:
        for name in ("peak_force_N", "displacement_at_peak_mm", "compressive_strength_MPa"):
            shown.pop(name, None)
    if shown.get("energy_absorption_limit_reached") is False:
        for name in (
            "energy_absorption_50pct_mJ",
            "specific_energy_absorption_J_per_g",
            "energy_density_50pct_MJ_per_m3",
        ):
            shown.pop(name, None)
    if shown.get("energy_density_limit_reached") is False:
        shown.pop("energy_density_50pct_MJ_per_m3", None)
    return shown


def measurement_lines(metrics, quality):
    """Report both intervals without printing internal checks or unmeasured values."""
    from math import isfinite

    m = windowed_metrics(metrics)

    def valid(n):
        return type(n) in (float, int) and abs(n) < 1e30 and isfinite(n)

    def number(n):
        if abs(n) < 1:
            return format(n, ".6g")
        return f"{n:,.2f}".rstrip("0").rstrip(".")

    def span(key):
        mm = m.get(key)
        return f"0–{number(mm)} mm" if valid(mm) and mm > 0 else "기록 구간"

    lines = []
    peak = span("peak_force_limit_mm")
    energy = span("energy_absorption_limit_mm")
    if m.get("peak_force_limit_reached") is False:
        lines.append(f"{peak} 최대 하중 · 목표 변위 미도달")
    if m.get("energy_absorption_limit_reached") is False:
        lines.append(f"{energy} 흡수에너지 · 목표 변위 미도달")
    for label, key, unit in (
        (f"{peak} 최대 하중", "peak_force_N", "N"),
        ("전체 최대 하중", "full_curve_peak_force_N", "N"),
        (f"{energy} 흡수에너지 · 초기 하중 보정", "energy_absorption_50pct_mJ", "mJ"),
        (f"{energy} 질량당 흡수에너지", "specific_energy_absorption_J_per_g", "J/g"),
        ("전체 구간 일 · 원본 하중", "energy_absorption_mJ", "mJ"),
    ):
        if valid(m.get(key)):
            lines.append(f"{label} {number(m[key])} {unit}")
    if isinstance(quality, dict):
        if quality.get("ok_for_metrics") is True:
            lines.append("측정 품질 검사 통과")
        elif quality.get("ok_for_metrics") is False:
            lines.append("측정 품질 확인 필요")
    return "".join(f"- {line}\n" for line in lines)
