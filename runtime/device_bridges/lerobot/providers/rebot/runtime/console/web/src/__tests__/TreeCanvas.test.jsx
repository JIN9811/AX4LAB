import React from 'react';
import {afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import {api} from '../api';
import TreeCanvas from '../components/TreeCanvas';
const updateNodeInternals=vi.hoisted(()=>vi.fn());
afterEach(()=>vi.restoreAllMocks());
// ReactFlow reports DOM measurements through onNodesChange. Keep its boundary
// explicit so an unrelated editor rerender cannot silently erase handle bounds.
vi.mock('@xyflow/react',()=>({
 ReactFlow:({nodes,edges,nodeTypes,onNodesChange,onNodeClick,nodesConnectable,nodesDraggable,children})=><div data-testid="flow" data-editable={nodesConnectable||nodesDraggable}><button onClick={()=>onNodesChange([{id:'root',type:'dimensions',dimensions:{width:208,height:72}}])}>Measure root</button><output data-testid="measurement">{JSON.stringify(nodes[0]?.measured||null)}</output><output data-testid="edges">{JSON.stringify(edges.map(({source,target})=>[source,target]))}</output>{nodes.map(node=><div key={node.id} data-position={JSON.stringify(node.position)} onClick={event=>onNodeClick(event,node)}>{React.createElement(nodeTypes[node.type],{data:node.data,selected:node.selected})}</div>)}{children}</div>,
 useUpdateNodeInternals:()=>updateNodeInternals,Background:()=>null,Handle:({type,position})=><span data-testid={type} data-position={position}/>,Position:{Top:'top',Bottom:'bottom'},Controls:({children})=><div>{children}</div>,ControlButton:({children,...props})=><button {...props}>{children}</button>,Panel:({children})=><div>{children}</div>
}));
const task={id:'task',root:{id:'root',type:'Sequence',label:'User label',params:{},children:[]},layout:{}};
it('retains measured dimensions when node data changes so existing edges keep their handle geometry',()=>{
 const props={task,selected:'root',onSelect:vi.fn(),onEdit:vi.fn(),run:null,errors:[],busy:false};
 const {rerender}=render(<TreeCanvas {...props}/>);
 fireEvent.click(screen.getByRole('button',{name:'Measure root'}));
 rerender(<TreeCanvas {...props} task={{...task,root:{...task.root,label:'Edited label'}}}/>);
 expect(screen.getByTestId('measurement')).toHaveTextContent('{"width":208,"height":72}');
});
it('exposes the complete MoveTo summary when the canvas truncates a long pose name',()=>{
 const move={id:'root',type:'MoveTo',label:'Stored pose',params:{group:'left_arm',state:'A long saved pose name',gripper_mode:'saved'},children:[]};
 render(<TreeCanvas task={{...task,root:move}} selected="root" onSelect={()=>{}} onEdit={()=>{}} run={null} errors={[]} busy={false}/>);
 expect(screen.getByTitle('Apply saved gripper · Left arm · A long saved pose name')).toHaveTextContent('Apply saved gripper · Left arm · A long saved pose name');
});

const transfer={id:'root',type:'MtcTransfer',label:'Transfer specimen from table to UTM',params:{arm:'auto',source:'table',destination:'utm_platen',operation:'plan'},children:[]};
const graph={schema:'rebot.mtc.transfer-graph.v1',stages:[
 {id:'task',name:'Native task',type:'Task',parent:null},
 {id:'start',name:'Fixed robot state',type:'FixedState',parent:'task'},
 {id:'fallback',name:'Ranked candidates',type:'Fallbacks',parent:'task'},
 {id:'candidate',name:'Candidate template',type:'SerialContainer',parent:'fallback'},
 {id:'approach',name:'Cartesian approach',type:'MoveTo',parent:'candidate',solver:'CartesianPath',phase:'APPROACH'},
 {id:'attach',name:'Attach to hand',type:'ModifyPlanningScene',parent:'candidate'},
 {id:'another',name:'Other candidate',type:'SerialContainer',parent:'fallback'},
]};
const withTransfer={task:{...task,root:transfer},selected:'root',onSelect:()=>{},onEdit:()=>{},run:null,errors:[],busy:false,revision:7};

it('opens the native graph in the usual read-only canvas and lets the operator return to the BT',async()=>{
 vi.spyOn(api,'transferGraph').mockResolvedValue(graph);
 vi.spyOn(api,'transferStatus').mockResolvedValue({available:true,busy:false});
 const onInspectStage=vi.fn();
 render(<TreeCanvas {...withTransfer} onInspectStage={onInspectStage}/>);
 const approach=await screen.findByText('Cartesian approach');
 expect(approach.closest('.bt-node')).toBeVisible();
 expect(screen.getByTestId('flow')).toHaveAttribute('data-editable','false');
 expect(screen.getByTestId('edges')).toHaveTextContent(JSON.stringify([
  ['mtc:task','mtc:start'],['mtc:start','mtc:fallback'],
  ['mtc:fallback','mtc:candidate'],['mtc:candidate','mtc:approach'],['mtc:approach','mtc:attach'],
  ['mtc:fallback','mtc:another'],
 ]));
 expect(screen.getByText('MoveTo · CartesianPath')).toBeVisible();
 expect(screen.getByRole('button',{name:'Zoom in'})).toBeEnabled();
 fireEvent.click(approach);
 expect(onInspectStage).toHaveBeenLastCalledWith(expect.objectContaining({name:'Cartesian approach',solver:'CartesianPath'}));
 fireEvent.click(screen.getByRole('button',{name:'Task tree'}));
 expect(screen.getByText('Transfer specimen from table to UTM')).toBeVisible();
 expect(screen.getByTestId('flow')).toHaveAttribute('data-editable','true');
 fireEvent.click(screen.getByRole('button',{name:'MTC transfer stages'}));
 expect(await screen.findByText('Attach to hand')).toBeVisible();
});

it('uses stage solution metadata only for the saved revision and matching transfer route',async()=>{
 vi.spyOn(api,'transferGraph').mockResolvedValue(graph);
 const solved={...graph,arm:'right',candidate:9,stages:graph.stages.filter(stage=>stage.id!=='another').map(stage=>stage.id==='candidate'?{...stage,name:'Candidate 9',solved:true}:stage.id==='approach'?{...stage,solved:true,waypoints:42,duration_s:2.5}:stage)};
 vi.spyOn(api,'transferStatus').mockResolvedValue({available:true,busy:false,job_id:'job-1',project_id:'task',revision:7,source:'table',destination:'utm_platen',side:'auto',assigned_side:'right',operation:'plan',phase:'DONE',mtc_graph:solved});
 const onInspectStage=vi.fn();
 const {rerender}=render(<TreeCanvas {...withTransfer} onInspectStage={onInspectStage}/>);
 expect(await screen.findByText('Candidate 9')).toBeVisible();
 const approach=screen.getByText('Cartesian approach');
 expect(approach.closest('.bt-node')).toHaveTextContent('Planned');
 expect(approach.closest('.bt-node').querySelector('[data-testid="source"]')).toHaveAttribute('data-position','left');
 expect(approach.closest('.bt-node').querySelector('[data-testid="target"]')).toHaveAttribute('data-position','top');
 fireEvent.click(approach);
 expect(onInspectStage).toHaveBeenLastCalledWith(expect.objectContaining({waypoints:42,duration_s:2.5}));
 rerender(<TreeCanvas {...withTransfer} dirty onInspectStage={onInspectStage}/>);
 expect(screen.queryByText('Candidate 9')).toBeNull();
 expect(screen.getByText('Candidate template')).toBeVisible();
 expect(screen.getByText('The latest plan does not match this task.')).toBeVisible();
 expect(onInspectStage).toHaveBeenLastCalledWith(expect.not.objectContaining({waypoints:42}));
 rerender(<TreeCanvas {...withTransfer} revision={8} onInspectStage={onInspectStage}/>);
 expect(screen.queryByText('Candidate 9')).toBeNull();
 const changed={...withTransfer.task,root:{...transfer,params:{...transfer.params,destination:'scale_pan'}}};
 rerender(<TreeCanvas {...withTransfer} task={changed} onInspectStage={onInspectStage}/>);
 expect(screen.queryByText('Candidate 9')).toBeNull();
});

it('only marks a stage running when the matching transfer node is active',async()=>{
 const solved={...graph,stages:graph.stages.map(stage=>stage.id==='approach'?{...stage,solved:true}:stage)};
 vi.spyOn(api,'transferGraph').mockResolvedValue(graph);
 vi.spyOn(api,'transferStatus').mockResolvedValue({available:true,busy:true,job_id:'job-1',project_id:'task',revision:7,source:'table',destination:'utm_platen',side:'auto',operation:'plan',phase:'APPROACH',mtc_graph:solved});
 const activeRun={task_id:'task',revision:7,mode:'planning',status:'RUNNING',node_states:{root:'RUNNING'}};
 const {rerender}=render(<TreeCanvas {...withTransfer} activeRun={activeRun}/>);
 await screen.findByText('Running');
 expect(screen.getByText('Cartesian approach').closest('.bt-node')).toHaveClass('status-running');
 rerender(<TreeCanvas {...withTransfer} activeRun={{...activeRun,node_states:{other:'RUNNING'}}}/>);
 expect(screen.getByText('Cartesian approach').closest('.bt-node')).toHaveClass('status-planned');
 expect(screen.queryByText('Running')).toBeNull();
});

it('shows an incomplete printer preview with the required observation and hides another run on the same revision',async()=>{
 const definition=vi.spyOn(api,'transferGraph').mockResolvedValue(graph);
 vi.spyOn(api,'transferStatus').mockResolvedValue({
  available:true,busy:false,job_id:'printer-1',run_id:'run-1',node_id:'root',project_id:'task',revision:7,
  source:'printer_right',destination:'held_home',side:'right',operation:'plan',phase:'PLANNED',
  plan_complete:false,message:'Fresh D405 observation required',
 });
 const printer={...transfer,type:'MtcPrinterPick',params:{arm:'right',printer:'printer_right',operation:'plan'}};
 const props={...withTransfer,task:{...task,root:printer},run:{id:'run-1',task_id:'task',revision:7,mode:'planning',status:'SUCCEEDED'}};
 const {rerender}=render(<TreeCanvas {...props}/>);
 expect(await screen.findByText('Fresh D405 observation required')).toBeVisible();
 expect(screen.getByText('Exterior observation path only')).toBeVisible();
 expect(screen.getByRole('region',{name:'MTC printer pick stages'})).toBeVisible();
 expect(definition).not.toHaveBeenCalled();
 rerender(<TreeCanvas {...props} activeRun={{...props.run,id:'run-2',status:'RUNNING',node_states:{root:'RUNNING'}}}/>);
 expect(screen.queryByText('Fresh D405 observation required')).toBeNull();
});

it('shows solved printer stages from the matching saved run without a transfer template',async()=>{
 const definition=vi.spyOn(api,'transferGraph').mockResolvedValue(graph);
 const solved={...graph,arm:'right',candidate:9,stages:graph.stages.map(stage=>stage.id==='approach'?{...stage,solved:true,waypoints:35}:stage)};
 vi.spyOn(api,'transferStatus').mockResolvedValue({
  available:true,busy:false,job_id:'printer-1',run_id:'run-1',node_id:'root',project_id:'task',revision:7,
  source:'printer_right',destination:'held_home',side:'right',operation:'plan',phase:'PLANNED',plan_complete:true,mtc_graph:solved,
 });
 const printer={...transfer,type:'MtcPrinterPick',params:{arm:'right',printer:'printer_right',operation:'plan'}};
 const onInspectStage=vi.fn();
 render(<TreeCanvas {...withTransfer} task={{...task,root:printer}} onInspectStage={onInspectStage}/>);
 const approach=await screen.findByText('Cartesian approach');
 expect(approach.closest('.bt-node')).toHaveTextContent('Planned');
 expect(screen.queryByRole('button',{name:'Edit stages'})).toBeNull();
 fireEvent.click(approach);
 expect(onInspectStage).toHaveBeenLastCalledWith(expect.objectContaining({waypoints:35}));
 expect(definition).not.toHaveBeenCalled();
});

it('refreshes handle geometry when wrapping a root or changing a leaf to a parent type',()=>{
 const props={task,selected:'root',onSelect:vi.fn(),onEdit:vi.fn(),run:null,errors:[],busy:false};
 const {rerender}=render(<TreeCanvas {...props}/>);updateNodeInternals.mockClear();
 rerender(<TreeCanvas {...props} task={{...task,root:{id:'wrapper',type:'Repeat',label:'Repeat',params:{mode:'count',count:1},children:[task.root]}}}/>);
 expect(updateNodeInternals).toHaveBeenCalledWith('root');updateNodeInternals.mockClear();
 rerender(<TreeCanvas {...props} task={{...task,root:{...task.root,type:'Wait',params:{seconds:1}}}}/>);updateNodeInternals.mockClear();
 rerender(<TreeCanvas {...props}/>);expect(updateNodeInternals).toHaveBeenCalledWith('root');
});

it('keeps unchosen authored branches visible and prevents another transfer leaf from marking them solved',async()=>{
 const editable={strategy:'alternatives',branches:[
  {id:'candidate',name:'Primary sequence',stages:[{id:'approach',name:'My approach',target:'grasp',solver:'cartesian'}]},
  {id:'spare',name:'Spare sequence',stages:[{id:'raise',name:'Extra lift',target:'lift',solver:'ompl'}]},
 ]};
 const native={...graph,editable,stages:graph.stages.map(stage=>stage.id==='fallback'?{...stage,id:'fallbacks'}:stage.parent==='fallback'?{...stage,parent:'fallbacks'}:stage)};
 const solution={...native,stages:native.stages.filter(stage=>stage.id!=='another').map(stage=>stage.id==='approach'?{...stage,solved:true,waypoints:12}:stage)};
 vi.spyOn(api,'transferGraph').mockResolvedValue(native);
 vi.spyOn(api,'transferStatus').mockResolvedValue({available:true,busy:false,job_id:'job-1',project_id:'task',revision:7,source:'table',destination:'utm_platen',side:'auto',operation:'plan',node_id:'root',mtc_graph:solution});
 const {rerender}=render(<TreeCanvas {...withTransfer}/>);
 expect(await screen.findByText('Spare sequence')).toBeVisible();
 expect(screen.getByText('My approach').closest('.bt-node')).toHaveClass('status-planned');
 expect(screen.getByText('Extra lift').closest('.bt-node')).toHaveClass('status-configured');
 expect(screen.getByText('Alternatives')).toBeVisible();
 expect(screen.getByTestId('edges')).toHaveTextContent('["mtc:fallbacks","mtc:spare"]');
 rerender(<TreeCanvas {...withTransfer} selected="other" task={{...task,root:{...transfer,id:'other'}}}/>);
 expect(screen.getByText('My approach').closest('.bt-node')).toHaveClass('status-configured');
});

it('renders authored stages immediately even while the default graph request is unavailable',()=>{
 vi.spyOn(api,'transferGraph').mockRejectedValue(new Error('Offline'));
 vi.spyOn(api,'transferStatus').mockResolvedValue({available:false});
 const authored={...transfer,params:{...transfer.params,mtc:{strategy:'fallbacks',branches:[
  {id:'authored',name:'Operator branch',stages:[{id:'custom',name:'Release object',action:'detach'}]},
 ]}}};
 render(<TreeCanvas {...withTransfer} task={{...task,root:authored}} dirty/>);
 expect(screen.getByText('Release object')).toBeVisible();
 expect(screen.getByText('ModifyPlanningScene')).toBeVisible();
});
