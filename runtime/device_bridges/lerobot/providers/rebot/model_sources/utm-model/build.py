#!/usr/bin/env python3
"""Generate all UTM artifacts from parameters.json. No device access."""
import json
import math
import shutil
import struct
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade

from model import UTM

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'exports'


def rgb(value):
    return [int(value[i:i+2],16)/255 for i in (1,3,5)]


def crease_normals(parts):
    """Smooth cylindrical walls while preserving bore rims and planar faces."""
    for p in parts:
        tri=p.v[p.f];cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
        face=cross/np.maximum(np.linalg.norm(cross,axis=1)[:,None],1e-20)
        adjacency=[[] for _ in p.v]
        weights=np.empty((len(p.f),3))
        for corner in range(3):
            a=tri[:,(corner+1)%3]-tri[:,corner];b=tri[:,(corner+2)%3]-tri[:,corner]
            weights[:,corner]=np.arctan2(np.linalg.norm(np.cross(a,b),axis=1),np.sum(a*b,axis=1))
            for fi,vi in enumerate(p.f[:,corner]):adjacency[vi].append((fi,weights[fi,corner]))
        normals=np.empty((len(p.f),3,3))
        threshold=np.cos(np.deg2rad(40)) if p.category!='Bellows' else .99999
        for vi,attached in enumerate(adjacency):
            if not attached:continue
            ids=np.array([item[0] for item in attached]);weight=np.array([item[1] for item in attached])
            local=face[ids];sums=((local@local.T>=threshold)*weight[None,:])@local
            sums/=np.maximum(np.linalg.norm(sums,axis=1)[:,None],1e-20)
            for fi,n in zip(ids,sums):normals[fi,p.f[fi]==vi]=n
        if p.uv is not None:p.uv=p.uv[p.f].reshape(-1,2)
        p.v=tri.reshape(-1,3);p.f=np.arange(len(p.v)).reshape(-1,3);p.normals=normals.reshape(-1,3)


