import numpy as np
import pytest

from .study import PROTOCOL, design, digest, save


def test_proposal_matches_parent_and_mesh(tmp_path):
    from .bridge import binding

    p = tmp_path / "candidate.stl"
    p.write_bytes(b"dummy")
    proposal = {
        "parent_sha256": "1234",
        "protocol": PROTOCOL,
        "index": 3,
        "parameters": design(3),
        "stl_sha256": digest(p),
        "hardware_action": None,
        "status": "offline_candidate",
    }
    save(tmp_path / "proposal.json", proposal)
    assert binding(tmp_path, "1234") == 3
    with pytest.raises(ValueError):
        binding(tmp_path, "1235")
    p.write_bytes(b"changed")
    with pytest.raises(ValueError):
        binding(tmp_path, "1234")


def test_derived_density_and_isaac_records():
    from .bridge import episode, fractions

    phi = fractions(0.209)
    assert phi.shape == (25,) and phi[12] == 0.209
    assert np.all(np.diff(phi.reshape(5, 5), axis=1) > 0)
    assert np.all(np.diff(phi.reshape(5, 5), axis=0) < 0)
    data = episode((20.0, 1.2), np.ones(361), np.ones(361) * 200)
    assert data["actions"].shape == (1, 2)
    assert data["obs"]["goal_N"].shape == (1, 360)
    assert data["rewards"].item() < 0
