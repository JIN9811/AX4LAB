import numpy as np
import pytest
from rebot_vr_mock.specimen_collision import fit_specimen_box
from rebot_vr_mock.specimen_visual import attached_cloud

def points():
 p=np.array([[x,y,z] for x in np.linspace(-.015,.015,5) for y in np.linspace(-.02,.02,5) for z in (-.01,.01)])
 a=.6;r=np.array([[np.cos(a),-np.sin(a),0],[np.sin(a),np.cos(a),0],[0,0,1]])
 return p@r.T+[.5,.1,.04]
def test_box_fits_rotated_scan_and_contains_every_target_point():
 p=points();t,d=fit_specimen_box(p)
 local=(p-t[:3,3])@t[:3,:3]
 assert np.all(np.abs(local)<=d/2+1e-9)
 assert np.allclose(sorted(d),[.022,.032,.042],atol=1e-6)
 assert np.prod(d)<np.prod(np.ptp(p,axis=0)+.002)
def test_unknown_or_background_sized_cloud_rejected():
 with pytest.raises(ValueError):fit_specimen_box(np.ones((2,3)))
 with pytest.raises(ValueError):fit_specimen_box(points()*10)
def test_attached_cloud_accounts_for_original_rotated_box_frame():
 p=points();world,d=fit_specimen_box(p);link=np.eye(4);link[:3,3]=[.1,.2,.3]
 out=attached_cloud(p,np.ones(len(p),bool),np.linalg.inv(link)@world,world)
 assert np.allclose(out,p-link[:3,3])
