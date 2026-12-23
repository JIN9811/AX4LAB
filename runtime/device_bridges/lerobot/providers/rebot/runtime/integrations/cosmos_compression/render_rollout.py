"""Render Newton states with the existing AX4LAB UTM meshes and export USD replay."""
import argparse
import json
import sys
import subprocess
from pathlib import Path

import numpy as np


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--run',type=Path,required=True)
    p.add_argument('--vendor',type=Path,required=True)
    p.add_argument('--utm',type=Path,required=True)
    p.add_argument('--proxy',action='store_true',help='Render a reduced-order geometry hypothesis only')
    args=p.parse_args()
    sys.path.append(str(args.vendor.resolve()))
    import pyvista as pv
    from PIL import Image
    from pxr import Usd,UsdGeom,Gf,Vt,UsdShade,Sdf
    data=np.load(args.run/'rollout.npz'); pos=data['positions']; faces=data['faces']
    source='render_input.json' if args.proxy else 'newton.json'
    manifest=json.loads((args.run/source).read_text())
    prefix='proxy' if args.proxy else 'newton'
    displacements=np.asarray(data['physical_times_s'])*manifest['speed_mm_min']/60
    travel=float(displacements[-1]-displacements[0])
    index=json.loads((args.utm/'index.json').read_text())
    lower=pv.read(args.utm/'parts_0034.stl')
    upper=pv.read(args.utm/'parts_0035.stl')
    center=np.array([0,-.095,lower.bounds[5]])
    height=manifest['initial_height_m']
    initial_shift=center[2]+height-upper.bounds[4]
    movable=lambda name: name.startswith(('Upper','LoadCell','Crosshead'))
    plot=pv.Plotter(off_screen=True,window_size=(832,480))
    plot.set_background('#bcc5cc')
    moving=[]
    for part in index['parts']:
        mesh=pv.read(args.utm/part['file'])
        actor=plot.add_mesh(mesh,color=part['color'],smooth_shading=True,
                            ambient=.25,diffuse=.7,specular=.35,specular_power=30)
        if movable(part['name']): moving.append(actor)
    surface=pv.PolyData(pos[0]+center,np.column_stack([np.full(len(faces),3),faces]).reshape(-1))
    plot.add_mesh(surface,color='#bb2032',smooth_shading=True,ambient=.18,diffuse=.8,specular=.12)
    # Keep the 30 mm compressed specimen visible below the upper platen.
    # The camera remains fixed for every frame of a run.
    camera_target_height=height/2 if args.proxy else (height-manifest['displacement_mm']/1000)/2
    plot.camera_position=[(.10,-.27,center[2]+camera_target_height+.005),
                          (0,-.095,center[2]+camera_target_height),(0,0,1)]
    plot.camera.view_angle=27
    plot.camera.clipping_range=(.001,3)
    plot.enable_anti_aliasing('ssaa')
    out=args.run/'frames';out.mkdir(exist_ok=True)
    depthdir=args.run/'depth';depthdir.mkdir(exist_ok=True)
    depth_all=[]
    for i,q in enumerate(pos):
        disp=displacements[i]/1000
        for actor in moving: actor.position=(0,0,initial_shift-disp)
        surface.points=q+center
        plot.render()
        rgb=plot.screenshot(return_img=True)
        depth=-plot.get_image_depth(fill_value=np.nan)
        Image.fromarray(rgb).save(out/f'{i:04d}.png')
        if i==0: Image.fromarray(rgb).save(args.run/'initial.png')
        # Fixed camera-depth normalization across the entire rollout, never per-frame.
        control=np.where(np.isfinite(depth),np.clip((.50-depth)/(.50-.10),0,1),0)
        Image.fromarray(np.repeat((control*255).astype(np.uint8)[...,None],3,axis=2)).save(depthdir/f'{i:04d}.png')
        depth_all.append(depth.astype(np.float32))
        if i%20==0: print('Rendered',i,flush=True)
    plot.close()
    np.savez_compressed(args.run/'depth-metres.npz',depth=np.asarray(depth_all))
    for folder,target in [(out,prefix+'.mp4'),(depthdir,'depth-control.mp4')]:
        subprocess.run(['ffmpeg','-y','-loglevel','error','-framerate','16','-i',str(folder/'%04d.png'),
            '-c:v','libx264','-crf','16','-pix_fmt','yuv420p',str(args.run/target)],check=True)
    # Offline replay, not a second physics engine. Existing asset remains unchanged.
    stage=Usd.Stage.CreateNew(str((args.run/(prefix+'-replay.usda')).resolve()))
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z);UsdGeom.SetStageMetersPerUnit(stage,1)
    stage.SetStartTimeCode(0);stage.SetEndTimeCode(len(pos)-1);stage.SetTimeCodesPerSecond(16)
    root=UsdGeom.Xform.Define(stage,'/World');stage.SetDefaultPrim(root.GetPrim())
    utm=stage.DefinePrim('/World/UTM','Xform');utm.GetReferences().AddReference(str((args.utm/'model.usdc').resolve()),'/Asset')
    for part in index['parts']:
        if movable(part['name']):
            path='/World/UTM/parts/'+Path(part['file']).stem
            xf=UsdGeom.Xformable(stage.GetPrimAtPath(path));op=xf.AddTranslateOp(opSuffix='compression')
            for i in range(len(pos)):
                op.Set(Gf.Vec3d(0,0,initial_shift-displacements[i]/1000),i)
    mesh=UsdGeom.Mesh.Define(stage,'/World/Specimen')
    mesh.CreateFaceVertexCountsAttr([3]*len(faces));mesh.CreateFaceVertexIndicesAttr(faces.reshape(-1).tolist())
    mesh.CreateSubdivisionSchemeAttr('none');mesh.CreateDisplayColorAttr([(0.73,.08,.13)])
    for i,q in enumerate(pos):mesh.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy((q+center).astype(np.float32)),i)
    stage.GetRootLayer().Save()
    if args.proxy:
        from contracts import render_hashes
        (args.run/'render.json').write_text(json.dumps(dict(renderer='VTK/PyVista',
            asset=str(args.utm.resolve()),render_fps=16,frames=len(pos),camera_center_m=camera_target_height,
            input_digests=render_hashes(args.run),
            physical_duration_s=float(data['physical_times_s'][-1]),
            source=manifest['source'],validated_geometry=False),indent=2))
        return
    # Initial context is fixed: no future measured camera data is used.
    prompt=('A locked-off close-up laboratory camera shows a red 50 mm 3D printed PLA gyroid lattice cube '
        'between two circular steel compression platens of a universal testing machine. '
        f'The lower platen remains stationary. The upper platen slowly descends vertically by {travel:g} mm, '
        'compressing the porous cube. Preserve the detailed interconnected gyroid pores and solid walls, '
        'the apparatus geometry and the fixed camera. The visible deformation follows the supplied physics depth sequence. '
        'Realistic matte red printed polymer, brushed metal platens, consistent neutral laboratory illumination. '
        'The clip is a time-compressed view of a quasi-static test, with no cuts or camera motion.')
    cfg=dict(name='pla_gyroid50_newton_depth',prompt=prompt,
        video_path=str((args.run/'newton.mp4').resolve()),image_context_path=str((args.run/'initial.png').resolve()),
        depth=dict(control_path=str((args.run/'depth-control.mp4').resolve()),control_weight=1.0),
        resolution='480',num_video_frames_per_chunk=93,num_steps=35,seed=42,guidance=3,
        max_frames=len(pos),show_input=False,show_control_condition=False)
    (args.run/'cosmos-transfer.json').write_text(json.dumps(cfg,indent=2))
    (args.run/'render.json').write_text(json.dumps(dict(renderer='VTK/PyVista',asset=str(args.utm.resolve()),
        render_fps=16,physical_duration_s=float(data['physical_times_s'][-1]-data['physical_times_s'][0]),
        absolute_compression_start_mm=float(displacements[0]),absolute_compression_end_mm=float(displacements[-1]),
        depth_near_m=.10,depth_far_m=.50,depth_encoding='near=white, far=black; fixed throughout',
        future_condition_source='Newton simulated geometry, not future real observations'),indent=2))
    print('Saved render, depth control, Cosmos config and Isaac-compatible USD replay',flush=True)


if __name__=='__main__':main()
