#!/usr/bin/env python3
"""Generate approximate CAS MWII PLUS-300 visual assets; no ROS/motor access.
Needs numpy and usd-core==26.11. Units metres, Z up, +X toward rear.
"""
import argparse,json,math,struct
from pathlib import Path
import numpy as np
from pxr import Gf,Usd,UsdGeom,UsdShade,Sdf
ROOT=Path(__file__).resolve().parents[1]
PARTS=[]

def mesh(name,vertices,faces,color,metallic=0.,roughness=.5):
    PARTS.append(dict(name=name,v=np.asarray(vertices,float),f=np.asarray(faces,int),color=color,metallic=metallic,roughness=roughness))

def ring(length,width,radius,n=8):
    out=[]
    for cx,cy,a in [(length/2-radius,width/2-radius,0),(-length/2+radius,width/2-radius,90),(-length/2+radius,-width/2+radius,180),(length/2-radius,-width/2+radius,270)]:
        # starts on +X side, traverses counterclockwise
        for t in np.linspace(a,a+90,n,endpoint=False):
            out.append([cx+radius*math.cos(math.radians(t)),cy+radius*math.sin(math.radians(t))])
    return np.array(out)

def solid(name,rings,color,metallic=0.,roughness=.5):
    n=len(rings[0]);v=np.concatenate(rings);f=[]
    for j in range(len(rings)-1):
        for i in range(n):
            a=j*n+i;b=j*n+(i+1)%n;c=b+n;d=a+n;f.extend([[a,b,c],[a,c,d]])
    lo=len(v);hi=lo+1;v=np.vstack([v,np.mean(rings[0],axis=0),np.mean(rings[-1],axis=0)])
    for i in range(n):f.extend([[lo,(i+1)%n,i],[hi,(len(rings)-1)*n+i,(len(rings)-1)*n+(i+1)%n]])
    mesh(name,v,f,color,metallic,roughness)

def rounded(name,length,width,radius,z0,z1,color,center=(0,0),metallic=0.,roughness=.5):
    xy=ring(length,width,radius)+center
    rings=[]
    for z in [z0,z1]:rings.append(np.c_[xy,[z(x) if callable(z) else z for x,y in xy]])
    solid(name,rings,color,metallic,roughness)

def cylinder(name,x,y,z0,z1,r,color,metallic=0.,roughness=.5):
    a=np.arange(96)*2*np.pi/96;xy=np.c_[x+r*np.cos(a),y+r*np.sin(a)]
    solid(name,[np.c_[xy,np.full(96,z0)],np.c_[xy,np.full(96,z1)]],color,metallic,roughness)

def top(x):return .036+(.074-.036)*np.clip((x+.125)/.105,0,1)

def generate():
    PARTS.clear()
    white=(.82,.83,.82);dark=(.055,.075,.10)
    for x in [-.0915,.0915]:
        for y in [-.08,.08]:cylinder('Foot_'+str(len(PARTS)),x,y,0,.012,.009,(.12,.13,.14))
    rounded('Lower_shell',.264,.184,.014,.009,.020,(.65,.66,.65))
    lower=ring(.264,.184,.015);belt=ring(.270,.190,.016);upper=ring(.258,.178,.017)
    solid('Housing',[np.c_[lower,np.full(len(lower),.016)],np.c_[belt,np.full(len(belt),.027)],np.c_[upper,[top(x) for x,y in upper]]],white)
    # Pan offset and subpart dimensions are estimates from the manufacturer drawing.
    # Split housing roof at the slope break; each cap is genuinely planar.
    housing=PARTS[-1];n=len(upper);housing['f']=np.vstack([housing['f'][:-2*n],housing['f'][-2*n::2]])
    for sign in [-1,1]:
        poly=[]
        for i,a in enumerate(upper):
            b=upper[(i+1)%len(upper)];inside_a=sign*(a[0]+.020)>=0;inside_b=sign*(b[0]+.020)>=0
            if inside_a:poly.append(a)
            if inside_a!=inside_b:poly.append(a+(b-a)*(-.020-a[0])/(b[0]-a[0]))
        xy=np.array(poly);v=np.c_[xy,[top(x) for x,y in xy]];center=v.mean(0);offset=len(housing['v'])
        housing['v']=np.vstack([housing['v'],v,center]);housing['f']=np.vstack([housing['f'],[[offset+len(v),offset+i,offset+(i+1)%len(v)] for i in range(len(v))]])
    cylinder('Pan_support',.043,0,.073,.077,.050,(.23,.24,.25),.5)
    cylinder('Pan_rim',.043,0,.077,.081,.065,(.58,.60,.62),.85,.22)
    cylinder('Weighing_pan',.043,0,.081,.083,.064,(.74,.76,.78),.85,.3)
    rounded('Control_panel',.094,.157,.008,lambda x:top(x)+.0002,lambda x:top(x)+.0007,(.68,.70,.69),center=(-.076,0))
    rounded('Display_bezel',.036,.132,.003,lambda x:top(x)+.0008,lambda x:top(x)+.0012,(.045,.20,.42),center=(-.061,0))
    rounded('LCD',.025,.105,.001,lambda x:top(x)+.0013,lambda x:top(x)+.0015,(.66,.76,.70),center=(-.061,0))
    rounded('Keypad',.021,.143,.003,lambda x:top(x)+.0008,lambda x:top(x)+.0013,dark,center=(-.109,0))
    for i,y in enumerate(np.linspace(-.055,.055,6)):
        # Buttons sit on the sloped keyboard plane.
        a=np.arange(32)*2*np.pi/32;xy=np.c_[-.109+.006*np.cos(a),y+.006*np.sin(a)]
        solid('Button_'+str(i+1),[np.c_[xy,[top(x)+.0014 for x,y in xy]],np.c_[xy,[top(x)+.002 for x,y in xy]]],(.25,.48,.66) if i==5 else (.27,.30,.34))
    # Small seven-segment "0.00" mesh graphics on the LCD (no texture files).
    for i,y in enumerate([.018,-.002,-.022]):
        for j,(dx,dy,l,w) in enumerate([(-.007,0,.001,.010),(.007,0,.001,.010),(-.0035,-.005,.006,.001),(.0035,-.005,.006,.001),(-.0035,.005,.006,.001),(.0035,.005,.006,.001)]):
            rounded(f'Digit_{i}_{j}',l,w,.00025,lambda x:top(x)+.0016,lambda x:top(x)+.0017,(.07,.10,.09),center=(-.061+dx,y))
    cylinder('Decimal',-.067,.007,top(-.067)+.0016,top(-.067)+.0018,.001,(.07,.10,.09))

