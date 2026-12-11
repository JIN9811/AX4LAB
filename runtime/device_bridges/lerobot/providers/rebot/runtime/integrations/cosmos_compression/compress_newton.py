"""Newton VBD quasi-static compression spike. SI units; never talks to hardware.

End-face nodes follow no-slip prescribed platens; interior nodes are solved by
Newton, not scaled. Physical loading time and numerical relaxation time differ.
"""
import argparse
import csv
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import warp as wp
import newton


@wp.kernel
def prescribe(q: wp.array[wp.vec3], qd: wp.array[wp.vec3], rest: wp.array[wp.vec3],
              tags: wp.array[int], displacement: wp.array[float]):
    i = wp.tid()
    qd[i] = wp.vec3(0.0)
    if tags[i] != 0:
        p = rest[i]
        if tags[i] == 1:
            p[2] = p[2] - displacement[0]
        q[i] = p


@wp.kernel
def elastic_metrics(q: wp.array[wp.vec3], tets: wp.array2d[int], invs: wp.array[wp.mat33],
                    volumes: wp.array[float], mu: float, lam: float,
                    forces: wp.array[wp.vec3], energy: wp.array[float], jacobians: wp.array[float]):
    e = wp.tid()
    a, b, c, d = tets[e, 0], tets[e, 1], tets[e, 2], tets[e, 3]
    F = wp.matrix_from_cols(q[b]-q[a], q[c]-q[a], q[d]-q[a]) * invs[e]
    f0 = wp.vec3(F[0,0],F[1,0],F[2,0])
    f1 = wp.vec3(F[0,1],F[1,1],F[2,1])
    f2 = wp.vec3(F[0,2],F[1,2],F[2,2])
    cof = wp.matrix_from_cols(wp.cross(f1,f2), wp.cross(f2,f0), wp.cross(f0,f1))
    J = wp.determinant(F)
    ln = lam + mu
    alpha = 1.0 + mu/ln
    P = mu*F + ln*(J-alpha)*cof
    H = -volumes[e]*P*wp.transpose(invs[e])
    fb = wp.vec3(H[0,0],H[1,0],H[2,0])
    fc = wp.vec3(H[0,1],H[1,1],H[2,1])
    fd = wp.vec3(H[0,2],H[1,2],H[2,2])
    wp.atomic_add(forces,a,-fb-fc-fd)
    wp.atomic_add(forces,b,fb)
    wp.atomic_add(forces,c,fc)
    wp.atomic_add(forces,d,fd)
    I1 = wp.dot(f0,f0)+wp.dot(f1,f1)+wp.dot(f2,f2)
    energy[e] = volumes[e]*(0.5*mu*(I1-3.0)+0.5*ln*(J-alpha)*(J-alpha)-0.5*mu*mu/ln)
    jacobians[e] = J


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--mesh',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--young-pa',type=float,default=3.2e9)
    p.add_argument('--poisson',type=float,default=0.36)
    p.add_argument('--density',type=float,default=1250)
    p.add_argument('--displacement-mm',type=float,default=2.0)
    p.add_argument('--speed-mm-min',type=float,default=2.0)
    p.add_argument('--frames',type=int,default=93)
    p.add_argument('--iterations',type=int,default=500)
    p.add_argument('--relaxations',type=int,default=4)
    p.add_argument('--max-relax-batches',type=int,default=16)
    p.add_argument('--loading-substeps',type=int,default=1)
    p.add_argument('--boundary-band-mm',type=float,default=0.05)
    p.add_argument('--self-contact',action='store_true')
    p.add_argument('--self-contact-margin-mm',type=float,default=0.02)
    p.add_argument('--self-contact-stiffness',type=float,default=1e8)
    p.add_argument('--resume-state',type=Path)
    p.add_argument('--device',default='cuda:0')
    args=p.parse_args()
    assert 0 < args.poisson < 0.5 and args.young_pa > 0
    assert args.frames > 1 and args.speed_mm_min > 0 and 0 < args.displacement_mm < 50
    args.output.mkdir(parents=True,exist_ok=True)
    start=time.monotonic()
    wp.init()
    wp.set_device(args.device)
    src=np.load(args.mesh)
    v=src['vertices'].astype(np.float32).copy(); t=src['tets'].astype(np.int32)
    mesh_bounds=np.array([v.min(axis=0),v.max(axis=0)])
    # Restore the CAD's exact 50 mm envelope after fTetWild's small envelope error.
    v=(v-mesh_bounds[0])/(mesh_bounds[1]-mesh_bounds[0])*.05
    v[:,:2]-=.025
    height=float(v[:,2].max())
    tags=np.zeros(len(v),np.int32)
    tags[v[:,2] < args.boundary_band_mm/1000]=-1
    tags[v[:,2] > height-args.boundary_band_mm/1000]=1
    resume_q=None;resume_rest=None;start_displacement=0.0
    if args.resume_state:
        checkpoint=np.load(args.resume_state)
        resume_q=checkpoint['positions'].astype(np.float32)
        start_displacement=float(checkpoint['displacement_mm'])/1000
        if 'tags' in checkpoint:
            tags=checkpoint['tags'].astype(np.int32)
            resume_rest=checkpoint['rest'].astype(np.float32)
        else:
            # The initial diagnostic snapshot predates full checkpoints. With
            # sticking contact, captured nodes are exactly on a platen plane.
            plane=np.float32(height)-np.float32(start_displacement)
            tags[(tags==0)&(resume_q[:,2]==plane)]=1
            tags[(tags==0)&(resume_q[:,2]==0.0)]=-1
            resume_rest=resume_q.copy()
            resume_rest[tags==1,2]+=np.float32(start_displacement)
        assert resume_q.shape==v.shape and start_displacement<args.displacement_mm/1000
    assert min(np.sum(tags==1),np.sum(tags==-1))>3
    E=args.young_pa; nu=args.poisson
    mu=E/(2*(1+nu)); lam=E*nu/((1+nu)*(1-2*nu))
    builder=newton.ModelBuilder(gravity=(0.0,0.0,0.0))
    builder.add_soft_mesh(pos=wp.vec3(0.0),rot=wp.quat_identity(),scale=1.0,vel=wp.vec3(0.0),
        vertices=v.tolist(),indices=t.reshape(-1).tolist(),density=args.density,
        k_mu=mu,k_lambda=lam,k_damp=0.0,particle_radius=0.0,
        add_surface_mesh_edges=args.self_contact, label='PLA_gyroid_50mm')
    mass=float(sum(builder.particle_mass))
    for i in np.flatnonzero(tags): builder.particle_mass[int(i)]=0.0
    builder.color()
    model=builder.finalize(device=args.device)
    model.soft_contact_ke=args.self_contact_stiffness
    model.soft_contact_kd=0.0
    model.soft_contact_mu=0.0
    solver=newton.solvers.SolverVBD(model,iterations=args.iterations,
        particle_enable_self_contact=args.self_contact,
        particle_self_contact_margin=args.self_contact_margin_mm/1000,
        particle_self_contact_gap=args.self_contact_margin_mm/1000,
        particle_vertex_contact_buffer_size=64,particle_edge_contact_buffer_size=128)
    s0,s1=model.state(),model.state(); control=model.control()
    rest_cpu=v.copy() if resume_rest is None else resume_rest
    if resume_q is not None: s0.particle_q.assign(resume_q)
    rest=wp.array(rest_cpu,dtype=wp.vec3); wt=wp.array(tags,dtype=int); displacement=wp.zeros(1)
    displacement.assign(np.array([start_displacement],np.float32))
    masses=model.particle_mass.numpy()
    inv_masses=model.particle_inv_mass.numpy()
    # dt is numerical pseudo-time. Resetting velocities implements damped relaxation.
    dt=0.1
    def relax():
        wp.launch(prescribe,len(v),inputs=[s0.particle_q,s0.particle_qd,rest,wt,displacement])
        s0.clear_forces()
        solver.step(s0,s1,control,None,dt)
        wp.copy(s0.particle_q,s1.particle_q)
    relax()  # compile before CUDA graph capture
    graph=None
    if wp.get_device().is_cuda:
        with wp.ScopedCapture() as capture:
            for _ in range(args.relaxations): relax()
        graph=capture.graph
    D=np.stack([v[t[:,i]]-v[t[:,0]] for i in [1,2,3]],axis=-1)
    inv64=np.linalg.inv(D.astype(np.float64))
    vol64=np.linalg.det(D.astype(np.float64))/6
    wi=wp.array(np.linalg.inv(D),dtype=wp.mat33)
    vols=np.linalg.det(D)/6
    assert np.all(vols>0)
    wv=wp.array(vols,dtype=float); wtet=wp.array(t,dtype=int)
    wf=wp.zeros(len(v),dtype=wp.vec3); we=wp.zeros(len(t)); wj=wp.zeros(len(t))
    contact_force=wp.zeros(len(v),dtype=wp.vec3)
    contact_hessian=wp.zeros(len(v),dtype=wp.mat33)
    if args.self_contact:
        from newton._src.solvers.vbd.particle_vbd_kernels import accumulate_self_contact_force_and_hessian
    positions=[]; records=[]
    states=args.output/'states';states.mkdir(exist_ok=True)
    for frame in range(args.frames):
        d=start_displacement+(args.displacement_mm/1000-start_displacement)*frame/(args.frames-1)
        if frame and args.loading_substeps>1:
            previous=start_displacement+(args.displacement_mm/1000-start_displacement)*(frame-1)/(args.frames-1)
            # Move the prescribed boundary in small increments, allowing the
            # interior to respond before moving the platen further.
            for load_step in range(1,args.loading_substeps):
                ramp=previous+(d-previous)*load_step/args.loading_substeps
                displacement.assign(np.array([ramp],np.float32))
                if graph: wp.capture_launch(graph)
                else:
                    for _ in range(args.relaxations): relax()
        displacement.assign(np.array([d],np.float32))
        for batch in range(args.max_relax_batches):
            if graph: wp.capture_launch(graph)
            else:
                for _ in range(args.relaxations): relax()
            wp.synchronize()
            q=s0.particle_q.numpy()
            if not np.isfinite(q).all(): raise RuntimeError('Nonfinite Newton state')
            # Active-set, perfectly sticking platen contact. Nodes that meet a
            # platen become constrained at that plane, then the interior is
            # re-equilibrated by Newton. No post-hoc deformation of the video.
            new_top=(tags==0)&(q[:,2]>height-d)
            new_bottom=(tags==0)&(q[:,2]<0.0)
            captured=new_top|new_bottom
            if captured.any():
                rest_cpu[captured]=q[captured]
                rest_cpu[new_top,2]=height;rest_cpu[new_bottom,2]=0.0
                tags[new_top]=1;tags[new_bottom]=-1
                masses[captured]=0;inv_masses[captured]=0
                rest.assign(rest_cpu);wt.assign(tags)
                model.particle_mass.assign(masses);model.particle_inv_mass.assign(inv_masses)
                wp.launch(prescribe,len(v),inputs=[s0.particle_q,s0.particle_qd,rest,wt,displacement])
                q=s0.particle_q.numpy()
            wf.zero_()
            wp.launch(elastic_metrics,len(t),inputs=[s0.particle_q,wtet,wi,wv,mu,lam,wf,we,wj])
            forces=wf.numpy(); jac=wj.numpy()
            if np.min(jac)<=0:
                if batch+1<args.max_relax_batches:
                    continue  # Stable NH may recover a transient iterative inversion.
                np.savez_compressed(args.output/'failed-state.npz',positions=q,faces=src['faces'],
                    jacobians=jac,displacement_mm=d*1000,frame=frame,rest=rest_cpu,tags=tags)
                raise RuntimeError(f'Unresolved inverted tetrahedron at frame {frame}: {jac.min()}')
            contact_max=0.0
            if args.self_contact:
                # Re-evaluate the official contact force at the same final state
                # as the elastic diagnostic, rather than call contact force a residual.
                contact_force.zero_();contact_hessian.zero_()
                for color in range(len(model.particle_color_groups)):
                    wp.launch(accumulate_self_contact_force_and_hessian,
                        dim=solver.particle_self_contact_evaluation_kernel_launch_size,
                        inputs=[dt,color,s0.particle_q,s0.particle_q,model.particle_colors,
                            model.tri_indices,model.edge_indices,solver.trimesh_collision_info,
                            solver.particle_self_contact_margin,model.soft_contact_ke,0.0,0.0,
                            solver.friction_epsilon,solver._self_contact_edge_edge_parallel_epsilon],
                        outputs=[contact_force,contact_hessian],max_blocks=model.device.sm_count)
                cf=contact_force.numpy();forces+=cf
                contact_max=float(np.max(np.linalg.norm(cf,axis=1)))
            top=float(forces[tags==1,2].sum()); bottom=float(forces[tags==-1,2].sum())
            imbalance=abs(top+bottom)/max(abs(top),abs(bottom),1.0)
            residual=float(np.linalg.norm(forces[tags==0]))
            if not captured.any() and (d==0 or (imbalance<.02 and residual<.05*max(abs(top),1.0))): break
        # Evaluate small-strain energy in float64 to avoid cancellation of large
        # Lamé constants in the float32 visual solver's near-rest diagnostic.
        Ds=np.stack([q[t[:,i]].astype(float)-q[t[:,0]] for i in [1,2,3]],axis=-1)
        F=Ds@inv64; J=np.linalg.det(F); B=F-np.eye(3)
        strain_energy=vol64*(mu/2*np.sum(B*B,axis=(1,2))+mu*np.trace(B,axis1=1,axis2=2)
                            -mu*(J-1)+(lam+mu)/2*(J-1)**2)
        record=dict(frame=frame,physical_time_s=d*1000/args.speed_mm_min*60,
            displacement_mm=d*1000,top_reaction_N=top,bottom_reaction_N=-bottom,
            force_imbalance_fraction=abs(top+bottom)/max(abs(top),abs(bottom),1e-5),
            free_residual_l2_N=residual,relax_batches=batch+1,
            max_self_contact_nodal_force_N=contact_max,
            top_contact_nodes=int(np.sum(tags==1)),bottom_contact_nodes=int(np.sum(tags==-1)),
            max_platen_penetration_mm=float(max(0.0,float(q[:,2].max())-(height-d),-float(q[:,2].min()))*1000),
            equilibrium_pass=bool(not captured.any() and (d==0 or (imbalance<.02 and residual<.05*max(abs(top),1.0)))),
            elastic_energy_J=float(strain_energy.sum()),min_det_F=float(jac.min()),max_det_F=float(jac.max()))
        records.append(record); positions.append(q)
        np.savez_compressed(states/f'{frame:04d}.npz',positions=q,rest=rest_cpu,tags=tags,
                            displacement_mm=d*1000,frame=frame)
        with (args.output/'progress-history.jsonl').open('a') as log:
            log.write(json.dumps(record)+'\n')
        (args.output/'progress.json').write_text(json.dumps(record,indent=2))
        if frame%10==0 or frame==args.frames-1: print(json.dumps(record),flush=True)
    np.savez_compressed(args.output/'rollout.npz',positions=np.asarray(positions),faces=src['faces'],tets=t,
                        boundary_tags=tags,physical_times_s=[r['physical_time_s'] for r in records])
    with (args.output/'force-displacement.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    manifest={k:str(val) if isinstance(val,Path) else val for k,val in vars(args).items()}
    manifest.update(newton_version=newton.__version__,warp_version=wp.__version__, solver='SolverVBD',
        material='PLA; literature prior, not calibrated to the printed specimen',
        material_source='https://doi.org/10.1007/s43621-025-02491-0',
        constitutive_model='Newton stable Neo-Hookean (elastic); no plasticity, damage or fracture',
        boundary_condition='No-slip end faces plus active-set sticking platen contact; free lateral surface',
        contact_limitation='Platen contact stays bonded after activation; no platen sliding/release; self-contact is frictionless when enabled',
        cad_envelope_restored_m=[.05,.05,.05],meshed_input_bounds_m=mesh_bounds.tolist(),
        physical_rate_applies_to='Timestamp mapping only: quasi-static numerical relaxation, not rate-dependent PLA',
        start_displacement_mm=start_displacement*1000,
        numerical_dt_s=dt, specimen_mass_kg=mass, initial_height_m=height,
        mesh_sha256=hashlib.sha256(args.mesh.read_bytes()).hexdigest(),
        real_hardware_commands=False, measured_validation=False, mesh_convergence_checked=False,
        max_force_imbalance_fraction=max(r['force_imbalance_fraction'] for r in records[1:]),
        all_frames_equilibrated=all(r['equilibrium_pass'] for r in records),
        final=records[-1],wall_seconds=time.monotonic()-start)
    (args.output/'newton.json').write_text(json.dumps(manifest,indent=2))
    print('SAVED',args.output, 'seconds',time.monotonic()-start,flush=True)


if __name__=='__main__': main()
