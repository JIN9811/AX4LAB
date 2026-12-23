"""Instance edits and selection policy. Only a fresh LAN observation verifies a device."""
from .instances import InstanceStore, adapter_for, private_json
from .dispatch import resource, fresh_state, requires_pickup_route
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
    if profile.read_only:
        # A local alias is not a change to the printer or its permissions.
        if verify or connection or set(record) - {"profile_id", "revision", "protocol", "label"}:
            raise Conflict("Read-only printer: only the registration name is editable")
    if "read_only" in record:
        raise Conflict("Cannot change read-only access through an instance edit")
    if not connection and set(record).intersection({
        "host", "serial", "printer_name", "model", "access_code", "lan_mode_confirmed", "developer_mode_confirmed",
    }):
        raise ValueError("Apply the printer first, then save its connection at /api/printer/connection.")
    if not verify and ("camera_key" in record or "route_confirmed" in record):
        raise ValueError("Confirm the pickup station and ActiveCam at /api/printer/fleet/verify.")
    if "station" in record:
        record = {**record, "station": record["station"].strip()}
    if "label" in record:
        record = {**record, "label": str(record["label"]).strip()}
        if not record["label"]:
            raise ValueError("Registration name required")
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
        row = old.copy()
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
            if row == old:
                return key
        row["revision"] += 1
        rows[key] = row
        private_json(store.index, rows)
    return key


def save_policy(manager, key, mode, allowed):
    profile = manager.config.profile(key)
    if not profile.enabled or profile.read_only:
        raise ValueError("Disabled or read-only printer")
    ids = list(dict.fromkeys(allowed)) if mode == "auto" else [key]
    if mode == "auto":
        requires_pickup_route(manager, key, ids)
    private_json(manager.config.connection_memory_path, dict(schema="printer_fleet_selection.v2",
                 active_profile_id=key, policy=mode, allowed_profile_ids=ids))
    return manager.for_profile(profile).fleet_payload()


def observe(manager, key):
    """Only subscribe to this device's report topic, without selecting it or publishing."""
    from .bridge import normalize_bambu_report
    profile = manager.config.profile(key)
    if not profile.read_only:
        raise ValueError("Select a read-only printer")
    saved = adapter_for(profile.protocol)(profile.connection_memory_path).load()
    auth = saved.get("auth") or {}
    # Studio LAN certificates identify a printer, not a stable IP address.
    pin = profile.connection_memory_path.with_name("peer.pem")
    context = None
    if saved.get("peer_pinned") or pin.exists():
        import ssl
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.load_verify_locations(cafile=str(pin))
            context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        except (OSError, ValueError):
            return dict(ok=False, profile_id=key, read_only=True, state="UNAVAILABLE",
                        failure_code="INVALID_PRINTER_CERTIFICATE")
    snapshot = manager.mqtt_client.read_snapshot(
        tls_context=context, host=saved.get("host"), serial=saved.get("serial"),
        username=auth.get("username", "bblp"), access_code=auth.get("access_code"),
        timeout_sec=6, force_refresh=True, passive=True)
    if not snapshot.get("ok"):
        return dict(ok=False, profile_id=key, read_only=True, state="UNAVAILABLE",
                    failure_code=snapshot.get("failure_code", "NO_REPORT"))
    report = normalize_bambu_report(snapshot["report"])
    return dict(ok=True, profile_id=key, read_only=True, state=report["state"],
                received_at=snapshot["received_at"], progress_percent=report["job"]["progress_percent"])
