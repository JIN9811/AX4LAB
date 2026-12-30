"""StarArm and CAN identities follow their physical adapters across reboots."""
import json

from rebot_vr_mock.side_identity import ADAPTER_SERIALS
from rebot_vr_mock.teleop_ports import resolve_teleop_ports


def test_resolve_ports_on_each_launch_and_keep_custom_names(tmp_path):
    path=tmp_path/'stararm-ports.json'
    slots={s:str(tmp_path/s) for s in ('left','right')}
    path.write_text(json.dumps(slots))
    old_leaders={'left':'/dev/ttyUSB1','right':'/dev/ttyUSB3'}
    old_followers={'left':'can1','right':'can0'}
    def resolve(leaders=old_leaders,followers=old_followers):
        return resolve_teleop_ports(leaders,followers,port_file=path,net_root=tmp_path)
    for side,serial in ADAPTER_SERIALS.items():
        (tmp_path/serial/'iface').mkdir(parents=True)
        (tmp_path/serial/'serial').write_text(serial)
    for index in (0,1):
        for num,side in enumerate(('left','right')):
            port=tmp_path/f'ttyUSB{num+index+2}'
            port.touch()
            link=tmp_path/side
            link.unlink(missing_ok=True)
            link.symlink_to(port)
            net=tmp_path/f'can{num^index}'
            net.mkdir(exist_ok=True)
            (net/'device').unlink(missing_ok=True)
            (net/'device').symlink_to(tmp_path/ADAPTER_SERIALS[side]/'iface')
        for serial,can in (resolve(),resolve(dict.fromkeys(slots,'auto'),dict.fromkeys(slots,'auto'))):
            assert serial=={'left':str(tmp_path/f'ttyUSB{index+2}'),'right':str(tmp_path/f'ttyUSB{index+3}')}
            assert can=={'left':f'can{index}','right':f'can{1-index}'}
    (tmp_path/'left').unlink()
    assert resolve()[0]['left']==slots['left']
    custom={'left':'/dev/my-left','right':'/dev/my-right'}
    assert resolve(custom)[0]==custom
    path.unlink()
    assert resolve()==(old_leaders,old_followers)
