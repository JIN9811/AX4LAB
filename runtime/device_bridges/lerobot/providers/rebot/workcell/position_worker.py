import argparse,json
from position_measurement import measure_positions
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--job',type=Path,required=True);a=p.parse_args()
state=json.loads((a.job/'status.json').read_text());layout=json.loads((a.job/'layout-before.json').read_text())
def progress(value):
 print(value,flush=True);p=a.job/'progress.json';tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps({'message':value}));tmp.replace(p)
try:
 report=measure_positions(a.job/'capture',layout,state['targets'],progress,wrist_run=state.get('wrist_run'));print(json.dumps(report['results']),flush=True)
except Exception as e:raise SystemExit(str(e))