def textures(default_gap_mm):
    folder=ROOT/'textures';folder.mkdir(exist_ok=True)
    def font(size,bold=False):
        return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans'+('-Bold' if bold else '')+'.ttf',size)
    im=Image.new('RGB',(600,840),'#a9d2c8');dr=ImageDraw.Draw(im)
    dr.rounded_rectangle((30,25,570,420),radius=12,fill='#e4bc24')
    dr.rectangle((67,63,533,355),fill='#26333c');dr.rectangle((82,78,518,338),fill='#a7d8ed')
    dr.text((94,95),'LOAD:      0.0',font=font(33),fill='#25587d')
    dr.text((94,147),f'GAP:    {default_gap_mm:.2f}',font=font(31),fill='#25587d')
    for yy in (196,232,270):dr.line((87,yy,510,yy),fill='#3d7aa2',width=2)
    dr.text((100,203),'AX4LAB  /  UTM MODEL',font=font(20),fill='#25587d')
    dr.text((100,244),'KINEMATIC PREVIEW',font=font(20),fill='#25587d')
    dr.text((105,291),'STATUS:  MODEL',font=font(24),fill='#25587d')
    dr.text((110,377),'QUALITY MEASUREMENT SYSTEM',font=font(17,bold=True),fill='#263331')
    labels=[['ZERO','PEAK','RAN','POINT','MODE','ENT','<','>'],['ZERO','TEST','RAN','CAL','SET','>>','UP','DN']]
    dr.rectangle((38,448,562,604),fill='#777f7e')
    for row,items in enumerate(labels):
        for col,label in enumerate(items):
            xx=48+col*64;yy=466+row*63
            dr.rounded_rectangle((xx,yy,xx+54,yy+48),radius=4,fill='#edcb30' if col==3 else '#cadbd7',outline='#32413f',width=2)
            dr.text((xx+5,yy+17),label,font=font(12,bold=True),fill='#2d4241')
    # Match the photographed key groups, including the lower left 3 x 2 controls.
    dr.rectangle((25,433,575,814),fill='#a9d2c8')
    for bounds,title in [((30,446,210,597),'LOAD / DISP.'),((216,446,278,597),'CALIB'),((284,446,570,597),'FUNCTION')]:
        dr.rectangle(bounds,fill='#919a98',outline='#e4e5df',width=2)
        dr.text((bounds[0]+7,451),title,font=font(13,bold=True),fill='white')
    def key(x,y,w,label,fill='#d4dfd6'):
        dr.rounded_rectangle((x,y,x+w,y+42),radius=3,fill=fill,outline='#354c48',width=2)
        dr.text((x+4,y+15),label,font=font(12,bold=True),fill='#274941')
    for row,items in enumerate([['ZERO','PEAK','RAN'],['ZERO','TEST','RAN']]):
        for col,label in enumerate(items):key(38+col*56,481+row*58,48,label)
    for row,label in enumerate(['POINT','CAL']):key(223,481+row*58,46,label,'#ecc836')
    for row,items in enumerate([['MODE','ENT','<','>'],['SET','>>','UP','DN']]):
        for col,label in enumerate(items):key(292+col*67,481+row*58,57,label)
    for col,title in enumerate(['TEST SEL','RETURN','SPD SEL']):
        xx=32+col*66
        dr.rectangle((xx,617,xx+61,788),fill='#8c9994',outline='#e4e5df',width=2)
        dr.text((xx+2,624),title,font=font(10),fill='white')
        for row,label in enumerate([['PC / LC','AT / MN'],['RTN','SET'],['UP','DN']][col]):key(xx+7,648+row*61,47,label,'#93c6df')
    dr.rectangle((239,617,570,643),fill='#e0b82c');dr.text((335,622),'TEST CONTROL',font=font(14,bold=True),fill='#283c38')
    for x,t,c in [(286,'RTN','#c3d6ce'),(414,'STOP','#b22d28')]:
        dr.ellipse((x-32,683,x+32,747),fill=c,outline='#4e6861',width=4)
        dr.ellipse((x-26,689,x+26,741),outline='#e4e6db',width=2)
        dr.text((x-21,707),t,font=font(14,bold=True),fill='white' if t=='STOP' else '#18382e')
    for yy,up in [(682,True),(744,False)]:
        points=[(516,yy),(542,yy+35),(490,yy+35)] if up else [(490,yy),(542,yy),(516,yy+35)]
        dr.polygon(points,fill='#458a5c',outline='#e5e8de',width=4)
    im.save(folder/'indicator.png')
    im=Image.new('RGB',(720,300),'#d4d9d7');dr=ImageDraw.Draw(im)
    dr.text((30,16),'BONGSHIN',font=font(64,bold=True),fill='#ab242d')
    dr.rectangle((25,96,695,272),fill='#ad2530')
    for i,(a,b) in enumerate([('MODEL','DSCK'),('CAPACITY','1000 kgf'),('OUTPUT','3.0 mV/V')]):
        yy=110+i*50;dr.text((42,yy),a,font=font(25,bold=True),fill='white');dr.rectangle((290,yy-3,675,yy+34),fill='#e2e4de');dr.text((310,yy),b,font=font(26),fill='#49555a')
    im.save(folder/'loadcell.png')
    im=Image.new('RGB',(720,472),'#daddd7');dr=ImageDraw.Draw(im)
    dr.text((22,18),'UNIVERSAL TESTING MACHINE',font=font(27,bold=True),fill='#273431')
    dr.text((25,80),'QM100T FAMILY',font=font(34,bold=True),fill='#3d5550')
    for i,label in enumerate(['MODEL    QM100T FAMILY','S/N        PHOTO REFERENCE','POWER    AC220V','DATE       PHOTO REFERENCE']):
        yy=90+i*63;dr.rectangle((20,yy,700,yy+60),outline='#818a83',width=2);dr.text((32,yy+16),label,font=font(22),fill='#3b4541')
    dr.text((25,382),'QMESYS',font=font(44,bold=True),fill='#354b3d');dr.text((360,399),'MADE IN KOREA',font=font(20,bold=True),fill='#354b3d')
    im.save(folder/'cabinet.png')
    im=Image.new('RGB',(900,410),'#ced2c9');dr=ImageDraw.Draw(im)
    dr.rounded_rectangle((8,8,892,402),radius=18,outline='#636c66',width=6)
    dr.rectangle((30,25,870,105),fill='#3c8850');dr.text((48,32),'QMESYS',font=font(55,bold=True),fill='#204733')
    dr.text((40,120),'WARRANTY',font=font(35,bold=True),fill='#3c4542')
    for i in range(6):dr.line((45,180+i*23,825-(i%3)*30,180+i*23),fill='#929c93',width=3)
    dr.rounded_rectangle((40,340,400,375),radius=7,fill='#9aa299');dr.text((530,344),'www.qmesys.com',font=font(23),fill='#59665c')
    im.save(folder/'warranty.png')
    shutil.copytree(folder,OUT/'textures',dirs_exist_ok=True)


