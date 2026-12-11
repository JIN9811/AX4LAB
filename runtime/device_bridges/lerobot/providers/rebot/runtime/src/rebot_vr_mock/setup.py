from pathlib import Path
from setuptools import setup, find_packages

name = 'rebot_vr_mock'
data = [('share/ament_index/resource_index/packages', ['resource/' + name]),
        ('share/' + name, ['package.xml'])]
for folder in ('launch', 'config', 'vendor', 'web', 'assets'):
    for directory in sorted({p.parent for p in Path(folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts}):
        data.append(('share/' + name + '/' + str(directory), [str(p) for p in directory.iterdir() if p.is_file()]))
setup(name=name, version='0.1.0', packages=find_packages(), data_files=data,
      install_requires=['setuptools'], zip_safe=False,
      entry_points={'console_scripts': ['supervisor = rebot_vr_mock.ros_node:main',
                                       'utm_scene = rebot_vr_mock.utm_node:main',
                                       'gripper_assets = rebot_vr_mock.gripper_asset_node:main',
                                       'webxr_bridge = rebot_vr_mock.web_bridge:main',
                                       'placo_pose_bridge = rebot_vr_mock.placo_node:main']})
