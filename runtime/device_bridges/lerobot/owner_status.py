"""Passive observation of the registered CAN pair and its existing planning owner."""
from pathlib import Path
import json
import math
import os
import time


def _holders(lock):
    # Read without opening the lock, even briefly. Match device and inode,
    # not a process name or a PID left over from the previous controller.
    key = (os.major(lock.st_dev), os.minor(lock.st_dev), lock.st_ino)
    owners = set()
    for line in Path("/proc/locks").read_text().splitlines():
        cols = line.split()
        if len(cols) < 8 or cols[1] == "->":
            continue
        major, minor, inode = cols[5].split(":")
        if (int(major, 16), int(minor, 16), int(inode)) == key:
            owners.add(int(cols[4]))
    return owners


def controller(provider, links):
    """Identify the registered controller only. This is never a motion permit."""
    unknown = {"owner":"unverified"}
    try:
        root = Path(provider.paths.state_root)
        lock = root / "can-owner.lock"
        first = lock.stat()
        holders = _holders(first)
        if not holders:
            return {"owner":"free"}
        data = json.loads((root / "hardware-sink-status.json").read_bytes())
        pid = data["pid"]
        pair = links["pair"]
        if (type(pid) is not int or pid < 2 or holders != {pid}
                or data["lifecycle"] != "session_v1" or data["controller_running"] is not True
                or not 0 <= time.time() - data["timestamp"] < 1
                or set(pair) != {"left","right"} or not all(pair.values()) or len(set(pair.values())) != 2
                or data["adapter_serials"] != pair or not os.path.samestat(first,lock.stat())
                or _holders(first) != holders):
            return unknown
        samples = sum(1 for side in ("left","right") for x in data["raw"].get(side,[])
                      if type(x) in (float,int) and math.isfinite(x))
        return dict(owner="registered_controller", controller_pid=pid, joint_samples=samples,
                    fault=str(data.get("fault") or "")[:200])
    except (OSError,AttributeError,KeyError,ValueError,TypeError,OverflowError):
        return unknown


def _positions(interface):
    """Listen to the owner's existing RobStride mechPos replies. Never poll a motor."""
    import socket
    import struct

    # Type 17 parameter reply to host FD, index 0x7019 (mechPos).
    frame = struct.Struct("=IB3x8s")
    samples = {}
    with socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW) as bus:
        bus.bind((interface,))
        deadline = time.monotonic() + .10
        for _ in range(512):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            bus.settimeout(remaining)
            packet = bus.recv(frame.size)
            if len(packet) != frame.size:
                continue
            ident, size, body = frame.unpack(packet)
            mid = (ident >> 8) & 255
            if (ident & 0xffff00ff != 0x910000fd or not 1 <= mid <= 7 or size != 8
                    or body[:4] != b"\x19\x70\x00\x00"):
                continue
            value, = struct.unpack_from("<f", body, 4)
            if math.isfinite(value):
                samples[mid] = round(value, 6)
            if len(samples) == 7:
                return dict(arm_rad=[samples[i] for i in range(1, 7)],
                            gripper_native_rad=samples[7], observed_at=time.time())
    return None


def _wrist_estimate(provider, side, pid, native):
    """A separate optical estimate, never input to motor conversion or a permit."""
    root = Path(provider.paths.runtime_root) / ".runtime" / "grasp-search"
    status = json.loads((root / "status.json").read_bytes())
    cam = status["camera_status"]["cameras"]["d405_" + side]
    now = time.time()
    if (status["busy"] is not False or cam["in_use"] is not False
            or cam["state"] != "streaming" or not 0 <= now-status["timestamp"] < 2
            or not 0 <= now-cam["last_frame_at"] < 2):
        return None
    matches = []
    for file in root.glob(f".d405-{side}-*.json"):
        try:
            if file.is_symlink() or not 0 <= now-file.stat().st_mtime < 2:
                continue
            health = json.loads(file.read_bytes())
            obs = health["aperture"]
            if (obs["controller_pid"] != pid or obs["worker_pid"] != status["worker_pid"]
                    or obs["side"] != side or obs["diagnostic_only"] is not True or obs["frames"] != 3
                    or not (0 <= now-obs["frame_time"] < 2 and obs["frame_time"] <= health["timestamp"] <= now)
                    or not abs(health["timestamp"] - cam["last_frame_at"]) < 1.
                    or not abs(native-obs["native_rad"]) < .005
                    or not 45 < obs["gap_mm"] < 120 or not 0 < obs["estimate_deg"] < 720):
                continue
            matches.append(dict(gap_mm=obs["gap_mm"], estimate_deg=obs["estimate_deg"],
                                frame_time=obs["frame_time"], diagnostic_only=True))
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            continue
    return matches[0] if len(matches) == 1 else None


