"""RS CAN management tests. All interfaces, USB nodes and activation are local fixtures."""
import importlib.util
import json
import math
from pathlib import Path
import shutil
import socket
import sys
import threading
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

STOCK = {"left": "0044003E4646570E20323433", "right": "002A00174346570220333833"}
PAIR = {"left": "NEW-L", "right": "NEW-R"}


def _identity_path():
    # Keep the optional provider out of collection on a core-only checkout.
    from device_bridges.lerobot.providers.rebot.runtime.src.rebot_vr_mock.rebot_vr_mock import side_identity
    return Path(side_identity.__file__)


def _provider_root():
    return _identity_path().resolve().parents[3]


def identity_at(root):
    # Both host and container import from their own mount of the same workspace.
    dest = root / "src/rebot_vr_mock/rebot_vr_mock/side_identity.py"
    dest.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(_identity_path(), dest)
    spec = importlib.util.spec_from_file_location("isolated_identity", dest)
    identity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(identity)
    return identity


def test_mapping_is_a_process_snapshot_relative_to_the_runtime(tmp_path):
    before = identity_at(tmp_path)
    assert before.ADAPTER_SERIALS == STOCK
    profile = tmp_path / ".runtime/rs-can.json"
    profile.parent.mkdir()
    profile.write_text(json.dumps(PAIR))
    assert identity_at(tmp_path).ADAPTER_SERIALS == PAIR
    assert before.ADAPTER_SERIALS == STOCK


@pytest.mark.parametrize("pair", [
    {}, {"left": "L"}, {"left": "L", "right": "L"}, {"left": "$0", "right": "R"},
    {"left": STOCK["right"], "right": STOCK["left"]},
])
def test_invalid_assignment_does_not_fall_back_to_stock(tmp_path, pair):
    profile = tmp_path / ".runtime/rs-can.json"
    profile.parent.mkdir()
    profile.write_text(json.dumps(pair))
    with pytest.raises(ValueError):
        identity_at(tmp_path).ADAPTER_SERIALS


@pytest.fixture
def isolated_runtime(lab, monkeypatch):
    """Fresh short-name imports as used by standalone CLI and ROS processes."""
    monkeypatch.syspath_prepend(str(_provider_root() / "src/rebot_vr_mock"))
    monkeypatch.setenv("AX4LAB_REBOT_PROFILE", str(lab.root / "unused.json"))
    monkeypatch.setenv("REBOT_STATE_ROOT", str(lab.state))
    monkeypatch.setenv("REBOT_GRIPPER_WIDTH_CONFIG", str(lab.zeros.with_name("gripper-width.json")))
    def modules():
        return [name for name in sys.modules if name == "rebot_vr_mock" or name.startswith("rebot_vr_mock.")]

    saved = {name: sys.modules.pop(name) for name in modules()}
    try:
        identity = identity_at(lab.root)
        sys.modules["rebot_vr_mock.side_identity"] = identity
        yield identity
    finally:
        for name in modules():
            del sys.modules[name]
        sys.modules.update(saved)


@pytest.mark.parametrize("action", ["status", "stop"])
def test_broken_profile_does_not_block_physical_dispatch(lab, isolated_runtime, monkeypatch, action):
    lab.conf.write_text("{")
    spec = importlib.util.spec_from_file_location("physical", _provider_root() / "tools/physical.py")
    physical = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(physical)
    events = []
    monkeypatch.setattr(physical, action, lambda: events.append(action))
    monkeypatch.setattr(physical, "run", lambda *args: None)
    monkeypatch.setattr(sys, "argv", ["physical.py", action])
    physical.main()
    assert events == [action] and lab.writes == []


@pytest.fixture
def virtual_launch(lab, isolated_runtime, monkeypatch):
    lab.conf.write_text("{")
    shutil.copyfile(_provider_root() / "config/gripper-zero.json", lab.zeros)
    # Evaluate the launch description and real model, but only collect ROS actions.
    share = _provider_root() / "src/rebot_vr_mock"
    for module, names in {
            "launch_ros.actions": "Node",
            "launch.conditions": "IfCondition", "launch.events": "Shutdown",
            "launch.event_handlers": "OnProcessExit",
            "launch.actions": "DeclareLaunchArgument RegisterEventHandler EmitEvent OpaqueFunction ExecuteProcess",
    }.items():
        monkeypatch.setitem(sys.modules, module, SimpleNamespace(**{
            name: (lambda *args, **kw: kw) for name in names.split()}))
    monkeypatch.setitem(sys.modules, "launch", SimpleNamespace(LaunchDescription=list))
    monkeypatch.setitem(sys.modules, "ament_index_python.packages",
                        SimpleNamespace(get_package_share_directory=lambda _: share))
    monkeypatch.setitem(sys.modules, "launch.substitutions", SimpleNamespace(
        LaunchConfiguration=lambda name: SimpleNamespace(perform=lambda context: context[name])))
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(lab.root))
    def load(path):
        spec = importlib.util.spec_from_file_location("virtual_launch", path)
        launch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launch)
        return launch
    return load


