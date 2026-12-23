"""Include separately managed fingers in self-contained model exports."""
import json
import xml.etree.ElementTree as E
import numpy as np
from scipy.spatial.transform import Rotation
from grippers import ROOT, state


def complete_description(root):
    data = state()
    for arm, kind in data['arms'].items():
        for jaw in ('left', 'right'):
            link = root.find(f"link[@name='{arm}_gripper_{jaw}']")
            for node in list(link):
                if node.get('name', '').startswith('ax4lab_removable_'):
                    link.remove(node)
            for i, part in enumerate(data['catalog'][kind][jaw]):
                for tag in ('visual', 'collision'):
                    node = E.SubElement(link, tag, name=f'ax4lab_removable_{i}')
                    E.SubElement(E.SubElement(node, 'geometry'), 'mesh',
                                 filename='package://rebot_vr_mock/vendor/' + part['mesh'])
                    if tag == 'visual':
                        material = E.SubElement(node, 'material', name=f'{arm}_{jaw}_removable_{i}')
                        E.SubElement(material, 'color', rgba=' '.join(map(str, part['color'])))


def export_parts(side):
    data = state()
    robot = json.loads((ROOT / 'assets/robot-kinematics.json').read_text())
    fk = {'world': np.eye(4)}
    pending = list(robot['joints'])
    while pending:
        count = len(pending)
        for j in pending[:]:
            if j['parent'] not in fk:
                continue
            motion = np.eye(4)
            q = robot['home'].get(j['name'], 0)
            if j['type'] in ('revolute', 'continuous'):
                motion[:3, :3] = Rotation.from_rotvec(np.array(j['axis']) * q).as_matrix()
            elif j['type'] == 'prismatic':
                motion[:3, 3] = np.array(j['axis']) * q
            fk[j['child']] = fk[j['parent']] @ np.array(j['transform']).reshape(4, 4).T @ motion
            pending.remove(j)
        if count == len(pending):
            raise ValueError('Unresolved robot joint tree')
    result = []
    for jaw in ('left', 'right'):
        link = side + '_gripper_' + jaw
        tf = np.linalg.inv(fk[side + '_base_link']) @ fk[link]
        for i, part in enumerate(data['catalog'][data['arms'][side]][jaw]):
            raw = (ROOT / part['url']).read_bytes()
            count = int.from_bytes(raw[80:84], 'little')
            if len(raw) != 84 + count * 50:
                raise ValueError('Invalid binary finger STL')
            v = np.ndarray((count, 3, 3), dtype='<f4', buffer=raw, offset=96,
                           strides=(50, 12, 4)).reshape(-1, 3).astype(float)
            result.append({'name': link + '_asset_' + str(i), 'link': link,
                           'vertices': v @ tf[:3, :3].T + tf[:3, 3],
                           'faces': np.arange(count * 3).reshape(-1, 3),
                           'color': '#' + ''.join(f'{round(c * 255):02x}' for c in part['color'][:3]),
                           'roughness': .7, 'metallic': 0})
    return result
