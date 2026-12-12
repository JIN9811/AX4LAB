"""Deterministic CAD ray casting for virtual RGB-D validation, not camera physics."""
import numpy as np

def render_capture(mesh_path, world_object, world_camera, width=640, height=480):
    import open3d as o3d
    scene=o3d.t.geometry.RaycastingScene()
    palette={}
    t=np.asarray(world_object);camera=np.asarray(world_camera)
    with np.load(mesh_path) as mesh:
        for i in range(len(mesh.files)//3):
            vertices=mesh[f'{i}_v']@t[:3,:3].T+t[:3,3]
            gid=scene.add_triangles(o3d.core.Tensor(vertices.astype('float32')),o3d.core.Tensor(mesh[f'{i}_f'].astype('uint32')))
            palette[gid]=np.rint(mesh[f'{i}_color']*255).astype('uint8')
    # Same 900 mm square support plane as the planning scene.
    vertices=np.array([[0,-.45,0],[.9,-.45,0],[.9,.45,0],[0,.45,0]],np.float32)
    gid=scene.add_triangles(o3d.core.Tensor(vertices),o3d.core.Tensor(np.array([[0,1,2],[0,2,3]],np.uint32)))
    palette[gid]=np.array([92,96,98],np.uint8)
    # Synthetic pinhole intrinsics are explicit; never labelled D405 calibration.
    fx=fy=width*.82;cx=(width-1)/2;cy=(height-1)/2
    u,v=np.meshgrid(np.arange(width),np.arange(height))
    directions=np.stack([(u-cx)/fx,(v-cy)/fy,np.ones_like(u)],axis=-1)
    rays=np.concatenate([np.broadcast_to(camera[:3,3],directions.shape),directions@camera[:3,:3].T],axis=-1).astype('float32')
    hit=scene.cast_rays(o3d.core.Tensor(rays));depth=hit['t_hit'].numpy();ids=hit['geometry_ids'].numpy()
    valid=np.isfinite(depth)&(depth>.07)&(depth<.9)
    xyz=(directions*np.where(valid,depth,0)[...,None]).astype('float32')
    rgb=np.zeros((height,width,3),np.uint8)
    for gid,color in palette.items():rgb[(ids==gid)&valid]=color
    return rgb,xyz,[fx,fy,cx,cy]
