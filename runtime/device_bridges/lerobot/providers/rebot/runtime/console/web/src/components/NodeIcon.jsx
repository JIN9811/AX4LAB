import {Workflow,Network,GitBranch,Repeat2,RotateCcw,ArrowRight,Move,Link2,Grab,Clock3,Route,Cpu,ScanSearch,Target,Merge,Box,PackageCheck,Scale} from 'lucide-react';
const icons={MoveUntilContact:Target,ForceControlledMove:Move,CallTask:Workflow,Sequence:Network,Fallback:GitBranch,Repeat:Repeat2,Retry:RotateCcw,MoveTo:ArrowRight,Gripper:Grab,Wait:Clock3,ReplayTrajectory:Route,
 VLA:Cpu,GraspModel:Cpu,GraspDetect:ScanSearch,GraspCandidate:Target,MtcMerge:Merge,MtcTransfer:Route,MtcPrinterPick:PackageCheck,MtcTask:Route,
 Task:Route,Fallbacks:GitBranch,SerialContainer:Network,FixedState:Target,CurrentState:Target,GeneratePose:Target,GenerateGraspPose:Grab,GeneratePlacePose:Target,ComputeIK:Cpu,Alternatives:GitBranch,Merger:Merge,MoveRelative:Move,Connect:Link2,ModifyPlanningScene:Box,ReadMeasurement:Scale};
export default function NodeIcon({type,size=19,...props}) {const Icon=icons[type]||Network;return <Icon size={size} strokeWidth={1.7} {...props}/>;}
