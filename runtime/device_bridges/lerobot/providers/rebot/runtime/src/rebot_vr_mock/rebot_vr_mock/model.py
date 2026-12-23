"""Compose the pinned official RS model; never expose a physical backend."""
from copy import deepcopy
from functools import partial
from math import pi, isfinite
from pathlib import Path
import xml.etree.ElementTree as E
import yaml
from .workcell import append_table, load_workcell
from .gripper_width import model_span, open_position, standalone_gripper
from .gripper_coordinates import motor_to_finger
from .joint_limits import ARM_POSITION_BOUNDS

SIDES = ('left', 'right')
# World +X goes from the near edge towards the far edge; +Y is table-left.
_TABLE = load_workcell()['table']
TABLE_SIZE = tuple(_TABLE[k] for k in ('depth_m','width_m','wood_thickness_m'))
# Approved / table \ installation: align the stand's BOTTOM footprint.
# Its world X half-width is 125mm; the outer bottom edge is 56.922095mm
# from base_link in Y. The measured placement is Xmin=60mm and
# a 130mm side inset, giving outer bottom Y=+/-320mm (900mm table).
MOUNT_PITCH = -pi/4
MOUNTS = {'left': ((0.185, 0.26307790466239195, 0.056922095885517096), -pi/2),
          'right': ((0.185, -0.26307790466239195, 0.056922095885517096), pi/2)}


def seed_mock_from_measured(urdf, raw):
    """Initialize only the virtual command trajectory, never rewrite feedback.

    Project virtual initial values into the URDF range without rejecting a
    session based on its starting angle. Report projections while keeping
    measured feedback unchanged.
    """
    from .hardware_sink import canonical_gripper
    root=E.fromstring(urdf);adjusted={}
    if set(raw)!=set(SIDES):raise ValueError('Both measured arms required')
    for side in SIDES:
        q=raw[side]
        if len(q)!=7 or not all(isfinite(v) for v in q):raise ValueError('Invalid measured arm')
        for i in range(1,7):
            name=f'{side}_joint{i}';limit=root.find(f"joint[@name='{name}']/limit")
            value=max(float(limit.get('lower')),min(float(limit.get('upper')),q[i-1]))
            delta=value-q[i-1]
            if delta:adjusted[name]=delta
            root.find(f"ros2_control/joint[@name='{name}']/state_interface[@name='position']/param").text=str(value)
        ratio=max(0.,min(1.,canonical_gripper(q[6])/model_span(side)))
        for i in (1,2):
            # Match encoder feedback geometry; the motor command cap is separate.
            root.find(f"ros2_control/joint[@name='{side}_gripper_joint{i}']/state_interface[@name='position']/param").text=str(motor_to_finger(side, ratio*model_span(side)))
    return E.tostring(root,encoding='unicode'),adjusted


def demo_positions(vendor):
    config = Path(vendor).parent / 'config/seeed/draw_square_rs.yaml'
    return tuple(yaml.safe_load(config.read_text())['draw_square']['ros__parameters']['start_point'])


