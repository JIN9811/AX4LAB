"""AX4LAB ToolRegistry adapter; no process launch or physical API auto-start."""
from .client import ObjectTaskClient

def register_rebot_object_tools(registry,config=None):
    config=config or {}
    client=ObjectTaskClient(config.get('url','http://127.0.0.1:8768'),config.get('backend','simulation'))
    def update(payload):
        payload=dict(payload or {})
        if set(payload)-{'object_id','idempotency_key','views','plan_only'}:raise ValueError('Unknown object task field')
        plan_only=payload.get('plan_only',False)
        if type(plan_only) is not bool:raise ValueError('plan_only must be boolean')
        return client.submit(payload['object_id'],payload['idempotency_key'],payload.get('views',2),plan_only)
    registry.register('rebot.objects.capabilities',lambda payload:client.request('capabilities'))
    registry.register('rebot.objects.update',update,device='robot:rebot')
    registry.register('rebot.objects.status',lambda payload:client.status(payload['job_id']))
    registry.register('rebot.objects.cancel',lambda payload:client.cancel(payload['job_id']))
    return client
