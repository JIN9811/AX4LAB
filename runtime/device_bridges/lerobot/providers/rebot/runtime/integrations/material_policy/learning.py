"""One-step model-based design. Force in kN, work in J and stroke in mm."""

import numpy as np
import torch
from integrations.cosmos_compression import rom
from physicsnemo.models.mlp import FullyConnected
from torch import nn

from .study import ACTIONS, REFERENCE, D


def weights(module):
    return torch.cat([x.detach().flatten() for x in module.parameters()]).clone()


def dist(module, prev):
    return float(torch.linalg.vector_norm(weights(module) - prev))


def geometry():
    return (torch.tensor(ACTIONS) - torch.tensor([20.0, 1.2])) / torch.tensor(
        [2.0, 0.2]
    )


class World(nn.Module):
    """Constrained effective crush law. The reference point is the uncalibrated ROM."""

    def __init__(self, phi):
        super().__init__()
        self.register_buffer(
            "prior",
            torch.tensor(np.array([rom.prior(p) for p in phi]), dtype=torch.float32),
        )
        self.register_buffer(
            "features",
            torch.cat(
                [
                    geometry(),
                    torch.tensor((phi - 0.21) / 0.05, dtype=torch.float32)[:, None],
                ],
                1,
            ),
        )
        self.register_buffer("transfer", torch.zeros(len(ACTIONS), len(ACTIONS)))
        self.register_buffer("mm", torch.tensor(D, dtype=torch.float32))
        self.net = FullyConnected(
            in_features=3, out_features=7, num_layers=2, layer_size=24
        )
        for p in self.net.final_layer.parameters():
            nn.init.zeros_(p)

    def coefficients(self):
        # Smooth bounded corrections near measured designs. Positive stiffness, yield,
        # decay width and hardening. Allow a nonnegative platen seating distance.
        r = self.transfer @ torch.tanh(self.net(self.features))
        base = self.prior
        return torch.stack(
            [
                base[:, 0] * torch.exp(1.3 * r[:, 0]),
                base[:, 1] * torch.exp(0.7 * r[:, 1]),
                base[:, 2] + 0.48 * r[:, 2],
                base[:, 3] * torch.exp(1.3 * r[:, 3]),
                base[:, 4] + 0.18 * r[:, 4],
                base[:, 5] * torch.exp(1.5 * r[:, 5]),
                torch.clamp(1.5 * r[:, 6], min=0.0),
            ],
            1,
        )

    def forward(self):
        theta = self.coefficients().T[:, :, None]
        return rom.constitutive(self.mm, theta, xp=torch)[0] * 0.001


def update_world(world, rows, simulation=None, steps=240):
    idx = [r["index"] for r in rows]
    if any(i not in range(len(ACTIONS)) for i in idx):
        raise ValueError("Unknown action")
    y = torch.tensor([r["force"] for r in rows], dtype=torch.float32) * 0.001
    if simulation is not None:
        idx.append(REFERENCE)
        y = torch.cat(
            [
                y.reshape(-1, 360),
                torch.tensor(simulation[None, 1:], dtype=torch.float32) * 0.001,
            ]
        )
    if (
        not idx
        or y.shape != (len(idx), 360)
        or not torch.isfinite(y).all()
        or y.min() < 0
    ):
        raise ValueError("Invalid observations")
    # Use distance to the nearest known design as a transfer heuristic, not a calibrated variance.
    anchors = sorted(set(idx))
    d2 = (geometry()[:, None, :] - geometry()[anchors]).square().sum(2)
    # An unobserved design must not acquire slopes from unidentified network
    # directions. Interpolate only the identified shifts, retaining exact knots.
    neighbors = torch.softmax(-4 * d2, dim=1)
    neighbors[anchors] = torch.eye(len(anchors))
    world.transfer.zero_()
    world.transfer[:, anchors] = neighbors * torch.exp(-0.5 * d2.amin(1, keepdim=True))
    opt = torch.optim.Adam(world.parameters(), lr=0.018)
    for _ in range(steps):
        pred = world()[idx, 1:]
        err = pred - y
        work_error = torch.trapezoid(err, dx=0.1) / 35.9
        loss = err.square().mean() + 0.25 * work_error.square().mean()
        loss = loss + 0.006 * torch.tanh(world.net(world.features)).square().mean()
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(world.parameters(), 2.0, error_if_nonfinite=True)
        opt.step()
    if not torch.isfinite(world()).all():
        raise ValueError("Nonfinite response")


def utility(goals, curves):
    # All actions are cheap to evaluate. Dense rewards avoid sampling noise.
    err = goals[:, None, 1:] - curves[None, :, 1:]
    return -(
        err.square().mean(-1) + 0.25 * (torch.trapezoid(err, dx=0.1) / 35.9).square()
    )


class Actor(nn.Module):
    """Goal-conditioned energy policy with a rank-eight Cosmos readout."""

    def __init__(self, context):
        super().__init__()
        x = context.float()
        self.register_buffer("context", nn.functional.normalize(x - x.mean(0), dim=-1))
        self.register_buffer("variables", geometry())
        self.adapter = nn.Linear(x.shape[-1], 8, bias=False)
        self.key = nn.Sequential(nn.Linear(10, 48), nn.SiLU(), nn.Linear(48, 360))

    def prototypes(self, ablate=False):
        z = self.adapter(self.context)
        if ablate:
            z = torch.zeros_like(z)
        u = self.key(torch.cat([self.variables, torch.tanh(z)], 1))
        return nn.functional.pad(6.0 * nn.functional.softplus(u), (1, 0))

    def forward(self, goals, ablate=False):
        return utility(goals, self.prototypes(ablate)) / 0.15


def update_actor(actor, curves, steps=210):
    # Fit a standalone action policy to soft optimal decisions for a family of
    # target curves. Neither measured test curves nor the CLI target are labels.
    with torch.no_grad():
        curves = curves.detach()
        goals = torch.cat([curves, curves * 0.93, curves * 1.07])
        target = torch.softmax(utility(goals, curves) / 0.15, dim=1)
    opt = torch.optim.AdamW(actor.parameters(), lr=0.004, weight_decay=0.01)
    for _ in range(steps):
        keys = actor.prototypes()
        logits = utility(goals, keys) / 0.15
        loss = (
            nn.functional.cross_entropy(logits, target)
            + 0.8 * (keys - curves).square().mean()
        )
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(actor.parameters(), 5.0, error_if_nonfinite=True)
        opt.step()
    if not torch.isfinite(actor(goals)).all():
        raise ValueError("Nonfinite policy")
