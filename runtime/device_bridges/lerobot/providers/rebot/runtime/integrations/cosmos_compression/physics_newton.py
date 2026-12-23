"""Offline Newton MPM numerical tests. Impulses on the plates, no force rescaling."""

import argparse
from pathlib import Path

import numpy as np

if __package__:
    from .contracts import digest, geometry, protocol, save_json
else:
    from contracts import digest, geometry, protocol, save_json


def particles(v, tets, subdivision=1):
    corners = v[tets]
    volume = np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6
    if np.any(volume <= 0):
        raise ValueError("Degenerate tetrahedron")
    if subdivision == 1:
        return corners.mean(1), volume
    if subdivision != 4:
        raise ValueError("Use centroid or four-point quadrature")
    weights = np.eye(4) / np.sqrt(5) + (1 - 1 / np.sqrt(5)) / 4
    return (weights @ corners).reshape(-1, 3), np.repeat(volume / 4, 4)


def audit(d, top, bottom, penetration, ke, end=36.0):
    data = np.asarray([d, top, bottom, penetration, ke], dtype=float)
    if not np.isfinite(data).all() or data.shape[1] < 2:
        return {"passed": False, "error": "nonfinite_or_incomplete"}
    d, top, bottom, penetration, ke = data
    f = (top + bottom) / 2
    # Only the upper plate moves. External work is a diagnostic proxy for
    # internal work and does not establish an energy balance.
    work = np.cumsum((top[1:] + top[:-1]) * 0.0005 * np.diff(d))
    loaded = f > max(1.0e-6, 0.01 * f.max())
    residual = float(
        np.max(np.abs(top[loaded] - bottom[loaded]) / f[loaded], initial=0)
    )
    ratio = float(np.max(ke[1:] / np.maximum(work, 1.0e-10)))
    checks = {
        "complete": bool(
            abs(d[0]) < 1.0e-8 and abs(d[-1] - end) < 1.0e-7 and (np.diff(d) > 0).all()
        ),
        "load": bool(
            loaded.any() and work[-1] > 0 and min(top.min(), bottom.min()) >= -1.0e-6
        ),
        "balance": residual <= 0.02,
        "contact": bool(penetration.max() <= 0.1),
        "quasistatic": ratio <= 0.01,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "work_J": float(work[-1]),
        "work_basis": "moving upper platen, external only",
        "max_relative_imbalance": residual,
        "max_particle_center_penetration_mm": float(penetration.max()),
        "max_kinetic_over_work": ratio,
    }


