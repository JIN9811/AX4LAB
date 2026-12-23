"""Read-only projections of exact Skill manifests and their registered instrument profiles."""


def skill_rows(manifests, profiles):
    devices = {p.profile_id: p.selection_metadata() for p in profiles.list()}
    return [{**row, "equipment": devices.get(row.get("target_profile"))} for row in manifests]


def planning_skills(registry, profiles, *, scan_limit=128):
    manifests, complete = registry.discovery_manifests(scan_limit)
    skills = []
    devices = {}
    for row in skill_rows(manifests, profiles):
        if row.get("lifecycle") != "deployed" or row.get("enabled") is False:
            continue
        device = row["equipment"]
        if device is None:
            complete = False
            continue
        if len(skills) >= 32:
            complete = False
            break
        devices[device["profile_id"]] = device
        skills.append({"skill_id": row["skill_id"], "version": row["version"],
                       "name": str(row.get("name") or row["skill_id"])[:160], "target_profile": device["profile_id"]})
    return {"authority": "selection_only", "complete": complete, "profiles": devices, "skills": skills}
