"""Revision-pinned references shared by Live planning and geometry receipts."""
import re

from utils.source_identity import attest_module_source

attest_module_source(__file__)

FIELDS = ("design_profile_id", "design_profile_revision")


def profile_reference(value):
    if not any(key in value for key in FIELDS):
        return {}
    profile_id, revision = (value.get(key) for key in FIELDS)
    if (not isinstance(profile_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", profile_id)
            or type(revision) is not int or revision < 1):
        raise ValueError("Expected a saved design profile ID and a positive integer revision")
    return dict(zip(FIELDS, (profile_id, revision)))


def planning_draft(reference):
    return (f"Use Design Workspace profile {reference['design_profile_id']} "
            f"at revision {reference['design_profile_revision']} for experiment planning.")


def publication_pin(contract):
    from workspaces.design.engine import request_sha256

    profile = profile_reference(contract)
    if not profile:
        return None
    return {**profile, "cycle": contract["cycle_index"], "request_sha256": request_sha256(contract["geometry_request"])}
