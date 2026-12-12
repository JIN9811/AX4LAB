"""Launch only scene readers/viewers. Never starts hardware control."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import json,os,signal,subprocess,sys,time,threading
from pathlib import Path
from scene_data import ROOT,RUNTIME,status,atomic_json
lock=threading.Lock()
CONFIG=STATE_ROOT/'connections.json'
DEFAULT={'moveit_auto_connect':True,'isaac_root':'/home/jin/IsaacSim-6.2.0','isaac_auto_start':False}
def configuration():
 try:return DEFAULT|json.loads(CONFIG.read_text())
 except (OSError,ValueError):return DEFAULT.copy()
def start_moveit():
 result=subprocess.run(['docker','inspect','rebot-planning','--format','{{.State.Running}}'],capture_output=True,text=True,timeout=5)
 if result.returncode or result.stdout.strip()!='true':return {'message':'MoveIt 대기 · rebot-planning 시작 후 자동 연결'}
 subprocess.run(['docker','exec','-d','rebot-planning','bash','-lc','source /workspace/install/setup.bash && exec /usr/bin/python3 /workspace/tools/ax4lab_scene_bridge.py >> /workspace/.runtime/workcell-scene/moveit.log 2>&1'],check=True,timeout=5)
 return {'message':'MoveIt 환경 연결 요청 완료'}
def stop_moveit():
 code="import os,signal; from pathlib import Path; name=b'/workspace/tools/ax4lab_scene_bridge.py'; ids=[int(p.parent.name) for p in Path('/proc').glob('[0-9]*/cmdline') if p.read_bytes().split(b'\\0')[1:2]==[name]]; [os.kill(pid,signal.SIGINT) for pid in ids]"
 subprocess.run(['docker','exec','rebot-planning','python3','-c',code],capture_output=True,timeout=5)
def isaac_alive():
 try:
  d=json.loads((RUNTIME/'isaac-process.json').read_text());pid=d['pid'];cmd=Path(f'/proc/{pid}/cmdline').read_text()
  return pid if 'isaac' in cmd and 'isaac_scene.py' in cmd else None
 except (OSError,ValueError,KeyError):return None
def action(name):
 with lock:
  RUNTIME.mkdir(exist_ok=True,parents=True)
  if name=='moveit-start':return start_moveit()
  if name=='isaac-start':
   if isaac_alive():return {'message':'Isaac 실행 중 · 환경 연결 대기'}
   cfg=configuration();exe=Path(cfg['isaac_root'])/'python.sh'
   if not exe.is_file():raise ValueError('Isaac python.sh를 찾을 수 없습니다.')
   log=open(RUNTIME/'isaac.log','a');p=subprocess.Popen([str(exe),str(ROOT/'isaac_scene.py')],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env=os.environ.copy());log.close();atomic_json(RUNTIME/'isaac-process.json',{'pid':p.pid,'started':time.time()});return {'message':'Isaac 시작 중 · 준비되면 상태가 갱신됩니다.'}
  if name=='isaac-stop':
   pid=isaac_alive()
   if pid:os.killpg(pid,signal.SIGTERM)
   return {'message':'Isaac 종료 요청 · MoveIt 연결 유지'}
  raise ValueError('Unknown connector action')
def supervise():
 RUNTIME.mkdir(exist_ok=True,parents=True)
 def run():
  while True:
   if configuration()['moveit_auto_connect'] and not status()['moveit']['connected']:
    try:start_moveit()
    except (OSError,subprocess.SubprocessError):pass
   if configuration().get('isaac_auto_start'):
    try:action('isaac-start')
    except (OSError,ValueError,subprocess.SubprocessError):pass
   time.sleep(15)
 threading.Thread(target=run,name='scene-connectors',daemon=True).start()
if __name__=='__main__':
 import argparse
 p=argparse.ArgumentParser();p.add_argument('action',choices=['status','moveit-start','isaac-start','isaac-stop']);a=p.parse_args();print(json.dumps(status() if a.action=='status' else action(a.action),ensure_ascii=False,indent=2))