def test_standalone_mock_uses_stock_geometry_without_loading_physical_pair(lab, virtual_launch):
    launch = virtual_launch(_provider_root() / "src/rebot_vr_mock/launch/mock.launch.py")
    context = dict(initial_state="home", measured_display="false", measured_start_file="", ik_backend="pinocchio")
    actions = launch.build_nodes(context)
    supervisor = next(node for node in actions if node.get("executable") == "supervisor")
    params = {k: v for group in supervisor["parameters"] for k, v in group.items()}
    assert params["standalone_mock"] is True
    urdf, srdf = params["robot_description"], params["robot_description_semantic"]
    for side in PAIR:
        limit = ET.fromstring(urdf).find(f"joint[@name='{side}_gripper_joint1']/limit")
        opened = ET.fromstring(srdf).find(f"group_state[@name='open'][@group='{side}_gripper']/joint")
        assert float(limit.get("upper")) == pytest.approx(.05)
        assert float(opened.get("value")) == pytest.approx(.05)
    with pytest.raises(ValueError):
        launch.build_nodes(dict(context, measured_start_file="measured.json"))
    assert lab.writes == []


@pytest.mark.parametrize("name,domain", [("reorient", "176"), ("object_scan", "175")])
def test_virtual_launch_does_not_need_physical_pair(lab, virtual_launch, name, domain, monkeypatch):
    monkeypatch.setenv("ROS_DOMAIN_ID", domain)
    monkeypatch.setenv("REBOT_MODEL_ROOT", str(_provider_root()))
    launch = virtual_launch(_provider_root() / f"tools/{name}_virtual.launch.py")
    actions = launch.generate_launch_description()
    move_group = next(node for node in actions if node.get("executable") == "move_group")
    srdf = ET.fromstring(move_group["parameters"][0]["robot_description_semantic"])
    for side in PAIR:
        opened = srdf.find(f"group_state[@name='open'][@group='{side}_gripper']/joint")
        assert float(opened.get("value")) == pytest.approx(.05)
    assert lab.writes == []


def test_virtual_receiver_uses_model_open_while_measured_remains_strict(virtual_launch):
    from rebot_vr_mock.bimanual_reorient import receiver_open_positions
    assert receiver_open_positions("left", standalone=True) == pytest.approx((.05, .05))
    with pytest.raises(ValueError):
        receiver_open_positions("left")


def test_media_metadata_matches_the_active_width_mapping(lab, isolated_runtime, monkeypatch):
    from rebot_vr_mock import media_record
    dataset = SimpleNamespace(writer=SimpleNamespace())
    monkeypatch.setitem(sys.modules, "lerobot.datasets.lerobot_dataset",
                        SimpleNamespace(LeRobotDataset=SimpleNamespace(create=lambda **kw: dataset)))
    monkeypatch.setitem(sys.modules, "lerobot.configs.video",
                        SimpleNamespace(RGBEncoderConfig=dict, DepthEncoderConfig=dict))
    (lab.root / "meta").mkdir()
    recording = media_record.create_dataset({}, lab.root, 30)
    recording.images.stop()
    meta = json.loads((lab.root / "meta/vr_media.json").read_text())
    assert meta["adapter_serials"] == PAIR
    assert meta["gripper_conversion"]["adapters"]["NEW-L"]["side"] == "left"
    assert meta["gripper_conversion"]["adapters"]["NEW-R"]["side"] == "right"


