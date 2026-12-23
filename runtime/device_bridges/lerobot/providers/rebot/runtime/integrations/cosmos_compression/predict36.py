"""Offline Cosmos Predict2.5 2B flow adapter experiment, driven by simulated future states.
A low-noise video-to-video rollout is conditioned on synthetic images, never target recordings.
"""

from pathlib import Path

import numpy as np
import torch
from torch import nn

from contracts import protocol
from rom import constitutive
from run_experiment import load, read_state

DEFAULT_HF = (
    Path.home()
    / ".cache/huggingface/hub/models--nvidia--Cosmos-Predict2.5-2B/snapshots/85f8ae7bfe8f5525c8d103429524dcf12f98bf7b"
)


def clip_indices():
    return [np.arange(93), np.arange(92, 185)]


def check_source(meta):
    if (
        meta.get("source") != "reduced_kinematic_proxy"
        or meta.get("frames") != 185
        or meta.get("physical_duration_s") != 1080
    ):
        raise ValueError("Requires complete synthetic renders")


def mechanical_features(theta, frames):
    d = theta.new_tensor(protocol()["video_mm"])[frames[::4]]
    f, crush, dense = constitutive(d, theta, torch)
    return torch.stack((d / 36, (50 - d) / 50, f / 10000, crush, dense), dim=-1)


class CoupledProjection(nn.Module):
    """Rank-r update to the actual DiT output projection, gated by per-frame mechanics."""

    def __init__(self, base, rank=8):
        super().__init__()
        self.base = base.requires_grad_(False)
        self.down = nn.Linear(base.in_features, rank, bias=False)
        self.up = nn.Linear(rank, base.out_features, bias=False)
        self.gate = nn.Linear(5, rank)
        nn.init.normal_(self.up.weight, std=0.002)
        self.features = None

    def forward(self, x):
        h = self.down(x.float())
        if self.features is None or h.shape[1] != len(self.features):
            raise ValueError("Mechanical condition must match the latent timeline")
        g = 1.0 + torch.tanh(self.gate(self.features.float()))[None, :, None, None, :]
        return self.base(x.to(self.base.weight.dtype)) + self.up(h * g).to(x.dtype)


def load_predict(folder):
    from cosmos_predict2._src.predict2.configs.video2world.defaults.net import (
        COSMOS_V1_2B_NET_MININET,
    )
    from cosmos_predict2._src.predict2.networks.minimal_v1_lvg_dit import (
        MinimalV1LVGDiT,
    )
    from cosmos_predict2._src.predict2.tokenizers.wan2pt1 import WanVAE

    weights = (
        folder / "base/post-trained/81edfebe-bd6a-4039-8c1d-737df1a790bf_ema_bf16.pt"
    )
    checkpoint = torch.load(weights, map_location="cpu", weights_only=True, mmap=True)
    opts = dict(COSMOS_V1_2B_NET_MININET)
    opts.pop("_target_")
    from cosmos_predict2._src.predict2.networks.minimal_v4_dit import (
        CheckpointMode,
        SACConfig,
    )

    opts["sac_config"] = SACConfig(mode=CheckpointMode.NONE)
    opts.update(
        atten_backend="torch",
        rope_enable_fps_modulation=False,
        rope_h_extrapolation_ratio=3.0,
        rope_w_extrapolation_ratio=3.0,
        use_crossattn_projection=True,
        crossattn_proj_in_channels=100352,
        crossattn_emb_channels=1024,
        timestep_scale=0.001,
        use_wan_fp32_strategy=True,
    )
    with torch.device("meta"):
        net = MinimalV1LVGDiT(**opts)
    keys = {k.removeprefix("net."): v for k, v in checkpoint.items()}
    missing, unexpected = net.load_state_dict(keys, strict=False, assign=True)
    mismatch = [
        n for n in list(missing) + list(unexpected) if not n.endswith("._extra_state")
    ]
    if mismatch:
        raise ValueError(f"Unexpected checkpoint mismatch {mismatch[:8]}")
    net = net.eval().requires_grad_(False).cuda().bfloat16()
    net.t_embedder.float()
    net.t_embedding_norm.float()
    net.final_layer.adaln_modulation.float()
    for block in net.blocks:
        block.adaln_modulation_self_attn.float()
        block.adaln_modulation_cross_attn.float()
        block.adaln_modulation_mlp.float()
    update = CoupledProjection(net.final_layer.linear.float()).cuda()
    net.final_layer.linear = update
    text = (
        torch.load(
            folder / "robot/action-cond/cr1_empty_string_text_embeddings.pt",
            map_location="cpu",
            weights_only=True,
        )
        .cuda()
        .bfloat16()
    )
    vae = WanVAE(vae_pth=str(folder / "tokenizer.pth"), is_amp=False)
    print("Loaded", weights, flush=True)
    return net, update, text, vae


@torch.autocast("cuda", dtype=torch.bfloat16)
def velocity(net, update, text, z, sigma, theta, frames):
    update.features = mechanical_features(theta, frames)
    mask = torch.zeros_like(z[:, :1])
    mask[:, :, 0] = 1
    time = torch.full((1, z.shape[2]), float(sigma) * 1000.0, device=z.device)
    time[:, 0] = 0.0
    padding = torch.zeros((1, 1, z.shape[3] * 8, z.shape[4] * 8), device=z.device)
    return net(
        x_B_C_T_H_W=z.bfloat16(),
        timesteps_B_T=time,
        crossattn_emb=text,
        condition_video_input_mask_B_C_T_H_W=mask,
        padding_mask=padding.bfloat16(),
        fps=torch.tensor([16.0], device=z.device),
    ).float()


def encode(path, frames, vae, shape):
    import cv2

    check_source(load(path / "render.json"))
    rgb = np.array(
        [
            cv2.resize(
                cv2.imread(str(path / "frames" / f"{i:04d}.png")),
                shape,
                interpolation=cv2.INTER_AREA,
            )
            for i in frames
        ]
    )
    x = (
        torch.from_numpy(rgb[:, :, :, ::-1].copy())
        .permute(3, 0, 1, 2)[None]
        .cuda()
        .float()
        / 127.5
        - 1
    )
    return vae.encode(x).float()


def probe(root, weights):
    torch.manual_seed(3612)
    net, head, text, vae = load_predict(weights)
    ids = clip_indices()[0]
    z = encode(root / "A", ids, vae, (192, 112))
    print(z.shape, flush=True)
    th = torch.tensor(
        read_state(root, "A")["theta"],
        device="cuda",
        dtype=torch.float32,
        requires_grad=True,
    )
    v = velocity(net, head, text, z, 0.2, th, ids)
    loss = v.square().mean()
    loss.backward()
    print("probe", loss.item(), th.grad, head.up.weight.grad.norm().item(), flush=True)
