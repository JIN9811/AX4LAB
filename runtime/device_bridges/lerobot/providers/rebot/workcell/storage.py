"""Single checked writer shared by manual editing and camera registration jobs."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import hashlib,json,os,threading
from layout import ROOT,validate
lock=threading.RLock()
class Conflict(ValueError):pass

def read():
 raw=(STATE_ROOT/'layout.json').read_bytes();return json.loads(raw),hashlib.sha256(raw).hexdigest()

def save(data,etag):
 clean=validate(data,json.loads((STATE_ROOT/'layout.initial.json').read_text()))
 with lock:
  old,h=read()
  if etag!=h:raise Conflict('측정/편집 중 배치가 변경됐습니다. 현재 저장값을 유지합니다.')
  previous={entity['id']:entity for entity in old['entities']}
  layout_changed=any(
   (entity['xyz_mm'],entity['rpy_deg'])!=(previous[entity['id']]['xyz_mm'],previous[entity['id']]['rpy_deg'])
   for entity in clean['entities']
  )
  beds_changed=any(
   entity.get('state',{}).get('bed_down_mm')!=previous[entity['id']].get('state',{}).get('bed_down_mm')
   for entity in clean['entities'] if entity['asset']=='printer'
  )
  if not layout_changed and not beds_changed:
   return {'layout':old,'etag':h,'saved':True}
  clean['revision']=old.get('revision',0)+int(layout_changed)
  clean['bed_revision']=old.get('bed_revision',0)+int(beds_changed)
  from export import export_layout
  export_layout(clean)
  history=STATE_ROOT/'history';history.mkdir(exist_ok=True);(history/f"revision-{old.get('revision',0)}-bed-{old.get('bed_revision',0)}-{h[:8]}.json").write_text(json.dumps(old,ensure_ascii=False,indent=2))
  tmp=STATE_ROOT/'layout.json.tmp';tmp.write_text(json.dumps(clean,ensure_ascii=False,indent=2));os.replace(tmp,STATE_ROOT/'layout.json');d,h=read()
 return {'layout':d,'etag':h,'saved':True}