def link(interface, up=False, rate=1_000_000, state=None):
    data = {"state": state or ("ERROR-ACTIVE" if up else "STOPPED"), "bittiming": {"bitrate": rate}}
    return {"ifname": interface, "ifindex": int(interface[-1]) + 100, "flags": ["UP"] if up else [],
            "linkinfo": {"info_kind": "can", "info_data": data}}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    from device_bridges.lerobot.providers.rebot.runtime.tools import rs_can as can
    net = tmp_path / "net"
    conf = tmp_path / ".runtime/rs-can.json"
    conf.parent.mkdir()
    conf.write_text(json.dumps(PAIR))
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps(PAIR))
    zeros = tmp_path / "config/gripper-zero.json"
    zeros.parent.mkdir()
    refs = {s: {"closed_native_deg": -31.5, "open_travel_deg": 392.0} for s in PAIR.values()}
    zeros.write_text(json.dumps({"schema": "gripper_closed_reference_v1", "adapters": refs}))
    links, writes = {}, []

    def plug(name, serial):
        device = tmp_path / "usb" / name / "interface"
        device.mkdir(parents=True, exist_ok=True)
        for file, value in {"serial": serial, "idVendor": "1d50", "idProduct": "606f"}.items():
            (device.parent / file).write_text(value + "\n")
        path = net / name
        if not path.exists():
            path.mkdir(parents=True)
            (path / "type").write_text("280\n")
            (path / "ifindex").write_text(str(int(name[-1]) + 100))
            (path / "device").symlink_to(device, target_is_directory=True)
        links[name] = link(name)

    def run(args, **kwargs):
        assert args == ["/usr/sbin/ip", "-json", "-details", "link", "show", "type", "can"]
        return SimpleNamespace(returncode=0, stdout=json.dumps(list(links.values())), stderr="")

    plug("can0", "NEW-R")
    plug("can1", "NEW-L")
    monkeypatch.setattr(can, "NET", net)
    monkeypatch.setattr(can, "ALLOWLIST", allow)
    monkeypatch.setattr(can, "SOCKET", str(tmp_path / "can.sock"))
    monkeypatch.setattr(can.subprocess, "run", run)
    requester = can._request_up
    monkeypatch.setattr(can, "_request_up", writes.append)
    monkeypatch.delenv("REBOT_GRIPPER_WIDTH_CONFIG", raising=False)
    return SimpleNamespace(root=tmp_path, state=tmp_path / "state", can=can, request=requester, plug=plug, links=links,
                           conf=conf, allow=allow, zeros=zeros, writes=writes)


def test_status_resolves_swapped_ports_and_is_read_only(lab):
    lab.links["can0"] = link("can0", True)
    info = lab.can.status(lab.root)
    ports = {a["serial"]: a["interface"] for a in info["adapters"]}
    swapped = {side: ports[serial] for side, serial in info["pair"].items()}
    assert swapped == {"left": "can1", "right": "can0"}
    assert not info["ready"] and info["provisioned"]
    assert lab.writes == [] and not lab.state.exists()


@pytest.mark.parametrize("problem", [
    "duplicate", "missing", "bad-up", "bus-off", "warning", "missing-zero", "wrong-side",
    "bad-width", "saved-HOLD", "saved-control", "stale-allowlist", "invalid-pair",
    "stale-index", "extra-usb", "null-allowlist",
    "duplicate-key", "stale-HOLD-zero", "invalid-width",
])
def test_bad_configuration_cannot_request_activation(lab, problem):
    if problem == "duplicate":
        lab.plug("can2", "NEW-L")
    elif problem == "stale-index":
        lab.links["can1"]["ifindex"] += 10
    elif problem == "extra-usb":
        lab.plug("can2", "NEW-R")
        del lab.links["can2"]
    elif problem == "null-allowlist":
        lab.allow.write_text("null")
    elif problem == "duplicate-key":
        lab.conf.write_text('{"left":"other","left":"NEW-L","right":"NEW-R"}')
    elif problem == "stale-HOLD-zero":
        lab.state.mkdir()
        (lab.state / "motor-hold-targets.json").write_text(json.dumps({
            "side_schema": "operator_left_right_v2", "adapter_serials": PAIR,
            "arms": {"left": {"gripper": {"zero_native": -1.0, "open_travel_rad": 6.84}}}}))
    elif problem == "invalid-width":
        lab.zeros.with_name("gripper-width.json").write_text(json.dumps({
            "schema": "rebot.gripper-width.v1", "adapters": []}))
    elif problem == "missing":
        lab.plug("can1", "UNKNOWN")
    elif problem == "bad-up":
        lab.links["can1"] = link("can1", True, rate=500_000)
    elif problem in ("bus-off", "warning"):
        lab.links["can1"] = link("can1", True, state="BUS-OFF" if problem == "bus-off" else "ERROR-WARNING")
    elif problem in ("missing-zero", "wrong-side"):
        data = json.loads(lab.zeros.read_text())
        if problem == "missing-zero":
            del data["adapters"]["NEW-R"]
        else:
            data["adapters"]["NEW-L"]["side"] = "right"
        lab.zeros.write_text(json.dumps(data))
    elif problem == "bad-width":
        lab.zeros.with_name("gripper-width.json").write_text(json.dumps({
            "schema": "rebot.gripper-width.v1", "adapters": {"NEW-R": {
                "closed_native_deg": -10, "slope_m_per_rad": 0.01, "offset_m": 0}}}))
    elif problem in ("saved-HOLD", "saved-control"):
        lab.state.mkdir()
        name = "motor-hold-targets.json" if problem == "saved-HOLD" else "motor-control-state.json"
        (lab.state / name).write_text(json.dumps({"side_schema": "operator_left_right_v2",
                                                  "adapter_serials": STOCK, "arms": {"right": {}}}))
    elif problem == "stale-allowlist":
        lab.allow.write_text(json.dumps(STOCK))
    else:
        lab.conf.write_text('{"left":"NEW-R","right":"NEW-R"}')
    with pytest.raises((ValueError, RuntimeError)) as exc:
        lab.can.ensure_up(lab.root, lab.state)
    assert exc.value.not_dispatched is True
    assert lab.writes == []


