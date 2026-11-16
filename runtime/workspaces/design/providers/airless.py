"""Independent annular spoke families, in millimetres and degrees."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)


def preflight(request: dict) -> None:
    p = request["parameters"]
    inner, outer = p["inner_diameter_mm"] / 2, p["outer_diameter_mm"] / 2
    a = inner + (p["inner_ring_thickness_mm"] if p["inner_ring"] else 0)
    b = outer - (p["outer_ring_thickness_mm"] if p["outer_ring"] else 0)
    thickness = p.get("spoke_thickness_mm", p.get("strut_diameter_mm"))
    if b - a <= thickness:
        raise ValueError("Diameters/rings leave insufficient radial spoke gap")
    spacing = max(request["specimen_size_mm"]) / (request["resolution"] - 1)
    samples = 4 if request["geometry_id"] == "airless_crossed" else 3
    features = [thickness] + [p[k + "_ring_thickness_mm"] for k in ("inner", "outer") if p[k + "_ring"]]
    if min(features) < samples * spacing:
        raise ValueError(f"Resolution requires {samples} samples across the minimum feature; increase resolution or thickness")
