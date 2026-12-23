"""Local, non-actuating device selection; no arbitrary device commands or model writes."""
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Callable, Literal

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from experiments.device_selection import RS, RS_VARIANTS, execution_profile, selection
from orchestrator.approval_binding import fingerprint
from utils.equipment_profiles import EquipmentProfileRegistry, EquipmentProfileStore
from utils.manipulation_profile import load_manipulation_agent_profile


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: Literal["robot", "utm"]
    profile_id: str | None = Field(max_length=128)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: StrictBool


def local(request: Request):
    try:
        direct = (request.client and ip_address(request.client.host).is_loopback
                  and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
                  and not any(h == "forwarded" or h.startswith("x-forwarded-") for h in request.headers)
                  and request.headers.get("sec-fetch-site") in {None, "none", "same-origin"})
    except ValueError:
        direct = False
    origin = request.headers.get("origin")
    if not direct or (origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}"):
        raise HTTPException(403, "Use the local operator interface.")


def ensure_idle(owner):
    from app.live_conversation import idle
    idle(owner)
    state = owner.snapshot()
    metadata = getattr(owner._state, "run_metadata", {}) or {}
    if (state.get("is_running") or owner._state.is_paused or (state.get("state") or {}).get("is_paused")
            or metadata.get("pending_specimen_input")):
        raise HTTPException(409, "An active or paused experiment owns the device selection.")


def _robots(rows):
    variants = [key for key in RS_VARIANTS if any(row["profile_id"] == key for row in rows)]
    fixtures = {row.get('test_fixture') for row in rows}
    result = []
    for row in rows:
        key = row["profile_id"]
        if key in fixtures or (key in RS_VARIANTS and key != variants[0]):
            continue
        if key in RS_VARIANTS:
            result.append(dict(profile_id=RS, label="Rebot B601 RS", variants=variants, executor="saved_mtc"))
        else:
            result.append(dict(profile_id=key, label=row.get("display_name") or key,
                               variants=[key], executor="lerobot"))
    return result


def _presses(registry):
    result = []
    for profile in registry.list():
        if profile.manual_knowledge_scope != "utm":
            continue
        module = getattr(profile, "equipment_module", "")
        if profile.profile_id == "utm_windows_v1":
            module = "shimadzu_trapezium"
        label = {"qm100t": "QM100T", "shimadzu_trapezium": "Shimadzu / TRAPEZIUM"}.get(module)
        result.append(dict(profile_id=profile.profile_id, label=f"{label} · {profile.label}" if label else profile.label,
                           module=module))
    return result


def _printers(fleet):
    rows = [dict(profile_id=p["profile_id"], label=p.get("label") or p.get("device_name") or p["profile_id"],
                 read_only=bool(p.get("read_only")), enabled=bool(p.get("enabled")), protocol=p.get("protocol"),
                 station=p.get("station"), camera_key=p.get("camera_key"), verified=p.get("verified") is True)
            for p in fleet.get("available_printers", [])]
    return dict(selected=fleet.get("active_profile_id"), options=rows, policy=fleet.get("policy"),
                allowed=fleet.get("allowed_profile_ids", []))


def saved_robot(paths):
    key = load_manipulation_agent_profile(paths=paths)["profile_id"]
    return RS if key in RS_VARIANTS else key


@dataclass
class Devices:
    current: Callable
    profiles: Callable
    fleet: Callable
    busy: Callable
    paired: Callable

    def snapshot(self):
        owner = self.current()
        root = owner._paths.memory_root
        registry = EquipmentProfileRegistry.default(memory_root=root)
        prefs = selection(root)
        saved = saved_robot(owner._paths)
        robot = prefs.get("robot", saved)
        effective = execution_profile({"profile_id": saved}, prefs)["profile_id"]
        options = _robots(self.profiles())
        roles = {
            "robot": dict(selected=robot, inherited="robot" not in prefs, options=options,
                          executor="saved_mtc" if robot == RS else "lerobot",
                          requires_task_binding=robot == RS, policy_matches=bool(
                              robot and robot == effective and any(r["profile_id"] == robot for r in options))),
            "utm": dict(selected=prefs.get("utm", registry.selected_id), options=_presses(registry)),
            "printer": _printers(self.fleet()),
        }
        version = EquipmentProfileStore(root).read().get("experiment_revision", 0)
        return dict(roles=roles, revision=fingerprint([version, roles, prefs]), non_actuating=True)

    def apply(self, command: Change):
        if not command.confirmed:
            raise HTTPException(422, "Review and confirm the selection first.")
        owner = self.current()
        ensure_idle(owner)
        if self.busy():
            raise HTTPException(409, "A device job is active.")
        store = EquipmentProfileStore(owner._paths.memory_root)
        with store.edit_selection() as data:
            current = self.snapshot()
            if command.revision != current["revision"]:
                raise HTTPException(409, "Device selection changed. Refresh and review again.")
            role, key = command.role, command.profile_id
            if key is not None and not any(row["profile_id"] == key for row in current["roles"][role]["options"]):
                raise HTTPException(422, "Select a registered experiment profile.")
            # An explicit choice (including Off) differs from inheriting a default.
            # Reapplying the same choice must keep saved experiment bindings valid.
            previous = data.copy()
            if role == "robot":
                data["experiment_robot"] = key
            else:
                if key is not None:
                    if not self.paired(key):
                        raise HTTPException(409, "Pair and select the UTM worker in its workspace first.")
                    data.update(selected_profile_id=key, selection_applied=True)
                if bool(data.get("experiment_utm_off")) != (key is None):
                    data["experiment_utm_off"] = key is None
            if data != previous:
                data["experiment_revision"] = data.get("experiment_revision", 0) + 1
        return self.snapshot()


def snapshot(owner: Devices) -> dict:
    return owner.snapshot()


def register(app, current, profiles, fleet, busy, paired):
    devices = Devices(current, profiles, fleet, busy, paired)
    app.state.experiment_devices = devices

    @app.get("/api/experiment/devices")
    async def read(request: Request, response: Response):
        local(request)
        response.headers["Cache-Control"] = "no-store"
        return snapshot(devices)

    @app.get("/api/experiment/devices/capabilities")
    async def capabilities(request: Request, response: Response):
        from app.device_capabilities import review
        local(request)
        response.headers["Cache-Control"] = "no-store"
        view = await review(devices, devices.snapshot())
        if view["robot"] == RS:
            from app.workcell_review import scale_binding
            try:
                scale_binding(current())
                view["scale_connected"] = True
            except (KeyError, ValueError, RuntimeError, OSError, AttributeError):
                view["scale_connected"] = False
        return view

    @app.post("/api/experiment/devices/apply")
    async def apply(request: Request, command: Change):
        local(request)
        return devices.apply(command)
