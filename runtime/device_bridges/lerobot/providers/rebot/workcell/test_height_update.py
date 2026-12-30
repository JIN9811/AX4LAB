import unittest
import numpy as np
from unittest.mock import patch
from test_position_job import SaveTests

class HeightMathTests(unittest.TestCase):
 def test_desk_contact_survives_repeated_optical_updates(self):
  from height_measurement import support_update
  from desk_geometry import calibrate_layout
  from layout import transforms,validate
  import copy
  def part(name,asset,z,parent='desk'):
   return dict(id=name,asset=asset,xyz_mm=[0,0,z],rpy_deg=[0,0,0],parent=parent)
  original=dict(schema='ax4lab.layout.v1',entities=[part('desk','desk',-551.77,None),
      part('scale','scale',748.3),part('printer_left','printer',748),part('foamboard','foamboard',641)])
  reference=calibrate_layout(copy.deepcopy(original))
  migrated=validate(original,reference)
  self.assertEqual(migrated,validate(migrated,reference))
  self.assertEqual(migrated,calibrate_layout(copy.deepcopy(migrated)))
  self.assertEqual(original['entities'][1]['xyz_mm'][2],748.3)
  for observed in [196.23,196.23,197.23]:
   report,migrated=support_update([dict(normal=[0,0,1],d=-observed/1000)]*4,migrated)
   self.assertAlmostEqual(report['height_world_mm'],observed+11.4)
   poses=transforms(migrated)
   self.assertAlmostEqual(poses['printer_left'][2,3]*1000,observed)
   self.assertAlmostEqual(poses['scale'][2,3]*1000,observed+.3)
   self.assertAlmostEqual(poses['foamboard'][2,3]*1000+94.7,observed+11.4-18.)
 def test_desk_legs_extend_upward_with_feet_and_top_thickness_unchanged(self):
  from desk_geometry import desk_vertices
  for name,lo,hi,start,end in [('leg_front_left',.010,.727,.010,.7384),
      ('foot_front_left',.001,.010,.001,.010),('mount_front_left',.727,.730,.7384,.7414),
      ('tabletop',.730,.748,.7414,.7594)]:
   old=np.array([[.03,-.3,lo],[.2,.3,hi]])
   new=desk_vertices(name,old,.748)
   np.testing.assert_allclose(new[:,2],[start,end])
   np.testing.assert_array_equal(new[:,:2],old[:,:2])
   np.testing.assert_array_equal(new,desk_vertices(name,new,.7594))
 def test_model_height_plane_is_transformed_into_camera_coordinates(self):
  from height_measurement import camera_plane_above_support
  from scipy.spatial.transform import Rotation
  t=np.eye(4);t[:3,:3]=Rotation.from_euler('xyz',[20,10,35],degrees=True).as_matrix();t[:3,3]=[.3,-.1,1.2]
  plane=camera_plane_above_support({'normal':[0,0,-1],'d':.19},t,.083)
  world=np.array([[.7,0,.273],[.8,.1,.273],[.65,-.08,.273]])
  camera=(world-t[:3,3])@t[:3,:3]
  np.testing.assert_allclose(camera@plane['normal']+plane['d'],0,atol=1e-12)
 def test_bed_height_ignores_walls(self):
  from height_measurement import bed_surface
  rng=np.random.default_rng(4)
  p=np.c_[rng.uniform(-.11,.11,1800),rng.uniform(-.18,-.08,1800),rng.normal(.237,.001,1800)]
  wall=np.c_[rng.uniform(-.11,.11,500),np.full(500,-.185),rng.uniform(.08,.34,500)]
  points=np.vstack([p,wall]);uv=np.c_[100+(points[:,0]+.11)*600,100+(points[:,1]+.18)*600]
  result=bed_surface(points,uv,np.ones(len(points),bool),[0,0,0],(300,400))
  self.assertAlmostEqual(result['height_above_support_mm'],237,delta=.5)
  self.assertGreater(result['plane']['points'],1000)
 def test_wall_only_is_not_a_bed(self):
  from height_measurement import bed_surface
  rng=np.random.default_rng(3);p=np.c_[rng.uniform(-.11,.11,1200),np.full(1200,-.18),rng.uniform(.08,.34,1200)];uv=np.c_[100+(p[:,0]+.11)*600,100+p[:,2]*300]
  with self.assertRaises(ValueError):bed_surface(p,uv,np.ones(len(p),bool),[0,0,0],(300,400))
 def test_height_summary_requires_repeatability(self):
  from height_measurement import height_summary
  self.assertTrue(height_summary([237,238,236,237])['accepted'])
  self.assertFalse(height_summary([237,237,260,260])['accepted'])

class HeightSaveTests(SaveTests):
 def test_bed_only_update_survives_failed_xy(self):
  import storage,position_job
  before,etag=storage.read();e=next(e for e in before['entities'] if e['id']=='printer_left');q=e['state']['bed_down_mm']-10
  report={'results':{'printer_left':{'accepted':True,'pose_accepted':False,'xyz_mm':[99,99,99],'rpy_deg':[0,0,99],'bed':{'accepted':True,'bed_down_mm':q}}}}
  with patch('export.export_layout'):saved,applied=position_job.apply_measurement(before,report,etag)
  changed=next(x for x in saved['layout']['entities'] if x['id']=='printer_left')
  self.assertEqual(changed['xyz_mm'],e['xyz_mm']);self.assertEqual(changed['rpy_deg'],e['rpy_deg']);self.assertEqual(changed['state']['bed_down_mm'],q)
 def test_support_parent_updates_once_with_children_seated(self):
  import storage,position_job
  from layout import transforms
  before,etag=storage.read();desk=next(e for e in before['entities'] if e['id']=='desk');xyz=desk['xyz_mm'].copy();xyz[2]+=10
  report={'support':{'accepted':True,'xyz_mm':xyz},'results':{'scale':{'accepted':False}}}
  with patch('export.export_layout'):saved,applied=position_job.apply_measurement(before,report,etag)
  self.assertIn('desk',applied);a,b=transforms(before),transforms(saved['layout'])
  for id in ['printer_left','printer_right','scale']:self.assertAlmostEqual((b[id][2,3]-a[id][2,3])*1000,10)
  for e in before['entities']:
   if e['id']!='desk':self.assertEqual(e,next(v for v in saved['layout']['entities'] if v['id']==e['id']))
