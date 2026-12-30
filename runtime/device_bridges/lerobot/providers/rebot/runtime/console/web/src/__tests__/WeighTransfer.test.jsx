import {expect,it} from 'vitest';
import {fireEvent,render,screen} from '@testing-library/react';
import {createWeighTransferSpec,isMtcDraft,mtcStageLimit,setCompressionAxis,supportsMtcExecution} from '../mtcSpec';
import {editTransfer,transferGraph,transferAddProblem} from '../transferEditor';
import {nodeLibrary} from '../nodeLibrary';
import {authoredMtcGraph} from '../mtcGraph';
import MtcInspector from '../components/MtcInspector';
import {LocaleProvider} from '../i18n';

it('adds the table sequence to all branches, preserving scale and transit variants',()=>{
 const direct=createWeighTransferSpec();
 const legacy=structuredClone(direct.branches[0]);
 legacy.id='legacy';
 legacy.stages.forEach(s=>{s.id='old-'+s.id;});
 const stage=(target,solver)=>({id:target,name:target,target,solver});
 legacy.stages.splice(5,0,stage('scale_retreat','cartesian'));
 legacy.stages.splice(8,0,stage('scale_regrasp','cartesian'));
 legacy.stages.splice(0,0,{...stage('scale_front','seeded_ompl'),offset_m:[-.15,0,0]});
 legacy.stages.splice(legacy.stages.findIndex(s=>s.target==='carry'),0,
  {...stage('base_transit','cartesian'),offset_m:[-.16,0,0]},stage('home_transit','ompl'));
 direct.branches.push(legacy);
 const snapshot=structuredClone(direct);
 expect(supportsMtcExecution(direct)).toBe(true);
 const spec=setCompressionAxis(direct,'right','x');
 expect(direct).toEqual(snapshot);
 expect(spec.table_regrasp).toEqual({axis:'x',point_xy_m:[.345,-.085],print_yaw_deg:0});
 expect(mtcStageLimit(spec.grasp_profile)).toBe(24);
 expect(mtcStageLimit(spec.grasp_profile,spec.table_regrasp)).toBe(36);
 expect(supportsMtcExecution(spec)).toBe(true);
 expect(spec.branches.map(b=>b.stages.length)).toEqual([31,36]);
 const allIds=spec.branches.flatMap(b=>b.stages.map(s=>s.id));
 expect(new Set(allIds).size).toBe(allIds.length);
 for(const {stages} of spec.branches){
  const i=stages.findIndex(s=>s.target==='carry');
  expect(stages.slice(i-13,i).map(s=>s.action??[s.target,s.solver])).toEqual([
   ['table_carry','seeded_ompl'],['table_place','cartesian'],['table_open','joint'],'table_detach',
   ['table_retreat','cartesian'],['table_pregrasp','seeded_ompl'],'table_allow_contact',['table_grasp','cartesian'],
   ['table_close','joint'],'table_attach',['table_lift','cartesian'],'restore_table_collision',
   ['table_home_transit','ompl'],
  ]);
 }
 expect(setCompressionAxis(spec,'right','z')).toEqual(snapshot);
 expect(supportsMtcExecution({...spec,table_regrasp:{...spec.table_regrasp,axis:'z'}})).toBe(false);
 expect(supportsMtcExecution({...direct,table_regrasp:spec.table_regrasp})).toBe(false);
});

