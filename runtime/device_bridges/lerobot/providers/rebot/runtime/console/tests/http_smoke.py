#!/usr/bin/env python3
"""End-to-end API -> rclpy -> official BT.ROS2; explicit simulation mode only."""
import json
import time
import unittest
import uuid
from urllib.request import Request, urlopen

BASE = 'http://127.0.0.1:8787/api'

def call(path, method='GET', data=None):
    headers = {'Content-Type':'application/json'}
    if method!='GET': headers['X-Rebot-Token']=call('/session')['token']
    with urlopen(Request(BASE+path, method=method, headers=headers, data=json.dumps(data).encode() if data is not None else None),timeout=5) as r:
        content=r.read().decode();return json.loads(content) if 'json' in r.headers['Content-Type'] else content

class Smoke(unittest.TestCase):
    def setUp(self):
        self.assertEqual(call('/status')['backend']['mode'],'simulation','Never run this suite against planning mode')
        self.id='api_'+uuid.uuid4().hex[:12]
        self.task={'schema_version':1,'id':self.id,'name':'API integration test','description':'','layout':{},'root':{'id':'repeat','type':'Repeat','label':'repeat','params':{'mode':'count','count':2,'duration_s':10},'children':[{'id':'wait','type':'Wait','label':'wait','params':{'seconds':.1},'children':[]}]}}
        self.rev=call('/tasks/'+self.id,'PUT',{'task':self.task,'revision':None})['revision']
    def tearDown(self):call('/tasks/'+self.id+'?revision='+str(self.rev),'DELETE',{})
    def terminal(self, ident):
        end=time.monotonic()+8
        while time.monotonic()<end:
            run=call('/runs/'+ident)
            if run['status'] in ('SUCCEEDED','FAILED','CANCELED'):return run
            time.sleep(.1)
        self.fail('No terminal result')
    def test_success_and_xml_roundtrip(self):
        self.assertTrue(call('/validate','POST',{'task':self.task})['valid'])
        xml=call('/tasks/'+self.id+'/xml');restored=call('/import','POST',{'format':'xml','content':xml})['task']
        self.assertEqual(restored['root']['children'][0]['id'],'wait')
        run=call('/runs','POST',{'task_id':self.id,'revision':self.rev,'mode':'simulation'})
        result=self.terminal(run['id']);self.assertEqual(result['status'],'SUCCEEDED');self.assertEqual(result['error'],'')
        self.assertEqual(result['node_states']['wait'],'SUCCESS');self.assertTrue(result['events'])
    def test_cancel_confirmed_by_action(self):
        self.task['root']['children'][0]['params']['seconds']=10
        self.rev=call('/tasks/'+self.id,'PUT',{'task':self.task,'revision':self.rev})['revision']
        run=call('/runs','POST',{'task_id':self.id,'revision':self.rev,'mode':'simulation'})
        call('/runs/'+run['id']+'/cancel','POST',{})
        self.assertEqual(self.terminal(run['id'])['status'],'CANCELED')

if __name__=='__main__':unittest.main(verbosity=2)
