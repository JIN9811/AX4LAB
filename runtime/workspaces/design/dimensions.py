"""Descriptor-owned dimensions; an annulus is never silently cropped or scaled."""
import math
from utils.source_identity import attest_module_source
attest_module_source(__file__)

OMITTED = object()


def normalize_size(descriptor: dict, parameters: dict, supplied=OMITTED) -> list[float]:
    from .engine import _vector
    annular = descriptor.get("dimension_mode") == "annular"
    derived = ([parameters["outer_diameter_mm"]] * 2 + [parameters["width_mm"]]
               if annular else [30, 30, 30])
    size = _vector(derived if supplied is OMITTED else supplied, "specimen_size_mm", positive=True)
    if annular and any(not math.isclose(a, b, rel_tol=0, abs_tol=1e-9) for a, b in zip(size, derived)):
        raise ValueError("specimen_size_mm conflicts with annular outer diameter/width")
    return size
