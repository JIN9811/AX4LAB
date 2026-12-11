import {useState} from 'react';
import {fireEvent,render,screen,within} from '@testing-library/react';
import {expect,it} from 'vitest';
import Inspector from '../components/Inspector';
import {DEFAULTS,historyReducer} from '../model';

const canonical=[
 ['pregrasp','ompl'],['grasp','cartesian'],['close','joint'],'attach',
 ['lift','cartesian'],'restore_source_collision',['carry','ompl'],['place','cartesian'],
 ['open','joint'],'detach',['retreat','cartesian'],
];
const defaultMtc={strategy:'fallbacks',branches:[{id:'candidate',name:'Candidate',stages:canonical.map((step,index)=>Array.isArray(step)
 ?{id:`stage-${index}`,name:step[0],target:step[0],solver:step[1]}
 :{id:`stage-${index}`,name:step,action:step})}]};
const task={id:'transfer-task',name:'Transfer task',layout:{},root:{id:'transfer',type:'MtcTransfer',label:'Transfer',params:{...DEFAULTS.MtcTransfer,operation:'run'},children:[]}};

function Harness({initialTask=task,showStageEditor=true}) {
 const [history,setHistory]=useState({past:[],present:initialTask,future:[]});
 const [selected,setSelected]=useState(null);
 const edit=operation=>{setHistory(previous=>historyReducer(previous,{type:'edit',operation}));return true;};
 const node=history.present.root;
 return <>
  <Inspector task={history.present} node={node} onEdit={edit} onSelect={()=>{}} mtcEditor={showStageEditor?{transferId:node.id,defaultMtc,selectedId:selected,select:setSelected}:null}/>
  <button onClick={()=>setHistory(previous=>historyReducer(previous,{type:'undo'}))}>Undo</button>
  <output aria-label="Task data">{JSON.stringify(node.params)}</output>
 </>;
}
const click=name=>fireEvent.click(screen.getByRole('button',{name}));
const change=(name,value)=>fireEvent.change(screen.getByRole('combobox',{name}),{target:{value}});
const params=()=>JSON.parse(screen.getByLabelText('Task data').textContent);
const addStage=preset=>{change('추가할 단계',preset);click('단계 추가');};

it('loads the UTM template on a saved plain transfer and undoes the route and template together',()=>{
 const initialTask=structuredClone(task);
 Object.assign(initialTask.root.params,{arm:'left',destination:'scale_pan',operation:'plan'});
 render(<Harness initialTask={initialTask} showStageEditor={false}/>);
 click('성공한 UTM 이송 불러오기');
 expect(params()).toEqual({arm:'auto',source:'table',destination:'utm_platen',operation:'plan',
  mtc:expect.objectContaining({grasp_profile:'specimen_faces'})});
 expect(screen.getByText('시편 면 파지 · 작업대 → UTM 압반')).toBeVisible();
 click('Undo');
 expect(params()).toEqual(initialTask.root.params);
});

it('keeps both arms and automatic assignment available for the UTM profile',()=>{
 render(<Harness showStageEditor={false}/>);
 click('성공한 UTM 이송 불러오기');
 expect(screen.getByRole('combobox',{name:'팔'})).toBeEnabled();
 expect(screen.getByRole('combobox',{name:'출발 위치'})).toBeDisabled();
 expect(screen.getByRole('combobox',{name:'도착 위치'})).toBeDisabled();
 for(const arm of ['left','right','auto']){
  change('팔',arm);
  expect(params().arm).toBe(arm);
  expect(params().mtc.grasp_profile).toBe('specimen_faces');
 }
});

it('shows the UTM procedure as individually editable stages and requires plan-only after reordering',()=>{
 render(<Harness/>);
 click('성공한 UTM 이송 불러오기');
 expect(params().mtc.branches[0].stages.map(stage=>stage.action??[stage.target,stage.solver])).toEqual([
  ['pregrasp','seeded_ompl'],['grasp','cartesian'],['close','joint'],'attach',
  ['lift','cartesian'],'restore_source_collision',['carry','seeded_ompl'],['hover','cartesian'],
  ['place','cartesian'],['open','joint'],'detach',['retreat','cartesian'],['home','ompl'],
 ]);
 expect(params().operation).toBe('run');
 expect(screen.getByRole('combobox',{name:'동작 방식'})).toHaveValue('run');
 click('접근 준비');
 expect(screen.getByRole('combobox',{name:'솔버'})).toHaveValue('seeded_ompl');
 change('솔버','ompl');
 expect(screen.getByText('실제 UTM 이송에는 검증된 단계 순서와 솔버가 필요합니다.')).toBeVisible();
 change('솔버','seeded_ompl');
 click('UTM 시편 이송');
 click('UTM 위 대기');
 const hover=params().mtc.branches[0].stages[7];
 expect(screen.getByRole('combobox',{name:'솔버'})).toHaveValue('cartesian');
 click('단계 순서 뒤로');
 expect(params().mtc.branches[0].stages[8]).toEqual(hover);
 click('경로 계획만으로 변경');
 expect(params().operation).toBe('plan');
 click('단계 삭제');
 addStage('hover');
 expect(params().mtc.branches[0].stages.at(-1)).toMatchObject({target:'hover',solver:'cartesian'});
});

