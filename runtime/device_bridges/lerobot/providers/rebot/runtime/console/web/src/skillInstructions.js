// The collection plan supplies suggestions. The node graph and execution
// parameters are read-only, including when a task matches several presets.
function matches(params, match){
 return Object.entries(match).every(([path,value])=>
  (path.split('.').reduce((obj,prop)=>obj?.[prop],params)??null)===value);
}

export function suggestedInstruction(items,presets){
 const matched=presets.filter(({match})=>match&&Object.keys(match).length&&items.some(({node})=>matches(node.params,match)));
 const texts=new Set(matched.map(row=>row.instruction));
 return texts.size===1?[...texts][0]:null;
}

export function instructionChoices({instruction_presets=[],takes=[]}){
 const labels=new Set(instruction_presets.map(p=>p.instruction));
 for(const take of takes){
  const m=take.metadata;
  if(!take.package||m?.split!=='train')continue;
  if(m.instruction_source==='task'&&m.instruction)labels.add(m.instruction);
  for(const label of take.training_instructions||[])labels.add(label);
 }
 return [...labels];
}

export function groupedInstructions(items,presets){
 const transfers=items.filter(({node})=>node.type==='MtcTransfer').map(({node})=>node.params);
 if(!transfers.some(p=>p.source?.startsWith('printer_')&&p.mtc?.start_from_home))return null;
 const routes=transfers.filter(p=>p.destination==='utm_platen'&&p.mtc?.grasp_profile==='weigh_transfer');
 const axes=new Set(routes.map(p=>p.mtc.table_regrasp?.axis??'z'));
 if(axes.size!==1)return null;
 const rows=presets.filter(p=>p.group&&!(axes.has('z')&&p.group==='table_place')&&matches(routes[0],p.match??{}));
 const labels=Object.fromEntries(rows.map(p=>[p.group,p.instruction]));
 return labels.axis_pick?labels:null;
}
