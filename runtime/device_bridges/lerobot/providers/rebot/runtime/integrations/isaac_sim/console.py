"""Existing AX4LAB task API/UI on an explicitly isolated Isaac endpoint."""
import os
import sys
from pathlib import Path
if os.environ.get('ROS_DOMAIN_ID')!='75':raise SystemExit('Isaac console requires domain 75')
sys.path.insert(0,'/workspace/console')
from rebot_tasks.ros_runtime import RosRuntime
from rebot_tasks import server
class IsaacRuntime(RosRuntime):
    def health(self):
        state=super().health()
        return {**state,'environment':'isaac_sim','physical_hardware':False,
                'message':'Isaac Sim · ROS 75 — '+state.get('message','')}
server.RosRuntime=IsaacRuntime
# main imports the class from its source module; replace only in this process.
import rebot_tasks.ros_runtime
rebot_tasks.ros_runtime.RosRuntime=IsaacRuntime
# Isaac owns execution snapshots, not a second task editor.
original_make_server=server.make_server
def make_server(*args,**kwargs):
    http=original_make_server(*args,**kwargs)
    store,runs=args[1],args[2]
    base=http.RequestHandlerClass
    class IsaacHandler(base):
        def route(self,method):
            from urllib.parse import urlsplit
            url=urlsplit(self.path)
            if method=='GET' and not url.path.startswith('/api/'):
                if not self.security(False):return
                query=('&'+url.query) if url.query else ''
                self.send_response(302)
                self.send_header('Location','http://127.0.0.1:8787/?target=isaac'+query)
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length','0')
                self.end_headers();return
            if method=='POST' and self.path=='/api/execution-snapshot':
                if not self.security(True):return
                from snapshot import install_snapshot
                from rebot_tasks.store import Conflict
                try:
                    value=self.body()
                    with runs.lock:result=install_snapshot(store,runs.current,value)
                    return self.respond(200,result)
                except Conflict as exc:return self.respond(409,{'error':str(exc)})
                except (ValueError,KeyError,TypeError) as exc:return self.respond(400,{'error':str(exc)})
            return super().route(method)
    http.RequestHandlerClass=IsaacHandler
    return http
server.make_server=make_server
sys.argv=['isaac-console','--host','127.0.0.1','--port','8789','--mode','planning',
          '--data','/sim/tasks','--static','/sim/web','--bt-config','/sim/bt.yaml']
server.main()
