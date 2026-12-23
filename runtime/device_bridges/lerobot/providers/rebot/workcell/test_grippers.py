import copy
import json
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as E
from grippers import ROOT, state
from gripper_export import complete_description, export_parts


class GripperExportTests(unittest.TestCase):
    def test_separate_fingers_are_exported_once_without_changing_joints(self):
        root = E.parse(ROOT/'exports/assets/robot_description/source.urdf').getroot()
        joints = [E.tostring(j) for j in root.findall('joint')]
        complete_description(root)
        complete_description(root)
        for arm in ('left', 'right'):
            for jaw in ('left', 'right'):
                link = root.find(f"link[@name='{arm}_gripper_{jaw}']")
                self.assertTrue(link.findall("visual[@name='ax4lab_removable_0']"))
                self.assertTrue(link.findall("collision[@name='ax4lab_removable_0']"))
                names = [v.get('name') for v in link.findall('visual') if v.get('name','').startswith('ax4lab_removable')]
                self.assertEqual(len(names), len(set(names)))
        self.assertEqual(joints, [E.tostring(j) for j in root.findall('joint')])

    def test_mixed_assets_follow_shared_catalog_in_both_export_paths(self):
        d = copy.deepcopy(state()); d['arms'] = {'left': 'soft', 'right': 'hard'}
        with patch('gripper_export.state', return_value=d):
            root = E.parse(ROOT/'exports/assets/robot_description/source.urdf').getroot()
            complete_description(root)
            for arm, count in [('left', 4), ('right', 2)]:
                exported = export_parts(arm)
                self.assertEqual(len(exported), count)
                self.assertTrue(all(len(p['faces']) > 0 for p in exported))
                visuals = [v for jaw in ('left','right') for v in root.find(f"link[@name='{arm}_gripper_{jaw}']").findall('visual') if v.get('name','').startswith('ax4lab_removable')]
                self.assertEqual(len(visuals), count)

if __name__ == '__main__': unittest.main()
