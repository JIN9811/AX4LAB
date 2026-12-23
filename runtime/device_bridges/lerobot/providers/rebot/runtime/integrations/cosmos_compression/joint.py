"""Small paired adapter experiment, conditioned on full simulated trajectories."""

import argparse
import subprocess
from pathlib import Path

import numpy as np
import torch

from contracts import (
    digest,
    folds,
    protocol,
    read_trial,
    render_hashes,
    save_json,
    validate_split,
)
from predict36 import (
    DEFAULT_HF,
    clip_indices,
    encode,
    load_predict,
    mechanical_features,
    velocity,
)
from rom import constitutive, observed_grid
from run_experiment import load, read_state, trial


def update_theta(head, base):
    # The same gate used by the video projection moderates the effective constitutive law.
    # Restrict changes to +/- 2% to avoid confounding material identification and image style.
    summary = mechanical_features(base, np.arange(185)).mean(dim=0)
    adjustment = head.gate(summary).tanh()[: len(base)]
    return base * (1.0 + 0.02 * adjustment)


def curve_loss(theta, targets):
    terms = []
    for d, y in targets:
        f, _, _ = constitutive(d, theta, torch)
        err = (f - y) / 10000.0
        step = torch.diff(d)
        work = torch.trapezoid(f, d) / 1000.0
        target_work = torch.trapezoid(y, d) / 1000.0
        terms.append(
            err.square().mean()
            + ((work - target_work) / 250.0) ** 2
            + (torch.relu(-f[1:] * step) / 1000.0).square().mean()
        )
    return torch.stack(terms).mean()


def training_targets(root, label, raw, dev):
    state = read_state(root, label)
    meta = load(root / label / "model.json")
    ids = meta["calibrated_on"]
    if label == "A":
        if ids or raw is not None:
            raise ValueError("No measurement files for A")
        targets = [(state["displacement_mm"], state["force_N"])]
    else:
        if label == "B-fit":
            if ids != list("123"):
                raise ValueError("Incomplete B fit")
        else:
            validate_split(ids, label[-1])
        paths = [trial(raw, i) for i in ids]
        if list(map(digest, paths)) != meta["metadata"]["train_sha256"]:
            raise ValueError("Training provenance mismatch")
        targets = [observed_grid(*read_trial(x)) for x in paths]
    arr = lambda x: torch.as_tensor(x, device=dev, dtype=torch.float32)
    return arr(state["theta"]), [(arr(d), arr(f)) for d, f in targets]


def capture(head):
    return {
        k: v.detach().cpu().clone()
        for k, v in head.named_parameters()
        if v.requires_grad
    }


def restore(head, state):
    params = dict(head.named_parameters())
    if set(state) != set(capture(head)):
        raise ValueError("Adapter keys do not match")
    with torch.no_grad():
        for k, t in state.items():
            params[k].copy_(t)


def train(model, clips, base, targets, steps, seed):
    net, head, text, _vae = model
    params = [p for p in head.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=4.0e-4, weight_decay=0.001)
    gen = torch.Generator(device="cuda").manual_seed(seed)
    logs = []
    for i in range(steps):
        opt.zero_grad(set_to_none=True)
        theta = update_theta(head, base)
        j = i % 2
        z = clips[j]
        noise = torch.randn(z.shape, device=z.device, generator=gen)
        sigma = [0.18, 0.18, 0.32, 0.32, 0.08, 0.08][i % 6]
        x = (1 - sigma) * z + sigma * noise
        x[:, :, 0] = z[:, :, 0]
        pred = velocity(net, head, text, x, sigma, theta, clip_indices()[j])
        flow = (pred[:, :, 1:] - (noise - z)[:, :, 1:]).square().mean()
        physical = curve_loss(theta, targets)
        if i == 0:
            dv = torch.autograd.grad(flow, theta, retain_graph=True)[0].norm().item()
            df = (
                torch.autograd.grad(physical, head.gate.weight, retain_graph=True)[0]
                .norm()
                .item()
            )
            if not (dv > 0 and df > 0):
                raise RuntimeError("Disconnected gradient")
        loss = flow + physical
        loss.backward()
        norm = torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
        opt.step()
        logs.append(
            {
                "step": i,
                "flow": flow.item(),
                "physics": physical.item(),
                "norm": norm.item(),
            }
        )
        if i == 0:
            logs[-1].update(video_to_theta=dv, physics_to_gate=df)
        print("train", logs[-1], flush=True)
    return update_theta(head, base).detach(), logs