def build_model(vendor, hardware='mock', initial_state='home', managed_grippers=False, *, standalone=False):
    if hardware != 'mock':
        raise ValueError('only mock hardware is supported')
    if initial_state not in ('home', 'seeed_demo'):
        raise ValueError('initial_state must be home or explicit seeed_demo preset')
    vendor = Path(vendor)
    source = E.parse(vendor / 'RS/urdf/ReBot_Arm_RS.urdf').getroot()
    original_sem = E.parse(vendor / 'single_rs.srdf').getroot()
    official_home = original_sem.find("group_state[@name='home'][@group='arm']")
    if official_home is None:
        raise ValueError('official RS home is missing')
    initial = {j.get('name'): float(j.get('value')) for j in official_home}
    if initial_state == 'seeed_demo':
        initial = {f'joint{i}': value for i, value in enumerate(demo_positions(vendor), 1)}
    root, sem = E.Element('robot', name='dual_rebot_rs'), E.Element('robot', name='dual_rebot_rs')
    E.SubElement(root, 'link', name='world')
    append_table(root,sem)
    for side in SIDES:
        if standalone:
            mapping, opened, span = standalone_gripper(side)
            to_finger = mapping.motor_to_finger
        else:
            opened, span = open_position(side), model_span(side)
            to_finger = partial(motor_to_finger, side)
        prefix = side + '_'
        for item in source:
            node = deepcopy(item)
            # All names are local to this robot: links, joints and materials.
            for sub in node.iter():
                for attr in ('name', 'link', 'joint'):
                    if attr in sub.attrib:
                        sub.set(attr, prefix + sub.get(attr))
                if sub.tag == 'mesh':
                    sub.set('filename', sub.get('filename').replace(
                        'package://rebotarm_bringup/description/', 'package://rebot_vr_mock/vendor/'))
            if node.tag=='joint' and node.get('name') in (prefix+'gripper_joint1',prefix+'gripper_joint2'):
                node.find('limit').set('lower',str(to_finger(0.)))
                node.find('limit').set('upper',str(to_finger(span)))
            if node.tag=='joint' and node.get('name') in {prefix+f'joint{i}' for i in range(1,7)}:
                index=int(node.get('name').removeprefix(prefix+'joint'))-1
                lower,upper=ARM_POSITION_BOUNDS[index]
                node.find('limit').set('lower',str(lower))
                node.find('limit').set('upper',str(upper))
            root.append(node)
        mount = E.SubElement(root, 'joint', name=prefix+'mount', type='fixed')
        E.SubElement(mount, 'parent', link='world')
        E.SubElement(mount, 'child', link=prefix+'base_link')
        xyz, yaw = MOUNTS[side]
        E.SubElement(mount, 'origin', xyz=' '.join(map(str, xyz)), rpy=f'0 {MOUNT_PITCH} {yaw}')
        support = E.SubElement(root, 'link', name=prefix+'robot45_support')
        for kind in ('visual', 'collision'):
            element = E.SubElement(support, kind)
            geometry = E.SubElement(element, 'geometry')
            E.SubElement(geometry, 'mesh', filename='package://rebot_vr_mock/vendor/robot45/robot45.stl')
            if kind == 'visual':
                material = E.SubElement(element, 'material', name=prefix+'robot45_black')
                E.SubElement(material, 'color', rgba='0.15 0.16 0.17 1')
        fixed = E.SubElement(root, 'joint', name=prefix+'robot45_fixed', type='fixed')
        E.SubElement(fixed, 'parent', link=prefix+'base_link')
        E.SubElement(fixed, 'child', link=prefix+'robot45_support')
        for contact in (prefix+'base_link', 'table_top'):
            E.SubElement(sem, 'disable_collisions', link1=contact,
                         link2=prefix+'robot45_support', reason='Adjacent')
        # A bolted base touches the tabletop; movable links remain checked.
        E.SubElement(sem, 'disable_collisions', link1='table_top',
                     link2=prefix+'base_link', reason='Adjacent')
        E.SubElement(root, 'link', name=prefix+'tcp')
        tcp = E.SubElement(root, 'joint', name=prefix+'tcp_fixed', type='fixed')
        E.SubElement(tcp, 'parent', link=prefix+'gripper_end')
        E.SubElement(tcp, 'child', link=prefix+'tcp')
        # Pinned Seeed D405 assembly, rooted at the official gripper_end.
        camera = E.parse(vendor / 'Camera/urdf/d405.urdf').getroot()
        for item in camera:
            if item.tag == 'link' and item.get('name') == 'gripper_end':
                continue
            node = deepcopy(item)
            for sub in node.iter():
                for attr in ('name', 'link', 'joint'):
                    if attr in sub.attrib:
                        sub.set(attr, prefix + sub.get(attr))
                if sub.tag == 'mesh':
                    sub.set('filename', 'package://rebot_vr_mock/vendor/Camera/' + sub.get('filename').removeprefix('../'))
            if node.tag == 'link' and node.get('name') == prefix+'camera_mount_link':
                collision = deepcopy(node.find('visual'))
                collision.tag = 'collision'
                node.append(collision)
                material = E.SubElement(node.find('visual'), 'material', name=prefix+'camera_mount_black')
                E.SubElement(material, 'color', rgba='0 0 0 1')
            root.append(node)
        # Only rigidly bolted assembly parts may overlap at mounting interfaces.
        # Fingers, other arm links, table and the opposite arm remain checked.
        from itertools import combinations
        for a, b in combinations(('link6','gripper_end','camera_mount_link','camera_link'),2):
            E.SubElement(sem,'disable_collisions',link1=prefix+a,link2=prefix+b,reason='Adjacent')
        control = E.SubElement(root, 'ros2_control', name=prefix+'mock', type='system')
        hw = E.SubElement(control, 'hardware')
        E.SubElement(hw, 'plugin').text = 'mock_components/GenericSystem'
        for i, joint_name in enumerate([f'joint{i}' for i in range(1, 7)] + ['gripper_joint1', 'gripper_joint2']):
            j = E.SubElement(control, 'joint', name=prefix+joint_name)
            E.SubElement(j, 'command_interface', name='position')
            state = E.SubElement(j, 'state_interface', name='position')
            E.SubElement(state, 'param', name='initial_value').text = str(initial[joint_name] if i < 6 else to_finger(0.))
            velocity = E.SubElement(j, 'state_interface', name='velocity')
            E.SubElement(velocity, 'param', name='initial_value').text = '0.0'
        group = E.SubElement(sem, 'group', name=side+'_arm')
        E.SubElement(group, 'chain', base_link=prefix+'base_link', tip_link=prefix+'tcp')
        gripper = E.SubElement(sem, 'group', name=side+'_gripper')
        E.SubElement(gripper, 'joint', name=prefix+'gripper_joint1')
        E.SubElement(gripper, 'joint', name=prefix+'gripper_joint2')
        E.SubElement(sem, 'end_effector', name=side+'_gripper',
                     parent_link=prefix+'gripper_end', group=side+'_gripper', parent_group=side+'_arm')
        for state_name,ratio in [('closed',0.),('half_open',.5),('open',1.)]:
            state=E.SubElement(sem,'group_state',name=state_name,group=side+'_gripper')
            for i in (1,2):
                E.SubElement(state,'joint',name=f'{prefix}gripper_joint{i}',value=str(to_finger(ratio*opened)))
        for c in original_sem.findall('disable_collisions'):
            attrs = {k: prefix+v.replace('gripper_tcp', 'tcp') if k in ('link1', 'link2') else v for k, v in c.attrib.items()}
            E.SubElement(sem, 'disable_collisions', **attrs)
        # Official origin/home is separate from the bent teleop starting pose.
        for original_home in original_sem.findall("group_state[@group='arm']"):
            official = E.SubElement(sem, 'group_state', name=original_home.get('name'), group=side+'_arm')
            for joint in original_home:
                E.SubElement(official, 'joint', name=prefix+joint.get('name'), value=joint.get('value'))
        # The TCP is a geometry-free marker; preserve upstream exclusions.
        home = E.SubElement(sem, 'group_state', name='seeed_demo', group=side+'_arm')
        for i, q in enumerate(demo_positions(vendor), 1):
            E.SubElement(home, 'joint', name=f'{prefix}joint{i}', value=str(q))
    both = E.SubElement(sem, 'group', name='both_arms')
    for side in SIDES:
        E.SubElement(both, 'group', name=side+'_arm')
    # Native MTC resolves a trajectory to an exact SRDF joint group. These
    # execution-only groups do not change kinematics, limits or controllers.
    for side in SIDES:
        teaching = E.SubElement(sem, 'group', name=side+'_teaching')
        E.SubElement(teaching, 'group', name=side+'_arm')
        E.SubElement(teaching, 'group', name=side+'_gripper')
    teaching_both = E.SubElement(sem, 'group', name='both_teaching')
    for side in SIDES:
        E.SubElement(teaching_both, 'group', name=side+'_teaching')
    if managed_grippers:
        from .gripper_assets import managed_model
        managed_model(root)
    return E.tostring(root, encoding='unicode'), E.tostring(sem, encoding='unicode')
