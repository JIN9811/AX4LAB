#!/usr/bin/env python3
"""Seeed YOLO/OBB inference on saved aligned RGB-D. No ROS/CAN/camera access."""
import argparse
from contextlib import chdir
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from grasp_model_assets import ModelFiles, verify_checkout
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.yolo_grasp import prepare_rgbd,world_targets,display_grasp,approach_candidates,clean_object_mask


def load_upstream(path,commit):
    verify_checkout(path, commit, 'utils')
    name='_seeed_grasp_utils'
    spec=importlib.util.spec_from_file_location(name,path/'utils/__init__.py',submodule_search_locations=[str(path/'utils')])
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module)
    return tuple(importlib.import_module(name+'.'+n) for n in ['yolo_utils','ordinary_grasp','transforms'])


class YoloModel:
    def __init__(self, upstream, config):
        os.environ['YOLO_AUTOINSTALL'] = 'false'
        import torch
        torch.set_num_threads(1)
        self.upstream = upstream.resolve()
        self.config = json.loads(config.read_text())
        cfg = self.config
        self.yolo, self.ordinary, self.transforms = load_upstream(self.upstream, cfg['upstream_commit'])
        self.model_file = self.yolo.resolve_yolo_model_path(cfg['yolo']['model_name'], self.upstream)
        self.text_file = self.upstream/'models'/cfg['text_encoder_file']
        if not self.model_file.is_file() or not self.text_file.is_file():
            raise RuntimeError(f'Install YOLO model and text encoder first: {self.model_file}, {self.text_file}')
        self.files = ModelFiles([self.model_file, self.text_file])
        # Upstream resolves its local text encoder relative to the current directory.
        with chdir(self.upstream/'models'):
            self.model, self.opts = self.yolo.load_yolo(cfg, project_root=self.upstream)
        self.files.verify()

    def request_settings(self, upstream, config):
        cfg = json.loads(config.read_text())
        if (upstream.resolve() != self.upstream or any(cfg[key] != self.config[key]
                for key in ('upstream_commit', 'yolo', 'text_encoder_file'))):
            raise ValueError('Request selects a different YOLO model or class vocabulary')
        verify_checkout(self.upstream, cfg['upstream_commit'], 'utils')
        self.files.verify()
        detection = cfg.get('detection', {})
        opts = dict(self.opts, conf=float(detection.get('conf_threshold', .25)),
                    iou=float(detection.get('iou_threshold', .45)))
        return cfg, opts