def stl(path,vertices,faces):
    tri=vertices[faces];n=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);n/=np.maximum(np.linalg.norm(n,axis=1)[:,None],1e-20)
    with path.open('wb') as f:
        f.write(b'UTM reconstruction / METRES / see parameters.json'.ljust(80,b'\0'))
        f.write(struct.pack('<I',len(tri)))
        for normal,t in zip(n,tri):f.write(struct.pack('<12fH',*normal,*t.ravel(),0))


def write_urdf(model,parts):
    r=ET.Element('robot',name='ax4lab_utm')
    r.append(ET.Comment('Metres. Crosshead gap is not the instrument DISP. Preview limits only. No calibrated inertials.'))
    r.append(ET.Comment('Emergency button: Henrique Enzweiler / FreeCAD-library / CC BY 3.0. Adapted cap and collar. See ATTRIBUTION.md.'))
    fixed=ET.SubElement(r,'link',name='utm_base')
    moving=ET.SubElement(r,'link',name='utm_crosshead')
    for p in parts:
        if p.group not in ('Fixed','Crosshead'):continue  # Decorative deforming bellows excluded from rigid URDF.
        link=fixed if p.group=='Fixed' else moving
        visual=ET.SubElement(link,'visual',name=p.name)
        ET.SubElement(ET.SubElement(visual,'geometry'),'mesh',filename='meshes/'+p.name+'.stl')
        mat=ET.SubElement(visual,'material',name='mat_'+p.name)
        ET.SubElement(mat,'color',rgba=' '.join(map(str,rgb(p.color)+[1])))
        if p.collision:
            c=p.collision;co=ET.SubElement(link,'collision',name=p.name+'_collision')
            ET.SubElement(co,'origin',xyz=' '.join(map(str,c['center'])),rpy=' '.join(map(str,c.get('rpy',[0,0,0]))))
            ge=ET.SubElement(co,'geometry')
            if c['type']=='box':ET.SubElement(ge,'box',size=' '.join(map(str,c['size'])))
            else:ET.SubElement(ge,'cylinder',radius=str(c['radius']),length=str(c['length']))
    joint=ET.SubElement(r,'joint',name='utm_crosshead_gap',type='prismatic')
    ET.SubElement(joint,'parent',link='utm_base');ET.SubElement(joint,'child',link='utm_crosshead')
    ET.SubElement(joint,'origin',xyz=f'0 0 {model.lower_surface}')
    ET.SubElement(joint,'axis',xyz='0 0 1')
    ET.SubElement(joint,'limit',lower=str(model.min_gap),upper=str(model.max_gap),velocity='.01',effort='0')
    ET.SubElement(joint,'dynamics',damping='0',friction='0')
    for name,parent,z in [('utm_lower_contact','utm_base',model.lower_surface),('utm_upper_contact','utm_crosshead',0)]:
        ET.SubElement(r,'link',name=name)
        j=ET.SubElement(r,'joint',name=name+'_fixed',type='fixed')
        ET.SubElement(j,'parent',link=parent);ET.SubElement(j,'child',link=name)
        ET.SubElement(j,'origin',xyz=f"0 {model.d['frame_y_offset']} {z}")
    ET.indent(r,space='  ')
    (OUT/'utm.urdf').write_bytes(ET.tostring(r,encoding='utf-8',xml_declaration=True))


