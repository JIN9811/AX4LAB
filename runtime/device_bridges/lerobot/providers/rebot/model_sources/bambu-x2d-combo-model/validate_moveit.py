#!/usr/bin/env python3
"""MoveIt RobotModel/FCL checks in process; no ROS node, planner or hardware."""
import json
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from moveit.core.robot_model import RobotModel
from moveit.core.robot_state import RobotState
from moveit.core.planning_scene import PlanningScene
from moveit.core.collision_detection import CollisionRequest, CollisionResult
from runtime import ROOT, EquipmentState


def main():
    state = EquipmentState()
    report = {'hardware_connected':False,'checks':{},'physical_calibration':'pending'}
    with tempfile.TemporaryDirectory(prefix='x2d-moveit-') as tmp:
        tmp = Path(tmp)
        tree = ET.parse(ROOT/'exports/x2d_combo.urdf')
        for mesh in tree.findall('.//mesh'):
            mesh.set('filename',(ROOT/'exports'/mesh.get('filename')).as_uri())
        tree.write(tmp/'x2d.urdf')
        (tmp/'x2d.srdf').write_text('<robot name="bambu_x2d_combo"/>')
        model = RobotModel(str(tmp/'x2d.urdf'),str(tmp/'x2d.srdf'))
        rs = RobotState(model)
        max_error = 0.0
        for pose in [state.pose,dict(head_x_mm=60,head_y_mm=210,bed_down_mm=180,door_deg=105,ams_lid_deg=45),
                     dict(head_x_mm=220,head_y_mm=40,bed_down_mm=140,door_deg=0,ams_lid_deg=0,nozzle_select_mm=20.5)]:
            state.update(**pose)
            rs.joint_positions = state.joint_positions()
            rs.update()
            for name,t in state.transforms().items():
                actual = rs.get_global_link_transform('x2d_'+name)
                error = float(np.max(np.abs(actual-t)))
                max_error = max(error,max_error)
                assert error < 1e-8,(name,error)
        report['checks']['moveit_fk_max_matrix_error'] = max_error

        # A 20 mm surrogate robot link tests the imported collision scene.
        root = ET.Element('robot',name='probe')
        ET.SubElement(root,'link',name='world')
        parent = 'world'
        for axis in 'xyz':
            child = 'probe_'+axis
            ET.SubElement(root,'link',name=child)
            j = ET.SubElement(root,'joint',name=axis,type='prismatic')
            ET.SubElement(j,'parent',link=parent)
            ET.SubElement(j,'child',link=child)
            ET.SubElement(j,'axis',xyz={'x':'1 0 0','y':'0 1 0','z':'0 0 1'}[axis])
            ET.SubElement(j,'limit',lower='-2',upper='2',velocity='1',effort='1')
            parent = child
        coll = ET.SubElement(root.find("link[@name='probe_z']"),'collision')
        ET.SubElement(ET.SubElement(coll,'geometry'),'box',size='.02 .02 .02')
        ET.ElementTree(root).write(tmp/'probe.urdf')
        (tmp/'probe.srdf').write_text('<robot name="probe"/>')
        probe_model = RobotModel(str(tmp/'probe.urdf'),str(tmp/'probe.srdf'))
        ps = PlanningScene(probe_model)
        probe = RobotState(probe_model)
        req = CollisionRequest()
        def install():
            for obj in state.moveit_scene(frame_id='world').world.collision_objects:
                ps.apply_collision_object(obj)
        def collision(x,y,z):
            probe.joint_positions = {'x':x,'y':y,'z':z}
            probe.update()
            result = CollisionResult()
            ps.check_collision(req,result,probe)
            return bool(result.collision)
        state.update(door_deg=0,bed_down_mm=160)
        install()
        assert collision(0,-.206,.24), 'Closed door must collide'
        state.configure(door_installed=False)
        install()
        assert not collision(0,-.206,.24), 'Removed door must clear entry without changing opening angle'
        base=next(obj for obj in state.moveit_scene(frame_id='world').world.collision_objects if obj.id=='x2d/base')
        assert len(base.meshes)==sum(c['link']=='base' for c in state.asset['colliders'])
        state.configure(door_installed=True)
        install()
        assert collision(0,-.206,.24), 'Reinstalled door must restore collision'
        report['checks']['removed_door_clears_and_restores_with_base_hinges_retained'] = True
        state.update(door_deg=105)
        install()
        assert not collision(0,-.206,.24), 'Open door must clear entry'
        report['checks']['door_collision_updates'] = True
        for bed in [160,180,140]:
            state.update(bed_down_mm=bed)
            install()
            z = state.transforms()['bed_z'][2,3]
            assert collision(.08,-.07,z+.009), (bed,'missing plate collision')
            assert not collision(.08,-.07,z+.025), (bed,'phantom collision above plate')
        report['checks']['bed_collision_updates'] = True
    report['passed'] = True
    (ROOT/'exports/moveit_validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