def export(output):
    output.mkdir(parents=True,exist_ok=True)
    stage=Usd.Stage.CreateNew(str(output/'cas_mwii_plus_300.usda'))
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z);UsdGeom.SetStageMetersPerUnit(stage,1.)
    root=UsdGeom.Xform.Define(stage,'/CAS_MWII_PLUS_300');stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetCustomData({'modelStatus':'approximate_visual_model_not_metrology','manufacturer':'CAS','capacity_g':300.,'panDiameter_m':.130,'bodyWidth_m':.190,'bodyDepth_m':.270,'nominalHeight_m':.083})
    for p in PARTS:
        path='/CAS_MWII_PLUS_300/Visuals/'+p['name'];m=UsdGeom.Mesh.Define(stage,path)
        m.CreatePointsAttr([Gf.Vec3f(*v) for v in p['v']]);m.CreateFaceVertexCountsAttr([3]*len(p['f']));m.CreateFaceVertexIndicesAttr(p['f'].ravel().tolist());m.CreateSubdivisionSchemeAttr('none')
        m.CreateDisplayColorAttr([Gf.Vec3f(*p['color'])]);m.CreateExtentAttr([Gf.Vec3f(*p['v'].min(0)),Gf.Vec3f(*p['v'].max(0))])
        mat=UsdShade.Material.Define(stage,'/CAS_MWII_PLUS_300/Materials/'+p['name']);shader=UsdShade.Shader.Define(stage,str(mat.GetPath())+'/Surface');shader.CreateIdAttr('UsdPreviewSurface')
        for name,kind,value in [('diffuseColor',Sdf.ValueTypeNames.Color3f,Gf.Vec3f(*p['color'])),('metallic',Sdf.ValueTypeNames.Float,p['metallic']),('roughness',Sdf.ValueTypeNames.Float,p['roughness'])]:shader.CreateInput(name,kind).Set(value)
        mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface');UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(mat)
    pan=UsdGeom.Xform.Define(stage,'/CAS_MWII_PLUS_300/PanSurface');pan.AddTranslateOp().Set(Gf.Vec3d(.043,0,.083));pan.GetPrim().SetCustomData({'poseStatus':'estimated_requires_measurement'})
    stage.GetRootLayer().Save();stage.GetRootLayer().Export(str(output/'cas_mwii_plus_300.usdc'))
    # Same visible triangles in STL; no claim these are a validated collision mesh.
    with (output/'cas_mwii_plus_300.stl').open('wb') as f:
        f.write(b'CAS MWII PLUS-300 approximate metre units'.ljust(80,b'\0'));f.write(struct.pack('<I',sum(len(p['f']) for p in PARTS)))
        for p in PARTS:
            for tri in p['v'][p['f']]:
                normal=np.cross(tri[1]-tri[0],tri[2]-tri[0]);normal/=max(np.linalg.norm(normal),1e-12)
                f.write(struct.pack('<12fH',*normal,*tri.ravel(),0))
    np.savez_compressed(output/'preview_mesh.npz',**{f'{i}_{k}':p[k] for i,p in enumerate(PARTS) for k in ['v','f','color']})
    bounds=np.concatenate([p['v'] for p in PARTS]);metadata={'units':'m','up_axis':'Z','front':'-X','origin':'footprint center at support plane','bounds_min':bounds.min(0).tolist(),'bounds_max':bounds.max(0).tolist(),'pan_surface_estimated':[.043,0,.083],'parts':len(PARTS),'triangles':sum(len(p['f']) for p in PARTS),'official_dimensions_m':{'width':.190,'depth':.270,'height':.083,'pan_diameter':.130},'not_dimensioned_estimates':['pan center offset','housing slope and fillets','feet','display and buttons'],'physics':'none: visual model only, no weighing sensor or runtime scene changes'}
    (output/'model.json').write_text(json.dumps(metadata,indent=2)+'\n');print(json.dumps(metadata,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=ROOT/'assets/cas_mwii_plus_300');a=p.parse_args();generate();export(a.output)