def write_usd(model,parts):
    stage=Usd.Stage.CreateNew(str(OUT/'utm.usda'))
    UsdGeom.SetStageMetersPerUnit(stage,1);UsdGeom.SetStageUpAxis(stage,'Z')
    root=UsdGeom.Xform.Define(stage,'/UTM');stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetCustomData({'modelStatus':'photo_reconstruction_not_calibrated',
        'assetAttribution':'Emergency button cap/collar: Henrique Enzweiler, FreeCAD-library, CC BY 3.0; adapted. See ATTRIBUTION.md; https://creativecommons.org/licenses/by/3.0/',
        'jointConvention':'q = compression contact gap in metres; not serial DISP',
        'previewMaxGap_m':model.max_gap,'hardwareConnected':False,
        'kinematicModel':True,'manufacturer':'QMESYS','loadcellSeries':'BONGSHIN DSCK'})
    transforms={}
    for name,tf in model.groups(model.default_gap).items():
        xf=UsdGeom.Xform.Define(stage,'/UTM/'+name)
        tr=xf.AddTranslateOp();tr.Set(Gf.Vec3d(*tf['translation']))
        sc=xf.AddScaleOp();sc.Set(Gf.Vec3f(*tf['scale']));transforms[name]=(tr,sc)
    body=UsdPhysics.RigidBodyAPI.Apply(stage.GetPrimAtPath('/UTM/Crosshead'))
    body.CreateKinematicEnabledAttr(True)  # Explicit pose input, not an uncalibrated dynamic actuator.
    joint=UsdPhysics.PrismaticJoint.Define(stage,'/UTM/CrossheadJoint')
    joint.CreateBody0Rel().SetTargets(['/UTM/Fixed']);joint.CreateBody1Rel().SetTargets(['/UTM/Crosshead'])
    joint.CreateAxisAttr('Z');joint.CreateLowerLimitAttr(model.min_gap);joint.CreateUpperLimitAttr(model.max_gap)
    joint.CreateLocalPos0Attr(Gf.Vec3f(0,0,model.lower_surface));joint.CreateLocalPos1Attr(Gf.Vec3f(0,0,0))
    joint.GetPrim().SetCustomData({'coordinate':'platen_gap_m','limits':'preview geometry; actual travel not measured'})
    for p in parts:
        path=f'/UTM/{p.group}/Visuals/{p.name}';mesh=UsdGeom.Mesh.Define(stage,path)
        mesh.CreatePointsAttr([Gf.Vec3f(*v) for v in p.v]);mesh.CreateFaceVertexCountsAttr([3]*len(p.f))
        mesh.CreateFaceVertexIndicesAttr(p.f.ravel().tolist());mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateExtentAttr([Gf.Vec3f(*p.v.min(0)),Gf.Vec3f(*p.v.max(0))]);mesh.CreateDoubleSidedAttr(True)
        mesh.CreateNormalsAttr([Gf.Vec3f(*n) for n in p.normals]);mesh.SetNormalsInterpolation('vertex')
        mesh.CreateDisplayColorAttr([Gf.Vec3f(*rgb(p.color))])
        material=UsdShade.Material.Define(stage,'/UTM/Materials/'+p.name)
        shader=UsdShade.Shader.Define(stage,str(material.GetPath())+'/Shader');shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*rgb(p.color)))
        shader.CreateInput('metallic',Sdf.ValueTypeNames.Float).Set(p.metallic)
        shader.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(p.roughness)
        if p.texture:
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st',Sdf.ValueTypeNames.TexCoord2fArray,UsdGeom.Tokens.vertex).Set([Gf.Vec2f(*uv) for uv in p.uv])
            reader=UsdShade.Shader.Define(stage,str(material.GetPath())+'/UV');reader.CreateIdAttr('UsdPrimvarReader_float2');reader.CreateInput('varname',Sdf.ValueTypeNames.String).Set('st')
            tex=UsdShade.Shader.Define(stage,str(material.GetPath())+'/Texture');tex.CreateIdAttr('UsdUVTexture')
            tex.CreateInput('file',Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(p.texture))
            tex.CreateInput('sourceColorSpace',Sdf.ValueTypeNames.Token).Set('sRGB')
            tex.CreateInput('st',Sdf.ValueTypeNames.Float2).ConnectToSource(reader.ConnectableAPI(),'result')
            shader.GetInput('diffuseColor').ConnectToSource(tex.ConnectableAPI(),'rgb')
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface')
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
        # Simplified rigid collision primitives, not a solid box across the working opening.
        if p.collision and p.group in ('Fixed','Crosshead'):
            c=p.collision;cp=f'/UTM/{p.group}/Collisions/{p.name}'
            if c['type']=='box':
                proxy=UsdGeom.Cube.Define(stage,cp);proxy.CreateSizeAttr(1);proxy.AddTranslateOp().Set(Gf.Vec3d(*c['center']));proxy.AddScaleOp().Set(Gf.Vec3f(*c['size']))
            else:
                proxy=UsdGeom.Cylinder.Define(stage,cp);proxy.CreateRadiusAttr(c['radius']);proxy.CreateHeightAttr(c['length']);proxy.CreateAxisAttr('Z');proxy.AddTranslateOp().Set(Gf.Vec3d(*c['center']))
                proxy.AddRotateXYZOp().Set(Gf.Vec3f(*[math.degrees(x) for x in c['rpy']]))
            proxy.CreatePurposeAttr('guide');proxy.CreateVisibilityAttr('invisible')
            UsdPhysics.CollisionAPI.Apply(proxy.GetPrim())
    lower=UsdGeom.Xform.Define(stage,'/UTM/Frames/LowerContact');lower.AddTranslateOp().Set(Gf.Vec3d(0,model.d['frame_y_offset'],model.lower_surface))
    upper=UsdGeom.Xform.Define(stage,'/UTM/Crosshead/UpperContact');upper.AddTranslateOp().Set(Gf.Vec3d(0,model.d['frame_y_offset'],0))
    stage.GetRootLayer().Save();stage.GetRootLayer().Export(str(OUT/'utm.usdc'))
    # Separate animated preview leaves the reusable model's default pose untouched.
    duration=float(model.preview['animation_seconds']);maximum=model.preview['animation_max_gap_mm']/1000
    stage.SetStartTimeCode(0);stage.SetEndTimeCode(duration*30);stage.SetTimeCodesPerSecond(30)
    samples=list(zip(np.linspace(0,duration*30,5),[model.default_gap,maximum,model.default_gap,model.min_gap,model.default_gap]))
    for frame,q in samples:
        q=min(model.max_gap,max(model.min_gap,q))
        for name,tf in model.groups(q).items():
            if name=='Fixed':continue
            tr,sc=transforms[name];tr.Set(Gf.Vec3d(*tf['translation']),frame);sc.Set(Gf.Vec3f(*tf['scale']),frame)
    stage.GetRootLayer().Export(str(OUT/'utm_animated.usda'))