it('keeps table actions and motion nodes individually editable and reconnectable',()=>{
 const spec=setCompressionAxis(createWeighTransferSpec(),'left','y');
 const graph=transferGraph(spec).nodes[0],path=[graph.id];
 const pass=graph.children.nodes.find(s=>s.params.target==='table_home_transit');
 expect(pass).toMatchObject({type:'MoveTo',params:{solver:'ompl'}});
 expect(authoredMtcGraph(spec).stages.find(s=>s.id===pass.id).phase).toBe('TABLE_HOME_TRANSIT');
 expect(supportsMtcExecution(editTransfer(spec,path,{type:'remove',id:pass.id}))).toBe(true);
 const release=graph.children.nodes.find(s=>s.params.target==='table_open');
 const detach=graph.children.nodes.find(s=>s.params.action==='table_detach');
 expect(release.type).toBe('MoveTo');
 expect(detach.type).toBe('ModifyPlanningScene');
 expect(authoredMtcGraph(spec).stages.find(s=>s.id===release.id).phase).toBe('TABLE_RELEASE');
 const missing=editTransfer(spec,path,{type:'remove',id:detach.id});
 expect(supportsMtcExecution(missing)).toBe(false);
 expect(transferAddProblem(missing,path,{kind:'stage',type:'ModifyPlanningScene'})).toBe('');
 const added=editTransfer(missing,path,{type:'add',stageType:'ModifyPlanningScene',id:'replacement'});
 const updates=[];
 render(<MtcInspector node={{id:'transfer',params:{mtc:added,operation:'plan'}}} editor={{selectedId:'replacement',select:()=>{}}} onEdit={op=>updates.push(op)}/>);
 fireEvent.change(screen.getByLabelText('Scene action'),{target:{value:'table_detach'}});
 const relinked=editTransfer(updates.at(-1).spec,path,{type:'connect',from:release.id,to:'replacement'});
 expect(supportsMtcExecution(relinked)).toBe(true);
 expect(transferGraph(relinked).nodes[0].children.edges).toContainEqual({from:release.id,to:'replacement'});
});

it('exposes a real measurement node in the common library and transfer graph',()=>{
 const spec=createWeighTransferSpec();
 expect(isMtcDraft(spec)).toBe(true);expect(supportsMtcExecution(spec)).toBe(true);
 const graph=transferGraph(spec).nodes[0].children;
 expect(graph.nodes).toHaveLength(18);
 expect(graph.nodes[5]).toMatchObject({type:'ReadMeasurement',params:{operation:'read_weight',timeout_s:12}});
 expect(nodeLibrary().filter(item=>item.variants.some(v=>v.type==='ReadMeasurement'))).toHaveLength(1);
 expect(authoredMtcGraph(spec).stages.find(s=>s.id===graph.nodes[5].id)).toMatchObject({type:'ReadMeasurement',operation:'read_weight',execution:'external'});
 const branch=spec.branches[0].id;
 expect(transferAddProblem(spec,[branch],{kind:'stage',type:'ReadMeasurement'})).toBe('');
 const edited=editTransfer(spec,[branch],{type:'add',stageType:'ReadMeasurement',id:'second-read'});
 expect(edited.branches[0].stages.at(-1)).toMatchObject({operation:'read_weight',timeout_s:12});
 expect(supportsMtcExecution(edited)).toBe(false);
 expect(supportsMtcExecution(editTransfer(edited,[branch],{type:'remove',id:'second-read'}))).toBe(true);
});

it('edits measurement timeout with the shared inspector',()=>{
 const spec=createWeighTransferSpec(),step=spec.branches[0].stages[5],updates=[];
 render(<LocaleProvider><MtcInspector node={{id:'transfer',params:{mtc:spec,operation:'plan'}}} editor={{selectedId:step.id,select:()=>{}}} onEdit={change=>{updates.push(change);return true;}}/></LocaleProvider>);
 expect(screen.getByDisplayValue('ReadMeasurement')).toBeVisible();
 fireEvent.change(screen.getByLabelText('Measurement timeout (s)'),{target:{value:'15'}});
 expect(updates.at(-1).spec.branches[0].stages[5].timeout_s).toBe(15);
});


it('adds editable MoveTo transit waypoints without changing release/measurement order',()=>{
 const spec=createWeighTransferSpec(),stages=spec.branches[0].stages;
 for(const [target,before] of [['scale_front','scale_carry'],['base_transit','carry']]){
  stages.splice(stages.findIndex(s=>s.target===before),0,{id:target,name:target,target,solver:'seeded_ompl',offset_m:[-.15,0,0]});
 }
 expect(supportsMtcExecution(spec)).toBe(true);
 expect(transferGraph(spec).nodes[0].children.nodes[0]).toMatchObject({type:'MoveTo',params:{offset_m:[-.15,0,0]}});
 const updates=[];
 render(<LocaleProvider><MtcInspector node={{id:'transfer',params:{mtc:spec,operation:'run'}}} editor={{selectedId:'scale_front',select:()=>{}}} onEdit={change=>{updates.push(change);return true;}}/></LocaleProvider>);
 fireEvent.change(screen.getByLabelText('Waypoint X offset (mm)'),{target:{value:'-180'}});
 expect(updates.at(-1).spec.branches[0].stages[0].offset_m).toEqual([-.18,0,0]);
 const moved=structuredClone(spec);moved.branches[0].stages.push(moved.branches[0].stages.shift());
 expect(supportsMtcExecution(moved)).toBe(false);
});


