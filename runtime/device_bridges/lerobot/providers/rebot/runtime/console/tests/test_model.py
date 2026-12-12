import copy
import json
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET
from rebot_tasks.model import CATALOG, mtc_plan_types, validate, to_xml, from_xml, InvalidTask


def task(root=None):
    return {'schema_version':1,'id':'demo','name':'Demo','description':'','root':root or {'id':'root','type':'Sequence','label':'Sequence','params':{},'children':[{'id':'w1','type':'Wait','label':'Wait','params':{'seconds':0.2},'children':[]}]},'layout':{}}

class ModelTests(unittest.TestCase):
    def test_grasp_ports_roundtrip(self):
        for kind, params in (
            ('GraspModel', {'operation': 'load'}),
            ('GraspModel', {'operation': 'unload'}),
            ('GraspDetect', {'group': 'left_arm'}),
            ('GraspDetect', {'group': 'right_arm'}),
            ('GraspCandidate', {'group': 'left_arm', 'velocity': .15, 'acceleration': .2, 'mode': 'plan', 'strategy': 'selected'}),
            ('GraspCandidate', {'group': 'left_arm', 'velocity': .15, 'acceleration': .2, 'mode': 'plan', 'strategy': 'alternatives'}),
            ('GraspCandidate', {'group': 'right_arm', 'velocity': 1., 'acceleration': .01, 'mode': 'execute', 'strategy': 'fallbacks'}),
        ):
            with self.subTest(kind=kind, params=params):
                doc = task({'id': 'action', 'type': kind, 'label': kind, 'params': params, 'children': []})
                xml = to_xml(doc)
                self.assertIn(f'<{kind} name="action"', xml)
                self.assertEqual(from_xml(xml)['root']['params'], params)

    def test_grasp_candidate_defaults_to_plan_for_json_and_xml(self):
        ports = {'group': 'right_arm', 'velocity': .1, 'acceleration': .1}
        doc = task({'id': 'action', 'type': 'GraspCandidate', 'label': '', 'params': ports, 'children': []})
        xml = to_xml(doc)
        self.assertIn('mode="plan"', xml)
        self.assertIn('strategy="selected"', xml)
        legacy = xml.replace(' mode="plan"', '').replace(' strategy="selected"', '')
        self.assertEqual(from_xml(legacy)['root']['params'], {**ports, 'mode': 'plan', 'strategy': 'selected'})

    def test_grasp_rejects_invalid_operations_groups_and_scales(self):
        for kind, change in (
            ('GraspModel', {'operation': 'capture'}),
            ('GraspModel', {'backend': 'another'}),
            ('GraspDetect', {'group': 'both_arms'}),
            ('GraspDetect', {'group': 'right'}),
            ('GraspCandidate', {'group': 'both_arms'}),
            ('GraspCandidate', {'group': '{arm}'}),
            ('GraspCandidate', {'velocity': 0}),
            ('GraspCandidate', {'acceleration': 1.1}),
            ('GraspCandidate', {'velocity': float('nan')}),
            ('GraspCandidate', {'gripper_mode': 'close'}),
            ('GraspCandidate', {'mode': 'simulation'}),
            ('GraspCandidate', {'strategy': 'parallel'}),
        ):
            with self.subTest(kind=kind, change=change):
                ports = next(node['defaults'] for node in CATALOG if node['type'] == kind)
                doc = task({'id': 'action', 'type': kind, 'label': kind, 'params': {**ports, **change}, 'children': []})
                with self.assertRaises(InvalidTask) as caught:
                    validate(doc)
                self.assertEqual(caught.exception.errors[0]['node_id'], 'action')

    def test_grasp_example_exports_load_approach_unload_in_order(self):
        example = Path(__file__).resolve().parents[1] / 'examples' / 'grasp-candidate.json'
        children = from_xml(to_xml(json.loads(example.read_text())))['root']['children']
        self.assertEqual([node['type'] for node in children], ['GraspModel', 'GraspDetect', 'GraspCandidate', 'GraspModel'])
        self.assertEqual(children[0]['params']['operation'], 'load')
        self.assertEqual(children[1]['params']['group'], children[2]['params']['group'])
        self.assertEqual(children[2]['params']['mode'], 'plan')
        self.assertEqual(children[-1]['params']['operation'], 'unload')

    def test_mtc_merge_roundtrip_and_plan_only_boundary(self):
        params = {'left_state': 'Left & bin', 'right_state': 'Rack', 'velocity': .25, 'acceleration': .1}
        doc = task({'id': 'merge', 'type': 'MtcMerge', 'label': '', 'params': params, 'children': []})
        self.assertEqual(from_xml(to_xml(doc))['root']['params'], params)
        for invalid in ({'mode': 'execute'}, {'left_state': ''}, {'right_state': '{blackboard}'}, {'velocity': 0}):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidTask):
                validate({**doc, 'root': {**doc['root'], 'params': {**params, **invalid}}})

    def test_mtc_transfer_roundtrip_and_execution_provenance(self):
        defaults = next(node['defaults'] for node in CATALOG if node['type'] == 'MtcTransfer')
        self.assertEqual(defaults, {'arm': 'auto', 'source': 'table', 'destination': 'utm_platen', 'operation': 'plan'})
        doc = task()
        params = {'arm': 'right', 'source': 'printer_right', 'destination': 'scale_pan', 'operation': 'run'}
        doc['root']['children'].append({'id': 'transfer', 'type': 'MtcTransfer', 'label': 'Transfer', 'params': params, 'children': []})
        ordinary = to_xml(doc)
        export_node = ET.fromstring(ordinary).find('.//MtcTransfer')
        self.assertEqual(export_node.attrib, {'name': 'transfer', **params})
        self.assertEqual(from_xml(ordinary)['root']['children'][-1]['params'], params)
        execution = to_xml(doc, execution_revision=7)
        tree = ET.fromstring(execution)
        self.assertEqual(tree.find('.//MtcTransfer').attrib, {'name': 'transfer', **params, 'task_id': 'demo', 'revision': '7'})
        self.assertEqual(tree.find('.//RebotWait').attrib, {'name': 'w1', 'seconds': '0.2'})
        self.assertEqual(from_xml(execution)['root']['children'][-1]['params'], params)
        self.assertEqual(doc['root']['children'][-1]['params'], params)
        for bad_execution in (
                execution.replace('task_id="demo"', 'task_id="wrong"'),
                execution.replace(' revision="7"', ''),
                execution.replace('revision="7"', 'revision="0"')):
            with self.subTest(execution=bad_execution), self.assertRaises(InvalidTask):
                from_xml(bad_execution)

    def test_mtc_transfer_validates_enums_distinct_zones_and_table_only_auto(self):
        params = {'arm': 'left', 'source': 'table', 'destination': 'utm_platen', 'operation': 'plan'}
        for change in ({'arm': 'both'}, {'destination': 'rack'}, {'destination': 'table'},
                       {'source': 'scale_pan', 'arm': 'auto'}, {'operation': 'execute'}, {'task_id': 'injected'}):
            doc = task({'id': 'transfer', 'type': 'MtcTransfer', 'label': '',
                        'params': {**params, **change}, 'children': []})
            with self.subTest(change=change), self.assertRaises(InvalidTask) as caught:
                validate(doc)
            self.assertEqual(caught.exception.errors[0]['node_id'], 'transfer')
        doc = task({'id': 'transfer', 'type': 'MtcTransfer', 'label': '',
                    'params': {**params, 'source': 'printer_left', 'destination': 'table', 'arm': 'auto'}, 'children': []})
        self.assertIs(validate(doc), doc)

    def test_printer_scan_is_an_editable_native_task(self):
        example = Path(__file__).resolve().parents[1] / 'examples' / 'printer-pick.json'
        doc = json.loads(example.read_text())
        self.assertEqual(doc['root']['type'], 'Sequence')
        observation = doc['root']['children'][0]
        self.assertEqual(observation['type'], 'MtcTask')
        self.assertNotIn('MtcPrinterPick', [node['type'] for node in CATALOG])
        spec = observation['params']['mtc_task']
        self.assertEqual([node['type'] for node in spec['nodes']], ['CurrentState', 'Connect', 'ComputeIK'])
        ik = spec['nodes'][-1]
        self.assertEqual(ik['params']['ik_frame'], 'right_camera_color_optical_frame')
        pose = ik['children']['nodes'][0]
        self.assertEqual(pose['type'], 'GeneratePose')
        self.assertEqual(pose['params']['frame'], 'ax4lab_printer_right_fixed')
        self.assertEqual(pose['params']['monitor'], 'current')
        self.assertEqual(observation['params']['operation'], 'run')
        self.assertEqual(mtc_plan_types(doc), set())
        roundtrip = from_xml(to_xml(doc))['root']['children'][0]['params']
        self.assertEqual(roundtrip['operation'], 'run')
        self.assertEqual(roundtrip['mtc_task']['nodes'][-1]['params'], ik['params'])
        self.assertEqual(roundtrip['mtc_task']['nodes'][-1]['children']['nodes'][0], pose)
        self.assertEqual(roundtrip['mtc_task']['edges'], spec['edges'])

    def test_previous_printer_task_keeps_its_typed_ports_and_provenance(self):
        defaults = {'arm': 'right', 'printer': 'printer_right', 'operation': 'plan', 'vision_backend': 'graspnet'}
        doc = task({'id': 'pick', 'type': 'MtcPrinterPick', 'label': 'Pick',
                    'params': dict(defaults), 'children': []})
        doc['id'] = 'printer-pick'
        del doc['root']['params']['vision_backend']
        legacy_xml = to_xml(doc)
        self.assertEqual(ET.fromstring(legacy_xml).find('.//MtcPrinterPick').get('vision_backend'), 'graspnet')
        self.assertEqual(from_xml(legacy_xml.replace(' vision_backend="graspnet"', ''))['root']['params'], defaults)
        self.assertEqual(mtc_plan_types(doc), {'MtcPrinterPick'})
        doc['root']['params'].update(arm='auto', printer='printer_left', operation='run', vision_backend='yolo_foundationpose')
        execution = to_xml(doc, execution_revision=2)
        self.assertEqual(from_xml(execution)['root']['params'], doc['root']['params'])
        ports = ET.fromstring(execution).find('.//MtcPrinterPick').attrib
        self.assertEqual(ports, {'name': 'pick', **doc['root']['params'], 'task_id': 'printer-pick', 'revision': '2'})
        self.assertEqual(mtc_plan_types(doc), set())
        for invalid in (
            execution.replace('printer_left', 'table'),
            execution.replace('yolo_foundationpose', 'yolo_obb'),
            execution.replace('yolo_foundationpose', ''),
            execution.replace(' operation=', ' mtc_spec="token" operation='),
            execution.replace(' revision=', ' destination="held_home" revision='),
            execution.replace('task_id="printer-pick"', 'task_id="some-other-task"'),
        ):
            with self.subTest(xml=invalid), self.assertRaises(InvalidTask):
                from_xml(invalid)

    def move_task(self, **params):
        return task({'id':'move','type':'MoveTo','label':'Move',
                     'params':{'group':'left_arm','state':'saved pose','velocity':0.3,'acceleration':0.4,**params},'children':[]})

    def test_attached_specimen_move_roundtrip_and_compatibility(self):
        for side in ("left_arm", "right_arm"):
            task = self.move_task(group=side, gripper_mode="preserve", payload="specimen")
            self.assertEqual(from_xml(to_xml(task))["root"]["params"], task["root"]["params"])
        for params in ({"group": "both_arms"}, {"gripper_mode": "saved"}, {"payload": "unknown"}):
            with self.subTest(params=params), self.assertRaises(InvalidTask):
                validate(self.move_task(**{"payload": "specimen", **params}))

    def test_move_to_catalog_defaults_to_preserving_gripper(self):
        defaults=next(node['defaults'] for node in CATALOG if node['type']=='MoveTo')
        self.assertEqual(defaults['gripper_mode'],'preserve')

    def test_move_to_explicit_gripper_modes_survive_xml_roundtrip(self):
        for mode in ('preserve','saved'):
            with self.subTest(mode=mode):
                doc=self.move_task(gripper_mode=mode)
                self.assertIs(validate(doc),doc)
                xml=to_xml(doc)
                self.assertIn(f'gripper_mode="{mode}"',xml)
                self.assertEqual(from_xml(xml)['root']['params'],doc['root']['params'])

    def test_legacy_move_to_json_stays_unchanged_and_exports_explicit_preserve(self):
        doc=self.move_task();before=copy.deepcopy(doc)
        self.assertIs(validate(doc),doc)
        xml=to_xml(doc)
        self.assertIn('gripper_mode="preserve"',xml)
        self.assertEqual(doc,before)
        self.assertEqual(from_xml(xml)['root']['params']['gripper_mode'],'preserve')

    def test_legacy_move_to_xml_import_defaults_to_preserve(self):
        xml='<root BTCPP_format="4"><BehaviorTree ID="demo"><RebotMoveTo name="move" group="left_arm" state="saved pose" velocity="0.3" acceleration="0.4"/></BehaviorTree></root>'
        self.assertEqual(from_xml(xml)['root']['params'],{**self.move_task()['root']['params'],'gripper_mode':'preserve'})

    def test_move_to_rejects_invalid_modes_unknown_params_and_missing_required_params(self):
        for mode in ('','current','SAVED',None,True,0,[],{}):
            with self.subTest(mode=mode),self.assertRaises(InvalidTask):
                validate(self.move_task(gripper_mode=mode))
        for mode in ('preserve','saved'):
            with self.subTest(unknown_param=mode),self.assertRaises(InvalidTask):
                validate(self.move_task(gripper_mode=mode,unknown='ignored'))
            for missing in ('group','state','velocity','acceleration'):
                doc=self.move_task(gripper_mode=mode);del doc['root']['params'][missing]
                with self.subTest(mode=mode,missing=missing),self.assertRaises(InvalidTask):validate(doc)

    def test_move_to_xml_rejects_invalid_mode_and_unknown_ports(self):
        for extra in ('gripper_mode="current"','gripper_mode=""','gripper_mode="saved" unknown="ignored"','unknown="ignored"'):
            xml=f'<root BTCPP_format="4"><BehaviorTree ID="demo"><RebotMoveTo name="move" group="left_arm" state="saved pose" velocity="0.3" acceleration="0.4" {extra}/></BehaviorTree></root>'
            with self.subTest(extra=extra),self.assertRaises(InvalidTask):from_xml(xml)

    def test_order_survives_xml_roundtrip_and_strings_are_escaped(self):
        doc=task();doc['root']['children'] += [{'id':'move','type':'MoveTo','label':'move','params':{'group':'left_arm','state':'A & B','velocity':0.3,'acceleration':0.4},'children':[]}]
        xml=to_xml(doc)
        self.assertIn('A &amp; B',xml)
        parsed=from_xml(xml)
        self.assertEqual([x['id'] for x in parsed['root']['children']],['w1','move'])
        self.assertEqual(parsed['root']['children'][1]['params']['state'],'A & B')
    def test_invalid_numbers_ids_children_and_parameters_rejected(self):
        for mutate in (lambda d:d['root']['children'][0]['params'].update(seconds=float('nan')),
                       lambda d:d['root']['children'].append(d['root']['children'][0]),
                       lambda d:d['root']['children'][0]['params'].update(shell='ls'),
                       lambda d:d['root'].update(children=[])):
            d=task();mutate(d)
            with self.subTest(doc=d),self.assertRaises(InvalidTask):validate(d)
    def test_script_include_subtree_and_entity_rejected(self):
        for xml in ('<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><root/>',
                    '<root BTCPP_format="4"><BehaviorTree ID="d"><Script code="x:=1"/></BehaviorTree></root>',
                    '<root BTCPP_format="4"><include path="foo"/></root>',
                    '<root BTCPP_format="4"><BehaviorTree ID="d"><SubTree ID="other"/></BehaviorTree></root>'):
            with self.subTest(xml=xml),self.assertRaises(InvalidTask):from_xml(xml)
    def test_blackboard_expression_rejected(self):
        doc=task({'id':'a','type':'MoveTo','label':'A','params':{'group':'left_arm','state':'{arbitrary}','velocity':.5,'acceleration':.5},'children':[]})
        with self.assertRaises(InvalidTask):validate(doc)
    def test_duration_repeat_and_retry_roundtrip(self):
        d=task();d['root']={'id':'repeat','type':'Repeat','label':'Repeat','params':{'mode':'duration','duration_s':600,'count':1},'children':[d['root']]}
        xml=to_xml(d);self.assertIn('RepeatFor',xml)
        self.assertEqual(from_xml(xml)['root']['params']['duration_s'],600)

    def test_recorded_trajectory_roundtrip_preserves_asset_and_speed(self):
        d=task({'id':'replay','type':'ReplayTrajectory','label':'손 티칭',
                'params':{'trajectory':'recorded_01','speed':0.5},'children':[]})
        xml=to_xml(d)
        self.assertIn('<ReplayTrajectory ',xml)
        self.assertEqual(from_xml(xml)['root']['params'],d['root']['params'])

    def test_recorded_trajectory_rejects_paths_and_invalid_speed(self):
        for asset,speed in [('../outside',1),('/tmp/path',1),('{blackboard}',1),('',1),
                            ('valid',0),('valid',1.01),('valid',True),('valid',float('nan'))]:
            d=task({'id':'replay','type':'ReplayTrajectory','label':'Replay',
                    'params':{'trajectory':asset,'speed':speed},'children':[]})
            with self.subTest(asset=asset,speed=speed),self.assertRaises(InvalidTask):validate(d)