def write_glb(model,parts):
    """Self-contained glTF 2.0 with matching mesh groups and a preview animation."""
    data=bytearray();views=[];accessors=[];nodes=[];meshes=[];materials=[];images=[];texs=[]
    def view(raw,target=None):
        while len(data)%4:data.append(0)
        off=len(data);data.extend(raw);v=dict(buffer=0,byteOffset=off,byteLength=len(raw))
        if target:v['target']=target
        views.append(v);return len(views)-1
    def accessor(arr,kind,component=5126,target=None):
        a=np.asarray(arr,dtype='<f4' if component==5126 else '<u4')
        count=a.shape[0];ac=dict(bufferView=view(a.tobytes(),target),componentType=component,count=count,type=kind)
        if kind!='MAT4':
            flat=a.reshape(count,-1);ac.update(min=flat.min(0).tolist(),max=flat.max(0).tolist())
        accessors.append(ac);return len(accessors)-1
    # The glTF root converts our Z-up model to glTF's standard Y-up.
    nodes.append(dict(name='UTM_Z_up_to_glTF_Y_up',rotation=[-math.sqrt(.5),0,0,math.sqrt(.5)],children=[]))
    group_ids={}
    for name,tf in model.groups(model.default_gap).items():
        group_ids[name]=len(nodes);nodes[0]['children'].append(len(nodes));nodes.append(dict(name=name,children=[],translation=tf['translation'],scale=tf['scale']))
    for p in parts:
        normal=p.normals
        attributes={'POSITION':accessor(p.v,'VEC3',target=34962),'NORMAL':accessor(normal,'VEC3',target=34962)}
        mat=dict(name=p.name,pbrMetallicRoughness=dict(baseColorFactor=rgb(p.color)+[1],metallicFactor=p.metallic,roughnessFactor=p.roughness),doubleSided=True)
        if p.texture:
            uv=p.uv.copy();uv[:,1]=1-uv[:,1];attributes['TEXCOORD_0']=accessor(uv,'VEC2',target=34962)
            images.append(dict(bufferView=view((ROOT/p.texture).read_bytes()),mimeType='image/png'));texs.append(dict(source=len(images)-1))
            mat['pbrMetallicRoughness']['baseColorTexture']=dict(index=len(texs)-1)
        materials.append(mat)
        meshes.append(dict(name=p.name,primitives=[dict(attributes=attributes,indices=accessor(p.f.ravel(),'SCALAR',5125,34963),material=len(materials)-1)]))
        nodes[group_ids[p.group]]['children'].append(len(nodes));nodes.append(dict(name=p.name,mesh=len(meshes)-1))
    duration=float(model.preview['animation_seconds']);maximum=model.preview['animation_max_gap_mm']/1000
    times=accessor(np.linspace(0,duration,5),'SCALAR');samplers=[];channels=[]
    poses=[model.groups(min(model.max_gap,max(model.min_gap,q))) for q in [model.default_gap,maximum,model.default_gap,model.min_gap,model.default_gap]]
    for group,node in group_ids.items():
        if group=='Fixed':continue
        for path in ['translation','scale']:
            out=accessor([p[group][path] for p in poses],'VEC3')
            samplers.append(dict(input=times,output=out,interpolation='LINEAR'));channels.append(dict(sampler=len(samplers)-1,target=dict(node=node,path=path)))
    document=dict(asset=dict(version='2.0',generator='AX4LAB UTM parametric reconstruction',copyright='Emergency button cap/collar: Henrique Enzweiler, FreeCAD-library, CC BY 3.0; adapted (mesh extraction, axes/units, recoloring). https://github.com/FreeCAD/FreeCAD-library/commit/e6cb89e6bbde7fa807b2fcf753e6f7227f40395b ; https://creativecommons.org/licenses/by/3.0/'),scene=0,scenes=[dict(nodes=[0])],nodes=nodes,
        meshes=meshes,materials=materials,bufferViews=views,accessors=accessors,buffers=[dict(byteLength=len(data))],
        animations=[dict(name='Crosshead gap preview (accelerated)',samplers=samplers,channels=channels)])
    if images:document.update(images=images,textures=texs)
    js=json.dumps(document,separators=(',',':')).encode();js+=b' '*((-len(js))%4);data+=b'\0'*((-len(data))%4)
    with (OUT/'utm.glb').open('wb') as f:
        f.write(struct.pack('<III',0x46546C67,2,12+8+len(js)+8+len(data)));f.write(struct.pack('<II',len(js),0x4E4F534A));f.write(js);f.write(struct.pack('<II',len(data),0x004E4942));f.write(data)


