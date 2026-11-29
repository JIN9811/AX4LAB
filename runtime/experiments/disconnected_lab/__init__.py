"""Measurement contracts shared with the optional device-disconnected verification kit."""
import os
from importlib.util import find_spec


def verification_kit_enabled():
    return os.environ.get("AX4LAB_DISCONNECTED_LAB") == "1" and find_spec("app.disconnected_lab") is not None
