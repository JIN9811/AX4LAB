"""Loopback-only common task editor with explicit, fixed execution targets."""
from dataclasses import dataclass
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,mimetypes,secrets,threading,time,urllib.request,urllib.error
from pathlib import Path
from urllib.parse import urlsplit
from .store import atomic_json
from .model import valid_id
from .task_calls import has_calls

TARGETS={'physical':'http://127.0.0.1:8787','isaac':'http://127.0.0.1:8789'}
TERMINAL={'SUCCEEDED','FAILED','CANCELED'}
ROOT=Path(__file__).resolve().parents[2]

@dataclass
class RawBody:
    data:bytes
    content_type:str

class GatewayError(Exception):
    def __init__(self,status,message):self.status=status;super().__init__(message)

class BackendTransport:
    def __init__(self,*,gateway=False):self.tokens={};self.gateway=gateway
    def __call__(self,target,method,path,body=None,*,refresh_session=True):
        if target not in TARGETS or not path.startswith('/api/'):raise GatewayError(400,'Invalid target or path.')
        headers={'Accept':'application/json'}
        if self.gateway:headers['X-AX4LAB-Target']=target
        if method!='GET':
            if target not in self.tokens:self.tokens[target]=self(target,'GET','/api/session')['token']
            headers.update({'X-Rebot-Token':self.tokens[target],'Content-Type':body.content_type if isinstance(body,RawBody) else 'application/json'})
        base='http://127.0.0.1:8790' if self.gateway else TARGETS[target]
        req=urllib.request.Request(base+path,method=method,headers=headers,data=None if body is None else body.data if isinstance(body,RawBody) else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req,timeout=3 if path=='/api/status' else 320) as f:
                raw=f.read()
                value=json.loads(raw) if 'json' in f.headers.get('Content-Type','') else RawBody(raw,f.headers.get('Content-Type','application/octet-stream'))
                if not self.gateway and target=='isaac' and path=='/api/status':
                    try:fresh=time.time()-json.loads((ROOT/'.runtime/isaac-execution/status.json').read_text())['timestamp']<3
                    except (OSError,ValueError,KeyError):fresh=False
                    if not fresh:value['backend'].update(connected=False,ready=False,message='Isaac physics feedback disconnected. Reconnect Isaac Sim.')
                return value
        except urllib.error.HTTPError as e:
            if e.code==403:self.tokens.pop(target,None)
            try:message=json.loads(e.read()).get('error',str(e))
            except ValueError:message=str(e)
            # This exact response is emitted before dispatching any mutation.
            # A restarted target has a new token; renew once, never replay a
            # timeout or an ambiguous run response and never change targets.
            if (e.code==403 and method!='GET' and refresh_session
                    and message==('Reload the console session.' if self.gateway else 'Missing session token. Reload the console.')):
                return self(target,method,path,body,refresh_session=False)
            raise GatewayError(e.code,message) from e
        except (OSError,ValueError) as e:raise GatewayError(503,target+' is unavailable: '+str(e)) from e

