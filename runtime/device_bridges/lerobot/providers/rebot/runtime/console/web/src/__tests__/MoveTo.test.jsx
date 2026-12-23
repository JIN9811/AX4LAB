import React,{useState} from 'react';
import {beforeEach,it,expect} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import Inspector from '../components/Inspector';
import {LocaleProvider} from '../i18n';
import {createNode,editTree,nodeSummary} from '../model';

const legacyNode={id:'move',type:'MoveTo',label:'User pose',params:{group:'left_arm',state:'내 저장 자세',velocity:0.3,acceleration:0.4},children:[]};
const legacyTask={schema_version:1,id:'task',name:'User task',description:'',root:legacyNode,layout:{}};
function Editor() {
 const [task,setTask]=useState(legacyTask);
 return <>
  <Inspector task={task} node={task.root} states={{states:['내 저장 자세'],available:true}} errors={[]} onEdit={operation=>setTask(previous=>editTree(previous,operation))} onSelect={()=>{}} busy={false}/>
  <output data-testid="document">{JSON.stringify(task)}</output></>;
}
beforeEach(()=>localStorage.clear());

it('creates MoveTo nodes with preserve as the explicit gripper default',()=>{
 expect(createNode('MoveTo').params.gripper_mode).toBe('preserve');
});

it('shows a legacy MoveTo as preserve without changing it, then edits the mode with English labels',()=>{
 render(<LocaleProvider><Editor/></LocaleProvider>);
 let selector=screen.getByRole('combobox',{name:'Gripper behavior'});
 expect(selector).toHaveValue('preserve');
 expect(screen.getByRole('option',{name:'Keep current gripper state'})).toBeInTheDocument();
 expect(screen.getByRole('option',{name:'Apply saved gripper value'})).toBeInTheDocument();
 expect(JSON.parse(screen.getByTestId('document').textContent)).toEqual(legacyTask);
 fireEvent.change(selector,{target:{value:'saved'}});
 expect(JSON.parse(screen.getByTestId('document').textContent).root.params).toEqual({...legacyNode.params,gripper_mode:'saved'});
 selector=screen.getByRole('combobox',{name:'Gripper behavior'});
 expect(selector).toHaveValue('saved');
 expect(screen.getByRole('option',{name:'Keep current gripper state'})).toBeInTheDocument();
 expect(screen.getByRole('option',{name:'Apply saved gripper value'})).toBeInTheDocument();
 fireEvent.change(selector,{target:{value:'preserve'}});
 expect(screen.getByRole('combobox',{name:'Gripper behavior'})).toHaveValue('preserve');
 expect(JSON.parse(screen.getByTestId('document').textContent).root.params).toEqual({...legacyNode.params,gripper_mode:'preserve'});
});

it('puts the gripper mode first in concise summaries so long pose names do not hide it',()=>{
 for(const [mode,ko,en] of [[undefined,'그리퍼 유지','Keep gripper'],['preserve','그리퍼 유지','Keep gripper'],['saved','저장 그리퍼 적용','Apply saved gripper']]) {
  const node={...legacyNode,params:{...legacyNode.params,...(mode?{gripper_mode:mode}:{})}};
  expect(nodeSummary(node,'ko')).toBe(`${ko} · 왼팔 · 내 저장 자세`);
  expect(nodeSummary(node,'en')).toBe(`${en} · Left arm · 내 저장 자세`);
 }
});

it('selects the attachment check for a single arm and preserves the gripper target',()=>{
 render(<LocaleProvider><Editor/></LocaleProvider>);
 const condition=screen.getByRole('combobox',{name:'Before moving'});
 expect(condition).toHaveValue('any');
 fireEvent.change(condition,{target:{value:'specimen'}});
 expect(JSON.parse(screen.getByTestId('document').textContent).root.params.payload).toBe('specimen');
 expect(screen.getByRole('option',{name:'Apply saved gripper value'})).toBeDisabled();
 expect(screen.getByRole('option',{name:'Both arms'})).toBeDisabled();
 fireEvent.change(condition,{target:{value:'any'}});
 expect(screen.getByRole('option',{name:'Both arms'})).toBeEnabled();
});
