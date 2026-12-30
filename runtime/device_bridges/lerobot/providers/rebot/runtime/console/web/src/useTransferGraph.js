import {useEffect,useMemo,useState} from 'react';
import {keepSnapshot} from './pollSnapshot';
import {api} from './api';
import {authoredMtcGraph,layoutMtcGraph,matchesTransfer,transferProgress,workerPhase} from './mtcGraph';
import {isMtcDraft,isMtcSpec} from './mtcSpec';

export default function useTransferGraph({transfer,liveTransfer,taskId,revision,dirty,run,selectedRun,includeDefinition=false}) {
 const watch = liveTransfer??transfer;
 const visible = !!watch;
 const printerPick = transfer?.type === 'MtcPrinterPick';
 const useDefinition = includeDefinition || (!!transfer && !printerPick) || (!!liveTransfer&&!liveTransfer.params.mtc);
 const active = visible && !dirty && run?.task_id === taskId && run.revision === revision
   && run.mode === 'planning' && run.status === 'RUNNING' && run.node_states?.[watch.id] === 'RUNNING';
 const [definition,setDefinition] = useState(null);
 const [status,setStatus] = useState(undefined);

 useEffect(()=>{
  if (!useDefinition) return;
  const controller = new AbortController();
  api.transferGraph(AbortSignal.any([controller.signal,AbortSignal.timeout(10000)])).then(graph=>{
   if (controller.signal.aborted) return;
   setDefinition(graph);
  }).catch(()=>{
   if (!controller.signal.aborted) setDefinition(previous=>previous??false);
  });
  return ()=>controller.abort();
 },[useDefinition]);

 useEffect(()=>{
  if (!visible) {
   setStatus(undefined);
   return;
  }
  const controller = new AbortController();
  let timer;
  const poll = async()=>{
   try {
    const result = await api.transferStatus(AbortSignal.any([controller.signal,AbortSignal.timeout(2000)]));
    if (controller.signal.aborted) return;
    // Preserve stable graphs, but let a solved graph replace an early preview.
    setStatus(previous=>{
     const next=previous?.job_id===result?.job_id&&previous?.mtc_graph&&result?.mtc_graph
      ?{...result,mtc_graph:keepSnapshot(result.mtc_graph)(previous.mtc_graph)}:result;
     return keepSnapshot(next)(previous);
    });
   } catch {
    if (controller.signal.aborted) return;
    setStatus(null);
   }
   timer = setTimeout(poll,active ? 300 : 2000);
  };
  poll();
  return ()=>{controller.abort();clearTimeout(timer);};
 },[active,visible,watch?.id,run?.id]);

 const params = printerPick ? {...transfer.params,source:transfer.params.printer,destination:'held_home'} : transfer?.params;
 const matchingRun = [run,selectedRun].find(item=>item?.task_id===taskId && item.revision===revision);
 const matches = !!transfer && !dirty && matchesTransfer(status,taskId,revision,params,transfer.id)
  && (!matchingRun?.id || !status.run_id || matchingRun.id===status.run_id)
  && (!printerPick || (status.node_id===transfer.id && (!matchingRun || status.run_id===matchingRun.id)));
 const live = active && status?.available && status.busy && (!status.run_id||status.run_id===run.id);
 const current = live && liveTransfer && matchesTransfer(status,taskId,revision,liveTransfer.params,liveTransfer.id);
 const solution = matches && status.available ? status.mtc_graph : null;
 const solvedLayout = useMemo(()=>layoutMtcGraph(solution),[solution]);
 const defaultMtc = useDefinition && isMtcSpec(definition?.editable)?definition.editable:null;
 const progress = useMemo(()=>current?transferProgress(liveTransfer,defaultMtc,status):null,
  [current,liveTransfer,defaultMtc,status?.phase,status?.mtc_graph]);
 const mtc = transfer?.params.mtc??defaultMtc;
 const layout = useMemo(()=>printerPick?solvedLayout:
  layoutMtcGraph(authoredMtcGraph(mtc,definition,solvedLayout?solution:null))??solvedLayout??layoutMtcGraph(definition),
  [printerPick,mtc,definition,solvedLayout,solution]);
 return {
  layout,
  defaultMtc,
  editable:useDefinition&&isMtcDraft(mtc),
  graphUnavailable:useDefinition&&definition!==null&&!layout,
  statusUnavailable:status!==undefined&&status?.available!==true,
  stale:!!status?.mtc_graph && !matches,
  solution:solvedLayout ? solution : null,
  progress,
  phase:live && matches && watch.id===transfer.id ? workerPhase(status.phase) : null,
  printerStatus:printerPick && matches && status.available ? status : null,
 };
}
