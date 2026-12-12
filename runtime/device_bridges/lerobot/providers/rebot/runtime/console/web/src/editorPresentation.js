// Presentation only: execution/readiness remains in the existing runtime.
export function executionLabel(root) {
 const kinds=new Set();
 function visit(node){
  if(!node)return;
  const p=node.params??{};
  if(['MtcTask','MtcTransfer','MtcPrinterPick'].includes(node.type))kinds.add(p.operation==='run'?'run':'plan');
  else if(node.type==='GraspCandidate')kinds.add(p.mode==='execute'?'run':'plan');
  else if(node.type==='MtcMerge')kinds.add('plan');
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
