"""Optional local implicit junction rounding; not a circular CAD fillet radius."""
import math
import numpy as np

from utils.source_identity import attest_module_source

attest_module_source(__file__)


def join_fields(first, second, width=0.):
    """Smooth union in mm-scaled field units; zero preserves the legacy union.

    The maximum field offset is width / 4. For non-distance input fields this
    is not a bound on surface displacement or a physical circular fillet size.
    Callers retain their outer envelope intersection after joining.
    """
    if not math.isfinite(width) or width < 0:
        raise ValueError('Joint blend width must be finite and nonnegative')
    base = np.minimum(first, second)
    if width == 0:
        return base
    overlap = np.maximum(width - np.abs(first - second), 0.) / width
    return base - overlap * overlap * width / 4
