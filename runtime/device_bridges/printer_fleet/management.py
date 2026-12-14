"""Instance edits and selection policy. Only a fresh LAN observation verifies a device."""
from .instances import LAN, InstanceStore, adapter_for, private_json
from .dispatch import resource, fresh_state
from experiments.resource_claims import ClaimStore


class Conflict(ValueError):
    pass


def editable(manager, profile, revision=None):
    if revision is not None and profile.revision != revision:
        raise Conflict("Printer settings changed. Reload before editing.")
    if adapter_for(profile.protocol)(profile.connection_memory_path).load().get("serial"):
        if ClaimStore(manager.memory_root).busy(resource(profile)):
            raise Conflict("Printer is assigned to a job")


def change(manager, record, *, verify=False, connection=False):
    store = InstanceStore(manager.memory_root, manager.config.profiles)
    key = record.get("profile_id")
    if not key:
        if verify or connection:
            raise ValueError("Select an instance")
        return store.register(record)
    profile = manager.config.profile(key)
    adapter = adapter_for(profile.protocol)(profile.connection_memory_path)
    if verify:
        if not profile.enabled or not profile.station:
            raise ValueError("Enable the printer and set a pickup station before verification")
        if record.get("route_confirmed") is not True or not str(record.get("camera_key") or "").strip():
            raise ValueError("Confirm pickup station and ActiveCam for this printer")
        result = manager.for_profile(profile).prepare({"runtime_mode": "live", "health_only": True,
                                                       "force_mqtt_refresh": True})
        if (not fresh_state(result, profile) or not result.get("device_identity")
                or result.get("observed_job_state") in {None, "", "UNKNOWN"}):
            raise ValueError("No authenticated status for this printer")
    with store.locked():
        rows = store.records()
        old = rows.get(key, profile.redacted())
        if old["revision"] != record.get("revision", profile.revision):
            raise Conflict("Printer revision changed")
        editable(manager, profile)
        row = {**old, "revision": old["revision"] + 1}
        if connection or verify:
            raw = record if connection else adapter.load()
            store.validate_unique(raw, exclude=key)
            if connection:
                previous = adapter.load()
                if previous.get("serial") and previous["serial"] != raw["serial"]:
                    raise ValueError("Register another printer for a different serial")
                adapter.save_from_payload(record)
            row["verified"] = verify
            if verify:
                row["camera_key"] = record["camera_key"].strip()
        else:
            for field in ("label", "enabled", "priority", "station"):
                if field in record:
                    row[field] = record[field]
            if row.get("station") != old.get("station") or not row["enabled"]:
                row["verified"] = False
        rows[key] = row
        private_json(store.index, rows)
    return key


def save_policy(manager, key, mode, allowed):
    profiles = manager.config.profiles
    profile = manager.config.profile(key)
    if not profile.enabled:
        raise ValueError("Disabled printer")
    ids = list(dict.fromkeys(allowed)) if mode == "auto" else [key]
    if mode == "auto":
        if key not in ids or not profile.station:
            raise ValueError("Include the selected printer and configure its pickup station")
        for other in ids:
            target = manager.config.profile(other)
            if not target.enabled or not target.verified or target.station != profile.station or target.camera_key != profile.camera_key or target.protocol != LAN:
                raise ValueError("Choose verified printers with a common pickup station")
    private_json(manager.config.connection_memory_path, dict(schema="printer_fleet_selection.v2",
                 active_profile_id=key, policy=mode, allowed_profile_ids=ids))
    return manager.for_profile(profile).fleet_payload()
