"""Exercise model residency without loading model weights or contacting ROS."""
from pathlib import Path
import sys

import pytest

from grasp_model_pool import ModelPool


@pytest.fixture
def commands(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text("""import argparse, json, socket
p = argparse.ArgumentParser()
p.add_argument('--fd', type=int)
p.add_argument('--config')
a = p.parse_args()
with socket.socket(fileno=a.fd).makefile('rwb', buffering=0) as stream:
    stream.write(b'{"ok":true}\\n')
    for line in stream:
        args = json.loads(line)['argv']
        if args == ['crash']:
            break
        ok = not args or args == [a.config]
        stream.write(json.dumps({'ok': ok, 'error': 'incorrect config'}).encode() + b'\\n')
""")
    command = [sys.executable, str(worker)]
    return {"graspnet": command, "yolo": command, "foundationpose": [*command, "--config", "old"]}


@pytest.fixture
def pool(commands, tmp_path):
    instance = ModelPool("graspnet", commands, tmp_path / "models.log")
    try:
        yield instance
    finally:
        instance.close()


def test_status_exposes_model_versions_and_supported_backend_requirements(commands, tmp_path):
    pool = ModelPool("graspnet", commands, tmp_path / "log", versions={"yolo": "weights-v4"})
    status = pool.status()
    assert status["backends"] == {
        "graspnet": ["graspnet"], "yolo_obb": ["yolo"],
        "yolo_foundationpose": ["yolo", "foundationpose"],
    }
    assert status["models"]["yolo"]["version"] == "weights-v4"
    assert status["models"]["graspnet"]["version"] is None
    assert all(not model["loaded"] and model["pid"] is None for model in status["models"].values())


def test_backend_selection_and_group_load_unload_preserve_other_residents(pool):
    pool.load()
    grasp_pid = pool.status()["models"]["graspnet"]["pid"]
    pool.load("yolo")
    yolo_pid = pool.status()["models"]["yolo"]["pid"]
    pool.select_backend("yolo_foundationpose")
    assert pool.status()["state"] == "partial"
    pool.load()
    assert pool.status()["state"] == "ready"
    assert pool.status()["models"]["yolo"]["pid"] == yolo_pid
    fp_pid = pool.status()["models"]["foundationpose"]["pid"]
    pool.unload("yolo")
    assert pool.status()["state"] == "partial"
    assert pool.status()["models"]["foundationpose"]["pid"] == fp_pid
    pool.unload()
    assert pool.status()["state"] == "unloaded"
    assert pool.status()["models"]["graspnet"]["pid"] == grasp_pid
    pool.close()
    assert not Path(f"/proc/{grasp_pid}").exists()
    assert not Path(f"/proc/{fp_pid}").exists()
    assert not Path(f"/proc/{yolo_pid}").exists()


def test_failed_load_preserves_residents_and_only_affects_dependent_backends(commands, tmp_path):
    commands["foundationpose"] = ["/bin/false"]
    pool = ModelPool("graspnet", commands, tmp_path / "log")
    try:
        pool.load()
        pool.load("yolo")
        yolo_pid = pool.status()["models"]["yolo"]["pid"]
        with pytest.raises(RuntimeError, match="foundationpose"):
            pool.load("foundationpose")
        assert pool.status()["state"] == "ready" and not pool.status()["error"]
        assert pool.status()["models"]["foundationpose"]["error"]
        pool.select_backend("yolo_foundationpose")
        assert pool.status()["state"] == "error"
        with pytest.raises(RuntimeError, match="foundationpose"):
            pool.load()
        assert pool.status()["models"]["yolo"]["pid"] == yolo_pid
        pool.select_backend("yolo_obb")
        assert pool.status()["state"] == "ready"
    finally:
        pool.close()


def test_fatal_inference_error_releases_only_its_worker(pool):
    pool.select_backend("yolo_foundationpose")
    pool.load()
    yolo_pid = pool.status()["models"]["yolo"]["pid"]
    with pytest.raises(RuntimeError, match="interrupted"):
        pool.infer("foundationpose_infer.py", ["crash"], 2, lambda: False)
    assert pool.status()["state"] == "error"
    assert pool.status()["models"]["yolo"]["pid"] == yolo_pid
    pool.load("foundationpose")
    assert pool.status()["state"] == "ready"
    assert pool.status()["models"]["yolo"]["pid"] == yolo_pid


@pytest.mark.parametrize("preload", [True, False])
def test_inactive_foundationpose_receives_committed_stl_on_current_or_next_load(pool, preload):
    if preload:
        pool.load("foundationpose")
    with pool.prepare_foundation_config("new"):
        pass
    pool.select_backend("yolo_foundationpose")
    pool.load()
    pool.infer("foundationpose_infer.py", ["new"], 2, lambda: False)


def test_unsupported_selections_do_not_change_pool(pool):
    pool.load()
    before = pool.status()
    for change in (pool.select_backend, pool.load, pool.unload):
        with pytest.raises(ValueError):
            change("unknown")
        assert pool.status() == before
