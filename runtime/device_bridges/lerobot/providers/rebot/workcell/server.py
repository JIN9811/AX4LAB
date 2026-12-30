#!/usr/bin/env python3
"""Loopback arrangement editor. Saves model layout only; no device controls."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import argparse,copy,hashlib,json,os,threading
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from urllib.parse import urlsplit,unquote
from layout import ROOT,validate
from storage import lock,read,save,Conflict
import position_job
import connectors
import grippers
from scene_data import bed_tracking,snapshot,status,RUNTIME
class Handler(SimpleHTTPRequestHandler):
 def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT),**kw)
 def log_message(self,*a):pass
 def end_headers(self):self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');super().end_headers()
 def local(self):
  host=self.headers.get('Host','');return urlsplit('http://'+host).hostname in ('127.0.0.1','localhost','::1') and self.headers.get('Origin','http://'+host)=='http://'+host and self.headers.get('Sec-Fetch-Site')!='cross-site'
 def reply(self,data,code=200):
  raw=json.dumps(data,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
 def do_GET(self):
  if not self.local():self.send_error(403);return
  path=urlsplit(self.path).path
  if path=='/api/grippers':
   try:self.reply(grippers.state())
   except (OSError,ValueError) as e:self.reply({'error':str(e)},503)
   return
  if path=='/api/environments':self.reply(status());return
  if path=='/api/live':
   try:self.reply(json.loads((RUNTIME/'live.json').read_text()))
   except (OSError,ValueError):self.reply({})
   return
  if path=='/api/scene':
   with lock:d,h=read()
   self.reply({**snapshot(d),'bed_tracking':bed_tracking(d)});return
  if path=='/api/layout':
   with lock:d,h=read()
   self.reply({'layout':d,'etag':h});return
  if path=='/api/bed-calibration':
   p=STATE_ROOT/'evidence/bed-latest.json';p=p if p.exists() else STATE_ROOT/'evidence/bed-calibration.json';self.reply(json.loads(p.read_text()) if p.exists() else {});return
  if path=='/api/position-update' or path.startswith('/api/position-update/'):
   try:self.reply({'job':position_job.get(path.rsplit('/',1)[-1] if path.startswith('/api/position-update/') else None)})
   except ValueError as e:self.reply({'error':str(e)},404)
   return
  if path=='/api/initial':self.reply(json.loads((STATE_ROOT/'layout.initial.json').read_text()));return
  super().do_GET()
 def do_POST(self):
  if not self.local():self.send_error(403);return
  path=urlsplit(self.path).path
  if path not in ('/api/layout','/api/position-update','/api/connectors'):self.send_error(404);return
  try:
   n=int(self.headers.get('Content-Length',0))
   if not 0<n<64000:raise ValueError('Invalid body')
   body=json.loads(self.rfile.read(n))
   if not isinstance(body,dict):raise ValueError('Invalid request')
   if path=='/api/connectors':self.reply(connectors.action(body.get('action')));return
   if path=='/api/position-update':self.reply({'job':position_job.start(body.get('targets'),body.get('etag'),wrist_run=body.get('wrist_run'))},202)
   else:self.reply(save(body.get('layout'),body.get('etag')))
  except Conflict as e:self.reply({'error':str(e)},409)
  except (ValueError,TypeError,KeyError,json.JSONDecodeError) as e:self.reply({'error':str(e)},400)
  except Exception as e:self.reply({'error':'요청 실패: '+str(e)},500)
 def translate_path(self,path):
  name=unquote(urlsplit(path).path).lstrip('/') or 'index.html'
  if '..' in name.split('/') or '\\' in name:return str(ROOT/'__missing__')
  if name.startswith('printer/'):
   rel=name.removeprefix('printer/') or 'index.html'
   if rel in ['index.html','viewer.js','scene.json','revision.json','runtime.js','kinematics.js'] or rel.startswith(('vendor/','exports/','textures/')):return str(MODEL_ROOT/'bambu-x2d-combo-model'/rel)
  if name=='desk/':return str(MODEL_ROOT/'2s-living-desk-1600/index.html')
  if name.startswith('desk/'):
   rel=name.removeprefix('desk/')
   if rel in ['index.html','viewer.js','scene.json'] or rel.startswith(('vendor/','exports/')):return str(MODEL_ROOT/'2s-living-desk-1600'/rel)
  if name in ['index.html','library.html','viewer.js','live_view.js','gripper_view.js','layout.initial.json'] or name.startswith(('assets/','vendor/','exports/')):return str(ROOT/name)
  return str(ROOT/'__missing__')
 def list_directory(self,path):self.send_error(404);return None
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8795);a=p.parse_args();connectors.supervise();print(f'http://127.0.0.1:{a.port}',flush=True);ThreadingHTTPServer(('127.0.0.1',a.port),Handler).serve_forever()
