import {expect,it} from 'vitest';
import {fireEvent,render,screen} from '@testing-library/react';
import {createWeighTransferSpec,isMtcDraft,supportsMtcExecution} from '../mtcSpec';
import {editTransfer,transferGraph,transferAddProblem} from '../transferEditor';
import {nodeLibrary} from '../nodeLibrary';
import {authoredMtcGraph} from '../mtcGraph';
import MtcInspector from '../components/MtcInspector';
import {LocaleProvider} from '../i18n';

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
