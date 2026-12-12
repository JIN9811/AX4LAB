import tempfile,unittest
from pathlib import Path
from rebot_tasks.store import TaskStore,Conflict
from test_model import task

class StoreTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.store=TaskStore(Path(self.tmp.name))
    def tearDown(self):self.tmp.cleanup()
    def test_persist_revision_and_no_lost_updates(self):
        a=self.store.save('demo',task(),None);self.assertEqual(a['revision'],1)
        b=TaskStore(Path(self.tmp.name)).get('demo');self.assertEqual(b['task']['name'],'Demo')
        self.store.save('demo',task(),1)
        with self.assertRaises(Conflict):self.store.save('demo',task(),1)
        with self.assertRaises(Conflict):self.store.delete('demo',1)
        self.store.delete('demo',2);self.assertEqual(self.store.list(),[])
    def test_bad_id_cannot_escape_directory(self):
        with self.assertRaises(ValueError):self.store.get('../other')
