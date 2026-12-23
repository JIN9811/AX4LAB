#!/usr/bin/env python3
"""AX4LAB scene lifecycle. Does not start or stop a physical robot session."""
import argparse,json,os,signal,subprocess,sys,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT))
from scene_data import RUNTIME,atomic_json
from connectors import action,status,stop_moveit

def alive():
 try:
  d=json.loads((RUNTIME/'server-process.json').read_text());pid=d['pid']
  return pid if str(ROOT/'server.py') in Path(f'/proc/{pid}/cmdline').read_text() else None
 except (OSError,ValueError,KeyError):return None

def running():
 try:
  with urllib.request.urlopen('http://127.0.0.1:8795/api/layout',timeout=1) as r:return json.load(r)['layout']['schema']=='ax4lab.layout.v1'
 except Exception:return False

def main():
 p=argparse.ArgumentParser();p.add_argument('command',choices=['start','stop','restart','status','moveit','isaac','isaac-stop']);a=p.parse_args();RUNTIME.mkdir(parents=True,exist_ok=True)
 if a.command in ('stop','restart'):
  pid=alive()
  if pid:
   os.kill(pid,signal.SIGTERM)
   for _ in range(30):
    if not running():break
    time.sleep(.1)
  elif running():raise SystemExit('Scene server was started outside this command. Leave it running, or stop that server first.')
  if a.command=='stop':action('isaac-stop');stop_moveit();print('Scene server stopped. MoveIt environment retained.');return
 if a.command in ('start','restart'):
  if not running():
   log=open(RUNTIME/'server.log','a');child=subprocess.Popen([sys.executable,str(ROOT/'server.py'),'--port','8795'],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env=os.environ|{'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'});log.close();atomic_json(RUNTIME/'server-process.json',{'pid':child.pid})
   for _ in range(40):
    if running():break
    if child.poll() is not None:raise SystemExit('Scene server failed; '+str(RUNTIME/'server.log'))
    time.sleep(.1)
   else:raise SystemExit('Scene server startup timeout')
  print('http://127.0.0.1:7861/static/virtual-lab.html');print('Direct: http://127.0.0.1:8795/');return
 if a.command=='status':print(json.dumps({'web':running(),**status()},ensure_ascii=False,indent=2));return
 print(json.dumps(action({'moveit':'moveit-start','isaac':'isaac-start','isaac-stop':'isaac-stop'}[a.command]),ensure_ascii=False))
if __name__=='__main__':main()
