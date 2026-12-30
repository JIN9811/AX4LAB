import {it,expect} from 'vitest';
import {canLinkStages,hasSubgraphs,insertRow,stageEdit,taskNodes} from '../taskNodes';
import {createNode,editTree} from '../model';
import {transferProgress} from '../mtcGraph';
import {createFaceTransferSpec} from '../mtcSpec';
import {nodeLibrary} from '../nodeLibrary';

function transfer(side){
 const mtc=createFaceTransferSpec(s=>s);
 return {type:'MtcTransfer',id:side,children:[],params:{arm:side,operation:'run',mtc}};
}

it('keeps both arms addressable and sends an edit only to the selected original path',()=>{
 const left=transfer('left'),right=transfer('right');
 const task={root:{type:'Fallback',id:'arms',params:{},children:[left,right]}};
 const snapshot=structuredClone(task);
 const {entries}=taskNodes(task.root);
 const branch=right.params.mtc.branches[0];
 const path=side=>[side,branch.id,branch.stages[1].id].join('/');
 const a=entries.get(path('left')),b=entries.get(path('right'));
 expect(entries.size).toBe(3+2*branch.stages.length);
 expect(a.owner).toBe(left);
 expect(b.owner).toBe(right);
 expect(canLinkStages(a,b)).toBe(false);
 const changed=editTree(task,stageEdit(b.scope,{type:'remove',id:b.node.id}));
 expect(changed.root.children[0]).toEqual(left);
 expect(changed.root.children[1].params.mtc.branches[0].stages).toEqual(branch.stages.filter(n=>n.id!==b.node.id));
 expect(task).toEqual(snapshot);
});

it('uses native connections for order, keeps nested children and never writes view positions',()=>{
 const camera={id:'camera',type:'GeneratePose',name:'View',params:{}};
 const ik={id:'ik',type:'ComputeIK',name:'IK',params:{},children:{nodes:[camera],edges:[],layout:{}}};
 const now={id:'start',type:'CurrentState',name:'Current',params:{}};
 const parent={id:'observe',type:'MtcTask',children:[],params:{operation:'run',
  mtc_task:{group:'right_arm',nodes:[ik,now],edges:[{from:'start',to:'ik'}],layout:{}}}};
 const task={root:parent,layout:{}};
 const before=structuredClone(task);
 expect(hasSubgraphs(task)).toBe(true);
 const {entries}=taskNodes(parent);
 expect([...entries.keys()]).toEqual(['observe','observe/start','observe/ik','observe/ik/camera']);
 const item=entries.get('observe/ik/camera');
 expect(item.anchor).toBe('observe/ik');
 const edited=editTree(task,stageEdit(item.scope,{type:'stage',id:'camera',name:'Camera pose'}));
 expect(edited.root.params.mtc_task.nodes[0].children.nodes[0].name).toEqual('Camera pose');
 expect(task).toEqual(before);
});

it('projects inherited transfer stages without materializing a draft or a fake branch',()=>{
 const node=transfer('left'),fallback=node.params.mtc;
 delete node.params.mtc;
 const {entries}=taskNodes(node,fallback);
 expect(entries.size).toEqual(1+fallback.branches[0].stages.length);
 expect(node.params).not.toHaveProperty('mtc');
 expect(taskNodes(null).entries.size).toBe(0);
});

it('lists one concept per capability and retains both MoveTo execution formats',()=>{
 const entries=nodeLibrary([{type:'MoveTo'},{type:'MoveTo'},{type:'MtcPrinterPick'},{type:'Wait'},{type:'Wait'}]);
 expect(entries.filter(e=>e.icon==='MoveTo').map(e=>e.variants.map(v=>v.key))).toEqual([['task:MoveTo','stage:MoveTo']]);
 expect(entries.filter(e=>e.icon==='Wait')).toHaveLength(1);
 expect(entries.some(e=>e.icon==='MtcPrinterPick')).toBe(false);
});

it('hides the contents in Simple and restores the same addresses in Detailed without an edit',()=>{
 const root={...createNode('Sequence'),children:[transfer('left'),transfer('right')]};
 const saved=structuredClone(root);
 const keys=[...taskNodes(root).entries.keys()];
 expect(keys.length).toBeGreaterThan(3);
 expect([...taskNodes(root,null,true).entries.keys()]).toEqual([root.id,'left','right']);
 expect([...taskNodes(root).entries.keys()]).toEqual(keys);
 expect(root).toEqual(saved);
});

it('inserts one real row without rewriting adjacent transfer paths or the single original root',()=>{
 const left=transfer('left'),right=transfer('right'),row=createNode('MtcTask');
 const task={root:{...createNode('Sequence'),children:[left,right]},layout:{}};
 for(const [anchor,where] of [[left,'after'],[right,'before']]){
  const inserted=editTree(task,insertRow(task,anchor,row,where));
  expect(inserted.root.children).toEqual([left,row,right]);
 }
 const single={root:left,layout:{}};
 const wrapped=editTree(single,insertRow(single,left,row,'after'));
 expect(wrapped.root.type).toBe('Sequence');
 expect(wrapped.root.children).toEqual([left,row]);
 expect(single.root).toEqual(left);
});

it('maps both the executed target and the worker phase to the solved branch only',()=>{
 const owner=transfer('left');
 const first=owner.params.mtc.branches[0];
 const second={...first,id:'second',stages:first.stages.map(s=>({...s,id:'custom-'+s.id}))};
 owner.params.mtc.branches.push(second);
 const stages=[first,second].map((b,i)=>({id:b.stages[1].id,parent:b.id,type:'MoveTo',phase:'APPROACH',solved:i===1}));
 for(const phase of ['GRASP','PRINTER_APPROACH']){
  const result=transferProgress(owner,null,{phase,mtc_graph:{stages}});
  expect(result.stages).toMatchObject([{id:second.stages[1].id,position:2,branch:'second'}]);
 }
 expect(transferProgress(owner,null,{phase:'GRASP'}).stages).toEqual([]);
 expect(transferProgress(owner,null,{phase:'CAPTURE',mtc_graph:{stages}}).stages).toEqual([]);
});
