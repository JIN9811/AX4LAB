#!/usr/bin/env python3
"""Synthetic RGB-D LeRobot save/readback; never connects a robot or camera."""
from pathlib import Path
import sys
import tempfile
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/rebot_vr_mock'))
from rebot_vr_mock.media_record import create_dataset
from rebot_vr_mock.media_core import Frame,Telemetry,pack_sample


def main():
    root=Path(tempfile.mkdtemp(prefix='rebot-media-test-'))/'dataset'
    cfg={n:{'width':64,'height':48} for n in ['front','left_wrist','right_wrist']}
    print('Creating synthetic dataset:',root,flush=True)
    for episode in range(2):
        dataset=create_dataset(cfg,root,30)
        for i in range(4):
            now=1+i/30+episode
            depth=np.full((48,64,1),.25,np.float32);depth[0,0]=0
            frames={n:Frame(now,np.full((48,64,3),80+i,np.uint8),depth) for n in cfg}
            frame=pack_sample(frames,Telemetry(now,now,np.zeros(14),np.ones(14),True,''),now,list(cfg))
            frame['task']='synthetic validation';dataset.add_frame(frame)
        dataset.save_episode(parallel_encoding=False);dataset.finalize()
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    loaded=LeRobotDataset('local/dataset',root=root,video_backend='pyav',depth_output_unit='m')
    frame=loaded[0]
    for name in cfg:
        depth=frame[f'observation.depth.{name}']
        assert abs(float(depth.max())-.25)<.001
        assert float(depth.min())==0
        assert frame[f'observation.images.{name}'].shape==(3,48,64)
    assert len(loaded)==8
    assert loaded.meta.total_episodes==2
    assert np.allclose(frame['action'],1.)
    assert np.allclose(frame['observation.state'],0.)
    assert np.allclose(frame['observation.source_time'],1.)
    print('ROUNDTRIP_OK',root,flush=True)

if __name__=='__main__':main()