def build():
    OUT.mkdir(exist_ok=True);(OUT/'meshes').mkdir(exist_ok=True)
    model=UTM(ROOT/'parameters.json');parts=model.build_parts();textures(model.default_gap * 1000)
    groups=model.groups(model.default_gap)
    names={p.name+'.stl' for p in parts}
    for stale in (OUT/'meshes').glob('*.stl'):
        if stale.name not in names:stale.unlink()  # This directory contains only generator-owned output.
    for p in parts:stl(OUT/'meshes'/f'{p.name}.stl',p.v,p.f)
    crease_normals(parts)
    write_urdf(model,parts);write_usd(model,parts);write_glb(model,parts)
    scene=dict(model=model.params['model'],units='m',up='Z',front='-Y',parts=[p.json() for p in parts],groups=groups,
        kinematics=dict(lower_surface_z=model.lower_surface,upper_stack=model.upper_stack,deck_height=model.d['deck_height'],
                        top_under=model.top_under,crosshead_thickness=model.d['crosshead_thickness'],frame_y_offset=model.d['frame_y_offset'],
                        min_gap=model.min_gap,max_gap=model.max_gap,default_gap=model.default_gap),
        provenance=model.params,triangles=sum(len(p.f) for p in parts))
    (ROOT/'scene.json').write_text(json.dumps(scene,separators=(',',':')))
    shutil.copy2(ROOT/'parameters.json',OUT/'parameters.json')
    credit=(ROOT/'assets/emergency-stop/ATTRIBUTION.md').read_text()
    (OUT/'ATTRIBUTION.md').write_text(credit+'\nScene adaptation: mm to m; source +Z to world -Y; red material recolored. White arrow and yellow guard are separate photo reconstructions.\n')
    report=dict(parts=len(parts),triangles=scene['triangles'],gap_limits_m=[model.min_gap,model.max_gap],
                default_pose=model.pose(model.default_gap),geometric_max_gap_m=model.geometric_max_gap,
                exports=['utm.usda','utm.usdc','utm_animated.usda','utm.urdf','utm.glb'],
                bounds_status='preview range, not physical travel',texture_status='schematic drawn labels, not calibrated instrument data')
    (OUT/'model-info.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))


if __name__=='__main__':build()
