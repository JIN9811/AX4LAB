#!/usr/bin/env python3
"""Deterministic orthographic mesh preview; renders generated geometry, not AI art."""
import argparse
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parents[1]
def render(folder):
    data=np.load(folder/'preview_mesh.npz');parts=len(data.files)//3
    zoom=2;w,h=1400,1000
    im=Image.new('RGB',(w*zoom,h*zoom),(238,241,244));d=ImageDraw.Draw(im)
    view=np.array([-.9,-.72,.85]);view/=np.linalg.norm(view)
    right=np.cross([0,0,1],view);right/=np.linalg.norm(right);up=np.cross(view,right)
    light=np.array([-.3,-.4,1.]);light/=np.linalg.norm(light)
    center=np.array([0,0,.035]);scale=3000*zoom
    faces=[]
    for i in range(parts):
        v=data[f'{i}_v'];f=data[f'{i}_f'];base=data[f'{i}_color']
        for tri in v[f]:
            normal=np.cross(tri[1]-tri[0],tri[2]-tri[0]);normal/=max(np.linalg.norm(normal),1e-12)
            if normal@view<=0:continue
            q=tri-center;xy=np.c_[q@right*scale+w*zoom/2,-q@up*scale+h*zoom*.52]
            intensity=.65+.35*max(0,normal@light)
            color=tuple(np.clip(base*255*intensity,0,255).astype(int))
            faces.append((tri@view,xy,color))
    pixels=np.array(im);depth=np.full((h*zoom,w*zoom),-np.inf)
    for z,xy,color in faces:
        xmin=max(0,int(np.floor(xy[:,0].min())));xmax=min(w*zoom-1,int(np.ceil(xy[:,0].max())))
        ymin=max(0,int(np.floor(xy[:,1].min())));ymax=min(h*zoom-1,int(np.ceil(xy[:,1].max())))
        if xmax<xmin or ymax<ymin:continue
        xx,yy=np.meshgrid(np.arange(xmin,xmax+1)+.5,np.arange(ymin,ymax+1)+.5)
        a,b,c=xy;den=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(den)<1e-9:continue
        wa=((b[1]-c[1])*(xx-c[0])+(c[0]-b[0])*(yy-c[1]))/den
        wb=((c[1]-a[1])*(xx-c[0])+(a[0]-c[0])*(yy-c[1]))/den;wc=1-wa-wb
        zz=wa*z[0]+wb*z[1]+wc*z[2];region=depth[ymin:ymax+1,xmin:xmax+1]
        keep=(wa>=0)&(wb>=0)&(wc>=0)&(zz>region)
        region[keep]=zz[keep];pixels[ymin:ymax+1,xmin:xmax+1][keep]=color
    im=Image.fromarray(pixels);d=ImageDraw.Draw(im)
    font='/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
    d.text((55*zoom,40*zoom),'CAS MWII PLUS-300',font=ImageFont.truetype(font,32*zoom),fill=(25,38,52))
    d.text((55*zoom,88*zoom),'USD visual model / 190 W x 270 D x 83 H mm / pan diameter 130 mm',font=ImageFont.truetype(font,18*zoom),fill=(72,88,104))
    d.text((55*zoom,940*zoom),'Manufacturer dimensions; undimensioned details approximated. Not calibrated for placement.',font=ImageFont.truetype(font,17*zoom),fill=(72,88,104))
    im.resize((w,h),Image.Resampling.LANCZOS).save(folder/'preview.png')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--folder',type=Path,default=ROOT/'assets/cas_mwii_plus_300');render(p.parse_args().folder)