@pytest.mark.parametrize("name", ["can-owner.lock", "physical.lock", "planning-cli.lock"])
def test_busy_rejects_binding_and_activation(lab, name):
    from device_bridges.lerobot.providers.rebot.runtime.src.rebot_vr_mock.rebot_vr_mock.motor_lifecycle import can_ownership
    with can_ownership(lab.state / name):
        with pytest.raises(RuntimeError) as refusal:
            lab.can.save_pair(lab.root, lab.state, PAIR)
        assert refusal.value.not_dispatched is True
        with pytest.raises(RuntimeError) as refusal:
            lab.can.ensure_up(lab.root, lab.state)
        assert refusal.value.not_dispatched is True
    assert lab.writes == []


def test_bind_only_changes_local_pair_and_does_not_swap_known_roles(lab):
    lab.conf.unlink()
    lab.allow.unlink()
    before = lab.zeros.read_bytes()
    result = lab.can.save_pair(lab.root, lab.state, PAIR)
    assert result["pair"] == PAIR and not result["provisioned"]
    for pair in [{"left": "NEW-R", "right": "NEW-L"}, dict(PAIR, left="missing"), dict(PAIR, right="NEW-L")]:
        with pytest.raises((ValueError, RuntimeError)) as exc:
            lab.can.save_pair(lab.root, lab.state, pair)
        assert exc.value.not_dispatched is True
    assert json.loads(lab.conf.read_text()) == PAIR
    assert before == lab.zeros.read_bytes()
    assert lab.writes == [] and not lab.allow.exists()


def test_no_permission_rejects_custom_pair_even_if_already_up(lab):
    lab.allow.unlink()
    for name in lab.links:
        lab.links[name] = link(name, True)
    with pytest.raises(RuntimeError, match="install_rebot_can"):
        lab.can.ensure_up(lab.root, lab.state)
    assert not lab.can.status(lab.root)["ready"] and lab.writes == []


def test_historical_pair_can_use_healthy_existing_links_without_install(lab):
    lab.conf.unlink()
    lab.allow.unlink()
    shutil.copyfile(_identity_path().parents[3] / "config/gripper-zero.json", lab.zeros)
    for name, serial in zip(lab.links, STOCK.values()):
        lab.plug(name, serial)
        lab.links[name] = link(name, True)
    result = lab.can.ensure_up(lab.root, lab.state)
    assert result["ready"] and not result["provisioned"] and lab.writes == []
    lab.allow.write_text("{}")
    assert not lab.can.status(lab.root)["ready"]


def test_failed_persistence_keeps_previous_profile(lab, monkeypatch):
    lab.conf.write_text(json.dumps(STOCK))
    def fail(*args):
        raise OSError("disk failure")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(RuntimeError, match="disk failure") as exc:
        lab.can.save_pair(lab.root, lab.state, PAIR)
    assert not getattr(exc.value, "not_dispatched", False)
    assert list(lab.conf.parent.iterdir()) == [lab.conf]
    assert json.loads(lab.conf.read_text()) == STOCK


