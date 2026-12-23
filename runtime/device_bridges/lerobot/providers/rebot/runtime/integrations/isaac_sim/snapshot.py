"""Install an explicit execution snapshot without changing the canonical task."""
from rebot_tasks.model import validate, valid_id
from rebot_tasks.store import Conflict, atomic_json

def install_snapshot(store,current,envelope):
    if current():raise Conflict('Finish the active Isaac task before loading another revision.')
    if set(envelope)-{'task','revision','updated_at','archived_at'}:raise ValueError('Unexpected snapshot fields.')
    if type(envelope.get('revision')) is not int or envelope['revision']<1:raise ValueError('Invalid source revision.')
    if envelope.get('archived_at'):raise Conflict('Restore the archived task before execution.')
    validate(envelope['task']);ident=valid_id(envelope['task']['id'])
    with store.lock:atomic_json(store.tasks/(ident+'.json'),envelope)
    return {'task_id':ident,'revision':envelope['revision']}
