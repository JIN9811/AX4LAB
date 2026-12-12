"""Local, bounded gravity request/reply transport independent of DDS displays.

Linux abstract datagrams stay on this host. No thread, ROS node or motor handle.
Replies use the acquisition time retained by the client, never receipt time.
"""
import json
import math
import socket
import time
import uuid
from .gravity_feedforward import GravityBlend

MAX_PACKET=65536
MAX_AGE=.1


def address(name):
    if not isinstance(name,str) or not name or len(name.encode())>90 or '\0' in name:
        raise ValueError('Invalid local gravity address')
    return '\0'+name


def torques(values):
    if len(values)!=12:raise ValueError('Expected twelve gravity torques')
    return GravityBlend.valid(values[:6])+GravityBlend.valid(values[6:])


class GravityClient:
    def __init__(self,name):
        self.server=address(name);self.session=uuid.uuid4().hex
        self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.socket.setblocking(False)
        self.socket.bind(address('rebot-g-'+self.session))
        self.pending={};self.sequence=0;self.accepted=0;self.dropped=0

    def submit(self,positions,sampled):
        if not math.isfinite(sampled):raise ValueError('Invalid acquisition time')
        self.sequence+=1
        data=json.dumps(dict(session=self.session,sequence=self.sequence,sampled=sampled,
            positions=positions),allow_nan=False).encode()
        if len(data)>MAX_PACKET:raise ValueError('Gravity request too large')
        try:self.socket.sendto(data,self.server)
        except OSError:
            self.dropped+=1;return False
        self.pending[self.sequence]=sampled
        while len(self.pending)>16:self.pending.pop(next(iter(self.pending)))
        return True

    def poll(self):
        result=None
        for _ in range(32):
            try:data=self.socket.recv(MAX_PACKET)
            except BlockingIOError:break
            try:
                reply=json.loads(data);seq=reply['sequence']
                if reply['session']!=self.session or not isinstance(seq,int) or seq<=self.accepted:continue
                sampled=self.pending.get(seq)
                if sampled is None or not 0<=time.monotonic()-sampled<=MAX_AGE:continue
                values=torques(reply['torques'])
            except (ValueError,TypeError,KeyError,OverflowError):continue
            self.accepted=seq;result=(values,sampled)
            self.pending={k:v for k,v in self.pending.items() if k>seq}
        return result

    def close(self):self.socket.close()
    def __enter__(self):return self
    def __exit__(self,*_):self.close()


class GravityServer:
    def __init__(self,name,compute):
        self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        try:self.socket.bind(address(name))  # Second worker fails; never steal a live socket.
        except BaseException:self.socket.close();raise
        self.compute=compute;self.last_error=''

    def step(self,timeout=.05):
        self.socket.settimeout(timeout)
        try:data,peer=self.socket.recvfrom(MAX_PACKET)
        except socket.timeout:return False
        self.socket.setblocking(False)
        # Drain a bounded burst and compute only its most recent observation.
        for _ in range(31):
            try:data,peer=self.socket.recvfrom(MAX_PACKET)
            except BlockingIOError:break
        try:
            request=json.loads(data)
            if (not isinstance(request['session'],str) or len(request['session'])!=32
                    or type(request['sequence']) is not int or request['sequence']<=0
                    or not 0<=time.monotonic()-request['sampled']<=MAX_AGE):return False
            values=torques(self.compute(request['positions']))
            response=json.dumps(dict(session=request['session'],sequence=request['sequence'],
                torques=values),allow_nan=False).encode()
            self.socket.sendto(response,peer);self.last_error='';return True
        except (ValueError,TypeError,KeyError,OverflowError,OSError) as exc:
            self.last_error=str(exc);return False

    def close(self):self.socket.close()
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
