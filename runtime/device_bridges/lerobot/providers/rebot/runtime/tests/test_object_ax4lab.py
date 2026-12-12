import importlib.util
from pathlib import Path

def test_registry_adapter_submits_structured_job_without_shell():
    root=Path(__file__).resolve().parents[1]
    import sys
    sys.path.insert(0,str(root/'integrations/ax4lab'))
    from rebot_objects.tools import register_rebot_object_tools
    class Registry:
        def __init__(self):self.tools={}
        def register(self,name,handler,**kwargs):self.tools[name]=handler
    registry=Registry()
    client=register_rebot_object_tools(registry,{'url':'http://127.0.0.1:8768','backend':'simulation'})
    client.request=lambda path,data=None,key=None: {'backend':'simulation','objects':{'scale_01':{}}} if path=='capabilities' else {'job_id':'job','request':data,'key':key}
    out=registry.tools['rebot.objects.update']({'object_id':'scale_01','idempotency_key':'run-1','views':2})
    assert out['request']['task']=='update_object_pose' and out['key']=='run-1'
    assert set(registry.tools)=={'rebot.objects.capabilities','rebot.objects.update','rebot.objects.status','rebot.objects.cancel'}
