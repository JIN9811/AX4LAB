"""Stdlib client for upper agents. No ROS, shell, camera or motor dependencies."""
import json,time
from urllib.request import Request,urlopen
from urllib.parse import quote

class ObjectTaskClient:
    def __init__(self,url='http://127.0.0.1:8768',expected_backend='simulation'):
        if expected_backend not in ('simulation','hardware'):raise ValueError('Unknown backend')
        self.url=url.rstrip('/')+'/v1/';self.expected_backend=expected_backend
    def request(self,path,data=None,key=None):
        headers={'Content-Type':'application/json'}
        if key is not None:headers['Idempotency-Key']=key
        req=Request(self.url+path,data=None if data is None else json.dumps(data).encode(),headers=headers)
        with urlopen(req,timeout=10) as response:return json.load(response)
    def submit(self,object_id,key,views=2,plan_only=False):
        caps=self.request('capabilities')
        if caps['backend']!=self.expected_backend:raise RuntimeError('Object service backend mismatch')
        if object_id not in caps['objects']:raise ValueError('Object model/detector not registered')
        if not isinstance(key,str) or not 1<=len(key)<=128:raise ValueError('Stable idempotency key required')
        if type(views) is not int or not 1<=views<=3:raise ValueError('views must be 1..3')
        return self.request('jobs',dict(task='update_object_pose',object_id=object_id,views=views,mode='plan_only' if plan_only else 'execute'),key)
    def status(self,job_id):return self.request('jobs/'+quote(job_id,safe=''))
    def cancel(self,job_id):return self.request('jobs/'+quote(job_id,safe='')+'/cancel',{})
    def wait(self,job_id,timeout=300):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            job=self.status(job_id)
            if job['status']!='running':return job
            time.sleep(.5)
        raise TimeoutError('Job '+job_id+' still running; query or explicitly cancel this same job, do not resubmit with a new key')
