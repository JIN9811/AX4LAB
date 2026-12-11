"""Compare current retained targets with the loaded session model; no projection."""
import math
import xml.etree.ElementTree as ET

def check_held_bounds(urdf,targets):
 root=ET.fromstring(urdf);outside=[]
 for side in ('left','right'):
  for index in range(1,7):
   name=f'{side}_joint{index}';q=targets.get(name)
   if q is None or not math.isfinite(q):raise ValueError('Missing/non-finite retained target: '+name)
   joint=root.find(f"joint[@name='{name}']");limit=None if joint is None else joint.find('limit')
   if limit is None:raise ValueError('Loaded model lacks arm bounds: '+name)
   lo=float(limit.attrib['lower']);hi=float(limit.attrib['upper'])
   if not math.isfinite(lo) or not math.isfinite(hi) or lo>hi:raise ValueError('Invalid model bounds')
   if not lo<=q<=hi:outside.append(dict(name=name,target=q,lower=lo,upper=hi))
 return dict(valid=not outside,refresh_required=bool(outside),joints=outside)
