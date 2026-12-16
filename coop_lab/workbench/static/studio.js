/* Offline strategy workbench. Drafts only live in this tab. */
(() => {
  const scenes = {
    selector:["分歧优先","在 16 份程序的输出中选一个输入核验。先看这次选点会不会换对稿，再用 311 道题和四种基线对照。"],
    shop:["优先传最短工期","从旧工单中选出值得分享的排法。模拟接收者用它安排新工单，比较全厂完工时间。"],
    rts:["优先传获胜记录","从赛后记录中挑选经验，观察接收者在另一张地图上的打法。使用 8 个历史现场的真实胜负，接收决策由规则模拟。"],
    cli:["优先传条件匹配的有效优化","从已知试验中挑选优化证据，检查接收者能否保留命令行输出并节约启动时间。调试使用合成耗时。"]
  };
  let scene="selector", kind="python", seq=0, saved=false, poll=0, cases=[], checked="", active=false;
  const drafts=new Map();
  let slot=null, challenge=null, casesReady;
  const ids=["strategy-name","strategy-source","studio-note","studio-parent","studio-hypothesis","studio-case","studio-mask"];
  const draftKey=()=>scene+":"+kind;
  const choice=(id,items,empty,defaultId)=>{
    const v=defaultId??$(id).value;
    $(id).innerHTML=(empty?'<option value="">'+esc(empty)+'</option>':'')+opts(items,v);
  };
  const title=v=>v.strategy.name+" · "+v.id.slice(-6);
  const versions=domain=>[...state.versions].reverse().filter(v=>v.domain===domain);
  const selected=id=>state.versions.find(v=>v.id===id);
  const finished=()=>state.jobs.filter(j=>j.execution_status==="succeeded"&&["study","selector"].includes(j.spec.scenario));
  const jobLabel=j=>({id:j.id,name:domains[j.spec.domain]+" · "+j.spec.sender.name+" · "+(j.spec.live?"模型":"离线")+" · "+j.id.slice(-6)});
  const body=()=>({domain:scene,kind,source:$("strategy-source").value,name:$("strategy-name").value.trim(),
    parent:$("studio-parent").value||null,note:$("studio-note").value,hypothesis:$("studio-hypothesis").value||null,
    challenge,...(scene==="selector"?{key:$("studio-case").value,slot}:{sample:+$("studio-case").value,mask:$("studio-mask").value})});
  const previewSignature=()=>JSON.stringify([scene,kind,$("strategy-source").value,$("studio-case").value,slot,$("studio-mask").value]);
  const showChange=n=>(n>0?"+":"")+Number(n.toFixed(3));
  const fmt=(d,score)=>d==="shop"?"工期 "+(-score):d==="cli"?(score?"优化有效":"未达标"):(score?"独胜":"未独胜");
  const masks={full:"完整证据",no_result:"隐藏结果",no_condition:"隐藏条件"};
  function explain(message){
    const text=String(message);
    const tips=[
      [/KeyError|TypeError|AttributeError/,"检查字段名和空值。读取可隐藏的结果可写成 item.get(\"result\") or {}。"],
      [/IndexError/,"访问了不存在的位置。请先用 len 检查列表长度。"],
      [/unavailable evidence/,"只能返回本次输入里实际出现的证据 ID。"],
      [/Invalid Python/,"请检查提示行附近的缩进、括号和拼写。"],
      [/Unsupported|Only |Exactly one|Expected def/,"请参照示例的函数签名，只使用受支持的 Python 语法。"],
      [/mapping|Return exactly/,"请返回只含 instruction 和 evidence_ids 的字典。"]
    ];
    const tip=tips.find(([pattern])=>pattern.test(text));
    return tip?tip[1]+"（"+text+"）":text;
  }

  function enableSave(ok){
    $("store-version").disabled=$("run-version").disabled=!ok;
    $("run-version").textContent=scene==="selector"?"保存并跑 311 题 →":"保存并配置对照 →";
    $("save-tip").textContent=ok?(scene==="selector"?"用同一批封存结果离线评测，费用 ¥0。":"保存后可调整案例数量与重复次数，默认离线。"):"调试通过后即可保存。";
  }
  function clear(){
    seq++;
    checked="";
    enableSave(false);
    $("preview-summary").className="";
    $("preview-summary").textContent="内容已变更。重新调试，查看这一版的实际输出。";
    $("studio-trace").replaceChildren();
    $("raw-preview").hidden=true;
    $("raw-preview").open=false;
    $("preview-output").textContent="";
  }
  function example(){
    const isPrompt=kind==="prompt";
    $("strategy-name").value=isPrompt?"补充经验的适用条件":scenes[scene][0];
    $("strategy-source").value=scene==="selector"?state.selector_example:isPrompt?
      "优先分享和接收者当前情景最接近的经验，说明动作、实际结果和适用条件。未观察到的信息请明确标注。":state.studio_examples[scene];
    $("studio-parent").value=$("studio-note").value=$("studio-hypothesis").value="";
    $("studio-mask").value="full";
  }
  function origin(){
    const bar=$("studio-origin");
    bar.hidden=!challenge;
    bar.innerHTML=challenge?`<a href="#challenges/${esc(challenge)}">← 返回挑战 #${esc(challenge)}</a>
      <span>当前草稿 · 保存时记录挑战来源</span><button class="quiet-button" type="button">解除关联</button>`:"";
    if(challenge)bar.querySelector("button").onclick=()=>{challenge=null;origin();};
    const line=$("studio-slot");
    line.hidden=slot===null;
    line.innerHTML=slot===null?"":`<a href="#counterexamples/${esc($("studio-case").value)}/${slot+1}">反例库 · 划分 ${slot+1} ↗</a>
      <button class="quiet-button" type="button">改用默认划分</button>`;
    if(slot!==null)line.querySelector("button").onclick=()=>{slot=null;origin();preview();};
  }
  function edit(domain,type,record,key,entry){
    if(active)drafts.set(draftKey(),{saved,slot,challenge,fields:Object.fromEntries(ids.map(id=>[id,$(id).value]))});
    slot=challenge=null;
    active=true;
    scene=domain;
    const code=scene==="selector";
    kind=code?"python":type;
    const prompt=kind==="prompt";
    document.querySelectorAll("[data-scene]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.scene===scene)));
    $("studio-goal").textContent=scenes[scene][1];
    $("strategy-kind").value=kind;
    $("strategy-kind").disabled=code;
    $("mask-field").hidden=code;
    $("strategy-file").accept=code?".py":".py,.txt,.md";
    $("editor-title").textContent=prompt?"交给摘要模型的提示词":code?"选点函数 · select_test(inputs)":"经验整理函数 · organize(packet)";
    $("studio-contract").textContent=code?
      "每条输入有 id、size（字节）、disagreement（输出不一致的程序对数）和 visible（输出分组）。函数返回一个整数 id。选择后才揭晓核验与留出结果。":
      prompt?"提示词指导摘要模型组织可见证据。离线规则只检查交付流程，不能判断提示词效果。":
      "packet 中有 target、own、memory、actions、default、task 和 evidence。每条证据有 id、action、condition 和 result。后两项可能为空。返回 instruction 和 evidence_ids，宿主决定实际交付内容。";
    choice("studio-case",code?cases:Array.from({length:scene==="rts"?8:6},(_,i)=>({id:String(i),name:domains[scene]+" · 样例 "+(i+1)})),null,code?"6.13":"0");
    library();
    example();
    saved=true;
    if(!record&&drafts.has(draftKey())){
      const draft=drafts.get(draftKey());
      slot=draft.slot;
      challenge=draft.challenge;
      saved=draft.saved;
      for(const [id,v] of Object.entries(draft.fields))$(id).value=v;
    }
    if(record){
      challenge=record.receipt?.challenge||null;
      slot=record.receipt?.slot??null;
      $("strategy-source").value=record.strategy.source;
      $("strategy-name").value=(record.strategy.name+" · 副本").slice(0,80);
      $("studio-parent").value=record.id||"";
      $("studio-hypothesis").value=record.hypothesis||"";
      if(record.receipt?.key)key=record.receipt.key;
      if(record.receipt?.mask)$("studio-mask").value=record.receipt.mask;
      if(record.receipt?.sample!=null)$("studio-case").value=String(record.receipt.sample);
    }
    if(entry){
      challenge=entry.id;
      slot=entry.slot??null;
      if(!code){
        $("studio-case").value=String(entry.sample);
        $("studio-mask").value=entry.mask;
      }
    }else if(key&&!record)slot=challenge=null;
    if(code&&cases.some(item=>item.id===key))$("studio-case").value=key;
    origin();
    $("studio-metadata").open=Boolean(record?.id);
    clear();
    preview();
  }

  function trace(d){
    const t=$("studio-trace");
    if(d.domain==="selector"){selectionUI.preview(t,d.result);return;}
    const messages=d.checks.map(r=>`<span class="tag ${r.passed?"":"warn"}">${masks[r.mask]} ${r.passed?"✓":"×"}</span>`).join(" ");
    const errors=d.checks.filter(r=>!r.passed).map(r=>`<p class="error">${masks[r.mask]} · ${esc(explain(r.error))}</p>`).join("");
    t.innerHTML=`<div class="st-checks">${messages}</div>${errors}`;
    if(d.runs){
      const {plugin:p,free:f}=d.runs, effect=p.score-f.score;
      const words=kind==="prompt"?"提示词仅检查传递，离线规则不解读文字。":
        !p.preference.evidence_ids.length?"未指定记录，模拟发送者按默认规则挑选。":
        p.influence.selected?.some(id=>p.preference.evidence_ids.includes(id))?"发出的记录在你推荐的范围内。":"推荐的记录没有交付。";
      const delta=!effect?"本例持平":scene==="shop"?(effect>0?"提前 ":"延后 ")+Math.abs(effect)+" 个时间单位":
        fmt(d.domain,f.score)+" → "+fmt(d.domain,p.score);
      const status=!p.delivery?"消息未送达":p.influence.adopted?"采纳记录":"保留默认动作";
      t.insertAdjacentHTML("beforeend",`<div class="st-flow">
        <div><span>推荐</span><strong>${esc(p.preference.evidence_ids?.join("、")||"未指定证据")}</strong><small>${esc(words)}</small></div>
        <div><span>实际发出</span><strong>${esc(p.influence.selected?.join("、")||"无")}　${p.message_units} / ${d.cap} 字节</strong>
        <details><summary>查看交付原文</summary><pre>${esc(p.message||"未交付")}</pre></details></div>
        <div><span>模拟接收</span><strong>${status} · ${esc(ui(p.action))}</strong><small>默认动作 · ${esc(ui(d.packet.default))}</small></div>
      </div><div class="st-outcome"><b>与自由摘要模拟规则相比 · ${delta}</b>
        <p>你的策略　${esc(ui(p.action))} · ${fmt(d.domain,p.score)}</p>
        <p>自由摘要　${esc(ui(f.action))} · ${fmt(d.domain,f.score)}</p></div>`);
    }
    t.insertAdjacentHTML("beforeend",`<details><summary>策略能看到哪些证据？（${d.packet.evidence.length} 条）</summary>
      <p>${esc(d.packet.task)}</p><pre>${esc(pretty(d.packet))}</pre></details>`);
  }
  async function preview(){
    clear();
    const id=seq;
    $("preview-summary").textContent="正在用封存样例检查…";
    try{
      const data=await api("/api/studio-preview",body());
      if(id!==seq)return;
      $("preview-output").textContent=pretty(data);
      $("raw-preview").hidden=false;
      trace(data);
      $("preview-summary").className=data.passed?"ok":"bad";
      $("preview-summary").textContent=!data.passed?"部分输入失败，修正后再保存。":scene==="selector"?"该划分选点有效，批量运行时会逐例检查。":
        kind==="prompt"?"交付流程通过。离线结果无法衡量提示词质量。":"三种证据条件均通过 · 模拟决策";
      if(data.passed)checked=previewSignature();
      enableSave(data.passed);
    }catch(e){
      if(id===seq){$("preview-summary").className="bad";$("preview-summary").textContent=explain(e.message);}
    }
  }

  function comparisons(right){
    const jobs=finished().filter(j=>j.spec.domain===scene);
    const newer=right||$("version-right").value||jobs[0]?.id;
    const earlier=$("version-left").value;
    choice("version-right",jobs.map(jobLabel),null,newer);
    const rest=jobs.filter(j=>j.id!==$("version-right").value);
    choice("version-left",rest.map(jobLabel),null,earlier);
    $("compare-versions").disabled=!rest.length;
    if(!rest.length)$("comparison-output").textContent="先在该场景完成两次对照，就能比较两个版本。";
    else $("comparison-output").textContent="";
  }
  function library(){
    const current=versions(scene);
    choice("studio-parent",current.map(v=>({id:v.id,name:title(v)})),"独立创建");
    choice("studio-hypothesis",state.hypotheses.map(h=>({id:h.id,name:h.title})),"暂不关联");
    choice("selection-version",versions("selector").map(v=>({id:v.id,name:title(v)})),"请选择核验策略");
    choice("selection-history",finished().filter(j=>j.spec.scenario==="selector").map(jobLabel),"选择一份报告");
    const old=scene==="selector"?[]:state.strategies.filter(s=>s.kind!=="builtin"&&!state.versions.some(v=>v.strategy.id===s.id));
    $("strategies").innerHTML=current.map(v=>{
      const parent=selected(v.parent),h=state.hypotheses.find(h=>h.id===v.hypothesis);
      const job=finished().find(j=>j.spec.domain===scene&&(j.spec.version?j.spec.version===v.id:j.spec.sender.id===v.strategy.id));
      return `<div class="st-version"><div><strong>${esc(title(v))}</strong> <span class="tag">${esc(ui(v.strategy.kind))}</span>
        <small>${v.receipt?.challenge?"挑战 #"+esc(v.receipt.challenge)+"　":""}${parent?"基于 "+esc(title(parent))+"　":""}${h?"假设 · "+esc(h.title)+"　":""}${esc(v.note||"")}</small></div>
        <div class="toolbar">${job?`<button class="quiet-button" data-previous="${esc(job.id)}">查看结果</button>`:""}
        ${v.receipt?.challenge?`<a class="ch-link" href="#community/new/${esc(v.id)}">提交社区</a>`:""}
        <button class="secondary" data-edit="${esc(v.id)}">编辑副本</button><button class="primary" data-apply="${esc(v.id)}">用于对照</button></div></div>`;
    }).join("")||'<p class="muted">当前场景还没有版本。试试上面的示例，调试通过后就能保存。</p>';
    if(old.length)$("strategies").insertAdjacentHTML("beforeend",`<details><summary>未绑定场景的旧策略（${old.length}）</summary>
      <p>可以复制到当前场景重新检查。记忆更新等专用插件请到「原生场景」使用。</p>
      ${old.map(v=>`<div class="st-version"><strong>${esc(v.name)}</strong><button class="secondary" data-legacy="${esc(v.id)}">复制到编辑器</button></div>`).join("")}</details>`);
    comparisons();
  }

  async function compare(){
    const out=$("comparison-output"), left=$("version-left").value, right=$("version-right").value;
    out.textContent="正在核对两份报告的任务和验收记录…";
    try{
      const d=await api("/api/version-comparison",{left,right});
      if(left!==$("version-left").value||right!==$("version-right").value)return;
      const changed=d.rows.filter(r=>r.delta||r.before!==r.after);
      out.innerHTML=`<div class="st-outcome"><b>${esc(d.right)} − ${esc(d.left)}　${showChange(d.delta)} ${esc(d.unit)}</b>
        <p>${d.roots} 个独立单元 · ${d.ci?"95% 配对区间 "+d.ci.map(showChange).join(" 至 "):"单元较少，仅展示观察差值"}。</p>
        <p>${d.count} 次配对中，改善 ${d.wins} 次，变差 ${d.losses} 次，持平 ${d.count-d.losses-d.wins} 次。</p>
        <p>成本　${d.costs.map(n=>Number(n.toFixed(4))).join(" → ")} ${esc(d.cost_unit)}</p></div>
        <details><summary>逐例变化（${changed.length}）</summary><div class="st-scroll">${changed.map(r=>`<p>${esc(r.case)} · 第 ${r.rep} 次　${r.before?esc(ui(r.before))+" → "+esc(ui(r.after)):"通过率"}　${showChange(r.delta)}</p>`).join("")||"没有变化"}</div></details>
        <details><summary>源码差异</summary><pre>${esc(d.diff||"源码一致")}</pre></details>
        <small>仅比较完整证据组或选点策略。重复按案例先求平均，再按独立单元等权汇总。</small>`;
    }catch(e){out.textContent=e.message;}
  }

  function apply(v){
    if(v.domain==="selector"){
      $("selection-version").value=v.id;
      $("selection-history").value="";
      location.hash="selector-lab";
      return;
    }
    $("study-domain").value=v.domain;
    $("study-strategy").value=v.strategy.id;
    $("study-strategy").dataset.version=v.id;
    $("study-receiver").value="fixture";
    $("map-select").value="sample";
    $("cli-time").value="fixture";
    if(v.receipt?.challenge){
      $("study-roots").value="6";
      $("study-reps").value="1";
    }
    $("study-result").replaceChildren();
    $("study-history").value="";
    $("study-status").textContent="";
    studyEstimate();
    location.hash="study";
  }
  async function save(e){
    e.preventDefault();
    if(!checked||checked!==previewSignature())return;
    const action=e.submitter?.id==="run-version", original=seq;
    enableSave(false);
    $("save-tip").textContent="正在复核并保存…";
    try{
      const v=await api("/api/studio-version",body());
      await refresh();
      if(original!==seq)return;
      saved=true;
      $("save-tip").textContent="已保存 · "+title(v);
      toast("已保存 "+title(v));
      if(action){
        if(scene==="selector")await start(v.id);
        else apply(v);
      }
    }catch(e){
      if(original===seq){enableSave(true);$("save-tip").textContent=explain(e.message);}
    }
  }
  async function start(version){
    if(!version){toast("请先调试并保存一个选点策略。");return;}
    const btn=$("selection-start");
    $("run-version").disabled=btn.disabled=true;
    try{
      const j=await api("/api/selector-freeze",{version});
      await api("/api/control",{id:j.id,action:"start"});
      location.hash="selector-lab/"+j.id;
      await refresh();
    }catch(e){
      btn.disabled=false;
      throw e;
    }
  }
  async function selection(id){
    const gen=++poll, status=$("selection-status"), target=$("selection-report"), head=$("selection-summary");
    target.replaceChildren();
    head.replaceChildren();
    $("selection-history").value=id||"";
    status.textContent=id?"正在读取本地记录…":"仅重放历史核验。策略只接收输入大小、输出分组与分歧数量。";
    $("selection-start").disabled=!!id||!$("selection-version").value;
    if(!id)return;
    const stillHere=()=>gen===poll&&location.hash==="#selector-lab/"+id;
    while(stillHere()){
      const {job,report:r}=await api("/api/job?"+query({id}));
      if(!stillHere())return;
      if(job.spec.scenario!=="selector")throw new Error("请选择代码核验报告。");
      $("selection-version").value=job.spec.version;
      const busy=["queued","running","pausing","cancelling"].includes(job.execution_status);
      $("selection-start").disabled=busy;
      status.textContent=job.spec.sender.name+" · "+ui(job.execution_status)+(busy?" · "+ui(job.phase):"")+" · API ¥0 "+(job.error||"");
      if(job.execution_status==="succeeded"){
        await refresh();
        if(!stillHere())return;
        $("selection-history").value=id;
        head.innerHTML=`<div class="titleline"><h2>${esc(r.strategy)} · 离线报告</h2><div class="toolbar">
          ${job.spec.revision?.receipt?.challenge?`<a class="ch-link" href="#community/new/${esc(job.spec.version)}">提交社区 →</a>`:""}
          <button class="secondary" data-revise="${esc(id)}">编辑副本</button><button class="secondary" data-compare-job="${esc(id)}">对比其他版本</button>
          <a class="button secondary" href="/api/native-export?${query({job:id})}">导出报告与源码 ↓</a></div></div>`;
        selectionUI.report(target,r,(key,slot)=>api("/api/selector-replay",{job:id,key,slot}));
        return;
      }
      if(!busy)return;
      await new Promise(resolve=>setTimeout(resolve,900));
    }
  }

  function enter(domain,type,record,key){
    edit(domain,type,record,key);
    location.hash="studio";
    window.scrollTo(0,0);
  }
  async function initCases(){
    const data=await verificationData();
    cases=data.cases.map(c=>({id:c.key,name:c.key+" · "+(c.high?"高负载":"小输入")}));
    if(scene==="selector"){
      choice("studio-case",cases,null,$("studio-case").value||"6.13");
    }
  }
  function init(){
    cases=["6.13","9.4"].map(id=>({id,name:id}));
    edit(scene,kind);
    casesReady=initCases().catch(e=>toast(e.message));
    $("studio-scene").onclick=e=>{
      const d=e.target.closest("[data-scene]")?.dataset.scene;
      if(d&&d!==scene)edit(d,"python");
    };
    $("strategy-kind").onchange=e=>edit(scene,e.target.value,null,null,challenge?{
      id:challenge,sample:+$("studio-case").value,mask:$("studio-mask").value
    }:null);
    for(const id of ["study-strategy","study-domain"]){
      $(id).addEventListener("change",()=>delete $("study-strategy").dataset.version);
    }
    $("strategy-file").onchange=guarded(async e=>{
      const f=e.target.files[0];
      if(!f)return;
      e.target.value="";
      if(f.size>16000)throw new Error("文件超过 16,000 字节。");
      const type=/\.py$/i.test(f.name)?"python":/\.(txt|md)$/i.test(f.name)?"prompt":"";
      if(!type||(scene==="selector"&&type!=="python"))throw new Error(scene==="selector"?"选点策略请上传 .py 文件。":"请上传 .py、.md 或 .txt 文件。");
      const source=new TextDecoder("utf-8",{fatal:true}).decode(await f.arrayBuffer());
      if(type!==kind)edit(scene,type);
      $("strategy-source").value=source;
      $("strategy-name").value=f.name.replace(/\.[^.]+$/,"").slice(0,80);
      $("studio-parent").value=$("studio-note").value=$("studio-hypothesis").value="";
      saved=true;
      await preview();
    });
    $("strategy-source").oninput=()=>{saved=false;clear();};
    for(const id of ["strategy-name","studio-parent","studio-note","studio-hypothesis"]){
      $(id).oninput=()=>{if(checked)enableSave(true);};
    }
    $("example").onclick=()=>{
      if(!confirm("用当前场景的示例替换编辑区内容？已保存版本会保留。"))return;
      example();saved=true;preview();
    };
    $("studio-case").onchange=()=>{slot=null;origin();preview();};
    $("studio-mask").onchange=$("preview-strategy").onclick=preview;
    $("strategy-form").onsubmit=save;
    $("version-right").onchange=()=>comparisons();
    $("version-left").onchange=()=>{$("comparison-output").textContent="";};
    $("goto-library").onclick=()=>$("studio-library").scrollIntoView();
    $("goto-comparison").onclick=()=>$("studio-compare").scrollIntoView();
    $("compare-versions").onclick=compare;
    $("selection-version").onchange=e=>{
      if($("selection-history").value)location.hash="selector-lab";
      $("selection-start").disabled=!e.target.value;
    };
    $("selection-start").onclick=guarded(()=>start($("selection-version").value));
    $("selection-history").onchange=e=>location.hash="selector-lab"+(e.target.value?"/"+e.target.value:"");
    document.addEventListener("click",guarded(async e=>{
      const b=e.target.closest("button");
      if(!b)return;
      const d=b.dataset;
      if(d.challenge)enter(d.challenge,"python",null,d.key);
      if(d.apply)apply(selected(d.apply));
      if(d.previous)await loadNative(d.previous);
      if(d.edit||d.legacy||d.revise||d.compareJob){
        const job=state.jobs.find(j=>j.id===(d.revise||d.compareJob));
        if(d.compareJob){
          if(scene!==job.spec.domain)edit(job.spec.domain,"python");
          location.hash="studio";
          comparisons(d.compareJob);
          setTimeout(()=>$("studio-compare").scrollIntoView(),60);
          return;
        }
        const v=selected(d.edit||job?.spec.version)||(
          job?{domain:job.spec.domain,strategy:job.spec.sender}:{domain:scene,strategy:state.strategies.find(x=>x.id===d.legacy)});
        if(!saved&&$("strategy-source").value&&!confirm("载入副本会替换当前草稿，继续吗？"))return;
        const copy=job&&!v.id?versions(v.domain).find(x=>x.strategy.id===v.strategy.id)||v:v;
        enter(copy.domain,copy.strategy.kind==="python"?"python":"prompt",copy);
      }
    }));
  }
  async function startChallenge(entry){
    await casesReady;
    if(entry.domain==="selector"&&!cases.some(c=>c.id===entry.key))throw new Error("题目列表未载入，请刷新重试。");
    edit(entry.domain,"python",null,entry.key,entry);
    location.hash="studio";
  }
  window.studioUI={init,library,selection,startChallenge};
})();
