"""Keep one specimen and payload IDs, never the environment mesh/history."""
from copy import deepcopy
from moveit_msgs.msg import PlanningScene, CollisionObject, AttachedCollisionObject
from rebot_vr_mock.gripper_assets import ASSET_IDS

SPECIMEN = 'grasp_search_specimen'


def compact_scene(scene):
    result = PlanningScene(is_diff=scene.is_diff)
    result.robot_state.is_diff = scene.robot_state.is_diff
    result.world.collision_objects = [deepcopy(o) for o in scene.world.collision_objects if o.id == SPECIMEN]
    for attached in scene.robot_state.attached_collision_objects:
        obj = attached.object
        if obj.id in ASSET_IDS:
            continue
        result.robot_state.attached_collision_objects.append(AttachedCollisionObject(
            link_name=attached.link_name,
            object=deepcopy(obj) if obj.id == SPECIMEN else CollisionObject(id=obj.id, operation=obj.operation)))
    return result


def merge_object(previous, update):
    if update.operation == CollisionObject.REMOVE:
        return None
    if update.operation in (CollisionObject.MOVE, CollisionObject.APPEND) and previous is not None:
        result = deepcopy(previous)
        result.header = deepcopy(update.header);result.pose = deepcopy(update.pose)
        for shapes, poses in [('primitives','primitive_poses'),('meshes','mesh_poses'),('planes','plane_poses')]:
            if update.operation == CollisionObject.APPEND:
                setattr(result, shapes, getattr(result, shapes) + deepcopy(getattr(update, shapes)))
                setattr(result, poses, getattr(result, poses) + deepcopy(getattr(update, poses)))
            elif getattr(update, poses):
                setattr(result, poses, deepcopy(getattr(update, poses)))
        return result
    return deepcopy(update)


class SpecimenSceneCache:
    def __init__(self):
        self.world = None
        self.attached = None
        self.link = None
        self.payload_ids = set()

    def apply(self, scene):
        if not scene.is_diff:
            self.world = None
        if not scene.robot_state.is_diff:
            self.attached = None;self.link = None;self.payload_ids.clear()
        for obj in scene.world.collision_objects:
            if obj.id == SPECIMEN:
                self.world = merge_object(self.world, obj)
        for entry in scene.robot_state.attached_collision_objects:
            obj = entry.object
            if obj.id in ASSET_IDS:
                continue
            if obj.operation == CollisionObject.REMOVE:
                self.payload_ids.discard(obj.id)
            else:
                self.payload_ids.add(obj.id)
            if obj.id == SPECIMEN:
                self.attached = merge_object(self.attached, obj)
                self.link = entry.link_name if self.attached is not None else None
                if self.attached is not None:
                    self.world = None

    def specimen(self):
        return (self.attached, self.link) if self.attached is not None else (self.world, None)
