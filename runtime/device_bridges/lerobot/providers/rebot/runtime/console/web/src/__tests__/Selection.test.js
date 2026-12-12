import {it,expect} from 'vitest';
import {createNode,createTask,editTree,flatten,historyReducer} from '../model';
import {editMtcTask,mtcTaskPath,mtcTaskCount,MTC_TASK_DEFAULT} from '../mtcTask';
import {createFaceTransferSpec} from '../mtcSpec';
import {editTransfer} from '../transferEditor';
import {treeClipboard,groupTree,pasteTree,stageClipboard,groupStages,pasteStages,alignPositions} from '../selection';

it('copies each subtree once and undoes a group without changing child order',()=>{
 const task=createTask();
 const parent=task.root;
 const children=parent.children=[createNode('Wait'),createNode('Retry'),createNode('Wait')];
 children[1].children=[createNode('Wait')];
 const ids=children.map(n=>n.id);
 const clip=treeClipboard(task,[ids[1],children[1].children[0].id]);
 const copy=editTree(task,pasteTree(task,ids[2],clip));
 expect(flatten(copy.root)).toHaveLength(7);
 expect(new Set(flatten(copy.root).map(({node})=>node.id)).size).toBe(7);
 expect(()=>groupTree(task,[ids[0],ids[2]])).toThrow(/adjacent/);
 const next=historyReducer({present:task,past:[],future:[]},{type:'edit',operation:groupTree(task,[ids[1],ids[0]])});
 expect(next.present.root.children[0].children).toEqual(children.slice(0,2));
 expect(historyReducer(next,{type:'undo'}).present).toEqual(task);
});
it('preserves serial connections and rewrites stage monitor references on paste',()=>{
 let root=MTC_TASK_DEFAULT;
 for(const [id,stageType] of [['a','CurrentState'],['b','MoveTo'],['c','ComputeIK'],['d','Connect']])
  root=editMtcTask(root,{type:'add',id,stageType});
 for(const [from,to] of [['a','b'],['b','c'],['c','d']])
  root=editMtcTask(root,{type:'connect',from,to});
 root=editMtcTask(root,{type:'add',path:['c'],id:'p',stageType:'GeneratePose'});
 root.nodes[2].children.nodes[0].params.monitor='b';
 const grouped=editMtcTask(root,groupStages(root,root,null,[],['c','b']));
 const group=grouped.nodes[1];
 expect(group.type).toBe('SerialContainer');
 expect(mtcTaskPath(grouped)).toEqual(['a',group.id,'d']);
 expect(mtcTaskPath(group.children)).toEqual(['b','c']);
 const clip=stageClipboard(grouped,[group.id]);
 const pasted=editMtcTask(grouped,pasteStages(grouped,grouped,null,[],clip));
 const copied=pasted.nodes.at(-1).children;
 expect(mtcTaskCount(pasted)).toBe(mtcTaskCount(grouped)+4);
 expect(copied.nodes[1].children.nodes[0].params.monitor).toBe(copied.nodes[0].id);
 expect(copied.nodes[0].id).not.toBe('b');
 expect(mtcTaskPath(copied)).toEqual(copied.nodes.map(n=>n.id));
 expect(()=>groupStages(root,root,null,[],['a','c'])).toThrow(/connected/);
});
it('aligns only the selected stages and keeps transfer copies within their own profile',()=>{
 const nodes=[{id:'a',position:{x:30,y:60}},{id:'b',position:{x:280,y:150}},{id:'c',position:{x:0,y:0}}];
 expect(alignPositions(nodes,['a','b'],'x')).toEqual({a:{x:30,y:60},b:{x:280,y:60}});
 const spec=createFaceTransferSpec();
 const branch=spec.branches[0];
 const first=branch.stages[0];
 const clip={kind:'transfer',profile:spec.grasp_profile,branch:true,items:[first]};
 const change={type:'paste',id:first.id,clip};
 const copied=editTransfer(spec,[branch.id],change);
 const duplicate=copied.branches[0].stages[1];
 expect(duplicate.id).not.toBe(first.id);
 expect({...duplicate,id:first.id}).toEqual(first);
 expect(()=>editTransfer(spec,[],change)).toThrow(/profile/);
});
