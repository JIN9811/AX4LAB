from pathlib import Path
import pytest
pin=pytest.importorskip('pinocchio')
import numpy as np
from rebot_vr_mock.gravity_model import GravityModel
from rebot_vr_mock.model import build_model

def test_gravity_matches_rnea_potential_gradient_and_both_mount_yaws():
 xml,_=build_model(Path(__file__).parents[1]/'src/rebot_vr_mock/vendor');g=GravityModel(xml)
 values={name:0. for name in g.q_indices}
 for side in ('left','right'):
  values.update({f'{side}_joint{i}':q for i,q in enumerate([.2,.3,.4,-.1,.1,-.1],1)})
 q=g.configuration(values);got=np.array(g.compute(values))
 expected=pin.rnea(g.model,g.model.createData(),q,np.zeros(g.model.nv),np.zeros(g.model.nv))
 assert np.allclose(got,np.array([expected[g.v_indices[n]] for n in g.names])*g.scale)
 assert np.allclose(got[:6],got[6:],atol=1e-9)
 for name,torque,scale in zip(g.names,got,g.scale):
  plus=q.copy();minus=q.copy();plus[g.q_indices[name]]+=1e-6;minus[g.q_indices[name]]-=1e-6
  derivative=(pin.computePotentialEnergy(g.model,g.model.createData(),plus)-pin.computePotentialEnergy(g.model,g.model.createData(),minus))/(2e-6)
  assert torque==pytest.approx(derivative*scale,abs=1e-6)

def test_missing_observation_rejected_not_silently_zero_filled():
 xml,_=build_model(Path(__file__).parents[1]/'src/rebot_vr_mock/vendor');g=GravityModel(xml)
 with pytest.raises(ValueError):g.compute({})
