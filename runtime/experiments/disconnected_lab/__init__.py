"""Measurement contracts shared with the optional device-disconnected verification kit."""
import os
from importlib.util import find_spec


def verification_kit_enabled():
    if os.environ.get("AX4LAB_DISCONNECTED_LAB") != "1" or find_spec("app.disconnected_lab") is None:
        return False
    from tools.repository_layout.sandbox import require_boundary
    try:
        require_boundary()
    except (OSError, RuntimeError, ValueError):
        return False
    return True


def require_disconnected_review():
    """Read-only owner inspection needs isolation, not the optional laboratory API."""
    from tools.repository_layout.sandbox import require_boundary
    if os.environ.get("AX4LAB_DISCONNECTED_LAB") != "1":
        raise ValueError("Measurement review requires a disconnected workspace")
    require_boundary()
