import tempfile,threading,unittest
from pathlib import Path
from rebot_tasks.client import ConnectorClient
from rebot_tasks.connector import capture_args
from rebot_tasks.server import make_server
from rebot_tasks.store import TaskStore
from rebot_tasks.runs import RunController
from rebot_tasks.cli import parser
from unittest.mock import patch
from types import SimpleNamespace
from rebot_tasks.cli import lifecycle
from rebot_tasks import cli
import json
from test_runs import Runtime

class ConnectorTests(unittest.TestCase):
    def test_cli_capture_and_external_environment_options(self):
        p=parser()
        self.assertEqual(p.parse_args(['pose','save','닫힘','--arm','left']).name,'닫힘')
        self.assertEqual(p.parse_args(['trajectory','record','opening','--arm','both']).trajectory_command,'record')
        a=p.parse_args(['start','--mode','planning','--external-planning','--ros-domain','91'])
        self.assertTrue(a.external_planning);self.assertEqual(a.ros_domain,91)
    def test_contract_rejects_unrelated_mutations(self):
        for data in [{'name':'../bad','arm':'both'},{'name':'name','arm':'third'},{'name':'x','arm':'left','torque':True}]:
            with self.assertRaises(ValueError):capture_args(data)
    def test_start_does_not_claim_to_switch_a_running_environment(self):
        state=[{'Config':{'Labels':{'rebot.tasks':'1'},'Env':['REBOT_TASKS_MODE=planning','ROS_DOMAIN_ID=73']},'State':{'Running':True}}]
        state[0]['Mounts'] = [
            {'Type': 'bind', 'Source': str(cli.DATA), 'Destination': '/data', 'RW': True},
            {'Type': 'bind', 'Source': str(cli.ROOT), 'Destination': '/workspace', 'RW': False},
        ]
        with patch('rebot_tasks.cli.docker', return_value=SimpleNamespace(returncode=0,stdout=json.dumps(state))) as docker:
            with self.assertRaisesRegex(RuntimeError,'another ROS domain'):
                lifecycle(parser().parse_args(['start','--mode','planning','--external-planning','--ros-domain','91']))
            self.assertEqual(docker.call_count,1)
    def test_client_connects_to_independent_environment_without_rviz(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime=Runtime();calls=[]
            runtime.connector=lambda:{'api_version':1,'id':'test_environment','capabilities':{'pose_capture':True}}
            runtime.states=lambda:{'states':['A'],'available':True}
            runtime.trajectories=lambda:{'trajectories':[],'available':True}
            runtime.save_pose=lambda name,arm:calls.append((name,arm)) or {'success':True,'message':name}
            store=TaskStore(Path(temp));server=make_server(('127.0.0.1',0),store,RunController(store,runtime),runtime,Path(temp))
            thread=threading.Thread(target=server.serve_forever);thread.start()
            try:
                client=ConnectorClient('http://127.0.0.1:'+str(server.server_address[1]))
                self.assertEqual(client.info()['id'],'test_environment')
                self.assertEqual(client.poses()['states'],['A'])
                self.assertTrue(client.save_pose('시편','right')['success'])
                self.assertEqual(calls,[('시편','right')])
                with self.assertRaises(RuntimeError):client.save_pose('../bad','both')
                self.assertEqual(len(calls),1)
            finally:server.shutdown();server.server_close();thread.join()
