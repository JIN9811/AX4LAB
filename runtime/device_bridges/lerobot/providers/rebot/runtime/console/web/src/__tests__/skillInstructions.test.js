import {expect,it} from 'vitest';
import {groupedInstructions,suggestedInstruction} from '../skillInstructions';

const presets=[
 {group:'table_place',instruction:'TABLE PLACE'},
 {group:'axis_pick',instruction:'X PICK',match:{'mtc.table_regrasp.axis':'x'}},
 {group:'axis_pick',instruction:'Z PICK',match:{'mtc.grasp_profile':'weigh_transfer','mtc.table_regrasp':null}},
 {group:'home',instruction:'HOMEPOSE'}
];
const transfer=params=>({node:{type:'MtcTransfer',params}});
it('matches direct Z only on the weighing route and keeps table labels on regrasp',()=>{
 const pick=transfer({source:'printer_left',mtc:{start_from_home:true}});
 const route=transfer({destination:'utm_platen',mtc:{grasp_profile:'weigh_transfer'}});
 expect(suggestedInstruction([pick],presets)).toBeNull();
 expect(groupedInstructions([pick,route],presets)).toEqual({axis_pick:'Z PICK',home:'HOMEPOSE'});
 route.node.params.mtc.table_regrasp={axis:'x'};
 expect(groupedInstructions([pick,route],presets)).toEqual({axis_pick:'X PICK',table_place:'TABLE PLACE',home:'HOMEPOSE'});
 expect(suggestedInstruction([pick,route],presets)).toBe('X PICK');
});
