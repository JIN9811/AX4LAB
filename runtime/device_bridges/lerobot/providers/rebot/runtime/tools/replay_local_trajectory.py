"""Offline replay only: no ROS, CAN, services, or motor commands.

Input JSON: {names: [...], points: [{t, q, v, a?}, ...]}.
CSV records local scheduler time, computed q/v, and polynomial evaluation cost.
This measures Python replay, not physical CAN frequency or tracking quality.
"""
import argparse,csv,json,time,statistics
from pathlib import Path
from rebot_vr_mock.local_trajectory import Trajectory

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('trajectory',type=Path);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--hz',type=float,default=100.)
    args=p.parse_args()
    if not 0<args.hz<=1000:p.error('hz must be in (0,1000]')
    data=json.loads(args.trajectory.read_text());tr=Trajectory(data['points']);rows=[]
    start=time.perf_counter();index=0
    while True:
        scheduled=index/args.hz;delay=start+scheduled-time.perf_counter()
        if delay>0:time.sleep(delay)
        now=time.perf_counter();elapsed=now-start
        q,v=tr.sample(elapsed);cost=(time.perf_counter()-now)*1e6
        rows.append([scheduled,elapsed,(elapsed-scheduled)*1000,cost,*q,*v])
        if elapsed>=tr.duration:break
        index+=1
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('w') as f:
        w=csv.writer(f);w.writerow(['scheduled_s','elapsed_s','lateness_ms','compute_us',*[f'q{i}_rad' for i in range(1,7)],*[f'v{i}_rad_s' for i in range(1,7)]]);w.writerows(rows)
    intervals=[(b[1]-a[1])*1000 for a,b in zip(rows,rows[1:])]
    print(json.dumps(dict(physical_output=False,samples=len(rows),duration=tr.duration,
        interval_mean_ms=statistics.mean(intervals),interval_max_ms=max(intervals),
        compute_mean_us=statistics.mean(r[3] for r in rows),compute_max_us=max(r[3] for r in rows),csv=str(args.output))))
if __name__=='__main__':main()