def _handoff_state(provider, links, result):
    """Absence is useful diagnostic evidence. A file never proves a live HOLD."""
    if not result.get("fault") or result.get("owner") != "registered_controller":
        return {}
    path = Path(provider.paths.state_root) / "motor-hold-targets.json"
    current = snapshot(provider)
    if (current["pid"] != result["controller_pid"] or current["adapter_serials"] != links["pair"]
            or current["enabled"] is not False or not current["fault"]):
        return {}
    saved = json.loads(path.read_bytes())
    if (saved["adapter_serials"] != current["adapter_serials"]
            or saved["side_schema"] != current["side_schema"] or not isinstance(saved["arms"], dict)):
        return {}
    return dict(hold_requested=current["hold_requested"] is True, session_enabled=False,
                missing_targets=[side for side in ("left", "right") if not saved["arms"].get(side)])


def _missing_feedback(provider, links, result):
    """Keep native observations separate from converted joints and motor targets."""
    if (result.get("owner") != "registered_controller" or not result.get("links_ready")
            or result.get("busy") is not False or result.get("active") is not False
            or result.get("ready") is not False or result.get("joint_samples") == 14):
        return {}
    data = snapshot(provider)
    if data["pid"] != result["controller_pid"] or data["adapter_serials"] != links["pair"]:
        return {}
    observations = {}
    for side, serial in links["pair"].items():
        if side in data["raw"] or not data["feedback_errors"].get(side):
            continue
        channels = [a["interface"] for a in links["adapters"] if a["serial"] == serial and a["up"]]
        if len(channels) != 1 or not channels[0].startswith("can") or not channels[0][3:].isdigit():
            continue
        try:
            row = _positions(channels[0])
        except (OSError, AttributeError):
            continue
        if row:
            observations[side] = row
    if not observations:
        return {}
    current = provider.can_status()
    if (not current.get("ready") or current["pair"] != links["pair"]
            or current["adapters"] != links["adapters"]
            or controller(provider, current).get("controller_pid") != result["controller_pid"]):
        return {}
    latest = snapshot(provider)
    if (latest["pid"] != result["controller_pid"] or latest["adapter_serials"] != links["pair"]
            or latest["timestamp"] < data["timestamp"]):
        return {}
    for side, row in observations.items():
        error = latest["feedback_errors"].get(side)
        if (side in latest["raw"] or not error or error != data["feedback_errors"][side]
                or not 0 <= time.time() - row["observed_at"] < 1):
            return {}
        if str(error).startswith("Gripper encoder turn unresolved"):
            row["gripper_turn"] = "unresolved"
            try:
                estimate = _wrist_estimate(provider, side, latest["pid"], row["gripper_native_rad"])
            except (OSError, AttributeError, TypeError, ValueError, KeyError, OverflowError):
                estimate = None
            if estimate:
                row["optical"] = estimate
    return observations


def read(provider):
    links = provider.can_status()
    result = controller(provider, links)
    result["links_ready"] = links.get("ready") is True
    try:
        task = provider.service_status()["services"]["tasks"]
        backend = task["status"]["backend"]
        result.update(console_connected=task.get("connected") is True, busy=backend.get("busy"),
                      active=bool(task["status"].get("active_run")), ready=backend.get("ready") is True,
                      execution_state=(backend.get("execution_recovery") or {}).get("state"))
    except (OSError,RuntimeError,KeyError,TypeError,ValueError,AttributeError):
        result.update(console_connected=False)
    try:
        native = _missing_feedback(provider, links, result)
        if native:
            result["native_observation"] = native
    except (OSError, AttributeError, RuntimeError, KeyError, ValueError, TypeError, OverflowError):
        pass  # No auxiliary observation available. Keep the original controller fault.
    try:
        handoff = _handoff_state(provider, links, result)
        if handoff:
            result["handoff"] = handoff
            data = snapshot(provider)
            if data["pid"] == result["controller_pid"] and data["adapter_serials"] == links["pair"]:
                if modes := observed_modes(data, historical=True):
                    result["last_mode_observation" if modes.get("historical") else "mode_observation"] = modes
                if (result.get("links_ready") and result.get("active") is False and result.get("busy") is False
                        and result.get("ready") is False and handoff.get("missing_targets")):
                    review = _target_history(provider, data, handoff)
                    if review:
                        result["target_review"] = review
    except (OSError, AttributeError, KeyError, ValueError, TypeError, OverflowError):
        pass
    return result


