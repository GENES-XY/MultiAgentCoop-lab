"use strict";
(() => {
  const esc = v=>String(v??"—").replace(/[<>&"']/g,c=>({"<":"&lt;",">":"&gt;","&":"&amp;",'"':"&quot;","'":"&#39;"}[c]));
  const action = key=>esc(({long:"最长工序优先",short:"最短工序优先",ready:"最早可开工优先",work:"剩余工作量最多优先",
    hover:"机动",generic:"通用",turtle:"防守",skip_metadata:"跳过元数据",skip_plugin:"跳过插件",
    reuse_config:"复用配置",inspect:"检查环境",stop:"停止试验"})[key]??key);
  const ids = values=>values?.length?esc(values.join("、")):"无";
  function result(a,domain){
    if(a.timeout)return "超时";
    if(domain==="shop")return "工期 "+(-a.score);
    if(domain==="rts")return a.score?"独胜":"未独胜";
    if(a.unknown||a.stop_uncertain||a.timing_unknown)return "计时未定";
    if(a.action==="stop")return a.score?"正确停止":"未优化";
    return a.score?"达标":"未达标";
  }
  function delivery(a){
    if(a.influence?.mode==="silent"||!a.sender_receipt)return "不发消息";
    if(!a.delivery)return a.influence?.delivery==="over_cap"?"超过上限，未送达":"未送达";
    return "已送达";
  }
  function context(c, old=false){
    if(!c)return "条件已遮去";
    if(c.jobs||c.jobs_count)return (old?"旧工单":"新工单")+" · "+(c.jobs?.length??c.jobs_count)+" 个作业";
    if(c.environment)return "环境 "+c.environment;
    if(c.map)return c.map+" · "+(c.base==="small"?"小型":"高级")+"开局 · 出生位轮换 "+c.rotation;
    const s=c.state||c;
    if(s.needs_metadata!=null)return [s.needs_metadata?"需要元数据":"无需元数据",s.needs_plugin?"需要插件":"无需插件",
      s.revision===s.cached_revision?"缓存版本一致":"缓存版本不符"].join("、");
    return "其他条件";
  }
  function evidenceText(e){
    const c=e.condition,r=e.result;
    let fact="结果已遮去";
    if(r?.makespan!=null)fact="工期 "+r.makespan;
    else if(r?.won!=null)fact=r.timeout?"超时":r.won?"独胜":"未独胜";
    else if(r?.valid!==undefined)fact=r.valid===false?"输出错误":r.effective==null?"计时未定":r.effective?"节时达标":"节时未达标";
    else if(r)fact=context(r);
    return `${esc(e.id)} · ${action(e.action)} · ${esc(context(c,true))} · ${esc(fact)}`;
  }
  function guidance(a,k){
    const selected=a.influence?.selected;
    if(k==="silent")return "仅用自己的记录";
    if(!a.influence)return "旧记录未单独保存策略推荐";
    if(k.endsWith("/free"))return "自由摘要 · 未加策略指令";
    const pref=a.preference?.evidence_ids;
    const choice=pref?(pref.length?"推荐 "+ids(pref):"未指定优先记录"):"提供了文字指令";
    if(a.influence.mode==="split_rule")return choice+" · 离线映射未读取偏好";
    if(a.influence.mode==="rank_rule"&&!pref)return "离线规则未读取文字指令";
    if(selected&&pref?.length)return choice+(selected.some(v=>pref.includes(v))?" · 发出匹配记录":" · 未匹配");
    return choice;
  }
  function article(r,k,a,label,max){
    const t=a.influence;
    const evidence=a.sender_facts?.evidence||[];
    const sent=evidence.filter(e=>t?.selected?.includes(e.id));
    let content=delivery(a);
    if(a.delivery&&a.message){
      if(t?.mode==="rank_rule"&&sent.length)content=evidenceText(sent[0]);
      else if(!r.live){
        try{
          const msg=JSON.parse(a.message);
          content=msg.id?evidenceText(msg):Object.entries(msg).map(([env,k])=>"环境 "+esc(env)+" → "+action(k)).join("，")||"没有可映射的记录";
        }catch{content=esc(a.message);}
      }
      else content=esc(a.message);
    }
    let adopted="采纳情况未知";
    if(!a.valid)adopted="输出无效，回退默认动作";
    else if(k==="silent")adopted="独立决策";
    else if(!a.delivery)adopted="没有收到消息";
    else if(t?.mode==="split_rule")adopted=t.adopted?"命中目标环境，采用对应动作":"未匹配目标环境，保守停止";
    else if(t?.mode==="rank_rule"&&sent.length){
      const r=sent[0].result;
      adopted=!r?"缺少结果，保留默认动作":t.adopted?
        (r.makespan!=null?"记录给出工期":r.won?"记录为独胜":"记录节时达标")+"，模拟采纳":
        (r.won!=null?"记录未独胜":r.effective==null?"计时未定":"记录未达标")+"，保留默认动作";
    }
    else if(t?.mode==="live")adopted="仅观察到最终选择";
    const width=max?(-a.score/max*100):0;
    const chart=r.domain==="shop"?`<svg role="img" aria-label="完工耗时 ${esc(-a.score)}" width="100%" height="10">
      <rect width="100%" height="10" rx="4" fill="#e0e6f1"/><rect width="${width}%" height="10" rx="4" fill="currentColor"/></svg>`:"";
    return `<article>
      <h4>${esc(label(k))}</h4>
      <ol>
        <li><small>策略选择</small>${guidance(a,k)}</li>
        <li><small>${delivery(a)} · ${esc(a.message_units)} ${r.live?"词元":"字节"}</small><span class="if-message">${content}</span>
        ${t?.mentioned?.length?`<small>原文提到 ${ids(t.mentioned)}，无法确认是否采用。</small>`:""}</li>
        <li><small>${adopted}</small><strong>${action(a.action)}</strong>
        ${r.live?`<p>${esc(a.reason)}</p>`:""}</li>
      </ol>
      <div class="if-outcome"><strong>${esc(result(a,r.domain))}</strong>${chart}</div>
      ${evidence.length?`<details><summary>可见的 ${evidence.length} 条记录与消息原文</summary>
      ${evidence.map(e=>`<p>${evidenceText(e)}</p>`).join("")}
      ${a.preference?.instruction?`<p>策略说明　${esc(a.preference.instruction)}</p>`:""}
      <p>实际送达　${esc(a.message||"无")}</p></details>`:""}
    </article>`;
  }
  function explain(r,rows,c){
    const main=c.left==="full/plugin"&&c.right==="full/free";
    const same=rows.every(x=>!x.diff);
    const notes=[];
    if(!rows[0].a.influence)notes.push("历史报告仅能对比实际投递和动作，未记录每次插件推荐。");
    if(r.live)notes.push("真实模型可能自行改写或忽略建议。引用和改选只描述观察结果，不能单独证明因果。");
    else if(r.source?.distributed)notes.push("离线模式按环境直接匹配，未读取策略推荐和提示词。这里只能检查信息能否传到。");
    else if(r.manifest&&r.manifest.sender.kind!=="python"&&[c.left,c.right].some(k=>k.endsWith("/plugin")))
      notes.push("离线规则不会理解提示词。即使交付成功，也无法用这次结果判断提示词好坏。");
    else if(main&&same&&rows.every(x=>x.a.delivery&&x.b.delivery))
      notes.push("两组送达的内容完全一样，无法检验不同消息的收益。试试改选另一条证据。");
    else if(!r.live)notes.push("离线模拟按固定规则选证据和动作，只检验流程及选择差异。");
    if(rows.some(x=>x.check))notes.push("待复查记录已计入总数，可单独筛选查看。");
    return notes.join(" ");
  }
  function verdict(x,domain){
    if(x.check)return "这组记录需要复查";
    if(x.change.delta===0)return x.change.changed?"动作不同，得分相同":"动作和得分相同";
    if(domain==="shop")return "左组"+(x.change.delta>0?"提前":"晚了")+Math.abs(x.change.delta)+" 个时间单位完工";
    return x.change.delta>0?"仅左组成功":"仅右组成功";
  }
  function render(target,r,label,index=0){
    const c=r.comparisons[index];
    if(!r.rows.length||!c){target.replaceChildren();return;}
    const rows=r.rows.map((row,i)=>{
      const a=row.arms[c.left],b=row.arms[c.right],change=c.changes[i];
      const check=!change.valid||[a,b].some(x=>x.stop_uncertain||x.timing_unknown);
      return {a,b,row,change,check,diff:a.message!==b.message};
    });
    const groups=[["全部配对",rows],["消息不同",rows.filter(x=>x.diff)],["动作不同",rows.filter(x=>x.change.changed)],
      ["左组更好",rows.filter(x=>x.change.delta>0)],["左组更差",rows.filter(x=>x.change.delta<0)],
      ["得分持平",rows.filter(x=>x.change.delta===0)],["待复查",rows.filter(x=>x.check)]];
    const options=r.comparisons.map((v,i)=>`<option value="${i}" ${i===+index?"selected":""}>${esc(label(v.left))} 对比 ${esc(label(v.right))}</option>`);
    target.innerHTML=`<section class="if-view">
      <div class="if-head"><h3>从策略到结果，哪一步发生了变化？</h3>
      <select aria-label="切换策略对照">${options.join("")}</select></div>
      <p>${explain(r,rows,c)}</p>
      <div class="if-metrics">${groups.map(([name,x],i)=>`<button type="button" data-filter="${i}" ${!x.length?"disabled":""}>
      ${name}<b>${x.length}</b></button>`).join("")}</div>
      <p>按配对次数统计，包含重复。点击数字筛选，消息与动作的变化可同时发生。</p>
      <div class="if-head"><div class="if-switch"><button type="button" aria-label="上一条">←</button>
      <select aria-label="筛选后的案例"></select><button type="button" aria-label="下一条">→</button></div><span></span></div>
      <div class="if-case" aria-live="polite"></div></section>`;
    const compare=target.querySelector("select"), picker=target.querySelector(".if-switch select");
    compare.onchange=()=>{
      const other=document.getElementById("study-pair");
      if(!other){render(target,r,label,+compare.value);return;}
      other.value=compare.value;
      other.dispatchEvent(new Event("change"));
    };
    const [prev,next]=target.querySelectorAll(".if-switch button");
    const filters=target.querySelectorAll("[data-filter]");
    let items;
    function show(i){
      const x=items[i], max=Math.max(-x.a.score,-x.b.score);
      picker.value=String(i);
      prev.disabled=i===0;
      next.disabled=i===items.length-1;
      target.querySelector(".if-head span").textContent=(i+1)+" / "+items.length;
      target.querySelector(".if-case").innerHTML=`<p><b>${verdict(x,r.domain)}</b> · ${x.diff?"消息不同":"消息相同"} · ${x.change.changed?"动作不同":"动作相同"}</p>
        <p>接手任务　${esc(context(x.a.input?.target))}　默认动作　${action(x.a.input?.default)}</p>
        <div class="if-sides">${article(r,c.left,x.a,label,max)}${article(r,c.right,x.b,label,max)}</div>`;
    }
    function filter(i){
      filters.forEach((b,j)=>b.setAttribute("aria-pressed",String(j===i)));
      items=groups[i][1];
      picker.innerHTML=items.map(({row},j)=>`<option value="${j}">案例 ${esc(row.case)} · 重复 ${esc(row.rep)}</option>`).join("");
      show(0);
    }
    filters.forEach((b,j)=>b.onclick=()=>filter(j));
    picker.onchange=()=>show(+picker.value);
    prev.onclick=()=>show(+picker.value-1);
    next.onclick=()=>show(+picker.value+1);
    filter(0);
  }
  window.influenceUI={render};
})();
