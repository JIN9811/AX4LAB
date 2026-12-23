from types import SimpleNamespace
import pytest
from rebot_vr_mock.ros_node import MockSupervisor
from rebot_vr_mock.control import Clutch, Pose


def test_parameter_updates_both_arms_and_refuses_mid_grip_change():
    node=SimpleNamespace(clutches={side:Clutch() for side in ('left','right')})
    def set_value(value):
        return MockSupervisor.set_translation_scale(node,[SimpleNamespace(name='translation_scale',value=value)])
    assert set_value(1.5).successful
    assert all(c.scale==1.5 for c in node.clutches.values())
    node.clutches['right'].engage(Pose((0,0,0),(0,0,0,1)),Pose((0,0,0),(0,0,0,1)))
    assert not set_value(2.).successful
    assert all(c.scale==1.5 for c in node.clutches.values())
    node.clutches['right'].release()
    for value in (0.,-1.,.49,5.01,float('nan'),float('inf'),True):
        assert not set_value(value).successful


@pytest.mark.parametrize('name',['translation_scale'])
def test_broker_relays_scale_and_reports_supervisor_rejection(name):
    import importlib.util
    from pathlib import Path
    import threading
    spec=importlib.util.spec_from_file_location('scale_broker',Path(__file__).resolve().parents[1]/'tools/lerobot_broker.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    requests=[]
    response=SimpleNamespace(result=SimpleNamespace(successful=True,reason=''))
    def send(req):
        requests.append(req)
        return SimpleNamespace(done=lambda:True,result=lambda:response)
    node=SimpleNamespace(scale_client=SimpleNamespace(wait_for_service=lambda **kw:True,call_async=send),stopping=threading.Event())
    assert module.Broker.set_translation_scale(node,5.,name=name)=={name:5.}
    assert requests[0].parameters[0].name==name
    assert requests[0].parameters[0].value.double_value==5.
    response.result.successful=False;response.result.reason='Release both grips'
    with pytest.raises(ValueError,match='Release both grips'):
        module.Broker.set_translation_scale(node,.5,name=name)


def test_scale_waits_for_delayed_ros_service():
    import importlib.util,threading,time
    from pathlib import Path
    import rclpy
    from rclpy.node import Node
    from rclpy.executors import MultiThreadedExecutor
    from rcl_interfaces.srv import SetParametersAtomically
    spec=importlib.util.spec_from_file_location('delayed_scale_broker',Path(__file__).resolve().parents[1]/'tools/lerobot_broker.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    rclpy.init()
    client_node=Node('delayed_scale_client');server_node=Node('delayed_scale_server')
    executor=MultiThreadedExecutor(num_threads=2)
    executor.add_node(client_node);executor.add_node(server_node)
    spin=threading.Thread(target=executor.spin);spin.start()
    received=[];services=[]
    def respond(req,res):
        received.append(req.parameters[0].value.double_value)
        res.result.successful=True;return res
    def delayed_start():
        time.sleep(1.5)
        services.append(server_node.create_service(SetParametersAtomically,'/test_delayed_scale',respond))
    starter=threading.Thread(target=delayed_start);starter.start()
    node=SimpleNamespace(scale_client=client_node.create_client(SetParametersAtomically,'/test_delayed_scale'),stopping=threading.Event())
    try:
        assert module.Broker.set_translation_scale(node,1.5)=={'translation_scale':1.5}
        assert received==[1.5]
    finally:
        starter.join();executor.shutdown();spin.join()
        client_node.destroy_node();server_node.destroy_node();rclpy.shutdown()
