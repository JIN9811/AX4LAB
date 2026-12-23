"""Checks geometric defects identified in official service photos, offline only."""
import numpy as np
from model import load_model

def main():
 _,_,parts=load_model(); by={p['name']:p for p in parts}
 lo=by['g05_b000']['vertices']; hi=by['g05_b001']['vertices']
 dz=(hi[:,2].mean()-lo[:,2].mean())*1000
 dy=(hi[:,1].mean()-lo[:,1].mean())*1000
 assert dz>30 and abs(dy)<1, f'X rods must stack vertically: dz={dz:.1f}, dy={dy:.1f} mm'
 # The old fan shroud was almost square. FAE053 is tall and narrow.
 front=by.get('photo_head_front_shell',by.get('g06_b001'))
 front_vertices=front['vertices']
 # The pale face and dark band are now distinct material meshes. Measure
 # their assembled silhouette, not just the portion above the colour seam.
 if 'photo_head_front_lower_band' in by:
  front_vertices=np.vstack((front_vertices,by['photo_head_front_lower_band']['vertices']))
 ext=np.ptp(front_vertices,axis=0)
 assert ext[2]/ext[0]>1.5, f'Front cover aspect is {ext[2]/ext[0]:.2f}, expected tall FAE053 silhouette'
 nozzle=by['g06_b015']['vertices']
 assert abs(nozzle[:,2].min())<1e-6,'Main nozzle must remain at its existing datum'
 print('Photo geometry: vertically stacked rods, tall front cover and preserved nozzle datum pass')

if __name__=='__main__':main()
