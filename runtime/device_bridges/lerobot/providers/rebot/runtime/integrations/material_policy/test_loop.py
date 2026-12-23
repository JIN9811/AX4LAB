from pathlib import Path

import numpy as np
import pytest
import torch

from .study import ACTIONS, REFERENCE, D, measurement, read_target


def test_screened_simulation_recomputed(tmp_path):
    from .study import MESH_HASH, digest, save, teacher

    path = tmp_path / "forces.csv"
    np.savetxt(path, np.array([D, 100 * D, 10 * D, D * 0, D * 0]).T, delimiter=",")
    save(
        tmp_path / "audit-revised.json",
        {
            "checks": dict.fromkeys(
                ["complete", "load", "balance", "contact", "quasistatic"], True
            ),
            "passed": True,
            "eligible_teacher": True,
            "mesh_sha256": MESH_HASH,
            "forces_sha256": digest(path),
        },
    )
    assert teacher(tmp_path)[1] is None


def test_design_loop(tmp_path):
    from .loop import Engine, answer, folds, publish, restore
    from .study import digest

    torch.manual_seed(8)
    target = read_target(Path(__file__).with_name("example_target.csv"))
    engine = Engine(
        np.linspace(0.18, 0.24, len(ACTIONS)), torch.randn(len(ACTIONS), 2048)
    )
    engine.learn()
    base = answer(engine, target)
    assert base["hardware_action"] is None
    assert len(base["ranked"]) == 25
    assert base["ranked"][0]["probability"] >= base["ranked"][1]["probability"]
    p = tmp_path / "v0"
    publish(p, engine, target, {"notes": "test"})
    with pytest.raises(FileExistsError):
        publish(p, engine, target, {})
    h = digest(p / "models.pt")
    model, goal, _meta = restore(p)
    assert np.allclose(goal, target)
    assert answer(model, target)["ranked"][0] == base["ranked"][0]
    trial = tmp_path / "trial.csv"
    trial.write_text(
        "Time,Load,Disp,Table\nsec,N,mm,mm\n"
        + "".join(f"{d * 30},{d * 140},{d},{d}\n" for d in D)
    )
    sample = measurement(trial, "example", REFERENCE)
    changes = model.learn(sample)
    assert (
        changes["world_L2"] > 0
        and changes["actor_L2"] > 0
        and changes["adapter_L2"] > 0
    )
    with pytest.raises(ValueError, match="duplicate"):
        model.learn(sample)
    assert digest(p / "models.pt") == h
    with pytest.raises(ValueError):
        folds([sample, sample], model)
    (p / "models.pt").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="hash"):
        restore(p)
