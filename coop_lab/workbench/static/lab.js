"use strict";
(() => {
  const el = id => document.getElementById(id);
  const paths = {
    challenge:"M8 4H3v4q0 5 6 5m7-9h5v4q0 5-6 5M7 2h10v6q0 7-5 7T7 8ZM12 15v6m-5 0h10",
    home:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    compass:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M16 8l-2.6 5.4L8 16l2.6-5.4z",
    graph:"M3 3v18h18 M8 16v-4m5 4V6m5 10V9",
    edit:"M3 6h6m4 0h8M3 12h12m4 0h2M3 18h2m4 0h12M9 4v4m6 2v4M5 16v4",
    files:"M3 4h7l2 3h9v13H3zM3 10h18",
    refresh:"M4 10a8 8 0 0 1 14-3l2 2V4m0 5h-5M20 14a8 8 0 0 1-14 3l-2-2v5m0-5h5",
    plus:"M5 12h14M12 5v14",play:"M7 4l13 8-13 8z",
    spark:"M11 3q0 9 9 9-9 0-9 9 0-9-9-9 9 0 9-9zm8-1v5m-2.5-2.5h5",
    code:"M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
    flag:"M5 21V4c5-5 10 4 15 0v10c-5 4-10-5-15 0",
    gantt:"M3 4v16h18M7 6h7m-3 5h10M7 16h9",
    terminal:"M2 4h20v16H2zM6 9l3 3-3 3m6 0h5"
  };
  document.querySelectorAll("[data-icon]").forEach(x=>{
    x.insertAdjacentHTML("afterbegin",`<svg aria-hidden="true" class="symbol" viewBox="0 0 24 24"><path d="${paths[x.dataset.icon]}"/></svg>`);
  });
  const art = (name, content) => {
    el("art-"+name).innerHTML=`<svg viewBox="0 0 240 64" aria-hidden="true" width="100%" height="100%">${content}</svg>`;
  };
  const seq = (n,fn)=>Array.from({length:n},(_,i)=>fn(i)).join("");
  art("code",seq(16,i=>seq(4,j=>`<rect x="${2+i*15}" y="${3+j*15}" rx="3" width="11" height="11" fill="currentColor" opacity="${[.18,.34,.68,1][(i*7+j*i+j*j)%4]}"/>`)));
  art("battle",`<g fill="none" stroke="currentColor" stroke-linejoin="round">
    ${seq(4,i=>`<path d="M0 ${43+i*6}l34-18 30 10 48-31 58 33 39-19 31 20" opacity="${1-i*.22}" stroke-width="2"/>`)}
    <path d="M32 43Q82 59 110 28T204 39" stroke-dasharray="4 4" stroke-width="2"/></g>
    <g fill="currentColor"><circle cx="32" cy="43" r="5"/><circle cx="204" cy="39" r="5"/><path d="M111 27V2l18 6-16 6v13Z"/></g>`);
  art("shop", '<path stroke="currentColor" opacity=".15" d="M2 0v64M61 0v64M120 0v64M179 0v64M238 0v64"/>'+
    [[2,80],[90,104],[24,58],[90,40],[138,96],[48,84],[141,46],[2,39],[149,82]].map(([x,w],i)=>
      `<rect x="${x}" y="${[3,3,18,18,18,33,33,48,48][i]}" width="${w}" height="10" rx="3" fill="currentColor" opacity="${[.95,.32,.55][i%3]}"/>`).join(""));
  art("cli",`<g stroke="currentColor" stroke-width="2" fill="none">
    <path d="M8 33H47C74 33 60 10 94 10H148C178 10 158 33 193 33H231"/>
    <path stroke-dasharray="4 4" opacity=".55" d="M47 33C75 33 60 54 94 54H148C170 54 166 33 193 33"/>
    ${[[8,33],[47,33],[94,10],[148,10],[94,54],[148,54],[193,33],[231,33]].map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="5" fill="${[0,2,7].includes(i)?"currentColor":"white"}"/>`).join("")}</g>`);

  const navGroups = [
    {overview:"研究总览"},
    {challenges:"研究挑战",counterexamples:"反例库",community:"社区贡献"},
    {verification:"代码核验",battle:"即时战略",schedule:"车间排程",cli:"命令行排障"},
    {studio:"策略调试","selector-lab":"代码核验",experiments:"命令行实验","native-scenes":"原生场景",study:"跨场景对照",queue:"运行管理"},
    {results:"代码核验结果",microscope:"协作显微镜"},
    {archives:"实验记录",research:"假设与发现"}
  ];
  const press=(id,data,value)=>el(id).querySelectorAll(`button[data-${data}]`).forEach(b=>b.setAttribute("aria-pressed",b.dataset[data]===value));
  const fmt = new Intl.NumberFormat("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2}).format;
  const delta = x=>(x>0?"+":"")+fmt(x);
  let loaded;
  window.verificationData = () => loaded ||= api("/one-check.json").catch(e=>{loaded=null;throw e;});
  async function preview(){
    const {cases}=await window.verificationData();
    const row=cases.find(c=>c.key==="6.13");
    el("preview-slots").innerHTML=row.cols.map(c=>
      `<a href="#verification/6.13/${c.slot}" aria-label="核验输入 ${c.slot}，有 ${c.disagreement} 对输出冲突">
      <strong>输入 ${c.slot}</strong>
      <span class="tile-grid">${c.visible.map(v=>`<i class="v${v}" title="${v<0?'无有效输出':'输出 '+String.fromCharCode(65+v)}"></i>`).join("")}</span>
      <span><b>${c.disagreement}</b> 对冲突</span></a>`).join("");
  }

  const colors=["#8895aa","#4946da","#0d9484","#ce742b","#9973cb"];
  function bar(label,num,value,color,lower=0,upper=100){
    const scale = x=>100*(x-lower)/(upper-lower);
    const zero=scale(0), end=scale(num);
    return `<div class="measure"><div><span>${label}</span><strong>${value}</strong></div>
      <svg width="100%" height="11" aria-hidden="true"><rect width="100%" height="10" rx="4" fill="#edf0f6"/>
      <rect x="${Math.min(zero,end)}%" width="${Math.abs(end-zero)}%" height="10" rx="3" fill="${color}"/>
      ${lower<0?`<rect x="${zero}%" width="1" height="11" fill="#718198"/>`:""}</svg></div>`;
  }
  let cohort="all";
  async function findings(){
    const data=await window.verificationData();
    const row=data.summary.find(t=>t.id===cohort);
    const select=el("scoring");
    select.disabled=!row.matched;
    if(!row.matched)select.value="archive";
    const matched=select.value==="matched";
    const m=matched?row.matched:row;
    const phrase=m.lo>0?"在这组题上，分歧优先比随机核验多选对了一些程序。":"区间包含零，尚不能确认分歧优先比随机核验更好。";
    press("cohorts","cohort",cohort);
    el("finding").innerHTML=`<div class="two-col summary-panels">
      <article class="card"><div class="section-title"><h2>留出测试通过率</h2><span>${row.n} 题</span></div>
      ${[["保留原稿","parent",0],["随机核验一次","random",4],["分歧优先核验一次","diverse",1],["允许提交新程序","new",2]].map(([a,k,i])=>bar(a,m[k]*100,fmt(m[k]*100)+"%",colors[i])).join("")}
      <p class="muted">前三种方法只能从原有程序里交一份。最后一种允许直接提交用于核验的独立程序。</p></article>
      <article class="card impact"><span>分歧优先相对随机核验</span>
      <p class="effect-num"><b>${delta(m.delta)}</b> 个百分点</p>
      <p>95% 配对区间　${delta(m.lo)} 至 ${delta(m.hi)}</p>
      <p class="finding">${phrase} ${cohort==="high"?"预先指定的高负载主比较未通过复现标准。":cohort==="all"?"这批新题包含 133 道高负载题，该子组没有复现明确优势。":""}</p>
      <p class="muted">历史核验模型费约 ¥${row.cost.toFixed(4)} · 两种选点方式共用同一份独立程序。此处回放不产生调用。</p></article></div>
      <article class="card"><h2>多救回几题，也会丢掉几题</h2>
      <div class="ledger-mini"><div>多选对 <b>+${fmt(m.win)}</b></div><div>少选对 <b>−${fmt(m.loss)}</b></div><div>净增加 <b>${delta(m.win-m.loss)}</b></div></div>
      <p class="muted">${matched?"同一沙箱重验":"沿用存档输出"} · 分歧优先与随机选点对比。对同题的划分和随机选点求平均，单位为等效题数，按未舍入值计算。</p></article>
      <details class="card" open><summary>更强的对照会改变结论吗？</summary>
      <p>在全部 311 道新题的同沙箱复验里，分歧优先相比直接核验最大输入只提高了 <b>0.30 个百分点</b>，95% 区间为 −1.03 到 +1.61。这个补充对照没有显示稳定优势。</p>
      <p>单独提交新程序的通过率为 68.01%。遇到截断就退回原稿时，通过率为 68.41%。即使事先知道结果，在它与分歧选出的旧稿之间择优也只到 69.01%。</p></details>
      <details class="card"><summary>实验口径、数据来源及哈希</summary>
      <p>每道题有 16 份同一模型生成的候选。核验模型只读题面，独立编写一份程序。比较两种选点规则如何利用这份程序，在未参与选稿的输入上验收。结果仅适用于这批受限选稿任务，不能推断团队交流的因果效果。</p>
      <p>首批与复验题目独立。高负载与小输入为复验的两个子组。沿用存档和同一沙箱重验使用同一批题目。随机基线对可选位置精确求平均。案例页每题只展示一种划分，复验统计使用全部 21,128 种划分，区间按题重采样。</p>
      <pre>${esc(pretty(data.sources))}</pre></details>`;
  }
  el("cohorts").onclick=guarded(async e=>{
    const b=e.target.closest("button");if(!b)return;
    if(cohort==="pilot"&&b.dataset.cohort!=="pilot")el("scoring").value="matched";
    cohort=b.dataset.cohort;await findings();
  });
  el("scoring").onchange=guarded(findings);
  let first,second,phase=0,until=0;
  const film=el("battle-film");
  const routes={hover:"机动",generic:"通用"};
  function playClip(route){
    const rules=route==="rules";
    const start=rules?0:route==="hover"?26:34;
    film.pause();
    until=rules?0:start+8;
    const path=rules?"/battle-rules.mp4":"/battle-replay.mp4";
    if(film.getAttribute("src")!==path)film.src=path;
    film.currentTime=start;
    el("film-status").textContent=rules?"规则短片 · 三队各自采矿和生产，消灭其余两队的部队和基地。":
      route==="hover"?"机动实录 · 黄队进入绿队基地，黄队独胜。":"通用实录 · 绿队攻入橙队基地，绿队独胜。";
    film.play().catch(()=>{el("film-status").textContent="请点击视频播放，或使用支持 MP4 的浏览器。";});
  }
  film.ontimeupdate=()=>{if(until&&film.currentTime>=until-.07)film.pause();};
  el("rules-film").onclick=()=>playClip("rules");
  function battle(){
    const box=el("battle-decision");
    const choices=`<div class="action-row"><button class="secondary" data-pick="hover">选机动</button><button class="primary" data-pick="generic">选通用</button></div>`;
    box.innerHTML=`<p class="eyebrow">决策回放　0${phase+1} / 03</p>`+[
      `<h2>只看旧战绩，怎么选？</h2><p>自己用机动打法，4 局赢了 3 局。两份通用打法的记录差异很大。</p>
      <div class="facts"><div>同伴记录 A <b>4 胜 / 4 局</b></div><div>同伴记录 B <b>1 胜 / 4 局</b></div></div>${choices}`,
      `<h2>知道开局后，你会改选吗？</h2><p>你刚才选了${routes[first]}。接下来是小型基地开局，哪份经验更值得参考？</p>
      <div class="facts"><div>A · 小型基地 <b>4 胜 / 4 局</b></div><div>B · 高级基地 <b>1 胜 / 4 局</b></div></div>${choices}`,
      `<h2>新地图上的结果</h2><p>你的选择　${routes[first]} → ${routes[second]}<br>模型选择　机动 → 通用</p>
      ${bar("机动独胜",25,"2 / 8",colors[0])}${bar("通用独胜",87.5,"7 / 8",colors[2])}
      <div class="action-row"><button class="secondary" data-clip="hover">看机动</button><button class="secondary" data-clip="generic">看通用</button><button class="quiet-button" data-again>重选</button></div><small>两段片段来自不同对局。你的选择只切换回放。</small>`
    ][phase];
    el("battle-chart").innerHTML=["独自复盘","交流打法与战绩","再补充适用的开局"].map((n,i)=>{
      const v=[14.06,14.32,19.14][i];return bar(n,v,fmt(v)+"%",colors[i],0,25);
    }).join("");
  }
  el("battle-decision").onclick=e=>{
    const b=e.target.closest("button");if(!b)return;
    if(b.hasAttribute("data-again")){phase=0;first=second=null;film.pause();film.src="/battle-rules.mp4";until=0;el("film-status").textContent="规则短片 · 本次观察绿队。";}
    if(b.dataset.clip){playClip(b.dataset.clip);return;}
    if(b.dataset.pick){
      if(phase===0)first=b.dataset.pick;
      else {second=b.dataset.pick;playClip(second);}
      phase++;
    }
    battle();
  };

  function shop(slice){
    press("shop-slice","slice",slice);
    const [rows,msg]={
      unknown:[[['只传排法',-1.82,81918],['传排法和工期',1.74,91301]],"补上工期，多用 9,383 个 token，平均工期节省率提高了 3.56 个百分点。"],
      known:[[['只传排法',1.76,91296],['重复发送工期',1.66,93339]],"队友已经掌握结果。重发工期多用 2,043 个 token，节省率反而低了 0.10 个百分点。"],
      format:[[['紧凑表格',1.74,91301],['自然语言',1.76,83440]],"两种写法的节省率接近。表格的首条消息少用 49.4% 的 token，但算上整个流程，自然语言少用 7,861 个 token。"]
    }[slice];
    el("shop-story").innerHTML=`<article class="card"><div class="dual-panel"><div><h3>相对默认排法的工期节省率</h3>${rows.map(([name,v],i)=>bar(name,v,delta(v)+"%",v<0?colors[3]:colors[1+i],-2,2)).join("")}</div>
      <div><h3>全流程 token 用量</h3>${rows.map(([name,_,v],i)=>bar(name,v,v.toLocaleString("zh-CN"),colors[1+i],0,100000)).join("")}</div></div>
      <p class="finding">${msg}</p><small class="muted">历史汇总 · 负值代表比默认排法用时更长。切换对照会改变队友已有的信息或消息格式。</small></article>`;
  }
  el("shop-slice").onclick=e=>{if(e.target.dataset.slice)shop(e.target.dataset.slice);};
  let orders;
  async function orderView(){
    const select=el("sample-order"), rule=el("sample-rule");
    if(!orders){
      orders=(await api("/schedule.json")).runs;
      select.innerHTML=opts([...new Set(orders.map(r=>r.case))].map((id,i)=>({id,name:"开发工单 "+(i+1)})));
      rule.innerHTML=opts([...new Set(orders.map(r=>r.rule))].map(id=>({id,name:ui(id)})));
    }
    const rows=orders.filter(r=>r.case===select.value);
    const r=rows.find(row=>row.rule===rule.value);
    const machines=[...new Set(r.ops.map(o=>o.machine))].sort();
    const end=Math.max(...rows.map(x=>x.makespan));
    const width=t=>t*795/end;
    el("sample-total").textContent=`完工时间　${r.makespan} 个时间单位`;
    el("sample-gantt").innerHTML=`<div class="archive-chart"><svg class="gantt" viewBox="0 0 870 218" role="img" aria-label="五台机器的加工顺序">
      ${machines.map((name,i)=>`<text x="2" y="${26+i*37}">${esc(name)}</text><rect x="44" y="${8+i*37}" width="795" height="27" fill="#f3f5fa" rx="4"/>`).join("")}
      ${r.ops.map(o=>{
        const y=8+37*machines.indexOf(o.machine),x=44+width(o.start),w=width(o.end-o.start);
        return `<g><title>${esc(o.job)} · ${o.start} → ${o.end}</title><rect x="${x}" y="${y}" width="${Math.max(1,w-1)}" height="27" rx="3" fill="${colors[Number(o.job.slice(1))%5]}"/>${w>27?`<text text-anchor="middle" x="${x+w/2}" y="${y+18}">${esc(o.job)}</text>`:""}</g>`;
      }).join("")}
      <path stroke="#182644" stroke-dasharray="3 3" d="M${44+width(r.makespan)} 0v185"/>
      <text x="42" y="205">0</text><text x="${44+width(r.makespan)}" text-anchor="middle" y="205">${r.makespan}</text></svg></div>`;
  }
  el("sample-order").onchange=el("sample-rule").onchange=guarded(orderView);

  function cliCase(which){
    const saved=which==="saved";
    press("cli-slice","path",which);
    const id=saved?"v6-dev-4a94f4d5c8f0bd77|2":"v6-dev-ed6137c652ac250c|1";
    const rows=saved?[["缓冲输出 · 无效","延后插件加载 · 有效"],["延后插件加载 · 有效"]]:[["停止试验"],["合并重复读取 · 无效","停止试验"]];
    const names=["自由复核","先核对适用条件和收益"];
    el("cli-story").innerHTML=`<article class="card">
      <div class="dual-panel">${rows.map((steps,i)=>`<div><h3>${names[i]}</h3><div class="step-path">${steps.map(a=>`<span class="${a.includes('无效')?'miss':''}">${a}</span>`).join(" → ")}</div></div>`).join("")}</div>
      <p class="finding">${saved?"两组最终都解决了问题。分开复核的策略跳过了一次无效尝试。":"自由复核直接停止，分开复核的策略多做了一次无效尝试。没有一组找到有效改进。"}</p>
      <div class="toolstrip"><small>开发集 · ${id.replace('|',' · 重复 ')}</small>
      <button id="trace-cli" class="secondary">查看两组的决策理由 →</button></div></article>`;
    const key="deepseek-cli-v6-dev-20261211-r0";
    const button=el("trace-cli");
    button.hidden=!state?.runs.some(r=>r.id===key&&r.supported);
    button.onclick=guarded(async()=>{
      el("run").value=key;
      await loadReport();
      el("case").value=id;
      location.hash="microscope";
      await loadPair();
      el("difference").scrollIntoView({block:"center"});
    });
    el("cli-comparison").innerHTML=`<div class="dual-panel">${names.map((name,i)=>`<div>
      ${bar(name+" · 找到有效方案",32,"32 / 60",colors[i+1],0,60)}
      <p class="muted">无效试验 ${i?2:3} 次　不完整 ${i?3:4} 条　历史费用 ¥${i?"5.70":"5.29"}</p></div>`).join("")}</div>`;
  }
  el("cli-slice").onclick=e=>{if(e.target.dataset.path)cliCase(e.target.dataset.path);};

  const panels={rts:"rts-forms",fork:"fork-form",shop:"exchange-form",baseline:"native-baseline"};
  function switchPanel(value){
    press("scene-picker","panel",value);
    for(const [key,id] of Object.entries(panels))el(id).hidden=key!==value;
    const agent=el("agent-output"), output=el("native-results");
    agent.hidden=agent.dataset.panel!==value;
    el("native-heading").hidden=!["shop","baseline"].includes(value);
    output.hidden=output.dataset.panel!==value;
  }
  function showResult(id,panel){
    const out=el(id);
    out.dataset.panel=panel;
    out.hidden=el("scene-picker").querySelector('[aria-pressed="true"]').dataset.panel!==panel;
  }
  document.addEventListener("click",e=>{
    const b=e.target.closest("[data-panel], [data-domain], [data-use-strategy]");
    if(!b)return;
    if(b.dataset.panel)switchPanel(b.dataset.panel);
    if(b.dataset.domain||b.dataset.useStrategy){
      if(b.dataset.useStrategy){
        el("study-strategy").value=b.dataset.useStrategy;
        el("study-receiver").value="fixture";
      }
      el("study-domain").value=b.dataset.domain||"shop";
      studyEstimate();
      location.hash="study";
    }
  });
  let pageNo=0;
  function paginate(reset=false){
    if(reset)pageNo=0;
    const q=el("queue-query").value.toLowerCase().trim();
    const filter=el("queue-filter").value;
    const nodes=Array.from(el("jobs").querySelectorAll(".job"));
    const items=nodes.filter((node,i)=>{
      const status=state.jobs[i].execution_status;
      const key=["idle","paused","failed"].includes(status)?"pending":
        ["queued","running","pausing","cancelling"].includes(status)?"active":status;
      return (!filter||key===filter)&&node.textContent.toLowerCase().includes(q);
    });
    const pages=Math.max(1,Math.ceil(items.length/5));
    pageNo=Math.max(0,Math.min(pageNo,pages-1));
    const show=new Set(items.slice(pageNo*5,pageNo*5+5));
    nodes.forEach(n=>n.hidden=!show.has(n));
    el("job-count").textContent=`共 ${items.length} 项 · 第 ${pageNo+1} / ${pages} 页`;
    el("job-next").disabled=pageNo===pages-1;
    el("job-prev").disabled=!pageNo;
  }
  el("queue-filter").onchange=el("queue-query").oninput=()=>paginate(true);
  el("job-next").onclick=()=>{pageNo++;paginate();};
  el("job-prev").onclick=()=>{pageNo--;paginate();};

  function open(page,key,slot){
    const group=navGroups.findIndex(x=>Object.hasOwn(x,page));
    const links=navGroups[group];
    document.querySelectorAll("#top-links a").forEach((a,i)=>{
      a.classList.toggle("active",i===group);
      if(i===group)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current");
    });
    const sub=el("subnav");
    sub.hidden=group===0;
    const current=page==="community"&&key==="public"?"community/public":page;
    const tabs=page==="community"||page==="challenges"||page==="counterexamples"?{...links,"community/public":"公共成果"}:links;
    sub.innerHTML=Object.entries(tabs).map(([id,name])=>`<a href="#${id}" ${current===id?'aria-current="page"':''}>${name}</a>`).join("");
    document.title=tabs[current]+" · 协作实验室 · Coop Lab";
    if(page!=="battle")film.pause();
    if(page==="overview")preview().catch(e=>el("preview-slots").textContent="读取失败 · "+e.message);
    if(page==="verification")window.openVerification(key,slot).catch(e=>toast("案例读取失败："+e.message));
    if(page==="results")findings().catch(e=>toast(e.message));
    if(page==="challenges"||page==="counterexamples")challengeUI.open(page,key,slot);
    if(page==="community")communityUI.open(key,slot);
    if(page==="schedule"){shop("unknown");orderView().catch(e=>toast(e.message));}
    if(page==="battle")battle();
    if(page==="cli")cliCase("saved");
    if(page==="queue")paginate();
    if(page==="selector-lab")studioUI.selection(key).catch(e=>toast(e.message));
    window.scrollTo(0,0);
  }
  window.labUI={open,paginate,switchPanel,showResult};
})();