def snapshot(provider):
    data = json.loads((Path(provider.paths.state_root)/"hardware-sink-status.json").read_bytes())
    if not 0 <= time.time()-data["timestamp"] < 1:
        raise ValueError("Controller status expired")
    return data


def observed_modes(data, *, since=0., historical=False):
    """Summarize the owner's latest type-2 replies. Never infer torque from a position."""
    sample = data.get("last_mode_observation")
    if (not sample or data.get("feedback_modes_available") is not True
            or data.get("controller_running") is not True or not data.get("fault")
            or data.get("enabled") is not False or data.get("manual_enable") is not True
            or data.get("hold_requested") is not True or data.get("commanded_velocity") != {}
            or data.get("last_submitted_arm_rad") != {} or data.get("local_trajectory") is not False
            or sample["diagnostic_only"] is not True or sample["pid"] != data["pid"]
            or sample["adapter_serials"] != data["adapter_serials"]
            or set(sample["arms"]) != {"left","right"}):
        return None
    start, end = sample["started"], sample["sampled_at"]
    now = time.time()
    if not (0 < start <= end <= now and since <= start and end-start <= 2.):
        return None
    result = dict(sampled_at=end, diagnostic_only=True)
    if now - end > 60.:
        if not historical:
            return None
        result["historical"] = True
    for side, bank in sample["arms"].items():
        if (len(bank) != 7 or [r["id"] for r in bank] != list(range(1,8))
                or any(type(r["id"]) is not int or type(r["mode"]) is not int or r["mode"] not in (0,2)
                       or type(r["flags"]) is not int or not 0 <= r["flags"] < 64
                       or not start <= r["at"] <= end for r in bank)):
            return None
        result[side] = dict(modes=[r["mode"] for r in bank], flags=[r["flags"] for r in bank])
    return result




def link_progress(data):
    """Only expose fresh, self-consistent evidence. This does not grant readiness."""
    row = data.get("link_recovery")
    if (not isinstance(row, dict) or not data.get("fault") or data.get("controller_running") is not True
            or data.get("planning_support") is not True or data.get("manual_enable") is not True
            or data.get("hold_requested") is not True or data.get("local_trajectory") is not False
            or data.get("motor_fault_incident") or data.get("link_recovery_blocked")
            or data.get("recovery", {}).get("phase") != "IDLE"
            or any(data.get("tracking", {}).values()) or any(data.get("vr_allowed", {}).values())
            or not 0 <= time.time() - data["timestamp"] < 1):
        return None
    phase = row.get("phase")
    if phase in {"waiting_feedback", "reconnected", "confirming_hold", "confirming"}:
        if row.get("restored") is not False:
            return None
        return dict(phase=phase, restored=False)
    if phase != "handoff_required" or row.get("restored") is not True or data.get("feedback_errors"):
        return None
    sample = observed_modes(data)
    if (not sample or sample["sampled_at"] != row.get("sampled_at")
            or type(row.get("samples")) is not int or row["samples"] < 2):
        return None
    running = {}
    for side in ("left", "right"):
        positions = data["raw"][side]
        if (len(positions) != 7 or any(type(x) not in (int, float) or not math.isfinite(x) for x in positions)
                or any(sample[side]["flags"])):
            return None
        running[side] = sample[side]["modes"].count(2)
    if running != row.get("running") or not any(running.values()):
        return None
    return dict(phase=phase, restored=True, running=running)