def live_owner():
    return {"pid": 42, "side_schema": "operator_left_right_v2", "adapter_serials": PAIR,
            "gripper_coordinates": {side: {"zero_native_rad": math.radians(-31.5),
                                           "open_travel_rad": math.radians(392.), "native_rad": .7}
                                    for side in PAIR}}


@pytest.mark.parametrize("legacy", [True, False])
def test_matching_owner_is_reused_read_only(lab, legacy):
    from device_bridges.lerobot.providers.rebot.runtime.src.rebot_vr_mock.rebot_vr_mock.motor_lifecycle import can_ownership
    owner = live_owner()
    if legacy:
        zeros = json.loads(lab.zeros.read_text())
        del zeros["adapters"]["NEW-L"]["open_travel_deg"]
        lab.zeros.write_text(json.dumps(zeros))
        owner["gripper_coordinates"]["left"]["open_travel_rad"] = None
    with can_ownership(lab.state / "can-owner.lock"):
        with pytest.raises(RuntimeError):
            lab.can.planning_preflight(lab.root, lab.state, owner)
        for name in lab.links:
            lab.links[name] = link(name, True)
        assert lab.can.planning_preflight(lab.root, lab.state, owner)["ready"]
    assert lab.writes == []


def test_helper_ack_is_not_proof_of_readiness(lab):
    with pytest.raises(RuntimeError) as exc:
        lab.can.ensure_up(lab.root, lab.state)
    assert not getattr(exc.value, "not_dispatched", False)
    assert lab.writes == [PAIR]


def test_missing_helper_is_confirmed_before_send(lab, monkeypatch):
    monkeypatch.setattr(lab.can, "_request_up", lab.request)
    with pytest.raises(RuntimeError, match="install_rebot_can") as exc:
        lab.can.ensure_up(lab.root, lab.state)
    assert exc.value.not_dispatched is True


@pytest.fixture
def planning(lab, monkeypatch):
    from device_bridges.lerobot.providers.rebot.runtime.tools import planning

    monkeypatch.setattr(planning, "ROOT", lab.root)
    monkeypatch.setattr(planning, "RUNTIME", lab.state)
    monkeypatch.setattr(planning.Manager, "owners", lambda self: [])
    monkeypatch.setattr(planning.Manager, "container_running", lambda self: False)
    monkeypatch.setattr(planning.Manager, "lifecycle_status", lambda *a, **k: None)
    monkeypatch.setattr(planning.Manager, "start_owner", lambda *_: pytest.fail("Owner dispatched"))
    monkeypatch.setattr(planning.Manager, "service", lambda *_: pytest.fail("Service dispatched"))
    monkeypatch.setattr(sys, "argv", ["planning.py", "start"])
    return planning


@pytest.mark.parametrize("saved_span", [392., 270., None])
def test_cold_start_retained_hold_after_travel_removed(lab, planning, capsys, saved_span):
    zeros = json.loads(lab.zeros.read_text())
    del zeros["adapters"]["NEW-L"]["open_travel_deg"]
    lab.zeros.write_text(json.dumps(zeros))
    gripper = {"zero_native": math.radians(-31.5)}
    if saved_span is not None:
        gripper["open_travel_rad"] = math.radians(saved_span)
    lab.state.mkdir()
    (lab.state / "motor-hold-targets.json").write_text(json.dumps({
        "side_schema": "operator_left_right_v2", "adapter_serials": PAIR,
        "arms": {"left": {"gripper": gripper}}}))
    if saved_span == 392.:
        with pytest.raises(SystemExit) as exc:
            planning.main()
        assert exc.value.code == 2
        assert "HOLD" in capsys.readouterr().err
    else:
        for name in lab.links:
            lab.links[name] = link(name, True)
        assert lab.can.ensure_up(lab.root, lab.state)["ready"]
    assert lab.writes == []


