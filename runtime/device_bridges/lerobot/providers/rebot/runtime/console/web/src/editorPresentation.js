// Presentation only: execution/readiness remains in the existing runtime.
import {callTarget} from './model';

export function executionLabel(root,tasks=[]) {
 const kinds=new Set();
 function visit(node){
  if(!node)return;
  const p=node.params??{};
  if(node.type==='CallTask') {
   callTarget(node,tasks)?.call_profile?.forEach(visit);
   return;
  }
  if(['MtcTask','MtcTransfer','MtcPrinterPick','MoveUntilContact','ForceControlledMove'].includes(node.type))kinds.add(p.operation==='run'?'run':'plan');
  else if(node.type==='GraspCandidate')kinds.add(p.mode==='execute'?'run':'plan');
  else if(node.type==='MtcMerge')kinds.add('plan');
  else if(node.type==='VLA')kinds.add(['play','load_play'].includes(p.operation)?'run':'vision');
  else if(['MoveTo','ReplayTrajectory','Gripper'].includes(node.type))kinds.add('run');
  else if(['GraspModel','GraspDetect'].includes(node.type))kinds.add('vision');
  (node.children??[]).forEach(visit);
 }
 visit(root);
 if(kinds.has('plan')&&kinds.has('run'))return '노드별 계획·실행';
 if(kinds.has('run'))return '계획 후 실행';
 if(kinds.has('plan'))return kinds.has('vision')?'경로 계획 · 비전 작업 포함':'경로 계획만';
 return kinds.has('vision')?'비전·모델 작업':'작업 흐름';
}
