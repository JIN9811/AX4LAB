"""Fresh native scene snapshots; only byte-identical mesh geometry is reused."""
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from moveit_msgs.msg import PlanningScene
from shape_msgs.msg import Mesh
from rclpy.serialization import deserialize_message


class SceneReader:
    """Return fresh state/poses with borrowed, read-only Mesh buffers.

    Callers replacing vertices/triangles must copy that Mesh first. Changing
    object poses, attachment lists or joint state does not mutate the cache.
    """
    def __init__(self):
        self.epoch = ''
        self.meshes = {}

    def read(self, root, request):
        # The caller serializes requests with the native worker lock. Everything
        # except immutable mesh buffers comes from this authoritative response.
        with TemporaryDirectory(prefix='graspnet-mtc-', dir=root) as name:
            folder = Path(name)
            request(folder, {'epoch':self.epoch, 'known_meshes':sorted(self.meshes)})
            meta = json.loads((folder/'snapshot.json').read_text())
            if not isinstance(meta['epoch'], str) or not meta['epoch']:
                raise ValueError('Missing native scene cache identity')
            cached = self.meshes if meta['epoch'] == self.epoch else {}
            scene = deserialize_message((folder/'scene.cdr').read_bytes(), PlanningScene)
            retained = {}
            for ref in meta['meshes']:
                ident = ref['id']
                if type(ident) is not int or ident < 1:
                    raise ValueError('Invalid mesh identity')
                if ident not in retained:
                    retained[ident] = cached[ident] if ident in cached else deserialize_message(
                        (folder/f'mesh-{ident}.cdr').read_bytes(), Mesh)
                objects = (scene.world.collision_objects if ref['scope']=='world' else
                    [a.object for a in scene.robot_state.attached_collision_objects] if ref['scope']=='attached' else None)
                if objects is None:
                    raise ValueError('Unknown scene mesh scope')
                objects[ref['object']].meshes[ref['mesh']] = retained[ident]
            # Publish a new cache only after the complete response was decoded.
            self.epoch, self.meshes = meta['epoch'], retained
            return scene
