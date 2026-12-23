"""Read-only adapters for the browser model; no ROS or device dependencies."""
import json
import math
import time
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from .hardware_observation import positions_to_joints
from .side_identity import SIDE_SCHEMA


def finite(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)


def robot_snapshot(data, *, now=None, max_age=1.5):
    now=time.time() if now is None else now
    result={'schema':'rebot.workcell.robot.v1','age_s':None,
            'arms':{s:{'state':'disconnected','joints':{}} for s in ('left','right')}}
    if not isinstance(data,dict):return result
    stamp=data.get('timestamp')
    if not finite(stamp):return result
    age=now-stamp
    result['age_s']=age
    if not 0<=age<=max_age or data.get('controller_running') is not True or data.get('side_schema')!=SIDE_SCHEMA:
        return result
    raw=data.get('raw');errors=data.get('feedback_errors')
    if not isinstance(raw,dict) or not isinstance(errors,dict):return result
    for side in result['arms']:
        q=raw.get(side)
        if side in errors or not isinstance(q,list) or len(q)!=7 or not all(finite(v) for v in q):continue
        names,values=positions_to_joints(side,q)
        result['arms'][side]={'state':'connected','joints':dict(zip(names,values))}
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class SerialReader:
    """GET existing QM profiles and snapshots only; never creates a session."""
    def __init__(self,base_url,get_json=None):
        url=urlsplit(base_url)
        if (url.scheme!='http' or url.hostname not in ('127.0.0.1','localhost','::1')
                or url.username or url.password or url.path not in ('','/') or url.query or url.fragment):
            raise ValueError('Serial API must be an HTTP loopback origin')
        self.base=base_url.rstrip('/')
        self.opener=build_opener(ProxyHandler({}),NoRedirect())
        self.get_json=get_json or self._get_json
        self.allowed={};self.profiles_at=0.

    def _get_json(self,path):
        request=Request(self.base+path,method='GET',headers={'Accept':'application/json'})
        with self.opener.open(request,timeout=1.) as response:
            raw=response.read(1024*1024+1)
        if len(raw)>1024*1024:raise ValueError('Serial snapshot too large')
        return json.loads(raw)

    def profiles(self):
        data=self.get_json('/api/serial/profiles')
        if not isinstance(data,dict) or not isinstance(data.get('profiles'),list):raise ValueError('Invalid profile response')
        self.allowed={p['id']:str(p.get('name') or 'QM100T') for p in data['profiles']
            if isinstance(p,dict) and p.get('module_id')=='qm_indicator' and isinstance(p.get('id'),str)}
        self.profiles_at=time.monotonic()
        return [{'id':key,'name':name} for key,name in self.allowed.items()]

    def latest(self,identity):
        if time.monotonic()-self.profiles_at>10:self.profiles()
        if identity not in self.allowed:raise ValueError('Select a QM100T profile')
        data=self.get_json('/api/serial/profiles/'+quote(identity,safe='')+'/latest')
        if not isinstance(data,dict):raise ValueError('Invalid serial snapshot')
        # Forward only decoded values needed by the viewer, excluding raw frames.
        m=data.get('measurement')
        measurement={k:m.get(k) for k in ('values','units','valid','checksum_valid','received_at')} if isinstance(m,dict) else None
        return {'profile_id':identity,'state':data.get('state'),'stale':data.get('stale'),
                'age_s':data.get('age_s'),'measurement':measurement}