@torch.no_grad()
def sample(model, clips, theta, out, seed, sigma, steps):
    net, head, text, vae = model
    gen = torch.Generator(device="cuda").manual_seed(seed)
    frames = []
    previous = None
    for ids, z in zip(clip_indices(), clips):
        noise = torch.randn(z.shape, device=z.device, generator=gen)
        x = (1.0 - sigma) * z + sigma * noise
        anchor = z[:, :, 0] if previous is None else previous
        x[:, :, 0] = anchor
        for s in np.linspace(sigma, 0.0, steps + 1)[:-1]:
            x = x - velocity(net, head, text, x, s, theta, ids) * (sigma / steps)
            x[:, :, 0] = anchor
        rgb = vae.decode(x).float()
        if not rgb.isfinite().all() or rgb.shape[2] != 93:
            raise ValueError("Bad decoder output")
        if ids[0] == 0:
            previous = vae.encode(rgb[:, :, -1:].contiguous()).float()[:, :, 0]
        video = (
            ((rgb[0].permute(1, 2, 3, 0) + 1) * 127.5)
            .clamp(0, 255)
            .byte()
            .cpu()
            .numpy()
        )
        frames.append(video[1:] if frames else video)
        print("decoded through", ids[-1], flush=True)
    rgb = np.concatenate(frames)
    n, h, w, _ = rgb.shape
    if n != 185:
        raise ValueError("Missing frames")
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-r",
            "16",
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-movflags",
            "+faststart",
            "-pix_fmt",
            "yuv420p",
            str(out / "predict.mp4"),
        ],
        input=rgb.tobytes(),
        check=True,
    )


def run(args):
    root = args.root
    torch.manual_seed(3612)
    model = load_predict(args.weights)
    head = model[1]
    a = None
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    for name in ["A", "A-extra", "B-fit", *["B-holdout-" + k for k in folds()]]:
        label = "A" if name == "A-extra" else name
        dest = out / name
        dest.mkdir(exist_ok=True)
        if name != "A":
            restore(head, a)
        print("condition", name, flush=True)
        base, targets = training_targets(
            root, label, None if label == "A" else args.raw, "cuda"
        )
        source = render_hashes(root / label)
        if source != load(root / label / "render.json")["input_digests"]:
            raise ValueError("Synthetic frames changed since render")
        clips = [
            encode(root / label, ids, model[3], (args.width, args.height))
            for ids in clip_indices()
        ]
        if source != render_hashes(root / label):
            raise ValueError("Synthetic frames changed during encoding")
        theta, logs = train(
            model, clips, base, targets, args.updates, 3612 if name == "A" else 3613
        )
        if name == "A":
            a = capture(head)
        torch.save(capture(head), dest / "adapter.pt")
        d = theta.new_tensor(protocol()["displacement_mm"])
        f, crush, dens = constitutive(d, theta, torch)
        np.savez(
            dest / "state.npz",
            displacement_mm=np.asarray(protocol()["displacement_mm"]),
            time_s=protocol()["time_s"],
            force_N=f.cpu().numpy(),
            theta=theta.cpu().numpy(),
            collapse_strain=crush.cpu().numpy(),
            densification_term=dens.cpu().numpy(),
        )
        sample(model, clips, theta, dest, 3614, args.sigma, args.steps)
        save_json(
            dest / "record.json",
            {
                "label": name,
                "teacher": "unvalidated reduced model",
                "forecast": "Cosmos Predict2.5 2B, low-noise synthetic video conditioning, empty text",
                "pretrained_revision": args.weights.name,
                "start_adapter": None if name == "A" else digest(out / "A/adapter.pt"),
                "training": logs,
                "calibrated_on": load(root / label / "model.json")["calibrated_on"],
                "source_geometry": digest(root / label / "rollout.npz"),
                "input_digests": source,
                "input_digests_at": "encoding",
                "video_sha256": digest(dest / "predict.mp4"),
                "adapter_sha256": digest(dest / "adapter.pt"),
                "state_sha256": digest(dest / "state.npz"),
                "next_clip_condition": "previous generated RGB re-encoded",
                "sigma": args.sigma,
                "steps": args.steps,
                "seed": 3614,
                "real_video_accuracy": None,
                "width": args.width,
                "height": args.height,
                "clip_ranges": [[0, 92], [92, 184]],
                "frames": 185,
            },
        )
        print("finished", name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("root", "raw", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--weights", type=Path, default=DEFAULT_HF)
    parser.add_argument("--updates", type=int, default=6)
    parser.add_argument("--sigma", type=float, default=0.18)
    parser.add_argument("--steps", type=int, default=4)
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--height", type=int, default=144)
    run(parser.parse_args())