it('authors actual native branch and stage data through the inspector and keeps task undo',()=>{
 render(<Harness/>);
 const editor=screen.getByRole('region',{name:'MTC 단계 편집'});
 expect(params().mtc).toBeUndefined();
 change('브랜치 전략','alternatives');
 expect(params().mtc.strategy).toBe('alternatives');
 click('Candidate');
 click('브랜치 복제');
 expect(params().mtc.branches).toHaveLength(2);
 const copied=params().mtc.branches[1];
 expect(copied.id).not.toBe('candidate');
 expect(copied.stages.every((stage,index)=>stage.id!==defaultMtc.branches[0].stages[index].id)).toBe(true);
 const branchName=screen.getByRole('textbox',{name:'브랜치 이름'});
 fireEvent.change(branchName,{target:{value:'Backup sequence'}});
 fireEvent.blur(branchName);
 expect(params().mtc.branches[1].name).toBe('Backup sequence');
 click('브랜치 순서 앞으로');
 expect(params().mtc.branches[0].id).toBe(copied.id);
 addStage('pregrasp');
 const stageName=screen.getByRole('textbox',{name:'단계 이름'});
 fireEvent.change(stageName,{target:{value:'Vertical inspection'}});
 fireEvent.blur(stageName);
 change('목표','lift');
 change('솔버','cartesian');
 const id=params().mtc.branches[0].stages.at(-1).id;
 expect(params().mtc.branches[0].stages.at(-1)).toEqual({id,name:'Vertical inspection',target:'lift',solver:'cartesian'});
 click('단계 순서 앞으로');
 expect(params().mtc.branches[0].stages.at(-2).id).toBe(id);
 expect(screen.getByText('실제 이송에는 기본 단계 순서가 필요합니다.')).toBeVisible();
 click('경로 계획만으로 변경');
 expect(params().operation).toBe('plan');
 change('단계 유형','scene');
 change('장면 동작','detach');
 expect(params().mtc.branches[0].stages.at(-2)).toEqual({id,name:'Vertical inspection',action:'detach'});
 change('브랜치로 이동','candidate');
 expect(params().mtc.branches[1].stages.at(-1).id).toBe(id);
 click('단계 삭제');
 expect(params().mtc.branches[1].stages).toHaveLength(11);
 click('Undo');
 expect(params().mtc.branches[1].stages.at(-1).id).toBe(id);
 fireEvent.click(within(editor).getByRole('button',{name:'브랜치 목록'}));
 click('기본 단계로 되돌리기');
 expect(params().mtc).toBeUndefined();
});

it('can remove the last stage and branch and rebuild from the empty draft',()=>{
 const initialTask=structuredClone(task);
 initialTask.root.params.operation='plan';
 initialTask.root.params.mtc={strategy:'fallbacks',branches:[{id:'candidate',name:'Candidate',stages:[defaultMtc.branches[0].stages[0]]}]};
 render(<Harness initialTask={initialTask}/>);
 click('Candidate');click('pregrasp');click('단계 삭제');
 expect(params().mtc.branches[0].stages).toEqual([]);
 expect(screen.getByText('저장하려면 각 브랜치에 단계를 하나 이상 추가하세요.')).toBeVisible();
 click('브랜치 삭제');
 expect(params().mtc.branches).toEqual([]);
 expect(screen.getByText('저장하려면 브랜치를 하나 이상 추가하세요.')).toBeVisible();
 click('브랜치 추가');
 expect(params().mtc.branches[0].stages).toEqual([]);
 addStage('open');
 addStage('detach');
 expect(params().mtc.branches[0].stages).toEqual([
  expect.objectContaining({target:'open',solver:'joint'}),
  expect.objectContaining({action:'detach'}),
 ]);
 const stage=params().mtc.branches[0].stages[1];
 click('새 브랜치로 분리');
 expect(params().mtc.branches.map(branch=>branch.stages.map(step=>step.id))).toEqual([
  [params().mtc.branches[0].stages[0].id],[stage.id],
 ]);
 expect(screen.getByRole('combobox',{name:'장면 동작'})).toHaveValue('detach');
 expect(screen.queryByText('저장하려면 각 브랜치에 단계를 하나 이상 추가하세요.')).not.toBeInTheDocument();
});
