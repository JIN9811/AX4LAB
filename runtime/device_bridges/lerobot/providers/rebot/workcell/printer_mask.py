"""Remove another observed object and disconnected clutter from printer input."""
import cv2
import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def scale_exclusion(image_shape, uv, height, detection):
    h,w=image_shape[:2]
    mask=np.zeros((h,w),np.uint8)
    contours=detection['icp_mask']['foreground_contours_pixels']
    cv2.fillPoly(mask,[np.asarray(c,np.int32) for c in contours],1)
    # Restore the removed border and include depth/RGB silhouette uncertainty.
    mask=cv2.dilate(mask,np.ones((7,7),np.uint8))
    pix=np.clip(np.nan_to_num(uv).astype(int),[0,0],[w-1,h-1])
    return mask[pix[:,1],pix[:,0]].astype(bool)&(height<.125)


def connected_body(points):
    if len(points)<160:raise ValueError('프린터 본체의 깊이점이 부족합니다')
    # Query a sparse 4 mm voxel cloud: bounded memory even with dense frames.
    _,indices,inverse=np.unique(np.floor(points/.004).astype(int),axis=0,return_index=True,return_inverse=True)
    sample=points[indices];pairs=cKDTree(sample).query_pairs(.012,output_type='ndarray')
    graph=coo_matrix((np.ones(len(pairs)),(pairs[:,0],pairs[:,1])),shape=(len(sample),len(sample)))
    _,labels=connected_components(graph,directed=False)
    labels=labels[inverse];keep=labels==np.argmax(np.bincount(labels))
    if keep.sum()<160:raise ValueError('분리된 잡음점 제외 후 프린터 본체 관측이 부족합니다')
    return points[keep]
