"""Fetch only pinned public Seeed assets; retain them as untracked vendor data."""
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
COMMIT='7506dc0fc5c2a7787dcb974d89d13f9f49d16d61'
URL='https://github.com/Seeed-Projects/reBotArmController_ROS2.git'


def main():
    checkout=ROOT/'vendor/seeed'
    target=ROOT/'src/rebot_vr_mock/vendor'
    if not checkout.exists():
        subprocess.run(['git','clone','--filter=blob:none','--no-checkout',URL,str(checkout)],check=True)
    subprocess.run(['git','-C',str(checkout),'fetch','origin',COMMIT],check=True)
    subprocess.run(['git','-C',str(checkout),'checkout','--detach',COMMIT],check=True)
    target.mkdir(parents=True,exist_ok=True)
    shutil.copytree(checkout/'src/rebotarm_bringup/description/RS',target/'RS',dirs_exist_ok=True)
    shutil.copy2(checkout/'src/rebotarm_moveit_config/config/rebotarm_rs.srdf',target/'single_rs.srdf')
    configs = target.parent / 'config/seeed'
    configs.mkdir(parents=True, exist_ok=True)
    for name in ('kinematics.yaml', 'joint_limits_rs.yaml', 'ros2_controllers_rs.yaml',
                 'ompl_planning.yaml', 'moveit_controllers_rs.yaml'):
        shutil.copy2(checkout/'src/rebotarm_moveit_config/config'/name, configs/name)
    shutil.copy2(checkout/'src/rebotarm_moveit_demos/config/draw_square_rs.yaml',configs/'draw_square_rs.yaml')
    print(f'Pinned Seeed RS model ready: {COMMIT}')


if __name__=='__main__':
    main()