it('offers HOME transit as a MoveTo goal without an XYZ offset',()=>{
 const spec=createWeighTransferSpec(),stages=spec.branches[0].stages;
 const added=editTransfer(spec,[spec.branches[0].id],{type:'add',stageType:'MoveTo',id:'new-motion'});
 expect(isMtcDraft(added)).toBe(true);
 stages.splice(stages.findIndex(s=>s.target==='carry'),0,{id:'home-transit',name:'HOME 통과',target:'home_transit',solver:'ompl'});
 expect(isMtcDraft(spec)).toBe(true);expect(supportsMtcExecution(spec)).toBe(true);
 expect(transferGraph(spec).nodes[0].children.nodes.find(s=>s.id==='home-transit')).toMatchObject({type:'MoveTo',params:{target:'home_transit',solver:'ompl'}});
 render(<LocaleProvider><MtcInspector node={{id:'transfer',params:{mtc:spec,operation:'run'}}} editor={{selectedId:'home-transit',select:()=>{}}} onEdit={()=>true}/></LocaleProvider>);
 expect(screen.getByDisplayValue('Pass HOME on the way to the UTM')).toBeVisible();
 expect(screen.queryByLabelText('Waypoint X offset (mm)')).toBeNull();
});


it('edits a Cartesian retreat followed by HOME and carry using existing MoveTo nodes',()=>{
 const spec=createWeighTransferSpec(),stages=spec.branches[0].stages;
 const i=stages.findIndex(s=>s.target==='carry');
 stages.splice(i,0,{id:'scale-exit',name:'뒤로 후퇴',target:'base_transit',solver:'cartesian',offset_m:[-.15,0,0]},
  {id:'home-pass',name:'HOME 통과',target:'home_transit',solver:'ompl'});
 expect(isMtcDraft(spec)).toBe(true);expect(supportsMtcExecution(spec)).toBe(true);
 const updates=[];
 render(<LocaleProvider><MtcInspector node={{id:'transfer',params:{mtc:spec,operation:'run'}}} editor={{selectedId:'scale-exit',select:()=>{}}} onEdit={change=>{updates.push(change);return true;}}/></LocaleProvider>);
 expect(screen.getByDisplayValue('CartesianPath')).toBeVisible();
 fireEvent.change(screen.getByLabelText('Waypoint X offset (mm)'),{target:{value:'-160'}});
 expect(updates.at(-1).spec.branches[0].stages[i]).toMatchObject({target:'base_transit',solver:'cartesian',offset_m:[-.16,0,0]});
 stages.splice(i+2,1);expect(supportsMtcExecution(spec)).toBe(false);
});

it('edits UTM retreat XYZ on the existing node without changing placement or legacy documents',()=>{
 const spec=createWeighTransferSpec(),before=structuredClone(spec),stages=spec.branches[0].stages;
 const retreat=stages.find(s=>s.target==='retreat'),updates=[];
 render(<LocaleProvider><MtcInspector node={{id:'transfer',params:{mtc:spec,operation:'run'}}} editor={{selectedId:retreat.id,select:()=>{}}} onEdit={change=>{updates.push(change);return true;}}/></LocaleProvider>);
 expect(screen.getByLabelText('Retreat X offset (mm)')).toHaveValue(0);
 expect(spec).toEqual(before);expect(updates).toHaveLength(0);
 fireEvent.change(screen.getByLabelText('Retreat X offset (mm)'),{target:{value:'250'}});
 const edited=updates.at(-1).spec;
 expect(edited.branches[0].stages.find(s=>s.target==='retreat').offset_m).toEqual([.25,0,0]);
 expect(supportsMtcExecution(edited)).toBe(true);
 expect(transferGraph(edited).nodes[0].children.nodes.find(s=>s.id===retreat.id).params.offset_m).toEqual([.25,0,0]);
 expect(edited.branches[0].stages.find(s=>s.target==='place')).toEqual(stages.find(s=>s.target==='place'));
});
