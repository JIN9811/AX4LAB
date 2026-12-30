"""Asynchronous camera-only registration. No motor owner, ROS or printer commands."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import copy,json,os,re,subprocess,threading,uuid
from pathlib import Path
from layout import ROOT
import storage
job_lock=threading.RLock();active=None;states={};JOBS=STATE_ROOT/'.position-jobs'
TERMINAL={'succeeded','partial','rejected','error','conflict','interrupted'}

def update(id,**values):
 with job_lock:
  states[id].update(values);p=JOBS/id/'status.json';tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(states[id],ensure_ascii=False,indent=2));os.replace(tmp,p)

def get(id=None):
 with job_lock:
  if id is None:
   if active:id=active
   elif (JOBS/'latest.json').exists():id=json.loads((JOBS/'latest.json').read_text())['id']
   else:return None
  if not re.fullmatch('[0-9a-f]{32}',id):raise ValueError('Invalid job id')
  if id in states:
   value=copy.deepcopy(states[id]);progress=JOBS/id/'progress.json'
   if value['status']=='measuring' and progress.exists():value['message']=json.loads(progress.read_text())['message']
   return value
  path=JOBS/id/'status.json'
  if not path.exists():raise ValueError('Job not found')
  value=json.loads(path.read_text())
  if value['status'] not in TERMINAL:value.update(status='interrupted',message='서버가 재시작되어 측정이 중단됐습니다. 다시 실행하세요.')
  return value

def apply_measurement(layout,report,etag):
 result=copy.deepcopy(layout);applied=[]
 support=report.get('support',{})
 if support.get('accepted'):
  next(e for e in result['entities'] if e['id']=='desk')['xyz_mm']=support['xyz_mm'];applied.append('desk')
 for e in result['entities']:
  measured=report['results'].get(e['id'])
  if measured and measured['accepted']:
   if measured.get('pose_accepted',True):e['xyz_mm']=measured['xyz_mm'];e['rpy_deg']=measured['rpy_deg']
   if e['asset']=='printer' and measured.get('bed',{}).get('accepted'):e.setdefault('state',{})['bed_down_mm']=measured['bed']['bed_down_mm']
   applied.append(e['id'])
 if not applied:return None,[]
 return storage.save(result,etag),applied

def start(targets,etag,*,wrist_run=None):
 global active
 with job_lock:
  if active and states[active]['status'] not in TERMINAL:raise storage.Conflict('D555 측정이 이미 진행 중입니다.')
  if not isinstance(targets,list) or not targets or len(set(targets))!=len(targets) or any(t not in ('scale','printer_left','printer_right') for t in targets):raise ValueError('Invalid measurement targets')
  with storage.lock:layout,h=storage.read()
  if h!=etag:raise storage.Conflict('먼저 최신 저장값을 불러오세요.')
  if wrist_run is not None:
   from paired_registration import read_views
   printers=[t for t in targets if t.startswith('printer_')]
   if not printers:raise ValueError('Wrist registration requires a printer')
   for printer in printers:read_views(RUNTIME_ROOT,wrist_run,layout,printer)
  id=uuid.uuid4().hex;folder=JOBS/id;folder.mkdir(parents=True);active=id;states[id]={'id':id,'wrist_run':wrist_run,'targets':targets,'status':'queued','message':'D555 측정 준비 중','base_revision':layout['revision'],'base_bed_revision':layout.get('bed_revision',0)};update(id)
  (folder/'layout-before.json').write_text(json.dumps(layout,ensure_ascii=False,indent=2));(JOBS/'latest.json').write_text(json.dumps({'id':id}))
  threading.Thread(target=run,args=(id,layout,etag),daemon=True).start();return get(id)

def run(id,layout,etag):
 folder=JOBS/id
 try:
  cfg=json.loads((ROOT/'registration/config.json').read_text());update(id,status='capturing',message='D555 컬러·깊이 촬영 중')
  env=dict(os.environ);env.update(OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
  cmd=[cfg['capture_python'],str(ROOT/'capture_d555.py'),'--out',str(folder/'capture'),'--samples','10','--serial',cfg['serial'],'--ip',cfg['ip']]
  with (folder/'capture.log').open('w') as log:completed=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,env=env,timeout=100)
  if completed.returncode:raise RuntimeError('D555 촬영 실패: '+(folder/'capture.log').read_text()[-900:])
  update(id,status='measuring',message='테이블 기준으로 카메라 좌표 재정합 중')
  # Bound the numerical worker as well; a backend failure must not leave the UI busy forever.
  cmd=['/usr/bin/python3',str(ROOT/'position_worker.py'),'--job',str(folder)]
  with (folder/'measurement.log').open('w') as log:completed=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,env=env,timeout=120)
  if completed.returncode:raise RuntimeError((folder/'measurement.log').read_text()[-1600:])
  report=json.loads((folder/'capture/measurement.json').read_text());update(id,status='saving',message='정합 결과를 확인하고 배치 저장 중')
  if states[id].get('wrist_run'):
   for name,entry in report['results'].items():
    if name.startswith('printer_') and not entry.get('pose_accepted'):
     raise ValueError(name + ': ' + (entry.get('reason') or 'D555 and wrist registration did not converge'))
  saved,applied=apply_measurement(layout,report,etag)
  complete=sum(r.get('complete',r['accepted']) for r in report['results'].values());total=len(states[id]['targets'])
  status='succeeded' if complete==total else 'partial' if applied else 'rejected';reasons=[]
  for name,r in report['results'].items():
   if not r.get('pose_accepted',r['accepted']):reasons.append(f"{name} 위치: "+r.get('reason','; '.join(r.get('fit',{}).get('issues',[]))))
   if 'bed' in r and not r['bed']['accepted']:reasons.append(f"{name} 베드: "+'; '.join(r['bed']['issues']+r['bed'].get('rejected_frames',[])[:1]))
  if 'support' in report and not report['support']['accepted']:reasons.append('받침면 높이: '+'; '.join(report['support']['issues']))
  # Report fresh height measurements separately from their successful application.
  bed_path=STATE_ROOT/'evidence/bed-latest.json'
  if any('bed' in r for r in report['results'].values()):
   previous=bed_path if bed_path.exists() else STATE_ROOT/'evidence/bed-calibration.json'
   beds=json.loads(previous.read_text()) if previous.exists() else {'printers':{}}
   beds={k:beds[k] for k in ('schema','printers') if k in beds};beds.update(schema='ax4lab.bed-calibration.v2',captured_utc=report['captured_utc'])
   for name,r in report['results'].items():
    if 'bed' in r:beds.setdefault('printers',{})[name]=r['bed']
   tmp=bed_path.with_suffix('.tmp');tmp.write_text(json.dumps(beds,ensure_ascii=False,indent=2));os.replace(tmp,bed_path)
  pose_count=sum(r.get('pose_accepted',r['accepted']) for r in report['results'].values())
  bed_count=sum(r.get('bed',{}).get('accepted',False) for r in report['results'].values())
  fields=[f'위치 {pose_count}/{total}']
  if any('bed' in r for r in report['results'].values()):fields.append(f'베드 높이 {bed_count}')
  if report.get('support',{}).get('accepted'):fields.append('책상 높이')
  msg=(' · '.join(fields)+' 갱신' if applied else '측정을 확정하지 못해 기존 배치를 유지했습니다')
  final_layout=saved['layout'] if saved else layout
  update(id,status=status,message=msg,applied=applied,reasons=reasons,results=report['results'],support=report.get('support'),camera_alignments=report['camera_alignments'],revision=final_layout['revision'],bed_revision=final_layout.get('bed_revision',0))
 except storage.Conflict as e:update(id,status='conflict',message=str(e))
 except Exception as e:update(id,status='error',message=str(e))
