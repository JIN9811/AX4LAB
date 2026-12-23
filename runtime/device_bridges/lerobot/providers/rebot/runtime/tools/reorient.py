#!/usr/bin/env python3
"""Start/stop/plan/replay the isolated Spinodoid virtual session."""
import argparse,json,os,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
NAME='rebot-reorient-virtual'
LABEL='rebot.virtual.reorient'

def inspect():
    r=subprocess.run(['docker','inspect',NAME],capture_output=True,text=True)
    return json.loads(r.stdout)[0] if r.returncode==0 else None

def managed(info):
    if info and info['Config'].get('Labels',{}).get(LABEL)!='1':raise RuntimeError('Container name is in use by an unmanaged session')

def status():
    i=inspect();p=ROOT/'.runtime/reorient/status.json'
    result={'running':bool(i and i['State']['Running']),'physical_execution':False,'domain':176}
    if p.exists():
        data=json.loads(p.read_text());data['status_age_s']=time.time()-data.get('timestamp',0);result['session']=data
    return result

def start(headless=False,speed=3.):
    i=inspect();managed(i)
    if i and i['State']['Running']:return status()
    if i:subprocess.run(['docker','rm',NAME],check=True,stdout=subprocess.DEVNULL)
    out=ROOT/'.runtime/reorient';out.mkdir(parents=True,exist_ok=True)
    a=['docker','run','-d','--name',NAME,'--label',LABEL+'=1','--network','host','--user',f'{os.getuid()}:{os.getgid()}']
    env={'HOME':'/tmp','ROS_DOMAIN_ID':'176','ROS_AUTOMATIC_DISCOVERY_RANGE':'LOCALHOST','REBOT_MODEL_ROOT':'/workspace',
         'REORIENT_SESSION':'1','REORIENT_GUI':'0' if headless else '1','REORIENT_SPEED':str(speed),'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
    mounts=[(str(ROOT),'/workspace:ro'),(str(out),'/results')]
    if not headless:
        display=os.environ.get('DISPLAY');auth=os.environ.get('XAUTHORITY','')
        if not display or not Path(auth).is_file():raise RuntimeError('DISPLAY and a readable XAUTHORITY are required; use --headless without a desktop')
        env.update(DISPLAY=display,XAUTHORITY='/tmp/rebot.xauth',QT_X11_NO_MITSHM='1')
        mounts.extend([('/tmp/.X11-unix','/tmp/.X11-unix:ro'),(auth,'/tmp/rebot.xauth:ro')])
    for k,v in env.items():a+=['-e',k+'='+v]
    for src,dst in mounts:a+=['-v',src+':'+dst]
    a+=['ax4lab-manipulation:jazzy','bash','-c','source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; export PYTHONPATH=/workspace/src/rebot_vr_mock:/workspace/tools:$PYTHONPATH; exec ros2 launch /workspace/tools/reorient_virtual.launch.py']
    launched_at=time.time()
    subprocess.run(a,check=True,stdout=subprocess.DEVNULL)
    deadline=time.monotonic()+35
    while time.monotonic()<deadline:
        s=status()
        if s['running'] and s.get('session',{}).get('timestamp',0)>=launched_at and s['session'].get('status_age_s',999)<2:return s
        time.sleep(.2)
    raise RuntimeError('Virtual session did not become ready; docker logs '+NAME)

def stop():
    i=inspect();managed(i)
    if i:
        subprocess.run(['docker','stop','-t','6',NAME],check=True,stdout=subprocess.DEVNULL)
        subprocess.run(['docker','rm',NAME],check=True,stdout=subprocess.DEVNULL)
    return {'stopped':True,'physical_execution':False}

def request(op):
    i=inspect();managed(i)
    if not i or not i['State']['Running']:raise RuntimeError('Start first: rebot-reorient start')
    command='source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; export PYTHONPATH=/workspace/src/rebot_vr_mock:/workspace/tools:$PYTHONPATH; exec python3 "$@"'
    subprocess.run(['docker','exec',NAME,'bash','-c',command,'bash','/workspace/tools/reorient.py','_request',op],check=True)

def ros_request(op):
    from rebot_vr_mock.bimanual_reorient import virtual_domain
    virtual_domain(os.environ.get('ROS_DOMAIN_ID'))
    import rclpy
    from std_srvs.srv import Trigger
    rclpy.init();n=rclpy.create_node('reorient_virtual_client');c=n.create_client(Trigger,'/reorient/'+op)
    try:
        if not c.wait_for_service(timeout_sec=5):raise RuntimeError('Virtual service unavailable')
        f=c.call_async(Trigger.Request());rclpy.spin_until_future_complete(n,f,timeout_sec=10)
        if not f.done():raise RuntimeError('Virtual command timeout')
        r=f.result();print(json.dumps({'accepted':r.success,'message':r.message}));return 0 if r.success else 1
    finally:n.destroy_node();rclpy.shutdown()

def main():
    p=argparse.ArgumentParser(description=__doc__);subs=p.add_subparsers(dest='command',required=True)
    s=subs.add_parser('start');s.add_argument('--headless',action='store_true');s.add_argument('--speed',type=float,default=3.)
    for c in ['stop','status','pause']:subs.add_parser(c)
    for c in ['plan','replay']:
        s=subs.add_parser(c);s.add_argument('--face',choices=['all']+list('123456'),default='all')
        if c=='plan':s.add_argument('--handover',action='store_true')
    s=subs.add_parser('_request');s.add_argument('operation')
    a=p.parse_args()
    try:
        if a.command=='_request':return ros_request(a.operation)
        if a.command=='start':result=start(a.headless,a.speed)
        elif a.command=='stop':result=stop()
        elif a.command=='status':result=status()
        elif a.command=='pause':request('stop');return 0
        elif a.command=='plan':
            if a.face!='all':raise ValueError('Plan all faces first; replay selects one face')
            request('plan_force_all' if a.handover else 'plan_all');return 0
        else:request('replay_all' if a.face=='all' else 'face_'+a.face);return 0
        print(json.dumps(result,indent=2));return 0
    except (RuntimeError,ValueError,subprocess.CalledProcessError) as e:print('rebot-reorient: '+str(e),file=sys.stderr);return 1
if __name__=='__main__':raise SystemExit(main())
