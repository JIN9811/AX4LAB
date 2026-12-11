#!/usr/bin/env python3
"""Load an aligned B601 scene in Isaac Lab and optionally export a Cosmos start image."""
import argparse
import hashlib
import json
from pathlib import Path

from isaac_workcell import SCENE_URL, VIRTUAL_LAB, read_scene, write_stage


def export_start_image(stage, output, snapshot):
    import omni.replicator.core as rep
    from PIL import Image
    from pxr import Gf, UsdGeom

    camera = UsdGeom.Camera.Define(stage, "/World/AX4LABCamera")
    eye, target = Gf.Vec3d(-1.5, -2.4, 1.8), Gf.Vec3d(.4, -.16, .15)
    camera.MakeMatrixXform().Set(Gf.Matrix4d().SetLookAt(eye, target, Gf.Vec3d(0, 0, 1)).GetInverse())
    camera.GetFocalLengthAttr().Set(24.0)
    product = rep.create.render_product(str(camera.GetPath()), (848, 480))
    rgba = rep.AnnotatorRegistry.get_annotator("rgb")
    rgba.attach([product])
    try:
        rep.orchestrator.step(rt_subframes=6, pause_timeline=True)
        rgb = rgba.get_data()
        if rgb.shape[:2] != (480, 848) or not rgb[..., :3].any():
            raise RuntimeError("Isaac Lab did not render a Cosmos start image.")
        image = output / "start_image.png"
        Image.fromarray(rgb[..., :3]).save(image)
        receipt = {
            "scene": snapshot,
            "start_image": image.name,
            "start_image_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
            "camera_prim": str(camera.GetPath()),
            "camera_eye_m": list(eye),
            "camera_target_m": list(target),
        }
        (output / "cosmos_scene.json").write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    finally:
        rgba.detach([product])
        product.destroy()


def main():
    from isaaclab.app import add_launcher_args, launch_simulation

    parser = argparse.ArgumentParser(description=__doc__)
    add_launcher_args(parser)
    parser.add_argument("--scene-url", default=SCENE_URL)
    parser.add_argument("--revision", type=int)
    parser.add_argument("--bed-revision", type=int)
    parser.add_argument("--virtual-lab", type=Path, default=VIRTUAL_LAB)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--headless", action="store_true", help="Run Kit without a viewport.")
    parser.add_argument("--export-only", action="store_true", help="Author USD without opening Kit.")
    parser.add_argument("--cosmos-start-image", action="store_true", help="Render a single RGB conditioning image.")
    args = parser.parse_args()
    if args.export_only and args.cosmos_start_image:
        parser.error("Rendering the Cosmos image requires Kit.")
    snapshot = read_scene(args.scene_url, args.revision, args.bed_revision)
    args.output.mkdir(parents=True, exist_ok=True)
    bed_revision = snapshot.get("bed_revision", 0)
    usd = args.output / f"workcell-r{snapshot['revision']}-b{bed_revision}.usda"
    if args.export_only:
        print(write_stage(snapshot, args.virtual_lab, usd), flush=True)
        return

    args.enable_cameras = args.cosmos_start_image
    args.visualizer = args.visualizer or ("none" if args.headless else "kit")
    args.require_kit = True
    with launch_simulation(None, args):
        import omni.kit.app
        import omni.usd
        from isaaclab.sim import UsdFileCfg
        from isaaclab.sim.utils.stage import use_stage
        from pxr import UsdGeom, UsdLux

        write_stage(snapshot, args.virtual_lab, usd)
        context = omni.usd.get_context()
        context.new_stage()
        stage = context.get_stage()
        UsdGeom.SetStageMetersPerUnit(stage, 1)
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
        cfg = UsdFileCfg(usd_path=str(usd.resolve()))
        with use_stage(stage):
            root = cfg.func("/World/B601", cfg)
        if (root.GetCustomDataByKey("ax4labSceneRevision") != snapshot["revision"]
                or root.GetCustomDataByKey("ax4labBedRevision") != bed_revision):
            raise RuntimeError("Isaac Lab did not load the requested workcell revision.")
        light = UsdLux.DomeLight.Define(stage, "/World/Lighting")
        light.CreateIntensityAttr(700)
        print(f"Loaded AX4LAB layout {snapshot['revision']}, printer beds {bed_revision}.", flush=True)
        if args.cosmos_start_image:
            export_start_image(stage, args.output, snapshot)
        elif not args.headless:
            from isaacsim.core.utils.viewports import set_camera_view

            set_camera_view(eye=[-1.5, -2.4, 1.8], target=[.4, -.16, .15])
            app = omni.kit.app.get_app()
            while app.is_running():
                app.update()


if __name__ == "__main__":
    main()