def recovery_status(provider):
    """No motor service, run lookup or recursive call to the task status API."""
    try:
        links = provider.can_status()
        if links.get("ready") is not True:
            return None
        owner = controller(provider, links)
        if owner["owner"] != "registered_controller" or not owner["fault"]:
            return None
        data = snapshot(provider)
        if (data["pid"] == owner["controller_pid"] and data["adapter_serials"] == links["pair"]
                and data["fault"][:200] == owner["fault"]):
            return link_progress(data)
    except (OSError, AttributeError, RuntimeError, KeyError, TypeError, ValueError, OverflowError):
        pass
    return None


async def current_recovery(ctx):
    import asyncio
    try:
        bridge = ctx.tools.resource("lerobot.bridge")
        return await asyncio.wait_for(asyncio.to_thread(recovery_status, bridge.rebot_provider), 2)
    except (OSError, AttributeError, RuntimeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def _home_offsets(provider):
    """Report why the console might lack HOME. Never certify HOME or send a command."""
    links = provider.can_status()
    if links.get("ready") is not True:
        return None
    owner = controller(provider, links)
    if (owner.get("owner") != "registered_controller" or owner["fault"]
            or owner["joint_samples"] != 14):
        return None
    data = snapshot(provider)
    if (data["pid"] != owner["controller_pid"] or data["adapter_serials"] != links["pair"]
            or not all(data[k] is True for k in ("controller_running","enabled","gravity_ready","planning_support"))
            or data["fault"] or data["released_sides"] or data["side_errors"] or data["feedback_errors"]
            or data["local_trajectory"] or data["recovery"]["busy"]):
        return None
    deviations = []
    for side in ("left", "right"):
        pose = data["raw"][side]
        goal = data["last_submitted_arm_rad"][side]
        if (data["tracking"][side] is not False or data["teaching"][side]["phase"] != "HOLD"
                or data["isolated_motors"][side] or any(data["commanded_velocity"][side])
                or len(pose) != 7 or len(goal) != 6
                or any(type(x) not in (int, float) or not math.isfinite(x) for x in [*pose, *goal])):
            return None
        # Mirror the Rebot console's home_supported display bound. Joint 7 is the gripper.
        for axis, (q, t) in enumerate(zip(pose[:6], goal), 1):
            if max(abs(q), abs(t), abs(q - t)) > math.radians(1):
                deviations.append(dict(arm=side, joint=axis, measured_deg=round(math.degrees(q), 2),
                                       target_deg=round(math.degrees(t), 2)))
    return deviations or None


async def home_note(ctx, status):
    """Facts for a waiting scheduler. An idle motion controller can be away from HOME."""
    import asyncio
    b = status.get("backend") or {}
    r = b.get("execution_recovery") or {}
    if (status.get("active_run") or b.get("busy") is not False or b.get("ready") is not True
            or b.get("environment") != "physical" or b.get("mode") != "planning"
            or b.get("connected") is not True or b.get("recovery_required") is not False
            or b.get("attachment") or b.get("unresolved") or r.get("state") != "ready" or r.get("home_hold") is True):
        return {}
    result = dict(note="제어기 준비 완료 · 스케줄러가 양팔 HOME 자세 확인을 기다리는 중")
    try:
        provider = ctx.tools.resource("lerobot.bridge").rebot_provider
        offsets = await asyncio.wait_for(asyncio.to_thread(_home_offsets, provider), 2)
    except (OSError, AttributeError, RuntimeError, LookupError, TypeError, ValueError, OverflowError, TimeoutError):
        return result
    if offsets:
        arms = {"left": "왼팔", "right": "오른팔"}
        parts = [f"{arms[x['arm']]} {x['joint']}축 {x['measured_deg']:+.2f}° (목표 {x['target_deg']:+.2f}°)"
                 for x in offsets]
        result.update(home_offsets=offsets, note="제어기 준비 완료 · HOME 1° 범위 초과 · " + ", ".join(parts))
    return result


def recovery_message(row):
    if row["phase"] == "handoff_required":
        parts = [f"{label} {row['running'][side]}/7개 RUN"
                 for side, label in (("left","왼팔"), ("right","오른팔")) if row["running"][side]]
        return "CAN 통신 복구 · " + ", ".join(parts) + " · 기존 HOLD 제어값 인계 미완료"
    return "CAN 통신 자동 복구 중 · 제어기 응답 확인 중"


def mode_note(sample):
    parts = []
    for side in ("left", "right"):
        row = sample[side]
        parts.append(f"{side} RUN {row['modes'].count(2)}/7 · flags {sum(bool(x) for x in row['flags'])}")
    prefix = " · last observation " if sample.get("historical") else " · observed "
    return prefix + time.strftime("%m-%d %H:%M:%S",time.localtime(sample["sampled_at"])) + " · " + " · ".join(parts)


def _history_json(path):
    """Read only local, small regular files published by the registered controller."""
    import stat
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Invalid observation source")
    with path.open("rb") as stream:
        body = stream.read(65537)
    if len(body) > 65536:
        raise ValueError("Unexpected observation size")
    doc = json.loads(body)
    if not isinstance(doc, dict):
        raise ValueError("Unexpected observation schema")
    return doc


def _sample_complete(row, fault_mono):
    def number(x):
        return type(x) in (float, int) and math.isfinite(x)
    def vector(name, size):
        v = row.get(name)
        return isinstance(v,list) and len(v)==size and all(number(x) for x in v)
    read, ack = row.get("acquired_monotonic"), row.get("acknowledged_monotonic")
    return (number(read) and number(ack) and number(fault_mono) and 0 < read <= ack <= fault_mono
            and 0 <= fault_mono - read <= .1 and row.get("stale_at_fault") is False
            and vector("measured",7) and vector("ack_target",6) and vector("ack_feedforward",6)
            and number(row.get("gripper_ack_target")))


def _target_history(provider, data, handoff):
    """Account for the missing targets without exporting old commands or accepting a pose match."""
    root = Path(provider.paths.state_root)
    fault = data["fault"]
    arm, sep, message = fault.partition(": ")
    if (not sep or arm not in {"left","right"} or not handoff.get("missing_targets")
            or data["enabled"] is not False or data["commanded_velocity"] or data["last_submitted_arm_rad"]):
        return None
    first = data["first_fault_timing"][arm]
    stamp = first["timestamp"]
    if type(stamp) not in (float,int) or not 0 < stamp <= data["timestamp"] or message != first["error"]:
        return None
    control = _history_json(root / "motor-control-state.json")
    if (control.get("fault") != fault or control.get("side_schema") != data["side_schema"]
            or control["first_fault_timing"][arm] != first):
        return None
    report = dict(incident_at=stamp, archive="absent", planning="absent", diagnostic_only=True)
    folder = root / "motor-fault-archive"
    found = []
    try:
        if folder.is_symlink():
            raise ValueError("Archive redirected")
        if folder.exists():
            for path in folder.iterdir():
                if path.suffix != ".json":
                    continue
                packet = _history_json(path)
                if (packet.get("schema") == "rebot.fault_diagnostics.v1" and packet.get("diagnostic_only") is True
                        and packet.get("first_fault") == stamp and packet.get("side") == arm
                        and packet.get("fault") == fault and packet.get("adapter_serials") == data["adapter_serials"]
                        and packet.get("side_schema") == data["side_schema"]):
                    found.append(packet)
                    if len(found) > 1:
                        break
        if len(found) > 1:
            report["archive"]="ambiguous"
        elif found:
            record = found[0]
            report["archive"]="matched"
            report["samples"]=[s for s in handoff["missing_targets"]
                               if _sample_complete(record["samples"].get(s,{}),record["fault_monotonic"])]
    except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        report["archive"]="unreadable"
    plan = Path(provider.paths.runtime_root) / ".runtime/planning/recovery-hold.json"
    try:
        if plan.parent.is_symlink() or plan.parent.parent.is_symlink():
            raise ValueError("Planning record redirected")
        if plan.exists() or plan.is_symlink():
            prior = _history_json(plan)
            when = prior["timestamp"]
            if type(when) not in (float,int) or not math.isfinite(when) or when<=0:
                raise ValueError("Invalid planning record time")
            report.update(planning="separate_snapshot", planning_at=when)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        report["planning"]="unreadable"
    latest=snapshot(provider)
    if (any(latest.get(k)!=data.get(k) for k in ("pid","adapter_serials","fault","controller_running",
            "first_fault_timing","enabled","last_submitted_arm_rad","commanded_velocity"))
            or latest["timestamp"]<data["timestamp"] or _history_json(root/"motor-control-state.json")!=control):
        return None
    return report
