import {expect,it} from 'vitest';
import {createHeldHomeSpec,isMtcDraft,supportsMtcExecution,targetSolvers,HELD_HOME_PROFILE} from '../mtcSpec';
import {editTransfer,transferGraph,transferAddProblem} from '../transferEditor';

it('edits held pickup stages through the common node library',()=>{
 const spec=createHeldHomeSpec();
 expect(isMtcDraft(spec)).toBe(true);
 expect(supportsMtcExecution(spec)).toBe(true);
 const branch=spec.branches[0].id;
 const graph=transferGraph(spec).nodes[0].children;
 expect(graph.nodes.map(n=>n.type)).toEqual(['MoveTo','MoveTo','MoveTo','ModifyPlanningScene','MoveRelative','ModifyPlanningScene','MoveRelative','MoveTo']);
 expect(transferAddProblem(spec,[branch],{kind:'stage',type:'MoveRelative'})).toBe('');
 const added=editTransfer(spec,[branch],{type:'add',stageType:'MoveRelative',id:'another-lift'});
 expect(added.branches[0].stages.at(-1).target).toBe('lift');
 expect(supportsMtcExecution(added)).toBe(false);
 expect(supportsMtcExecution(editTransfer(added,[branch],{type:'remove',id:'another-lift'}))).toBe(true);
});

it('can remove home in the common editor and execute through the printer exit',()=>{
 const spec=createHeldHomeSpec();
 const branch=spec.branches[0].id;
 const direct=editTransfer(spec,[branch],{type:'remove',id:'held-home'});
 expect(supportsMtcExecution(direct)).toBe(true);
 expect(transferGraph(direct).nodes[0].children.nodes.at(-1).id).toBe('held-exit');
 expect(spec.branches[0].stages.at(-1).target).toBe('home');
});

it('exposes the camera observation return as an ordinary editable MoveTo',()=>{
 const spec=createHeldHomeSpec();
 Object.assign(spec.branches[0].stages.at(-1),{target:'observation',name:'관측 자세 복귀'});
 expect(targetSolvers('observation',HELD_HOME_PROFILE)).toEqual(['ompl']);
 expect(isMtcDraft(spec)).toBe(true);
 expect(supportsMtcExecution(spec)).toBe(true);
 expect(transferGraph(spec).nodes[0].children.nodes.at(-1).type).toBe('MoveTo');
});