class TargetRouter:
    def __init__(self,transport,state,reconnect=None):
        self.transport=transport;self.state=Path(state);self.state.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock();self.reconnect=reconnect;self.run_file=self.state/'run-targets.json'
        self.target_locks={target:threading.RLock() for target in TARGETS}
        self.reconnecting=set()
        self.owners=json.loads(self.run_file.read_text()) if self.run_file.exists() else {}
    def annotate(self,target,value):
        if not value:return value
        value={**value,'execution_target':target}
        if 'id' in value:
            with self.lock:
                entry={'target':target,'status':value.get('status'),'task_id':value.get('task_id')}
                if self.owners.get(value['id'])!=entry:
                    self.owners[value['id']]=entry;atomic_json(self.run_file,self.owners)
        return value
    def target_status(self,target):
        if target in self.reconnecting:
            return {'backend':{'connected':False,'ready':False,'mode':'planning','environment':'isaac_sim' if target=='isaac' else 'physical','physical_hardware':target=='physical','message':'Reconnecting '+target},'active_run':None}
        try:
            s=self.transport(target,'GET','/api/status')
            b={**s['backend'],'environment':'isaac_sim' if target=='isaac' else 'physical','physical_hardware':target=='physical'}
            s={**s,'backend':b,'active_run':self.annotate(target,s.get('active_run'))}
        except GatewayError as e:
            pending=next(({'id':k,**v,'status':'UNKNOWN','execution_target':target} for k,v in self.owners.items() if v['target']==target and v.get('status') not in TERMINAL),None)
            s={'backend':{'connected':False,'ready':False,'mode':'planning','environment':'isaac_sim' if target=='isaac' else 'physical','message':str(e)},'active_run':pending}
        return s
    def all_status(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            return dict(zip(TARGETS,pool.map(self.target_status,TARGETS)))
    def dispatch(self,target,method,path,body=None):
        if target not in TARGETS:raise GatewayError(400,'Unknown execution target.')
        bare=urlsplit(path).path
        if bare.startswith('/api/reason/'):
            from .reason_client import reason_request
            return reason_request(target,method,path,body)
        if method=='GET' and bare in ('/api/status','/api/targets'):
            states=self.all_status()
            return {'targets':states,**states[target]}
        if bare=='/api/target/reconnect' and method=='POST':
            if body:raise GatewayError(400,'Reconnect requires an empty body.')
            with self.target_locks[target]:
                state=self.target_status(target)
                interrupted=target=='isaac' and (not state['backend'].get('connected') or state.get('active_run',{} ) and state['active_run'].get('status')=='UNKNOWN')
                if state.get('active_run') and not interrupted:raise GatewayError(409,'Finish or cancel this target\'s active task before reconnecting.')
                self.reconnecting.add(target)
                try:
                    if self.reconnect:self.reconnect(target)
                    else:self.transport(target,'POST','/api/mtc/reconnect',{})
                finally:self.reconnecting.discard(target)
            return self.dispatch(target,'GET','/api/status')
        # All definitions remain in the original task store. Switching target never saves.
        canonical=bare.startswith('/api/tasks') or bare in ('/api/catalog','/api/validate','/api/import')
        if canonical:return self.transport('physical',method,path,body)
        if bare=='/api/runs' and method=='POST':
            if not isinstance(body,dict):raise GatewayError(400,'Expected a run request.')
            valid_id(body.get('task_id',''))
            if 'research' in body and (not isinstance(body['research'], dict) or body['research'].get('target') != target):
                raise GatewayError(400, 'Research execution target mismatch.')
            with self.target_locks[target]:
                selected=self.target_status(target)
                if not selected['backend'].get('connected'):raise GatewayError(503,selected['backend'].get('message','Target disconnected'))
                if selected.get('active_run'):raise GatewayError(409,'This execution target already has an active task.')
                if target=='isaac':
                    saved=self.transport('physical','GET','/api/tasks/'+body['task_id'])
                    if saved['task'].get('root') and has_calls(saved['task']):
                        saved=self.transport('physical','GET','/api/tasks/'+body['task_id']+'?resolved=1')
                    revisions=saved.pop('call_revisions',{})
                    if 'call_revisions' in body:
                        body=body.copy()
                        if body.pop('call_revisions')!=revisions:
                            raise GatewayError(409,'A called task changed. Review its new revision before running.')
                    if type(body.get('revision')) is not int or saved['revision']!=body['revision']:raise GatewayError(409,'Task revision changed; reload the saved task.')
                    if saved.get('archived_at'):raise GatewayError(409,'Restore the archived task before execution.')
                    self.transport('isaac','POST','/api/execution-snapshot',saved)
                return self.annotate(target,self.transport(target,method,path,body))
        if bare.startswith('/api/runs/'):
            ident=bare.split('/')[3];owner=self.owners.get(ident)
            if owner and owner['target']!=target:raise GatewayError(409,'This run belongs to a different execution target.')
            if method!='GET' and not owner:raise GatewayError(409,'Read the run from its target before changing it.')
            return self.annotate(target,self.transport(target,method,path,body))
        if bare=='/api/runs' and method=='GET':
            return {'runs':[self.annotate(target,r) for r in self.transport(target,method,path)['runs']]}
        return self.transport(target,method,path,body)

def reconnect_target(target):
    import subprocess
    transport=BackendTransport()
    if target=='isaac':
        try:
            current=transport(target,'GET','/api/status')
            healthy=current['backend'].get('connected') and current['backend'].get('ready') and current.get('active_run',{} ) is None
            if current.get('active_run') and current['active_run'].get('status')=='UNKNOWN':healthy=False
        except GatewayError:healthy=False
        if not healthy:
            # Explicit reconnect may stop only the owned simulated executor.
            # control.py records interrupted outcomes after verified shutdown.
            subprocess.run(['python3',str(ROOT/'integrations/isaac_sim/control.py'),'restart','--gui','--cameras','all','--printer-specimen','printer_right'],check=True,timeout=300)
            return
    transport(target,'POST','/api/mtc/reconnect',{})

def make_gateway(address,router,static,*,editor_url=None):
    token=secrets.token_urlsafe(32);static=Path(static).resolve()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def respond(self,status,data,kind='application/json'):
            raw=json.dumps(data,ensure_ascii=False).encode() if kind=='application/json' else data
            self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers();self.wfile.write(raw)
        def route(self,method):
            try:
                host=self.headers.get('Host','');u=urlsplit('http://'+host)
                if u.hostname not in ('localhost','127.0.0.1','::1') or u.port!=self.server.server_port:raise GatewayError(403,'Use the local task console address.')
                if self.headers.get('Origin') not in (None,'http://'+host):raise GatewayError(403,'Cross-origin request rejected.')
                if method!='GET' and not secrets.compare_digest(self.headers.get('X-Rebot-Token',''),token):raise GatewayError(403,'Reload the console session.')
                path=urlsplit(self.path).path
                if path=='/api/session' and method=='GET':return self.respond(200,{'token':token})
                if path.startswith('/api/'):
                    if self.headers.get('Transfer-Encoding'):raise GatewayError(400,'Transfer encoding unsupported.')
                    length=int(self.headers.get('Content-Length',0))
                    kind=self.headers.get_content_type()
                    binary=method=='POST' and path=='/api/grasp/stls' and kind in ('model/stl','application/octet-stream')
                    if not 0<=length<=(64*1024*1024 if binary else 1048576):raise GatewayError(413,'Request exceeds size limit.')
                    raw=self.rfile.read(length)
                    body=RawBody(raw,kind) if binary else json.loads(raw) if length else None
                    target=self.headers.get('X-AX4LAB-Target','physical')
                    value=router.dispatch(target,method,self.path,body)
                    return self.respond(200,value.data,value.content_type) if isinstance(value,RawBody) else self.respond(200,value)
                if method!='GET':raise GatewayError(404,'Not found.')
                if editor_url:
                    self.send_response(302)
                    self.send_header('Location',editor_url+self.path)
                    self.send_header('Cache-Control','no-store')
                    self.send_header('Content-Length','0')
                    self.end_headers();return
                file=(static/(path.lstrip('/') or 'index.html')).resolve()
                if not file.is_relative_to(static) or not file.is_file():raise GatewayError(404,'Not found.')
                return self.respond(200,file.read_bytes(),mimetypes.guess_type(file)[0] or 'application/octet-stream')
            except GatewayError as e:return self.respond(e.status,{'error':str(e)})
            except (ValueError,KeyError,TypeError):return self.respond(400,{'error':'Invalid request.'})
            except (BrokenPipeError,ConnectionResetError):pass
            except Exception:
                import traceback;traceback.print_exc();return self.respond(500,{'error':'Gateway error; inspect task gateway logs.'})
        def do_GET(self):self.route('GET')
        def do_POST(self):self.route('POST')
        def do_PUT(self):self.route('PUT')
        def do_PATCH(self):self.route('PATCH')
        def do_DELETE(self):self.route('DELETE')
        def do_OPTIONS(self):self.respond(403,{'error':'Cross-origin request rejected.'})
    server=ThreadingHTTPServer(address,Handler);server.daemon_threads=True;return server

def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8790);p.add_argument('--static',type=Path,default=ROOT/'console/web/dist');p.add_argument('--state',type=Path,default=ROOT/'.runtime/target-gateway');a=p.parse_args()
    router=TargetRouter(BackendTransport(),a.state,reconnect_target)
    server=make_gateway(('127.0.0.1',a.port),router,a.static,editor_url='http://127.0.0.1:8787')
    print('AX4LAB execution targets: http://127.0.0.1:'+str(a.port),flush=True)
    server.serve_forever()
if __name__=='__main__':main()
