#!/usr/bin/env python3
"""Local SDL job API. Default backend is simulation; hardware is explicit."""
import argparse
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import shlex
import signal
import subprocess
import threading
import time
from urllib.request import Request, urlopen
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.object_jobs import JobStore, worker_failure
from rebot_vr_mock.object_localization import CAPABILITIES
from rebot_vr_mock.object_preflight import workspace_work

class Jobs:
    def __init__(self,root,backend,replay):
        self.root=root;self.backend=backend;self.replay=replay
        self.folder=root/'.runtime/object-tasks'/backend;self.folder.mkdir(parents=True,exist_ok=True)
        self.store=JobStore(self.folder/'jobs.db');interrupted=self.store.interrupt_active()
        if backend=='hardware' and interrupted:
            (root/'.runtime/object-scan-blocked.json').write_text(json.dumps({'reason':'server_restarted_with_active_jobs','jobs':interrupted}))
        self.lock=threading.Lock();self.threads=[];self.active=set();self.closing=False
    def submit(self,key,data):
        with self.lock:
            if self.closing:raise RuntimeError('Server shutting down')
            if self.backend=='hardware' and (self.root/'.runtime/object-scan-blocked.json').exists():raise RuntimeError('Previous hardware outcome unresolved; inspect evidence before retry')
            job,new=self.store.submit(key,data)
            if new:
                folder=self.folder/job['job_id'];folder.mkdir()
                (folder/'request.json').write_text(json.dumps(job['request']))
                self.active.add(job['job_id'])
                thread=threading.Thread(target=self.run,args=(job,folder),daemon=False)
                self.threads.append(thread);thread.start()
            return job
    def fail(self,job_id,error,launched):
        result=worker_failure(self.backend,error,launched)
        if result['status']=='outcome_uncertain':
            (self.root/'.runtime/object-scan-blocked.json').write_text(json.dumps({'job_id':job_id,'reason':'worker_outcome_unknown','error':str(error)}))
        self.store.finish(job_id,result)

    def run(self,job,folder):
        launched=False
        try:
            script=self.root/'tools'/('object_scan_simulate.py' if self.backend=='simulation' else 'object_scan_worker.py')
            args=['/usr/bin/python3',str(script),'--request',str(folder/'request.json'),'--output',str(folder)]
            if self.backend=='simulation':
                if self.replay:args+=['--replay',str(self.replay)]
                args[0]=str(workspace_work(self.root)/'graspnet-spike/venv/bin/python')
                command=args;env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
            else:
                work=workspace_work(self.root);ros=work/'grasp-search-ros/root/opt/ros/jazzy'
                env={**os.environ,'ROS_DOMAIN_ID':'73','ROS_AUTOMATIC_DISCOVERY_RANGE':'LOCALHOST','OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1',
                     'PYTHONPATH':str(ros/'lib/python3.12/site-packages')+':'+os.environ.get('PYTHONPATH',''),
                     'LD_LIBRARY_PATH':str(ros/'lib')+':'+os.environ.get('LD_LIBRARY_PATH','')}
                command=['bash','-c','source /opt/ros/jazzy/setup.bash\nexec '+shlex.join(args)]
            (folder/'lease').touch()
            with (folder/'worker.log').open('a') as log:
                process=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT)
                launched=True
                while process.poll() is None:
                    (folder/'lease').touch();time.sleep(.2)
            if not (folder/'result.json').exists():raise RuntimeError('Worker exited without result; inspect worker.log')
            result=json.loads((folder/'result.json').read_text())
            result['backend']=self.backend
            self.store.finish(job['job_id'],result)
        except Exception as e:self.fail(job['job_id'],e,launched)
        finally:
            with self.lock:self.active.discard(job['job_id'])
    def cancel(self,job_id):
        job=self.store.get(job_id)
        if job['status']=='running':(self.folder/job_id/'cancel').touch()
        return {'job_id':job_id,'status':job['status'],'cancel_requested':job['status']=='running'}
    def close(self):
        with self.lock:
            self.closing=True
            for job_id in list(self.active):(self.folder/job_id/'cancel').touch()
        for thread in self.threads:thread.join()


