import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'console'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from rebot_tasks.store import TaskStore, Conflict
from snapshot import install_snapshot

def envelope():
 return {'task':{'schema_version':1,'id':'demo','name':'demo','description':'','root':{'id':'wait','type':'Wait','label':'wait','params':{'seconds':.01},'children':[]},'layout':{}},'revision':7,'archived_at':None,'updated_at':'today'}

def test_exact_revision_and_definition(tmp_path):
 s=TaskStore(tmp_path);e=envelope();install_snapshot(s,lambda:None,e)
 assert s.get('demo')==e

def test_active_and_archived_cannot_replace(tmp_path):
 s=TaskStore(tmp_path);e=envelope()
 with pytest.raises(Conflict):install_snapshot(s,lambda:{'id':'active'},e)
 e['archived_at']='yesterday'
 with pytest.raises(Conflict):install_snapshot(s,lambda:None,e)
 assert not s.list()