def infer(capture,output,upstream,config,region,model=None,*,instance_only=False):
    import cv2
    started=time.monotonic()
    model = model or YoloModel(upstream, config)
    cfg, opts = model.request_settings(upstream, config)
    yolo, ordinary, transforms = model.yolo, model.ordinary, model.transforms
    with np.load(capture/'rgbd.npz') as data:
        color, xyz, valid_depth = data['color'], data['xyz'], data['mask']
    meta_path=capture/'registered-metadata.json'
    if not meta_path.exists():raise RuntimeError('Registered camera transform required before YOLO inference')
    meta=json.loads(meta_path.read_text());w=np.asarray(meta['world_camera'])
    bgr,depth,valid=prepare_rgbd(color,xyz,valid_depth,w,region)
    fx,fy,cx,cy=meta['intrinsics'];K=np.array([[fx,0,cx],[0,fy,cy],[0,0,1]],dtype=np.float32)
    if fx<=0 or fy<=0 or not np.isfinite(K).all():raise ValueError('Invalid RGB-D intrinsics')
    results,detections=yolo.detect_objects(model.model,bgr,opts)
    valid_grasps=[];rejected=[];instances=[]
    world_points=xyz@w[:3,:3].T+w[:3,3]
    for d in detections:
        selected=d.mask.astype(bool)&valid
        pixels=int(selected.sum());roi_fraction=pixels/max(1,int(d.mask.sum()))
        reason=None
        if pixels<cfg['minimum_target_pixels'] or roi_fraction<cfg['minimum_roi_fraction']:
            reason='insufficient object depth inside search region'
        grasp=None
        if reason is None:
            try:selected,component=clean_object_mask(world_points,selected,**cfg['object_component'])
            except ValueError as exc:reason=str(exc)
        if reason is None and instance_only:
            instances.append((d, selected, component))
            continue
        if reason is None:
            grasp=ordinary.estimate_grasp(results[d.result_index],d.detection_index,depth,K,
                depth_quantile=cfg['grasp_pipeline']['grasp']['depth_quantile'])
            if not grasp.is_valid:reason=grasp.rejected_reason
            elif not 0<grasp.jaw_width_m<=cfg['max_jaw_width_m']:reason='width outside gripper range'
            elif not region.contains((w[:3,:3]@grasp.position+w[:3,3])[None])[0]:reason='grasp point outside search region'
        if reason:
            rejected.append(dict(class_name=d.class_name,confidence=d.conf,reason=reason,pixels=pixels))
        else:valid_grasps.append((grasp,selected,d,component))
    target_mask=np.zeros(valid.shape,bool);candidates=[]
    result=dict(schema='seeed_yolo_obb.v1',backend='yolo_obb',detected=False,
                model=opts['model_name'],classes=opts['custom_classes'],raw_detections=len(detections),
                rejected=rejected,score_semantics='YOLO detection confidence, not grasp success probability',
                upstream_commit=cfg['upstream_commit'],model_sha256=model.files.digests[model.model_file],
                text_encoder_sha256=model.files.digests[model.text_file],
                source_capture=str(capture.resolve()),calibrated=False,executable=False)
    if instance_only:
        # The printer workflow fits CAD from a single segmented object. No
        # image-based grasp estimate or jaw-width guess is needed for that fit.
        instances.sort(key=lambda item: item[0].conf, reverse=True)
        if not instances:
            raise ValueError(f'Expected one YOLO specimen on the measured printer bed; found none ({rejected})')
        detection, target_mask, component = instances[0]
        if any(np.count_nonzero(target_mask & other) / np.count_nonzero(target_mask | other) < .5
               for _, other, _ in instances[1:]):
            raise ValueError('Expected one YOLO specimen on the measured printer bed; distinct instances found')
        result.update(schema='seeed_yolo_instance.v1', backend='yolo', detected=True,
                      detector='seeed_yoloe_seg', class_name=detection.class_name,
                      confidence=float(detection.conf), pixels=int(target_mask.sum()), object_component=component)
        bgr[target_mask] = bgr[target_mask] * .5 + np.array([0, 255, 0]) * .5
        best = None
    else:
        best = ordinary.select_best_grasp([item[0] for item in valid_grasps])
    if best is not None:
        best,target_mask,d,component=next(item for item in valid_grasps if item[0] is best)
        target,pre=world_targets(best.position,best.tcp_rotation,w,cfg['grasp_pipeline']['grasp']['pregrasp_offset_m'])
        # Upstream canonicalizes the symmetric gripper in the destination frame.
        target[:3,:3]=transforms.canonicalize_parallel_gripper_tcp_rotation(target[:3,:3]);pre[:3,:3]=target[:3,:3]
        object_world=xyz[target_mask]@w[:3,:3].T+w[:3,3]
        options=approach_candidates(target,object_world,
            cfg['grasp_pipeline']['grasp']['pregrasp_offset_m'],
            cfg['tabletop_approach']['tilt_degrees'],cfg['max_jaw_width_m'],region=region)
        for option in options:
            goal=option['target'];camera_rotation=w[:3,:3].T@goal[:3,:3]
            g=display_grasp(best.conf,option['width_m'],camera_rotation,best.position)
            candidates.append(dict(grasp=g.tolist(),target=goal.tolist(),pre=option['pre'].tolist(),joints=meta['joints'],
                approach={k:option[k] for k in ('edge','tilt_deg','flipped')}))
        result.update(detected=True,detector='seeed_yoloe_obb',class_name=best.class_name,confidence=best.conf,
                      bbox=list(best.bbox_xyxy),pixels=int(target_mask.sum()),center_px=list(best.center_px),
                      world_center=target[:3,3].tolist(),jaw_width_m=best.jaw_width_m,
                      object_component=component,
                      approach_method='official_pose_then_measured_obb_tabletop_variants',
                      black_face='unverified',rect_points=best.rect_points.tolist())
        ordinary.draw_grasp(bgr,best)
    result.update(elapsed_s=time.monotonic()-started,candidates=len(candidates))
    output.mkdir(parents=True,exist_ok=True)
    np.save(output/'target-mask.npy',target_mask)
    (output/'detection.json').write_text(json.dumps(result,indent=2))
    (output/'candidates.json').write_text(json.dumps(candidates,indent=2))
    cv2.imwrite(str(output/'overlay.png'),bgr)
    print(json.dumps(result,indent=2))
    return result


def main(argv=None, *, model=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--capture',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--upstream',type=Path,required=True);p.add_argument('--config',type=Path,default=ROOT/'config/yolo-grasp.json')
    p.add_argument('--region',type=Path,default=ROOT/'config/search-region.json')
    p.add_argument('--instance-only', action='store_true', help='Select one depth-supported instance for CAD fitting')
    a=p.parse_args(argv)
    infer(a.capture,a.output,a.upstream,a.config,Region(**json.loads(a.region.read_text())['region']),
          model=model,instance_only=a.instance_only)

if __name__=='__main__':main()