def serve(args):
    folder=ROOT/'.runtime/object-tasks';folder.mkdir(parents=True,exist_ok=True)
    lock=(folder/(args.backend+'.server.lock')).open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    class Handler(BaseHTTPRequestHandler):
        def respond(self,code,data):
            encoded=json.dumps(data).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(encoded)));self.end_headers();self.wfile.write(encoded)
        def do_GET(self):
            try:
                if self.path=='/v1/capabilities':self.respond(200,dict(CAPABILITIES,backend=args.backend,display='registered_objects_only'));return
                parts=self.path.strip('/').split('/')
                if len(parts)==3 and parts[:2]==['v1','jobs']:
                    self.respond(200,jobs.store.get(parts[2]));return
                self.respond(404,{'error':'Unknown endpoint'})
            except KeyError:self.respond(404,{'error':'Job not found'})
        def do_POST(self):
            try:
                # No browser-origin request can initiate physical actions.
                if self.headers.get('Origin'):raise ValueError('Browser-origin requests are not accepted')
                length=int(self.headers.get('Content-Length','0'))
                if not 0<=length<=8192:raise ValueError('Request body too large')
                data=json.loads(self.rfile.read(length) or '{}')
                if self.path=='/v1/jobs':self.respond(202,jobs.submit(self.headers.get('Idempotency-Key'),data));return
                parts=self.path.strip('/').split('/')
                if len(parts)==4 and parts[:2]==['v1','jobs'] and parts[3]=='cancel':self.respond(202,jobs.cancel(parts[2]));return
                self.respond(404,{'error':'Unknown endpoint'})
            except (ValueError,TypeError) as e:self.respond(400,{'error':str(e)})
            except KeyError:self.respond(404,{'error':'Job not found'})
            except RuntimeError as e:self.respond(409,{'error':str(e)})
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    jobs=Jobs(ROOT,args.backend,args.replay)
    signal.signal(signal.SIGTERM,lambda *_:threading.Thread(target=server.shutdown).start())
    print(f'Object tasks: http://127.0.0.1:{args.port} backend={args.backend}',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();jobs.close();lock.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('serve');p.add_argument('--backend',choices=['simulation','hardware'],default='simulation');p.add_argument('--replay',type=Path);p.add_argument('--port',type=int,default=8768)
    p=sub.add_parser('update');p.add_argument('object_id');p.add_argument('--views',type=int,default=2);p.add_argument('--plan-only',action='store_true');p.add_argument('--key',default=None);p.add_argument('--port',type=int,default=8768)
    for cmd in ['status','cancel']:
        p=sub.add_parser(cmd);p.add_argument('job_id');p.add_argument('--port',type=int,default=8768)
    p=sub.add_parser('capabilities');p.add_argument('--port',type=int,default=8768)
    p=sub.add_parser('ready');p.add_argument('--software-only',action='store_true')
    a=parser.parse_args()
    if a.command=='ready':
        command=[sys.executable,str(ROOT/'tools/object_preflight.py')]
        if a.software_only:command.append('--software-only')
        raise SystemExit(subprocess.call(command))
    if a.command=='serve':serve(a);return
    url=f'http://127.0.0.1:{a.port}/v1/'
    if a.command=='update':
        request=Request(url+'jobs',data=json.dumps({'task':'update_object_pose','object_id':a.object_id,'views':a.views,'mode':'plan_only' if a.plan_only else 'execute'}).encode(),headers={'Content-Type':'application/json','Idempotency-Key':a.key or uuid.uuid4().hex})
    elif a.command=='capabilities':request=Request(url+'capabilities')
    else:request=Request(url+'jobs/'+a.job_id+('/cancel' if a.command=='cancel' else ''),data=b'{}' if a.command=='cancel' else None)
    with urlopen(request,timeout=10) as response:print(json.dumps(json.load(response),ensure_ascii=False,indent=2))

if __name__=='__main__':main()
