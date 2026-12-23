"""Publish the same equipment frames used by existing native MTC task poses."""
def publish(node,snapshot):
    import numpy as np
    from scipy.spatial.transform import Rotation
    from geometry_msgs.msg import TransformStamped
    from tf2_ros import StaticTransformBroadcaster
    frames=[]
    for entity in snapshot['entities']:
        if entity['id'] in ('left_arm','right_arm','bench'):continue
        matrix=np.array(entity['world_transform']);positions=[('ax4lab_'+entity['id'],matrix)]
        if entity['asset']=='printer':
            bed=matrix.copy();bed[:3,3]+=bed[:3,2]*entity['bed_offset_m']
            positions.append(('ax4lab_'+entity['id']+'_bed_z',bed))
        for name,m in positions:
            f=TransformStamped();f.header.frame_id='world';f.child_frame_id=name;f.header.stamp=node.get_clock().now().to_msg()
            f.transform.translation.x,f.transform.translation.y,f.transform.translation.z=map(float,m[:3,3])
            q=Rotation.from_matrix(m[:3,:3]).as_quat();f.transform.rotation.x,f.transform.rotation.y,f.transform.rotation.z,f.transform.rotation.w=map(float,q)
            frames.append(f)
    broadcaster=StaticTransformBroadcaster(node);broadcaster.sendTransform(frames);return broadcaster
