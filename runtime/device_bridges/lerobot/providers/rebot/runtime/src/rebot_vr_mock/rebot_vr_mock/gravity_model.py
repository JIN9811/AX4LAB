"""Seeed computeGeneralizedGravity control law, applied to our composed model.

Reference: Seeed reBotArm_control_py 6415d431, dynamics/inverse_dynamics.py
and controllers/gravity_compensation.py. No actuator lifecycle code is imported.
"""
import math
import numpy as np
import pinocchio as pin
from .gravity_feedforward import RS_GRAVITY_SCALE

class GravityModel:
    def __init__(self,xml):
        self.model=pin.buildModelFromXML(xml);self.data=self.model.createData()
        self.names=[f'{s}_joint{i}' for s in ('left','right') for i in range(1,7)]
        self.q_indices={};self.v_indices={}
        for name in self.model.names[1:]:
            joint=self.model.joints[self.model.getJointId(name)]
            if joint.nq!=1 or joint.nv!=1:raise ValueError('Only fixed-base scalar joints supported')
            self.q_indices[name]=joint.idx_q;self.v_indices[name]=joint.idx_v
        if not set(self.names)<=set(self.q_indices):raise ValueError('Incomplete arm gravity model')
        # Official RS profile: raw motor radians, direction +1; 0.98 on J2/J3.
        self.scale=np.array(RS_GRAVITY_SCALE * 2)
    def configuration(self,positions):
        q=pin.neutral(self.model)
        for name,index in self.q_indices.items():
            value=positions.get(name,float('nan'))
            if not math.isfinite(value):raise ValueError('Missing/invalid measured joint '+name)
            q[index]=value
        return q
    def compute(self,positions):
        q=self.configuration(positions)
        g=pin.computeGeneralizedGravity(self.model,self.data,q)
        result=np.array([g[self.v_indices[n]] for n in self.names])*self.scale
        if not np.isfinite(result).all():raise ValueError('Non-finite gravity torque')
        return result.tolist()
