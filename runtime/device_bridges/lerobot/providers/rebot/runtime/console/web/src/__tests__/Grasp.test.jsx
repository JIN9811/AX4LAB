import {useState} from 'react';
import {render, screen, fireEvent} from '@testing-library/react';
import {beforeEach, expect, it} from 'vitest';
import Inspector from '../components/Inspector';
import {LocaleProvider} from '../i18n';
import {createNode, editTree, nodeSummary} from '../model';

function Editor({type}) {
 const [task, setTask] = useState(() => ({id:'test', name:'Test', description:'', root:createNode(type), layout:{}}));
 return <LocaleProvider>
  <Inspector task={task} node={task.root} states={{available:true,states:['L','R']}} onEdit={edit=>setTask(previous=>editTree(previous,edit))}/>
  <output>{nodeSummary(task.root, 'en')}</output>
 </LocaleProvider>;
}

beforeEach(()=>localStorage.clear());

it('edits the model lifecycle operation', ()=>{
 render(<Editor type="GraspModel"/>);
 const operation = screen.getByRole('combobox', {name:'Model operation'});
 expect(operation).toHaveValue('load');
 fireEvent.change(operation, {target:{value:'unload'}});
 expect(screen.getByRole('status')).toHaveTextContent('Unload model');
});

it('selects the detection wrist', ()=>{
 render(<Editor type="GraspDetect"/>);
 const arm = screen.getByRole('combobox', {name:'Arm'});
 expect(arm.options).toHaveLength(2);
 fireEvent.change(arm, {target:{value:'right_arm'}});
 expect(screen.getByRole('status')).toHaveTextContent('Right arm');
});

it('defaults to planning, exposes execution explicitly and edits motion scaling', ()=>{
 render(<Editor type="GraspCandidate"/>);
 const mode = screen.getByRole('combobox', {name:'Operation'});
 const arm = screen.getByRole('combobox', {name:'Arm'});
 expect(mode).toHaveValue('plan');
 expect(arm.options).toHaveLength(2);
 expect(screen.getByRole('status')).toHaveTextContent('Plan only');
 fireEvent.change(arm, {target:{value:'right_arm'}});
 fireEvent.change(mode, {target:{value:'execute'}});
 expect(screen.getByRole('status')).toHaveTextContent('Plan and move arm · Right arm');
 const strategy = screen.getByRole('combobox', {name:'MTC candidate strategy'});
 expect(strategy).toHaveValue('selected');
 fireEvent.change(strategy, {target:{value:'fallbacks'}});
 expect(strategy).toHaveAccessibleDescription(/first feasible/);
 fireEvent.change(strategy, {target:{value:'alternatives'}});
 expect(strategy).toHaveAccessibleDescription(/Compares feasible paths/);
 for(const field of ['Velocity scale', 'Acceleration scale']) {
  const scale = screen.getByRole('spinbutton', {name:field});
  expect(scale).toHaveValue(.1);
  fireEvent.change(scale, {target:{value:'.25'}});
  expect(scale).toHaveValue(.25);
 }
});

it('selects both stored goals and exposes Merger as plan-only', ()=>{
 render(<Editor type="MtcMerge"/>);
 fireEvent.change(screen.getByLabelText('Left arm target'), {target:{value:'L'}});
 fireEvent.change(screen.getByLabelText('Right arm target'), {target:{value:'R'}});
 expect(screen.getByRole('status')).toHaveTextContent('Plan only · L + R');
 expect(screen.queryByRole('option', {name:'Plan and execute'})).not.toBeInTheDocument();
});

it('edits a specimen transfer with a plan default and automatic assignment only on table routes', ()=>{
 render(<Editor type="MtcTransfer"/>);
 const source=screen.getByRole('combobox',{name:'Source'});
 const destination=screen.getByRole('combobox',{name:'Destination'});
 const arm=screen.getByRole('combobox',{name:'Arm'});
 const operation=screen.getByRole('combobox',{name:'Operation'});
 expect([...source.options].map(option=>option.value)).toEqual(['table','utm_platen','scale_pan','printer_left','printer_right']);
 expect(source).toHaveValue('table');
 expect(destination).toHaveValue('utm_platen');
 expect(arm).toHaveValue('auto');
 expect(operation).toHaveValue('plan');
 expect(screen.getByRole('status')).toHaveTextContent('Table → UTM platen · Plan only · Automatic assignment');
 fireEvent.change(source,{target:{value:'utm_platen'}});
 expect(destination).toBeInvalid();
 fireEvent.change(source,{target:{value:'printer_right'}});
 expect(arm).toBeInvalid();
 expect(screen.getByRole('option',{name:'Automatic assignment'})).toBeDisabled();
 fireEvent.change(arm,{target:{value:'right'}});
 expect(arm).toBeValid();
 fireEvent.change(operation,{target:{value:'run'}});
 expect(screen.getByRole('status')).toHaveTextContent('Right printer bed → UTM platen · Plan and transfer · Right arm');
});

it('edits a printer pick with left and right beds, all three arm choices, and a fixed held-home outcome', ()=>{
 render(<Editor type="MtcPrinterPick"/>);
 const printer=screen.getByRole('combobox',{name:'Printer'});
 const backend=screen.getByRole('combobox',{name:'Perception backend'});
 expect(backend).toHaveValue('graspnet');
 expect([...backend.options].map(option=>option.text)).toEqual(['GraspNet','YOLO + FoundationPose']);
 const arm=screen.getByRole('combobox',{name:'Arm'});
 const operation=screen.getByRole('combobox',{name:'Operation'});
 expect(printer).toHaveValue('printer_right');
 expect(arm).toHaveValue('right');
 expect(operation).toHaveValue('plan');
 expect([...printer.options].map(option=>option.value)).toEqual(['printer_left','printer_right']);
 expect(screen.getByRole('option',{name:'Automatic assignment'})).toBeEnabled();
 expect(screen.queryByRole('combobox',{name:'Destination'})).toBeNull();
 fireEvent.change(printer,{target:{value:'printer_left'}});
 fireEvent.change(backend,{target:{value:'yolo_foundationpose'}});
 fireEvent.change(arm,{target:{value:'auto'}});
 fireEvent.change(operation,{target:{value:'run'}});
 expect(screen.getByRole('status')).toHaveTextContent('Left printer bed → Home with specimen · Plan and pick · Automatic assignment · YOLO + FoundationPose');
});