def run(args):
    import newton
    import warp as wp
    from newton.solvers import SolverImplicitMPM as MPM

    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    p = protocol()
    if args.mesh:
        v, tet = geometry(args.mesh)
        q, volume = particles(v, tet, args.quadrature)
        if args.uniform:
            import sys

            sys.path.append(str(args.vendor))
            import pyvista as pv

            faces = np.load(args.mesh)["faces"]
            surface = pv.PolyData(v, np.c_[np.full(len(faces), 3), faces].ravel())
            mask = surface.voxelize_binary_mask(dimensions=(100, 100, 100))
            q = mask.points[mask.active_scalars.astype(bool)]
            print(
                "voxelization volume ratio",
                len(q) * 0.0005**3 / volume.sum(),
                flush=True,
            )
            volume = np.full(len(q), volume.sum() / len(q))
        height, stroke = 0.05, 0.036
    else:
        height, stroke = 0.01, 0.0001
        x = (np.arange(20) + 0.5) * 0.0005
        q = np.stack(np.meshgrid(x - 0.005, x - 0.005, x), axis=-1).reshape(-1, 3)
        volume = np.full(len(q), 0.0005**3)
    builder = newton.ModelBuilder()
    MPM.register_custom_attributes(builder)
    mass = p["density_kg_m3"] * volume
    # mm, g, ms: stress in MPa and impulse in g mm/ms. SI remains available for comparison.
    scale = 1000.0 if args.units == "mm" else 1.0
    builder.add_particles(
        pos=q * scale,
        vel=np.zeros_like(q),
        mass=mass * scale,
        radius=0.5 * np.cbrt(volume) * scale,
    )
    poses = np.array(
        [[0, 0, z * scale, 0, 0, 0, 1] for z in [-0.005, height + 0.005]],
        dtype=np.float32,
    )
    for pose in poses:
        b = builder.add_body(
            xform=wp.transform(wp.vec3(*pose[:3]), wp.quat_identity()),
            is_kinematic=True,
        )
        builder.add_shape_box(
            body=b,
            hx=0.08 * scale,
            hy=0.08 * scale,
            hz=0.005 * scale,
            cfg=newton.ModelBuilder.ShapeConfig(
                density=0.0, mu=p["trial_mu"] if args.mesh else 0.0
            ),
        )
    model = builder.finalize(device="cuda:0")
    model.set_gravity((0.0, 0.0, 0.0))
    m = model.mpm
    m.young_modulus.fill_(p["E_Pa"] / scale**2)
    m.poisson_ratio.fill_(p["nu"])
    m.yield_pressure.fill_(p["trial_pressure_Pa"] / scale**2)
    m.yield_stress.fill_(p["trial_shear_yield_Pa"] / scale**2)
    m.tensile_yield_ratio.fill_(1.0)
    m.friction.fill_(0.0)
    cfg = MPM.Config()
    cfg.voxel_size = args.voxel_mm / 1000 * scale
    cfg.grid_type = "sparse"
    cfg.integration_scheme = args.integration
    cfg.air_drag = args.air_drag
    cfg.transfer_scheme = args.transfer
    cfg.collider_basis = args.basis
    cfg.solver = args.solver
    cfg.collider_velocity_mode = "forward"
    cfg.warmstart_mode = "particles"
    cfg.max_iterations = args.iterations
    cfg.tolerance = 1.0e-5
    solver = MPM(model, config=cfg)
    a, b = model.state(), model.state()
    dt = args.dt
    qd = np.zeros((2, 6), np.float32)
    schedule = np.linspace(0.0, 1.0, args.steps + 1)
    if args.ramp:
        schedule = schedule**2 * (3 - 2 * schedule)
    schedule *= stroke
    rows = [[0.0] * 5]
    np.savez_compressed(out / "initial.npz", positions=q.astype(np.float32), mass=mass)
    for i in range(args.steps):
        poses[1, 2] = (height + 0.005 - schedule[i]) * scale
        qd[1, 2] = -(schedule[i + 1] - schedule[i]) / dt
        a.body_q.assign(poses)
        a.body_qd.assign(qd)
        solver.step(a, b, None, None, dt * scale)
        a, b = b, a
        imp, _, ids = solver.collect_collider_impulses(a)
        ix = ids.numpy()
        valid = ix >= 0
        bodies = solver.collider_body_index.numpy()[ix[valid]]
        reaction = imp.numpy()[valid, 2].astype(float) / (dt * scale)
        pos, vel = a.particle_q.numpy() / scale, a.particle_qd.numpy()
        d = schedule[i + 1]
        pen = max(0.0, -pos[:, 2].min(), pos[:, 2].max() - (height - d))
        rows.append(
            [
                d * 1000,
                reaction[bodies == 1].sum(),
                -reaction[bodies == 0].sum(),
                pen * 1000,
                0.5 * (mass * (vel**2).sum(1)).sum(),
            ]
        )
        if i == 0 or (i + 1) % max(1, args.steps // 184) == 0 or i + 1 == args.steps:
            print(i + 1, *map(float, rows[-1]), flush=True)
            np.savetxt(
                out / "forces.csv",
                rows,
                delimiter=",",
                header="d_mm,top_N,bottom_N,penetration_mm,ke_J",
            )
            if args.mesh:
                np.save(out / f"q-{i + 1:05d}.npy", pos)
        if not np.isfinite(rows[-1]).all() or not np.isfinite(pos).all():
            break
    np.savetxt(
        out / "forces.csv",
        rows,
        delimiter=",",
        header="d_mm,top_N,bottom_N,penetration_mm,ke_J",
    )
    np.savez_compressed(
        out / "final.npz",
        positions=pos,
        velocity=vel,
        elastic=a.mpm.particle_elastic_strain.numpy(),
        Jp=a.mpm.particle_Jp.numpy(),
        stress_Pa=a.mpm.particle_stress.numpy() * scale**2,
    )
    result = audit(*np.asarray(rows).T, end=stroke * 1000)
    if not args.mesh:
        result["coupon_linear_reference_N"] = p["E_Pa"] * 0.01**2 * stroke / height
        result["coupon_relative_error"] = abs(
            rows[-1][1] / result["coupon_linear_reference_N"] - 1.0
        )
        result["passed"] &= bool(result["coupon_relative_error"] < 0.1)
    result.update(
        newton_version=newton.__version__,
        config={k: str(v) for k, v in vars(args).items()},
        mesh_sha256=digest(args.mesh) if args.mesh else None,
        mass_kg=float(mass.sum()),
        accelerated_mean_speed_mm_s=float(stroke * 1000 / (args.steps * dt)),
        eligible_teacher=False,
    )
    save_json(out / "audit.json", result)
    print(result)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--mesh", type=Path)
    cli.add_argument("--steps", type=int, default=20)
    cli.add_argument("--voxel-mm", type=float, default=1.0)
    cli.add_argument("--iterations", type=int, default=100)
    cli.add_argument("--quadrature", type=int, default=1)
    cli.add_argument("--dt", type=float, default=0.001)
    cli.add_argument("--integration", default="pic", choices=["pic", "gimp"])
    cli.add_argument("--solver", default="auto")
    cli.add_argument("--ramp", action="store_true")
    cli.add_argument("--units", choices=["mm", "m"], default="m")
    cli.add_argument("--uniform", action="store_true")
    cli.add_argument("--vendor", type=Path)
    cli.add_argument("--air-drag", type=float, default=0.0)
    cli.add_argument("--transfer", default="apic", choices=["apic", "pic"])
    cli.add_argument("--basis", default="S2", choices=["S2", "Q1", "pic"])
    run(cli.parse_args())