@pytest.mark.parametrize("reuse", [False, True])
def test_direct_start_blocks_before_existing_owner_reset_or_cold_dispatch(
        reuse, lab, planning, capsys, monkeypatch):
    if reuse:
        for name in lab.links:
            lab.links[name] = link(name, True)
        monkeypatch.setattr(planning.Manager, "owners", lambda self: [42])
        monkeypatch.setattr(planning.Manager, "container_running", lambda self: True)
        monkeypatch.setattr(planning.Manager, "state", lambda *_: {
            "pid": 42, "side_schema": "operator_left_right_v2", "adapter_serials": STOCK,
            "fault": "previous fault"})
    else:
        lab.links["can0"] = link("can0", True, rate=500_000)
    with pytest.raises(SystemExit) as exc:
        planning.main()
    assert exc.value.code == 2
    assert capsys.readouterr().err.startswith("RS_CAN_PRECHECK_FAILED: ")
    assert lab.writes == []


@pytest.mark.parametrize("side,change", [
    ("left", "closed_native_deg"), ("right", "open_travel_deg"), ("left", "missing"),
    ("right", "missing-reader"), ("right", "removed-travel"),
])
def test_reuse_checks_reader_coordinates_even_without_hold(lab, planning, monkeypatch, capsys, side, change):
    owner = dict(live_owner(), fault="prior fault", released_sides=[side])
    if change == "missing":
        del owner["gripper_coordinates"]
    elif change == "missing-reader":
        del owner["gripper_coordinates"][side]
    else:
        zeros = json.loads(lab.zeros.read_text())
        record = zeros["adapters"][PAIR[side]]
        if change == "removed-travel":
            del record["open_travel_deg"]
        else:
            record[change] += 1
        lab.zeros.write_text(json.dumps(zeros))
    for name in lab.links:
        lab.links[name] = link(name, True)
    monkeypatch.setattr(planning.Manager, "owners", lambda self: [42])
    monkeypatch.setattr(planning.Manager, "container_running", lambda self: True)
    monkeypatch.setattr(planning.Manager, "state", lambda *_: owner)
    with pytest.raises(SystemExit) as exc:
        planning.main()
    assert exc.value.code == 2
    assert "gripper" in capsys.readouterr().err
    assert lab.writes == []


def test_direct_start_verifies_under_planning_lock(lab, planning, monkeypatch):
    from device_bridges.lerobot.providers.rebot.runtime.src.rebot_vr_mock.rebot_vr_mock.motor_lifecycle import can_ownership
    def activate(pair):
        with pytest.raises(RuntimeError), can_ownership(lab.state / "planning-cli.lock"):
            pytest.fail("Missing planning lock")
        for name in lab.links:
            lab.links[name] = link(name, True)
        lab.writes.append(pair)

    def launch(self):
        assert lab.writes == [PAIR]
        raise RuntimeError("simulated post-dispatch failure")

    monkeypatch.setattr(lab.can, "_request_up", activate)
    monkeypatch.setattr(planning.Manager, "start_owner", launch)
    with pytest.raises(RuntimeError, match="post-dispatch"):
        planning.main()


@pytest.mark.parametrize("lost_response", [False, True])
def test_direct_start_does_not_claim_no_dispatch_after_request(lab, planning, monkeypatch, lost_response):
    def activate(pair):
        lab.writes.append(pair)
        if lost_response:
            raise TimeoutError("lost response")

    monkeypatch.setattr(lab.can, "_request_up", activate)
    with pytest.raises(RuntimeError) as exc:
        planning.main()
    assert not getattr(exc.value, "not_dispatched", False)
    assert lab.writes == [PAIR]


@pytest.mark.parametrize("action", ["status", "stop"])
def test_observe_and_shutdown_are_not_gated_by_can(lab, planning, monkeypatch, action):
    lab.conf.write_text("{")
    events = []
    monkeypatch.setattr(planning.Manager, action, lambda self: events.append(action))
    monkeypatch.setattr(sys, "argv", ["planning.py", action])
    planning.main()
    assert events == [action] and lab.writes == []


def test_single_socket_request_and_postcheck(lab, monkeypatch):
    monkeypatch.setattr(lab.can, "_request_up", lab.request)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(lab.can.SOCKET)
        server.listen()
        server.settimeout(1)

        def handle():
            with server.accept()[0] as client:
                client.settimeout(1)
                lab.writes.append(json.loads(client.makefile("rb").readline()))
                for name in lab.links:
                    lab.links[name] = link(name, True)
                client.sendall(b'{"ok":true,"error":""}\n')

        worker = threading.Thread(target=handle)
        worker.start()
        try:
            assert lab.can.ensure_up(lab.root, lab.state)["ready"]
            assert lab.can.ensure_up(lab.root, lab.state)["ready"]
        finally:
            worker.join()
    assert lab.writes == [PAIR]
