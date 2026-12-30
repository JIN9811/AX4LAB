import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import storage,position_job
from layout import ROOT

class SaveTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
  for name in ('layout.json','layout.initial.json'):(self.root/name).write_bytes((ROOT/name).read_bytes())
  self.patch=patch.object(storage,'STATE_ROOT',self.root);self.patch.start()
 def tearDown(self):self.patch.stop();self.temp.cleanup()
 def test_only_accepted_pose_changes_and_bed_state_survives(self):
  original,etag=storage.read();report={'results':{'printer_left':{'accepted':True,'xyz_mm':[-590,16,748],'rpy_deg':[0,0,-1]},'scale':{'accepted':False}}}
  with patch('export.export_layout') as export:
   saved,applied=position_job.apply_measurement(original,report,etag)
  self.assertEqual(applied,['printer_left']);self.assertEqual(saved['layout']['revision'],original['revision']+1)
  self.assertEqual(saved['layout']['bed_revision'],original.get('bed_revision',0))
  for old,new in zip(original['entities'],saved['layout']['entities']):
   expected=copy.deepcopy(old)
   if old['id']=='printer_left':expected.update(xyz_mm=[-590,16,748],rpy_deg=[0,0,-1])
   self.assertEqual(new,expected)
  export.assert_called_once()
 def test_bed_only_updates_have_their_own_revision(self):
  original,etag=storage.read();original_revision=original['revision'];bed_revision=original.get('bed_revision',0)
  right=next(e for e in original['entities'] if e['id']=='printer_right')
  left=next(e for e in original['entities'] if e['id']=='printer_left')
  with patch('export.export_layout') as export:
   report={'results':{'printer_left':{'accepted':True,'pose_accepted':False,
                    'bed':{'accepted':True,'bed_down_mm':(left['state']['bed_down_mm']+20)%260}}}}
   saved,applied=position_job.apply_measurement(original,report,etag)
   unchanged=storage.save(saved['layout'],saved['etag'])
  self.assertEqual(applied,['printer_left'])
  self.assertEqual((saved['layout']['revision'],saved['layout']['bed_revision']),(original_revision,bed_revision+1))
  entities={e['id']:e for e in saved['layout']['entities']}
  self.assertEqual(entities['printer_right'],right)
  self.assertEqual(entities['printer_left']['xyz_mm'],left['xyz_mm'])
  self.assertEqual(unchanged,saved)
  export.assert_called_once()
 def test_manual_save_during_measurement_is_not_overwritten(self):
  original,etag=storage.read();edited=copy.deepcopy(original);edited['entities'][0]['xyz_mm'][0]+=1
  with patch('export.export_layout'):
   saved=storage.save(edited,etag)
  with patch('export.export_layout') as export,self.assertRaises(storage.Conflict):storage.save(original,etag)
  export.assert_not_called();self.assertEqual(storage.read()[0],saved['layout'])
 def test_no_good_measurements_leave_everything_unchanged(self):
  original,etag=storage.read()
  with patch('storage.save') as save:result=position_job.apply_measurement(original,{'results':{'scale':{'accepted':False}}},etag)
  self.assertEqual(result,(None,[]));save.assert_not_called();self.assertEqual(storage.read(),(original,etag))
if __name__=='__main__':unittest.main()
