import numpy as np
import pytest
import torch

from .study import ACTIONS, REFERENCE, D


def test_update_identification_and_actor():
    from integrations.cosmos_compression.rom import force, prior

    from .learning import Actor, World, dist, update_actor, update_world, weights

    torch.manual_seed(3)
    phi = np.array([0.21 * (w / 1.2) * (20 / c) for c, w in ACTIONS])
    x = torch.from_numpy(np.random.default_rng(0).normal(size=(25, 2048))).float()
    world = World(phi)
    actor = Actor(x)
    a = world().detach()
    assert a.shape == (len(ACTIONS), len(D))
    assert torch.allclose(
        a[REFERENCE], torch.tensor(force(D, prior(0.21)) / 1000).float(), atol=0.0001
    )
    update_actor(actor, a)
    old_w, old_p = weights(world), weights(actor.adapter)
    obs = a[REFERENCE, 1:] * 0.72
    row = {"name": "one", "index": REFERENCE, "force": (obs * 1000).tolist()}
    update_world(world, [row])
    b = world().detach()
    assert torch.all(b >= 0) and torch.all(b[:, 0] == 0)
    assert (
        torch.mean((b[REFERENCE, 1:] - obs) ** 2)
        < torch.mean((a[REFERENCE, 1:] - obs) ** 2) * 0.15
    )
    assert dist(world, old_w) > 0
    # Equal distances to the sole measured geometry must transfer exactly the
    # same normalized correction, regardless of untrained MLP directions.
    factors = world.coefficients()[:, 0] / world.prior[:, 0]
    assert abs(float((factors[7] - factors[17]).detach())) < 1.0e-6
    update_actor(actor, b)
    assert dist(actor.adapter, old_p) > 1e-6
    goals = torch.stack([b[0], b[-1]])
    logits = actor(goals)
    assert logits[0].argmax() != logits[1].argmax()
    assert not torch.allclose(logits, actor(goals, ablate=True))
    assert actor(goals).shape == (2, 25)
    assert torch.equal(world().detach(), b)


def test_immutable_state_rejects_unknown_action():
    from .learning import World, dist, update_world, weights

    w = World(np.full(25, 0.21))
    old = weights(w)
    with pytest.raises(ValueError):
        update_world(w, [{"index": -1, "force": [5000.0] * 360}])
    assert dist(w, old) == 0
