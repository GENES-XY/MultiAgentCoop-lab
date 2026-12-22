"use strict";
(() => {
  const names={selector:"代码核验",shop:"车间排程",rts:"即时战略",cli:"CLI 排障"};
  const labels={diverse:"分歧优先",largest:"最大输入优先"};
  const status={pass:"通过",wrong:"答错",timeout:"超时",runtime_error:"运行异常",output_limit:"输出超限",memory_limit:"内存超限",incomplete:"程序不完整"};
  const modes={full:"完整证据",no_result:"隐藏结果",no_condition:"隐藏条件"};
  const num=n=>n.toLocaleString("zh-CN"), pct=n=>(100*n).toFixed(2)+"%";
  const size=b=>b>=1048576?(b/1048576).toFixed(2)+" MiB":b>=1024?(b/1024).toFixed(1)+" KiB":b+" B";
  const ref=r=>r.key+"/"+(r.slot+1);
  const link=r=>"#counterexamples/"+ref(r);
  const pressed=(a,b)=>String(a===b);
  const getCase=r=>api("/api/counterexample?"+query({key:r.key,slot:r.slot}));
  const stats={selector:"历史执行",shop:"规则排程",rts:"历史胜负",cli:"合成耗时"};
  let request, serial=0;
  const filters={q:"",side:"",flip:false,saved:false,start:0};
  const pageSize=6;
  const saveKey=(d,r)=>"coop-lab:case:"+d.data_hash+":"+ref(r);
  function saved(d,r){
    try{return localStorage.getItem(saveKey(d,r))==="1";}catch{return false;}
  }
  function outcome(value){
    return `<b class="${value?"ch-positive":"ch-negative"}">${value?"✓ 通过":"× 未通过"}</b>`;
  }
  function tiles(input){
    return `<span class="tile-grid" aria-hidden="true">${input.visible.map(v=>`<i class="v${v}" title="${v<0?"无输出":"分组 "+v}"></i>`).join("")}</span>`;
  }
  function illustration(c){
    const path={
      "001":'<path d="M5 44H30L67 12H111M30 44H111"/><circle cx="30" cy="44" r="4"/><circle cx="67" cy="12" r="4"/>',
      "002":'<path d="M6 10H32C58 10 57 46 83 46H112M6 46H32C58 46 57 10 83 10H112"/><path d="m104 3 8 7-8 7m0 22 8 7-8 7"/>',
      "003":'<path stroke-width="9" d="M8 10H46M30 28H80M69 46H110"/><path opacity=".35" d="M6 28h12m42-18h50M6 46h50"/>',
      "004":'<path d="M4 49 30 24l12 11 27-28 45 42zM60 17 71 27l8-9"/><circle cx="30" cy="24" r="4"/>',
      "005":'<path d="m6 10 18 18L6 46M32 44h25M54 16h57M75 28h36M92 40h19"/>'
    };
    return `<svg viewBox="0 0 120 56" width="82" height="38" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round">${path[c.id]}</svg>`;
  }
  function progress(){
    const bar=$("ch-local");
    if(!bar||$("challenges").hidden)return;
    const id=bar.dataset.origin;
    const versions=state.versions.filter(v=>v.receipt?.challenge===id);
    const jobs=state.jobs.filter(j=>j.spec.revision?.receipt?.challenge===id);
    const done=jobs.filter(j=>j.execution_status==="succeeded");
    const busy=jobs.some(j=>["running","queued","pausing","cancelling"].includes(j.execution_status));
    bar.innerHTML=`<span>本机已保存 <b>${versions.length}</b> 个关联版本，完成 <b>${done.length}</b> 次实验</span>
      ${busy?'<a class="ch-link" href="#queue">查看运行进度 →</a>':done.length?'<button class="quiet-button" id="ch-result">回看最近报告 →</button>':"<span>调试、保存策略后可运行完整对照</span>"}`;
    if($("ch-result"))$("ch-result").onclick=guarded(()=>loadNative(done[0].id));
  }
  function hall(d,key){
    const c=d.challenges.find(item=>item.id===key)||d.challenges[0];
    const code=c.domain==="selector", root=$("challenges");
    const brief=code?`一次只查一个输入 · ${d.tasks} 题 · ${num(d.splits)} 个划分`:"每条消息最多 256 字节 · 七组对照 · 规则模拟接收";
    root.innerHTML=`<div class="titleline"><h1>研究挑战大厅</h1>
      <div class="action-row"><select id="ch-switch" aria-label="切换研究挑战">${d.challenges.map(v=>
        `<option value="${v.id}" ${v===c?"selected":""}>#${v.id} · ${{"001":"选择核验位置","002":"同题胜负反转"}[v.id]||names[v.domain]}</option>`).join("")}</select>
      <a class="ch-see" href="#counterexamples">反例库 <b>${num(d.rows.length)}</b> →</a>
      <a class="button secondary" href="#community/${c.id}">本机贡献</a>
      <a class="button secondary" href="#community/public/${c.id}">公共成果 →</a></div></div>
      <div class="ch-feature ch-${c.domain}">
        <div class="ch-lead">
          <div class="ch-meta"><b>#${c.id}　${names[c.domain]}</b><span>${c.level} · ${stats[c.domain]}</span></div>
          <h2>${c.title}</h2><p>${c.question}</p>
          <div class="ch-objective"><strong>怎么判断有没有改进</strong><p>${c.goal}</p></div>
          <div class="action-row"><button id="ch-start" class="primary" disabled>在工作台试策略 →</button>
            <button id="ch-copy" class="quiet-button">复制给 Agent</button></div>
          <small>${brief}</small>
        </div>
        <div class="ch-lab">
          <div class="ch-between"><strong>${code?"选一个输入核验":"换一种分享方式"}</strong>
          <div class="ch-tabs">${c.examples.map((ex,i)=>`<button data-example="${i}" aria-pressed="${!i}">${!code?"样例 "+(ex+1):c.id==="002"?"划分 "+(ex.slot+1):"题 "+ex.key}</button>`).join("")}</div></div>
          <div id="ch-demo"></div>
        </div>
      </div>
      <div class="ch-local" id="ch-local" data-origin="${c.id}"></div>
      <div class="section-title"><h2>换一个研究问题</h2><span>点击切换上方挑战</span></div>
      <div class="ch-deck">${d.challenges.filter(v=>v!==c).map(v=>`<a href="#challenges/${v.id}" class="ch-card ch-${v.domain}">
        <div class="ch-between"><b>#${v.id}　${names[v.domain]}</b>${illustration(v)}</div>
        <h3>${v.title}</h3><div class="ch-between"><span>${v.level} · ${stats[v.domain]}</span><strong>↗</strong></div></a>`).join("")}</div>
      <p class="ch-foot">本地开发挑战 · 使用随包数据和模拟接收者，API 费用 ¥0。根据已公开的例子调出的规则，还需要新任务独立验证。</p>`;
    progress();
    $("ch-switch").onchange=e=>location.hash="challenges/"+e.target.value;
    let cur=0,mask="full",ticket=0;
    $("ch-start").onclick=guarded(()=>studioUI.startChallenge({id:c.id,domain:c.domain,mask,
      ...(code?c.examples[cur]:{sample:c.examples[cur]})}));
    $("ch-copy").onclick=guarded(async()=>{
      const ex=c.examples[cur];
      const task=code?`题 ${ex.key}，第 ${ex.slot+1} 个划分（slot=${ex.slot}）。实现 select_test(inputs)，只读 id、size、visible 和 disagreement，返回一个输入编号。不得按题号或划分硬编码。`:
        `样例 ${ex+1}，${modes[mask]}。实现 organize(packet)，输出 instruction 和 evidence_ids。只用给定证据，兼容遮去结果或条件的输入。比较不发消息、自由摘要模拟规则和自定义策略。`;
      await navigator.clipboard.writeText(`请在 Coop Lab 本地参与挑战 #${c.id} · ${names[c.domain]}。${c.title}\n${c.question}\n起始现场为${task}\n${brief}。${c.goal}\n先运行 python -m coop_lab.agent challenges show ${c.id}，阅读 docs/agent.zh-CN.md。用 experiment preview、run 和 --parent 迭代两版策略，报告退步、收益和成本。只做离线验证，不调用付费 API，不发布 PR。`);
      toast("已复制挑战说明、策略接口与验收要求。");
    });
    async function demo(){
      const id=++ticket, box=$("ch-demo"),ex=c.examples[cur];
      $("ch-start").disabled=true;
      box.innerHTML='<p role="status">正在读取样例…</p>';
      try{
        const result=code?await getCase(ex):await api("/api/studio-preview",{domain:c.domain,kind:"python",source:state.studio_examples[c.domain],sample:ex,mask});
        if(id!==ticket||!box.isConnected)return;
        if(code)pick(box,result);
        else transfer(box,result,mask,k=>{mask=k;demo();});
        $("ch-start").disabled=false;
      }catch(e){if(id===ticket)box.textContent="样例载入失败。"+e.message;}
    }
    root.querySelectorAll("[data-example]").forEach(btn=>btn.onclick=()=>{
      cur=Number(btn.dataset.example);
      root.querySelectorAll("[data-example]").forEach(b=>b.setAttribute("aria-pressed",pressed(b,btn)));
      demo();
    });
    demo();
  }

  function pick(box,r){
    box.innerHTML=`<div class="ch-between ch-hint"><span>题 ${r.key} · 划分 ${r.slot+1}</span><span>同色代表同一输出，斜纹为无效输出</span></div>
      <div class="ch-inputs">${r.inputs.map(x=>`<button data-pick="${x.id}" aria-pressed="false">
        <b>输入 ${x.id}</b>${tiles(x)}<strong>${x.disagreement} 对分歧</strong><small>${size(x.size)}</small></button>`).join("")}</div>
      <div id="ch-verdict" aria-live="polite">点选上方输入，查看选稿和留出测试结果。</div>
      <a class="ch-link" href="${link(r)}">查看两条规则的逐项对照 →</a>`;
    box.querySelectorAll("[data-pick]").forEach(btn=>btn.onclick=()=>{
      box.querySelectorAll("[data-pick]").forEach(b=>b.setAttribute("aria-pressed",pressed(b,btn)));
      const o=r.outcomes.find(v=>v.id===Number(btn.dataset.pick));
      const why=o.checked.find(t=>t!=="pass");
      $("ch-verdict").innerHTML=`${outcome(o.passed)}　输入 ${o.id} → 稿 ${r.parent} ${o.choice===r.parent?"保留":"换成稿 "+o.choice} · 留出 ${o.checked.filter(t=>t==="pass").length}/${o.checked.length} ${why?"（"+esc(status[why]||why)+"）":""}`;
    });
  }

  function transfer(box,d,mask,select){
    const score=v=>d.domain==="shop"?"工期 "+(-v):d.domain==="rts"?(v?"独胜":"未独胜"):(v?"优化达标":"未达标");
    const p=d.runs.plugin;
    box.innerHTML=`<div class="ch-tabs ch-masks">${Object.entries(modes).map(([k,v])=>`<button data-mask-choice="${k}" aria-pressed="${pressed(mask,k)}">${v}</button>`).join("")}</div>
      <div class="ch-flow">${[["自由摘要",d.runs.free],["示例策略",p]].map(([name,r])=>`<div><span>${name} · ${esc(r.influence.selected?.join("、")||"未送达")}</span>
        <b>${esc(ui(r.action))}</b><strong>${score(r.score)}</strong>
        <svg width="100%" height="6" aria-hidden="true"><rect width="100%" height="6" fill="#ffffff" rx="3"/><rect width="${100*r.message_units/d.cap}%" height="6" fill="currentColor" rx="3"/></svg>
        <small>${r.message_units} / ${d.cap} 字节</small></div>`).join("")}</div>
      <p class="ch-hint">模拟接收者${p.influence.adopted?"采纳了示例策略发送的记录":"保留了默认动作"}。${p.action===d.runs.free.action?"两组最终选择相同。":"两组选择不同，请核对各自传了哪条证据。"}</p>
      <details><summary>查看两条实际消息</summary><b>自由摘要</b><pre>${esc(d.runs.free.message)}</pre><b>示例策略</b><pre>${esc(p.message)}</pre></details>`;
    box.querySelectorAll("[data-mask-choice]").forEach(b=>b.onclick=()=>select(b.dataset.maskChoice));
  }

  function library(d,key,slot){
    const root=$("counterexamples");
    const n=d.rows.length, wins=d.rows.filter(r=>r.winner==="diverse").length;
    const flip=r=>d.reversals.includes(r.key);
    // Interleave tasks so the opening page is not six variants of the same question.
    const byKey=new Map();
    for(const r of d.rows){
      if(!byKey.has(r.key))byKey.set(r.key,[]);
      byKey.get(r.key).push(r);
    }
    const rows=Array.from({length:Math.max(...[...byKey.values()].map(a=>a.length))},(_,i)=>
      [...byKey.values()].map(a=>a[i]).filter(Boolean)).flat();
    const requested=key&&rows.find(r=>r.key===key&&String(r.slot+1)===slot);
    if(key&&!requested){
      root.innerHTML='<h1>没有找到这个反例</h1><a class="ch-link" href="#counterexamples">返回反例库 →</a>';
      return;
    }
    const reset=()=>Object.assign(filters,{q:"",side:"",flip:false,saved:false,start:0});
    const matches=r=>(!filters.side||r.winner===filters.side)&&(!filters.flip||flip(r))&&
      (!filters.saved||saved(d,r))&&r.key.includes(filters.q.trim());
    if(requested&&!matches(requested))reset();
    const ratio=100*wins/n;
    root.innerHTML=`<div class="titleline"><h1>反例库 <small>代码核验 · 同一沙箱复验</small></h1>
      <a class="ch-link" href="#challenges">← 返回挑战大厅</a></div>
      <section class="ch-numbers">
        <div><strong>${num(n)} <small>个结果相反的划分</small></strong>
        <p>${num(d.tasks)} 题共 ${num(d.splits)} 个划分，两种策略在 ${num(d.changed)} 个划分选了不同输入。这里仅展示一方通过、另一方未通过的现场，涉及 ${byKey.size} 道题。</p></div>
        <div><div class="ch-between"><b>仅分歧优先通过　${wins}</b><b>仅最大输入通过　${n-wins}</b></div>
        <svg viewBox="0 0 100 3" preserveAspectRatio="none" height="14" width="100%" aria-hidden="true"><rect width="100" height="3" fill="#109182"/><rect width="${ratio}" height="3" fill="#5652d8"/><path d="M${ratio} 0v3" stroke="white" stroke-width=".6"/></svg>
        <p>全部题等权通过率分别为 ${pct(d.rates.diverse)} 和 ${pct(d.rates.largest)}。同题划分有关联，不能按独立题计数。</p></div>
      </section>
      <div class="ch-filters">
        <input type="search" id="ch-search" aria-label="搜索反例题号" placeholder="搜索题号，如 8.21" value="${esc(filters.q)}">
        <select id="ch-side" aria-label="按通过方筛选"><option value="">两种方向</option><option value="diverse">仅分歧优先通过</option><option value="largest">仅最大输入通过</option></select>
        <button id="ch-flip" aria-pressed="${filters.flip}" title="同一题在不同划分中出现两种相反结果">⇄ 反转题 · ${d.reversals.length}</button>
        <button id="ch-saved" aria-pressed="${filters.saved}">★ 我的收藏</button>
        <button class="quiet-button" id="ch-reset">清空筛选</button>
      </div>
      <div class="ch-library"><div class="ch-rail"><div class="ch-between" id="ch-count"></div>
        <div id="ch-list"></div><div class="ch-between" id="ch-pages"><button class="secondary" id="ch-prev">上一页</button>
        <small id="ch-index"></small><button class="secondary" id="ch-next">下一页</button></div></div>
        <section class="ch-detail" id="ch-detail" aria-live="polite"></section>
      </div>
      <p class="ch-foot">收藏仅保存在这个浏览器和本地地址。下载的复验单只包含公开划分、历史核验结果与校验值。</p>`;
    $("ch-side").value=filters.side;
    let items,seq=0;
    function show(row){
      const gen=++seq;
      const panel=$("ch-detail");
      for(const btn of root.querySelectorAll("[data-row]"))btn.setAttribute("aria-pressed",pressed(row&&ref(row),btn.dataset.row));
      history.replaceState(null,"",row?link(row):"#counterexamples");
      if(!row){
        panel.innerHTML='<h2>没有匹配的反例</h2><p>试试其他题号，或清空上方筛选条件。</p>';
        return;
      }
      panel.textContent="正在重放两种选点…";
      getCase(row).then(r=>{
        if(gen!==seq||!panel.isConnected)return;
        const other=byKey.get(row.key).find(o=>o.winner!==row.winner);
        panel.innerHTML=`<div class="ch-between"><h2>题 ${row.key} <small>划分 ${row.slot+1}</small></h2>
          <button id="ch-pin" class="secondary">${saved(d,row)?"★ 已收藏":"☆ 收藏反例"}</button></div>
          <p class="ch-hint">原稿 ${r.parent} · 可见输入 ${r.inputs.map(x=>x.id).join("、")} · 其余 ${r.hold.length} 项全部通过才能验收</p>
          <div class="ch-pair">${Object.entries(labels).map(([k,v])=>{
            const o=r.outcomes.find(item=>item.id===r[k]),x=r.inputs.find(i=>i.id===o.id);
            return `<article class="ch-method ${k}"><div class="ch-between"><strong>${v}</strong>${outcome(o.passed)}</div>
              <div class="ch-choice">${tiles(x)}<div><b>输入 ${o.id} → 稿 ${o.choice}</b>
              <small>${x.disagreement} 对分歧 · ${size(x.size)}</small>
              <small>核验用时 ${o.seconds.toFixed(3)} 秒</small></div></div>
              <div class="ch-tests">${o.checked.map((t,i)=>`<div class="${t==="pass"?"ok":"bad"}"><small>测试 ${r.hold[i]}</small><b>${esc(status[t]||t)}</b></div>`).join("")}</div></article>`;
          }).join("")}</div>
          <div class="ch-explain"><b>${labels[row.winner]}在这个划分选对了稿。</b>
          ${other?`同题还有相反结果。<a class="ch-link" href="${link(other)}">查看划分 ${other.slot+1} ⇄</a>`:"换一个划分，留出测试也会变化。单例不能判断总体优劣。"}</div>
          <div class="action-row"><button class="primary" id="ch-try">在此划分调试 →</button><button class="secondary" id="ch-download">下载复验单 ↓</button>
            <a class="button secondary" href="#community/case/${r.key}:${r.slot+1}">贡献反例</a>
            <button class="quiet-button" id="ch-url">复制链接</button></div>
          <details><summary>全部可见输入及核验记录</summary><pre>${esc(pretty(r))}</pre></details>`;
        $("ch-pin").onclick=guarded(()=>{
          const k=saveKey(d,row);
          if(saved(d,row))localStorage.removeItem(k);else localStorage.setItem(k,"1");
          if(filters.saved)render();else $("ch-pin").textContent=saved(d,row)?"★ 已收藏":"☆ 收藏反例";
        });
        $("ch-try").onclick=guarded(()=>studioUI.startChallenge({id:other?"002":"001",domain:"selector",key:r.key,slot:r.slot}));
        $("ch-download").onclick=()=>{
          const a=document.createElement("a");
          a.href=URL.createObjectURL(new Blob([pretty(r)],{type:"application/json"}));
          a.download="coop-lab-"+row.key+"-split-"+(row.slot+1)+".json";
          a.click();
          setTimeout(()=>URL.revokeObjectURL(a.href),1000);
        };
        $("ch-url").onclick=guarded(async()=>{await navigator.clipboard.writeText(location.href);toast("已复制本机链接。组员需要在相同端口启动同版工作台。");});
      }).catch(e=>{if(gen===seq)panel.textContent=e.message;});
    }
    function render(focus){
      items=rows.filter(matches);
      if(focus)filters.start=Math.floor(items.indexOf(focus)/pageSize)*pageSize;
      const pages=Math.max(1,Math.ceil(items.length/pageSize));
      filters.start=Math.max(0,Math.min(filters.start,(pages-1)*pageSize));
      const slice=items.slice(filters.start,filters.start+pageSize);
      $("ch-count").innerHTML=`<b>${num(items.length)} 个划分</b><small>${new Set(items.map(x=>x.key)).size} 道题</small>`;
      $("ch-list").innerHTML=slice.map(r=>`<button data-row="${ref(r)}"><span>题 ${r.key} <small>· 划分 ${r.slot+1} ${flip(r)?"⇄":""}</small></span>
        <b class="${r.winner}">${r.winner==="diverse"?"分歧":"最大输入"}通过</b></button>`).join("");
      $("ch-prev").disabled=!filters.start;
      $("ch-next").disabled=filters.start+pageSize>=items.length;
      $("ch-index").textContent=`${filters.start/pageSize+1} / ${pages}`;
      $("ch-pages").hidden=!items.length;
      show(focus||slice[0]);
    }
    $("ch-list").onclick=e=>{
      const b=e.target.closest("[data-row]");
      if(b){
        show(items.find(r=>ref(r)===b.dataset.row));
        if(matchMedia("(max-width: 850px)").matches)$("ch-detail").scrollIntoView({block:"start"});
      }
    };
    $("ch-prev").onclick=()=>{filters.start-=pageSize;render();};
    $("ch-next").onclick=()=>{filters.start+=pageSize;render();};
    $("ch-search").oninput=e=>{filters.q=e.target.value;filters.start=0;render();};
    $("ch-side").onchange=e=>{filters.side=e.target.value;filters.start=0;render();};
    for(const field of ["flip","saved"]){
      $("ch-"+field).onclick=e=>{
        filters[field]=!filters[field];
        e.currentTarget.setAttribute("aria-pressed",String(filters[field]));
        filters.start=0;render();
      };
    }
    $("ch-reset").onclick=()=>{reset();library(d);};
    render(requested);
  }

  async function open(page,key,slot){
    const root=$(page), id=++serial;
    root.innerHTML='<p role="status">正在从本地封存记录核对反例，首次加载需几秒…</p>';
    try{
      const d=await (request ||= api("/api/challenges"));
      if(id!==serial||root.hidden)return;
      if(page==="challenges")hall(d,key);
      else library(d,key,slot);
    }catch(e){
      request=null;
      if(id===serial)root.innerHTML=`<p class="error">加载失败 · ${esc(e.message)}</p><button class="secondary">重试</button>`;
      if(id===serial)root.querySelector("button").onclick=()=>open(page,key,slot);
    }
  }
  window.challengeUI={open,progress};
})();
