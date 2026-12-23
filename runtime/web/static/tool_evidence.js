/* Read-only facts from the selected run. No event payloads or model arguments are rendered. */
(function (scope) {
  "use strict";
  const run = /^[A-Za-z0-9][A-Za-z0-9._-]{0,191}$/;
  const key = /^[a-zA-Z0-9_.-]{1,80}$/;
  const esc = s => String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const number = n => Number.isSafeInteger(n) && n >= 0 ? n : 0;
  const names = {orchestrator:"ORC",design:"Design",specimen:"Specimen",vision:"Vision",manipulation:"Robot",
                 equipment:"Equipment",bo:"BO",guardian:"Guardian",analysis:"Analysis",knowledge:"Knowledge"};

  function slot(state, {owner="",loop=null,active}={}) {
    const id = state?.run_id;
    if (typeof id!=="string" || !run.test(id) || (owner && !key.test(owner))
        || state.mode==="replay" || state.stage==="idle" || scope.AX4LABReplay) return "";
    const isActive=active ?? !["complete","error"].includes(state.stage);
    // The report patches attributes. Only this component owns its polled rows.
    return '<ax-tool-evidence data-live-preserve="tool-evidence" data-run="'+esc(id)+'" data-owner="'+esc(owner)+'" '+
      (Number.isSafeInteger(loop) && loop>=0 ? 'data-loop="'+loop+'" ' : "")+
      (isActive ? 'data-active="1"' : '')+'></ax-tool-evidence>';
  }

  const copy={
    en: {
      cycle:"Selected cycle",run:"Full run",title:"Tool history",empty:"No executions recorded.",
      native:"Native responses",unknown:"Unverified",requests:"Tool requests",status:"Status queries",
      functions:"Confirmed function calls · ",finishes:"Responses ending in tool_calls · ",count:"",separator:" × ",
      missing:"The log does not confirm direct model calls.",partial:"Some records were unavailable. ",
      note:"Counts come from saved events. Check job history for equipment results.",
    },
    ko: {
      cycle:"선택한 회차",run:"전체 런",title:"도구 기록",empty:"확인할 실행 기록이 없습니다.",
      native:"Native 응답",unknown:"미확인",requests:"도구 실행 요청",status:"그중 상태 조회",
      functions:"함수 호출 확인 ",finishes:"모델 응답 종료 사유 tool_calls ",count:"건",separator:" ",
      missing:"이 기록만으로는 모델의 직접 호출 여부를 확인할 수 없습니다.",partial:"일부 기록을 읽지 못했습니다. ",
      note:"저장된 이벤트 기준입니다. 장비 동작 결과는 작업 이력에서 확인하세요.",
    },
  };

  // Preserve the public formatter's original locale. The Live UI selects English.
  function summary(data,{owner="",loop=null,locale="ko-KR"}={}) {
    const t=/^ko(?:-|$)/i.test(locale)?copy.ko:copy.en;
    const count=value=>number(value)+t.count;
    const byOwner=data?.owners || {};
    const row=loop!==null ? data?.cycles?.[String(loop)] :
      owner ? (Object.hasOwn(byOwner,owner)?byOwner[owner]:null) : data;
    const title=loop!==null ? t.cycle : owner ? names[owner]||owner : t.run;
    const badge='<b class="ax-evidence-title">'+esc(title)+" · "+t.title+"</b>";
    if (!row || !number(row.executions)) return badge+'<span class="ax-evidence-meta">'+t.empty+'</span>';
    const native=number(row.native_responses), direct=number(row.functions), replies=number(row.provider_finishes);
    const metrics=[
      [t.native,native ? count(native) : t.unknown],
      [t.requests,count(row.runtime_calls)],
      [t.status,count(row.status_queries)]
    ].map(([label,value])=>'<div><span>'+label+'</span><strong>'+value+'</strong></div>').join("");
    const details=[];
    if (direct) details.push(t.functions+count(direct));
    if (replies) details.push(t.finishes+count(replies));
    if (!native) details.push(t.missing);
    const actions=loop!==null ? [] : Object.entries(byOwner)
      .filter(([k,o])=>(!owner||k===owner) && key.test(k) && number(o?.native_responses))
      .map(([k,o])=>{
        const labels=Object.entries(o.actions||{}).filter(([name])=>key.test(name))
          .map(([name,n])=>esc(name)+" × "+number(n));
        return '<span>'+esc(names[k]||k)+t.separator+count(o.native_responses)+
          (labels.length?" · "+labels.join(", "):"")+'</span>';
      });
    return badge+'<div class="ax-evidence-counts">'+metrics+'</div>'+
      '<div class="ax-evidence-meta">'+details.join(" · ")+'</div>'+
      (actions.length?'<div class="ax-evidence-actions">'+actions.join("")+'</div>':"")+
      '<div class="ax-evidence-meta">'+(data.partial?t.partial:"")+t.note+"</div>";
  }

  function source(request,now=Date.now) {
    const cache=new Map();
    return async function load(id) {
      if (typeof id!=="string" || !run.test(id)) throw new Error("Invalid run");
      const previous=cache.get(id);
      if (previous && (previous.busy || now()-previous.at < 2500)) return previous.value;
      const record={busy:true};
      cache.set(id,record);
      record.value=Promise.resolve().then(()=>request(id)).then(data=>{
        if (data?.schema!=="ax4lab.tool_evidence.v1" || data?.run_id!==id ||
            data.commands_confirmed!==false) throw new Error("Unbound run evidence");
        return data;
      }).finally(()=>{record.busy=false;record.at=now();});
      if (cache.size>8) cache.delete(cache.keys().next().value);
      return record.value;
    };
  }

  const api=Object.freeze({slot,summary,source});
  if(typeof module!=="undefined" && module.exports) module.exports=api;
  scope.AX4LABToolEvidence=api;
  if(!scope.customElements || scope.customElements.get("ax-tool-evidence")) return;
  const load=source(async id=>{
    const signal=typeof AbortSignal.timeout==="function" ? AbortSignal.timeout(12000) : undefined;
    const result=await fetch("/api/runs/"+encodeURIComponent(id)+"/tool-evidence",{cache:"no-store",signal});
    if(!result.ok) throw new Error("Read unavailable");
    return result.json();
  });

  class Evidence extends HTMLElement {
    static get observedAttributes(){return ["data-run","data-owner","data-loop","data-active"];}
    connectedCallback(){this.refresh();}
    disconnectedCallback(){clearTimeout(this.timer);this.ticket=null;}
    attributeChangedCallback(name){
      if (!this.isConnected) return;
      if (name !== "data-active") this.replaceChildren();
      this.refresh();
    }
    async refresh(){
      clearTimeout(this.timer);
      const ticket=this.ticket={}, id=this.dataset.run, owner=this.dataset.owner || "";
      const loop=this.dataset.loop==null?null:Number(this.dataset.loop);
      if (!document.hidden && !scope.AX4LABReplay) {
        try {
          const payload=await load(id);
          if(this.ticket!==ticket || !this.isConnected || id!==this.dataset.run)return;
          const html=summary(payload,{owner,loop,locale:"en-US"});
          if(this.innerHTML!==html)this.innerHTML=html;
        } catch {
          if (this.ticket!==ticket || !this.isConnected) return;
          this.textContent="Tool history is unavailable.";
        }
      }
      if(this.isConnected && this.ticket===ticket && (this.dataset.active==="1" || document.hidden))
        this.timer=setTimeout(()=>this.refresh(),4000);
    }
  }
  scope.customElements.define("ax-tool-evidence",Evidence);
})(globalThis);
