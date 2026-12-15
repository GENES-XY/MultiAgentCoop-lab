"use strict";
// The selector only sees the inputs. Outcomes and held-out checks are shown after its choice.
(() => {
  const esc = x => String(x).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const names = {custom:"我的策略",parent:"不核验",random:"随机核验",diverse:"分歧优先",largest:"最大输入优先"};
  const status = {pass:"通过",wrong:"答错",timeout:"超时",runtime_error:"运行异常",incomplete:"程序不完整",
    output_limit:"输出超限",invalid_input:"输入无效",memory_limit:"内存超限"};
  const fmt = (x,n=2) => Number(Number(x).toFixed(10)).toLocaleString("zh-CN",{minimumFractionDigits:n,maximumFractionDigits:n});
  const pct = x => fmt(x*100)+"%";
  const sign = x => (x>0?"+":"")+fmt(x);
  const verdict = ok => ok?"通过":"未通过";
  const tone = x => x>0?"sx-up":x<0?"sx-down":"";
  const size = b => b>=1048576?fmt(b/1048576,1)+" MiB":b>=1024?fmt(b/1024,1)+" KiB":fmt(b,0)+" B";

  function preview(target,d,base) {
    const picked = d.outcomes.find(r=>r.id===d.selected);
    const badges = id => [
      id===d.selected?"我的策略":"",
      id===d.diverse?"分歧优先":"",
      id===d.largest?"最大输入":""
    ].filter(Boolean).join(" · ");
    const bench = {
      random:"随机核验的通过概率为 "+pct(d.random_ok),
      parent:"不核验会提交稿 "+esc(d.parent)+"，"+verdict(d.parent_ok)
    };
    if(base==="largest"||base==="diverse"){
      const r=d.outcomes.find(x=>x.id===d[base]);
      bench[base]=names[base]+"选择输入 "+esc(r.id)+"，"+(r.id===picked.id?"与我的选择相同":"提交稿 "+esc(r.choice)+"，"+verdict(r.passed));
    }
    const issue = picked.status!=="ok" ? "核验程序"+esc(status[picked.status]||picked.status)+"，保留原稿" :
      d.matches.length ? "有 "+d.matches.length+" 份候选与核验输出一致" : "没有匹配的候选，保留原稿";
    target.innerHTML=`<div class="sx-demo">
      <div class="sx-summary">
        <div><small>策略选中</small><b>输入 ${esc(d.selected)}</b></div>
        <div><small>${d.parent===d.choice?"保留原稿":"换稿"}</small><b>稿 ${esc(d.parent)} → ${esc(d.choice)}</b></div>
        <div class="${tone(d.passed?1:-1)}"><small>留出测试</small><b>${verdict(d.passed)} · ${d.checked.filter(t=>t==="pass").length}/${d.checked.length}</b></div>
      </div>
      <p>题号 ${esc(d.key)} · ${issue}。${bench[base]||bench.random}。</p>
      <div class="sx-col sx-thead"><span>输入与策略</span><span>大小</span><span>分歧</span><span>选稿及结果</span></div>
      ${d.inputs.map(x=>{
        const r=d.outcomes.find(o=>o.id===x.id);
        return `<div class="sx-col ${x.id===d.selected?"sx-picked":""}">
          <div><b>输入 ${esc(x.id)}</b><small>${badges(x.id)}</small></div>
          <span>${size(x.size)}</span><span>${fmt(x.disagreement,0)} 对</span>
          <span>稿 ${esc(r.choice)} <strong class="${tone(r.passed?1:-1)}">${verdict(r.passed)}</strong></span>
        </div>`;
      }).join("")}
      <p class="sx-sub">策略只核验一组。其余行展示改选该输入后的结果。只有通过全部留出测试才算成功。</p>
      <details><summary>检查策略输入与逐项验收</summary>
        <p>策略执行 ${fmt(d.steps,0)} 步，选中输入的历史核验用时 ${fmt(picked.seconds,3)} 秒。匹配稿号为 ${d.matches.length?esc(d.matches.join("、")):"无"}。</p>
        <p>稿 ${esc(d.choice)} 的留出测试　${d.checked.map((t,i)=>"输入 "+esc(d.hold[i])+" "+esc(status[t]||t)).join("、")}。</p>
        <p>每一对正常输出不同的候选计为一对分歧。下方是策略实际收到的输入。同一行中，相同编号代表同一答案，−1 表示无有效输出。</p>
        <pre>${esc("[\n  "+d.inputs.map(x=>JSON.stringify(x)).join(",\n  ")+"\n]")}</pre>
      </details>
    </div>`;
  }

  function report(target,d,getPreview) {
    const rows=Object.keys(names);
    const pageSize=6;
    let base="random", page=0, current, ticket=0;
    target.innerHTML=`<div class="sx-lab">
      <div class="sx-main">
        <section class="sx-box">
          <h3>${fmt(d.n,0)} 题的平均通过率</h3>
          <p class="sx-sub">选择一种对照，查看差距和逐题结果。</p>
          <div class="sx-chart sx-thead"><span>核验方式</span><span>通过率</span><span>核验用时</span></div>
          ${rows.map(k=>{
            const m=d.methods[k], tag=k==="custom"?"div":"button";
            return `<${tag} class="sx-chart" ${k==="custom"?'':'type="button" data-base="'+k+'"'}>
              <span>${names[k]}</span>
              <span class="sx-rate"><svg width="100%" height="10" aria-hidden="true">
                <rect width="100%" height="10" fill="#e7eaf4" rx="5"/>
                <rect width="${Math.min(100,Math.max(m.rate*100,0))}%" height="10" fill="currentColor" rx="5"/>
              </svg><b>${pct(m.rate)}</b></span>
              <span>${k==="parent"?"—":fmt(m.seconds,3)+" 秒"}</span>
            </${tag}>`;
          }).join("")}
          <p class="sx-sub">${fmt(d.splits,0)} 种划分 · 历史核验费用约 ¥${fmt(d.cost,4)} · 本次回放 ¥${fmt(d.api_cny)}</p>
        </section>
        <section class="sx-box sx-effect" aria-live="polite"></section>
      </div>
      <details class="sx-note"><summary>如何计分和比较成本？</summary>
        <p>每次从 16 份程序中选一份，在同一个沙箱用未参与选稿的测试验收。可核验的策略每次只查一个输入，共用同一份核验程序。随机核验遍历所有可见位置取平均。不核验直接保留原稿。</p>
        <p>先在每题的不同划分上取平均，再对所有题等权平均。95% 区间按题配对重采样。核验用时取自历史执行，选择不同输入的耗时可能不同。成本为历史核验模型费用，已计入重试预留。</p>
        <p>结果用于开发集上的策略探索。在同一批题上反复调整策略后，还需要新题验证。</p>
      </details>
      <div class="sx-tools">
        <h3>哪些题发生了变化？</h3>
        <input type="search" placeholder="搜索题号" aria-label="搜索题号" class="sx-query">
        <select aria-label="按输入规模筛选" class="sx-group"><option value="">全部规模</option><option value="high">高负载</option><option value="small">小输入</option></select>
        <select aria-label="按效果筛选" class="sx-direction"><option value="all">全部结果</option><option value="up">有改善</option><option value="down">有退步</option><option value="tie">持平</option></select>
      </div>
      <div class="sx-cases">
        <div class="sx-box">
          <div class="sx-count"></div>
          <div class="sx-list"></div>
          <div class="sx-page"><button type="button" data-move="-1">上一页</button><span></span><button type="button" data-move="1">下一页</button></div>
        </div>
        <section class="sx-box sx-detail"><div class="sx-question"></div><div class="sx-answer" aria-live="polite"></div></section>
      </div>
    </div>`;
    const root=target.firstElementChild;
    const find=q=>root.querySelector(q);
    const gap=c=>Number((100*(c.rates.custom-c.rates[base])).toFixed(10));
    function summary() {
      for(const node of root.querySelectorAll("[data-base]"))node.setAttribute("aria-pressed",String(node.dataset.base===base));
      const m=d.comparisons[base];
      const effect=m.lo>0?"本批题上，我的策略通过率更高。":m.hi<0?"本批题上，对照的通过率更高。":
        !m.win&&!m.loss?"两种方法在各划分上得到相同的通过结果。":"区间包含 0，目前难以判断哪种策略更好。";
      const changed=base==="parent"?"对照直接提交原稿。":
        m.changes===0?"每个划分的选点都与对照相同。":
        base==="random"?"随机核验与我的选点不同的概率为 "+pct(m.changes/d.splits)+"。":
        "有 "+fmt(m.changes,0)+" 个划分的选点与对照不同。";
      find(".sx-effect").innerHTML=`<h3>我的策略对比${names[base]}</h3>
        <div class="sx-delta ${tone(m.delta)}"><b>${sign(m.delta)}</b> 个百分点</div>
        <p>95% 配对区间　${sign(m.lo)} 至 ${sign(m.hi)}</p>
        <div class="sx-balance">
          <div><small>多通过</small><b class="sx-up">${fmt(m.win)}</b></div>
          <div><small>少通过</small><b class="sx-down">${fmt(m.loss)}</b></div>
          <div><small>净增</small><b>${sign(m.win-m.loss)}</b></div>
        </div>
        <small>按划分取平均，折算成题数后可能有小数。</small>
        <p>${changed}${effect}</p>`;
    }
    async function detail(slot) {
      const request=++ticket;
      const answer=find(".sx-answer");
      answer.textContent="正在载入划分…";
      try{
        const sample=await getPreview(current.key,slot);
        if(ticket===request)preview(answer,sample,base);
      }catch(err){
        if(ticket===request)answer.textContent="无法回放此划分。"+err.message;
      }
    }
    function open(c) {
      current=c;
      for(const row of root.querySelectorAll("[data-case]"))row.setAttribute("aria-pressed",String(c.key===row.dataset.case));
      const slot=c.examples[base], pair=c.comparisons[base];
      const overall=base==="parent"?"":base==="random"?"预计与随机选点不同的比例为 "+pct(pair.changes/c.splits)+"。":
        "选点不同的划分有 "+fmt(pair.changes,0)+" 个。";
      find(".sx-question").innerHTML=`<div class="sx-tools">
        <h3>题号 ${esc(c.key)} · ${c.high?"高负载":"小输入"}</h3>
        <select aria-label="选择要回放的划分" class="sx-split">
          ${Array.from({length:c.splits},(_,i)=>`<option value="${i}" ${slot===i?"selected":""}>划分 ${i+1}${slot===i?" · 示例":c.split===i?" · 探索页":""}</option>`).join("")}
        </select></div>
        <p>全部 ${fmt(c.splits,0)} 种划分　我的策略 ${pct(c.rates.custom)}　${names[base]} ${pct(c.rates[base])}</p>
        <p class="sx-sub">${overall}示例按整体方向挑选差异最大的划分。持平时优先展示策略占优的划分。</p>`;
      find(".sx-split").onchange=e=>detail(Number(e.target.value));
      detail(slot);
    }
    function list(reset=true) {
      if(reset)page=0;
      const search=find(".sx-query").value.trim(), group=find(".sx-group").value, filter=find(".sx-direction").value;
      const items=d.cases.filter(c=>c.key.includes(search)&&(!group||c.high===(group==="high"))&&
        (filter==="all"||filter===(gap(c)>0?"up":gap(c)<0?"down":"tie")))
        .sort((a,b)=>(b.key===search)-(a.key===search)||Math.abs(gap(b))-Math.abs(gap(a)));
      const slice=items.slice(page*pageSize,(page+1)*pageSize);
      find(".sx-count").textContent=items.length?"共 "+items.length+" 题 · 相对"+names[base]+"的差值":"未找到题目，请调整筛选条件。";
      find(".sx-list").innerHTML=slice.map(c=>`<button type="button" data-case="${esc(c.key)}">
        <span>题 ${esc(c.key)}<small>${c.high?"高负载":"小输入"} · ${fmt(c.splits,0)} 种划分</small></span>
        <b class="${tone(gap(c))}">${sign(gap(c))} <small>个百分点</small></b>
      </button>`).join("");
      find(".sx-page").hidden=!items.length;
      find(".sx-page span").textContent=(page+1)+" / "+Math.ceil(items.length/pageSize);
      find('[data-move="-1"]').disabled=page===0;
      find('[data-move="1"]').disabled=(page+1)*pageSize>=items.length;
      find(".sx-detail").hidden=!items.length;
      if(slice.length)open(slice[0]);else ++ticket;
    }
    for(const control of root.querySelectorAll(".sx-tools input,.sx-tools select"))control.oninput=()=>list();
    root.onclick=e=>{
      const b=e.target.closest("button");
      if(!b)return;
      if(b.dataset.base){
        base=b.dataset.base;
        summary();list();
      }else if(b.dataset.move){
        page+=Number(b.dataset.move);
        list(false);
      }else if(b.dataset.case){
        open(d.cases.find(c=>c.key===b.dataset.case));
        if(find(".sx-detail").getBoundingClientRect().top>=find(".sx-list").getBoundingClientRect().bottom)find(".sx-detail").scrollIntoView({block:"start"});
      }
    };
    summary();list();
  }
  window.selectionUI={preview,report};
})();
