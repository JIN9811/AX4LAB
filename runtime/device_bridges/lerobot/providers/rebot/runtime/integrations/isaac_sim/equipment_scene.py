"""Reuse equipment contracts from real MoveIt at the frozen simulation poses."""
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'tools'))


def scale_scene(snapshot,acm):
    from scale_scene import ScaleScene,allow_table_support
    transform=np.asarray(next(e for e in snapshot['entities'] if e['id']=='scale')['world_transform'],float)
    # The geometry builder is pure; constructing ScaleScene would subscribe to
    # live equipment updates. Simulation must retain its own frozen placement.
    scene=ScaleScene.scene(None,transform)
    scene.allowed_collision_matrix=allow_table_support(acm)
    return scene


def scale_contact_repair(acm):
    """Restore the real scale contract after MoveIt removes a specimen ACM row."""
    from moveit_msgs.msg import PlanningScene
    from scale_scene import allow_table_support,has_table_support
    if has_table_support(acm):return None
    scene=PlanningScene(is_diff=True)
    scene.robot_state.is_diff=True
    scene.allowed_collision_matrix=allow_table_support(acm)
    return scene
