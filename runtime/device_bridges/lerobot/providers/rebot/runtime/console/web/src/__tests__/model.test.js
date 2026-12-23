import {describe, it, expect} from 'vitest';
import {editTree, historyReducer, canReparent, runBlockReason} from '../model';
const leaf = id => ({id,type:'Wait',label:id,params:{seconds:1},children:[]});
const fixture = () => ({schema_version:1,id:'task-test',name:'테스트',description:'',root:{id:'root',type:'Sequence',label:'순서',params:{},children:[leaf('a'),{id:'branch',type:'Sequence',label:'분기',params:{},children:[leaf('b')]}]},layout:{a:{x:500,y:0},branch:{x:0,y:0}}});
describe('ordered task edits', () => {
  it('moves siblings by explicit order regardless of their canvas positions', () => {
    const result = editTree(fixture(),{type:'move',id:'branch',delta:-1});
    expect(result.root.children.map(n=>n.id)).toEqual(['branch','a']);
    expect(result.layout.a).toEqual({x:500,y:0});
  });
  it('reparents a whole subtree and preserves its descendants', () => {
    const result = editTree(fixture(),{type:'reparent',id:'a',parentId:'branch'});
    expect(result.root.children.map(n=>n.id)).toEqual(['branch']);
    expect(result.root.children[0].children.map(n=>n.id)).toEqual(['b','a']);
  });
  it('rejects cycles, root reparenting, and children on leaves', () => {
    const task=fixture();
    expect(canReparent(task,'branch','b')).toBe(false);
    expect(canReparent(task,'root','branch')).toBe(false);
    expect(canReparent(task,'a','b')).toBe(false);
    expect(()=>editTree(task,{type:'reparent',id:'branch',parentId:'b'})).toThrow();
  });
  it('does not create multiple parents and enforces decorator child capacity', () => {
    const task=fixture(); task.root.children[1].type='Repeat';
    expect(canReparent(task,'a','branch')).toBe(false);
    const result=editTree(fixture(),{type:'reparent',id:'b',parentId:'root'});
    expect(result.root.children.map(n=>n.id)).toEqual(['a','branch','b']);
    expect(result.root.children[1].children).toEqual([]);
  });
  it('undo and redo restore edits and clear redo on a new branch', () => {
    const task=fixture(); const initial={past:[],present:task,future:[]};
    const changed=historyReducer(initial,{type:'edit',operation:{type:'remove',id:'a'}});
    const undone=historyReducer(changed,{type:'undo'});
    expect(undone.present.root.children.map(n=>n.id)).toEqual(['a','branch']);
    expect(historyReducer(undone,{type:'redo'}).present.root.children.map(n=>n.id)).toEqual(['branch']);
    expect(historyReducer(undone,{type:'edit',operation:{type:'move',id:'branch',delta:-1}}).future).toEqual([]);
  });
});
describe('execution eligibility',()=>{
 const ready={connected:true,ready:true,mode:'simulation'};
 const base={backend:ready,dirty:false,revision:1,validated:true,activeRun:null};
 it('requires a saved validated revision and an available backend',()=>{
   expect(runBlockReason(base)).toBe('');
   expect(runBlockReason({...base,dirty:true})).toBeTruthy();
   expect(runBlockReason({...base,revision:null})).toBeTruthy();
   expect(runBlockReason({...base,validated:false})).toBeTruthy();
   expect(runBlockReason({...base,backend:{...ready,connected:false}})).toBeTruthy();
 });
 it('blocks replacement during cancellation and unknown action states',()=>{
   for(const status of ['STARTING','RUNNING','CANCELING','UNKNOWN']) expect(runBlockReason({...base,activeRun:{status}})).toBeTruthy();
   expect(runBlockReason({...base,activeRun:{status:'CANCELED'}})).toBe('');
 });
});
describe('root and subtree editing',()=>{
 it('changes compatible node types while preserving identity, label and every descendant',()=>{
  const task=fixture();const result=editTree(task,{type:'changeType',id:'root',nodeType:'Fallback'});
  expect(result.root.type).toBe('Fallback');expect(result.root.id).toBe('root');expect(result.root.label).toBe('순서');expect(result.root.children).toEqual(task.root.children);
  expect(()=>editTree(task,{type:'changeType',id:'root',nodeType:'Repeat'})).toThrow();
  expect(()=>editTree(task,{type:'changeType',id:'root',nodeType:'Wait'})).toThrow();
  const repeat=editTree(task,{type:'changeType',id:'branch',nodeType:'Repeat'});
  expect(repeat.root.children[1].params).toMatchObject({mode:'count',count:1});expect(repeat.root.children[1].children.map(n=>n.id)).toEqual(['b']);
 });
 it('wraps the root or a branch without losing descendants or sibling order',()=>{
  const task=fixture();const wrapper={id:'wrapper',type:'Repeat',label:'Repeat',params:{mode:'count',count:2},children:[]};
  const root=editTree(task,{type:'wrap',id:'root',node:wrapper});
  expect(root.root.id).toBe('wrapper');expect(root.root.children).toEqual([task.root]);
  const branch=editTree(task,{type:'wrap',id:'branch',node:wrapper});
  expect(branch.root.children.map(n=>n.id)).toEqual(['a','wrapper']);expect(branch.root.children[1].children[0]).toEqual(task.root.children[1]);
  expect(()=>editTree(task,{type:'wrap',id:'root',node:leaf('wrapper')})).toThrow();
 });
 it('unwraps a single child at the root or its original sibling position',()=>{
  const task=fixture();const branch=editTree(task,{type:'unwrap',id:'branch'});
  expect(branch.root.children.map(n=>n.id)).toEqual(['a','b']);expect(branch.layout.branch).toBeUndefined();
  const one={...task,root:{...task.root,children:[task.root.children[1]]}};
  expect(editTree(one,{type:'unwrap',id:'root'}).root).toEqual(task.root.children[1]);
  expect(()=>editTree(task,{type:'unwrap',id:'root'})).toThrow();
 });
 it('deletes the root subtree into an empty draft, restores it with undo, and accepts any first root',()=>{
  const task=fixture();const state=historyReducer({past:[],present:task,future:[]},{type:'edit',operation:{type:'remove',id:'root'}});
  expect(state.present.root).toBeNull();expect(state.present.layout).toEqual({});expect(historyReducer(state,{type:'undo'}).present).toEqual(task);
  const rebuilt=editTree(state.present,{type:'add',node:leaf('new-root')});expect(rebuilt.root.id).toBe('new-root');
  expect(editTree(state.present,{type:'layout'}).layout).toEqual({});
 });
 it('rejects wrapping when it exceeds tree size or depth without mutating the draft',()=>{
  const task=fixture();task.root.children=Array.from({length:255},(_,i)=>leaf(`n${i}`));
  const wrapper={id:'wrapper',type:'Sequence',label:'Wrapper',params:{},children:[]};
  expect(()=>editTree(task,{type:'wrap',id:'root',node:wrapper})).toThrow();expect(task.root.id).toBe('root');
  const deep=fixture();deep.root.children=[];let end=deep.root;for(let i=0;i<24;i++){const child={...wrapper,id:`depth${i}`,children:[]};end.children=[child];end=child;}
  expect(()=>editTree(deep,{type:'wrap',id:'root',node:wrapper})).toThrow();
 });
 it('matches the backend 24-level limit when wrapping, adding and reparenting',()=>{
  const chain=levels=>{let root=leaf(`depth${levels-1}`);for(let i=levels-2;i>=0;i--)root={id:`depth${i}`,type:'Sequence',label:'Sequence',params:{},children:[root]};return {...fixture(),root};};
  const wrapper={id:'wrapper',type:'Sequence',label:'Wrapper',params:{},children:[]};
  expect(editTree(chain(23),{type:'wrap',id:'depth0',node:wrapper}).root.id).toBe('wrapper');
  expect(()=>editTree(chain(24),{type:'wrap',id:'depth0',node:wrapper})).toThrow();
  const deep=chain(24);let end=deep.root;while(end.children.length)end=end.children[0];end.type='Sequence';end.params={};
  expect(()=>editTree(deep,{type:'add',id:end.id,node:leaf('added')})).toThrow();
  deep.root.children.push(leaf('sibling'));
  expect(canReparent(deep,'sibling',end.id)).toBe(false);
  expect(canReparent(deep,'sibling','depth22')).toBe(true);
 });
});
