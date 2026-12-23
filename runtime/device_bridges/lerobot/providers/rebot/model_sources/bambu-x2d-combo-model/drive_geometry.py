"""Photo-derived CoreXY belt visualization, in mm. Not a belt mechanics model.

Two open belts terminate at four toolhead clamps. Circle tangents and arcs keep
the visible runs attached during XY travel. Hidden return positions, pulley
diameters and wrap directions are provisional; OEM 1444 mm stock length is NOT
used as a claim that this reconstruction has a manufacturing-accurate route.
"""
import math
import numpy as np


def pulley_layout(side='A', y=128.):
    # One front, two rear, one tensioner and two moving idlers per belt.
    nodes=[(-156,y-138+13,12,'moving_left'),(-180,-174,12,'front'),
           (-180,174,12,'rear_outer'),(140,180,8,'rear_inner'),
           (174,181,8,'motor'),(180,157,12,'tensioner'),
           (156,y-138+13,12,'moving_right')]
    return [(x if side=='A' else -x,yy,r,n) for x,yy,r,n in nodes]


def tangent(a,b,wa,wb):
    ca,ra=np.array(a[:2],float),a[2];cb,rb=np.array(b[:2],float),b[2]
    d=cb-ca;length=np.linalg.norm(d);u=d/length;k=(wb*rb-wa*ra)/length
    if abs(k)>=1:raise ValueError('Overlapping pulley tangent')
    n=k*u+math.sqrt(1-k*k)*np.array([-u[1],u[0]])
    return ca-wa*ra*n,cb-wb*rb*n


def path(side='A', x=128., y=128.):
    # Mirror the second belt, including winding, to preserve the four clamps.
    mirror=1 if side=='A' else -1
    circles=pulley_layout('A',y)
    xx=(x-128)*mirror
    nodes=[(xx-22,y-138+25,0,'clamp_left')]+circles+[(xx+22,y-138+1,0,'clamp_right')]
    winds=[0,1,-1,-1,1,-1,1,-1,0]
    edges=[tangent(a,b,wa,wb) for a,b,wa,wb in zip(nodes,nodes[1:],winds,winds[1:])]
    points=[edges[0][0]]
    for i,(start,end) in enumerate(edges):
        points.append(end)
        if i<len(edges)-1:
            c=np.array(nodes[i+1][:2]);r=nodes[i+1][2]
            a=math.atan2(*(end-c)[::-1]);b=math.atan2(*(edges[i+1][0]-c)[::-1])
            w=winds[i+1];angle=((b-a)*w)%(2*math.pi)*w
            for t in np.linspace(0,angle,25)[1:]:points.append(c+r*np.array([math.cos(a+t),math.sin(a+t)]))
    result=np.array(points);result[:,0]*=mirror
    return result


def belt_mesh(side='A', x=128., y=128.):
    p=path(side,x,y);seg=np.diff(p,axis=0)
    seg/=np.maximum(np.linalg.norm(seg,axis=1)[:,None],1e-12)
    delta=np.vstack([seg[0],(seg[:-1]+seg[1:])/2,seg[-1]])
    n=np.c_[-delta[:,1],delta[:,0]];n/=np.linalg.norm(n,axis=1)[:,None]
    z=395.4 if side=='A' else 415.4
    vertices=[]
    for xy,nn in zip(p,n):
        for offset,dz in [(-.7,-3.5),(.7,-3.5),(.7,3.5),(-.7,3.5)]:
            vertices.append([*(xy+nn*offset),z+dz])
    faces=[]
    for i in range(len(p)-1):
        for j in range(4):
            a=4*i+j;b=4*i+(j+1)%4;c=b+4;d=a+4
            faces.extend([(a,b,c),(a,c,d)])
    faces.extend([(0,2,1),(0,3,2)])
    nlast=4*(len(p)-1);faces.extend([(nlast,nlast+1,nlast+2),(nlast,nlast+2,nlast+3)])
    return np.array(vertices),np.array(faces)
