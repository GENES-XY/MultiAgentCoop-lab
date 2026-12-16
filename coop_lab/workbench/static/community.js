"use strict";
window.communityUI=(()=>{
  const root=$("community"), kinds={strategy:"策略",review:"复验",example:"反例"};
  const modes={matched:"结果一致",different:"结果不一致",incompatible:"评测条件不同",needs_review:"质量待复查"};
  const refs={largest:"最大输入优先",diverse:"分歧优先","full/free":"自由摘要",silent:"不发消息"};
  const domains={selector:"代码核验",shop:"车间排程",rts:"即时战略",cli:"CLI 排障"};
  const units={selector:"通过率",shop:"平均工期",rts:"独胜率",cli:"有效优化率"};
  const plan={selector:"311 道题 · 21,128 个划分 · 四组基线",rts:"8 个历史现场 · 2 张地图 · 七组对照",
              shop:"6 对工单 · 七组对照",cli:"18 个案例 · 合成耗时 · 七组对照"};
  const pick=x=>db.items.find(r=>r.item.id===x);
  const domain=c=>tasks.find(t=>t.id===c).domain;
  const go=i=>`#community/${i.challenge}/${i.id}`;
  const related=id=>db.items.filter(r=>r.item.ref===id);
  const getReview=r=>r.item.kind==="review"&&r.job&&r.verdict==="matched";
  const nameField=()=>`<label>你的署名<input name="author" value="${esc(alias)}" maxlength="32" required placeholder="昵称或 GitHub 用户名"></label>`;
  const noteField=what=>`<label>${what}<textarea name="note" rows="3" maxlength="500" required placeholder="只写可公开的内容，最多 500 字"></textarea></label>`;
  const reportLink=id=>id?`<button type="button" class="ch-link quiet-button" data-report="${esc(id)}">打开本机报告 ↗</button>`:"";
  function status(r){
    if(r.item.kind==="example")return r.item.ref?"退步线索":"封存记录已核对";
    if(r.item.kind==="review")return r.job?modes[r.verdict]:"仅外部回执";
    const local=related(r.item.id).filter(x=>x.job&&x.item.kind==="review");
    if(local.some(x=>x.verdict==="different"))return "复验有差异";
    if(local.length)return local.every(getReview)?"本机复验一致":"需核对复验";
    return r.job?"本机原始报告":"待本机复验";
  }
  const code=s=>`<details class="co-code"><summary>查看策略源码 · ${esc(ui(s.kind))}</summary><pre>${esc(s.source)}</pre></details>`;
  const head=(name,back="#community")=>`<div class="titleline"><h1>${name}</h1><a href="${back}" class="ch-link">← 返回贡献列表</a></div>`;
  const foot='<p class="ch-foot">仅在本机保存 · 通过 JSON 文件交换。署名由参与者填写，内容校验不认证身份。离线结果用于复现流程和诊断行为。</p>';
  let tasks, db, generation=0, alias="", filter="", word="";
  const run=fn=>guarded(async e=>{
    e.preventDefault();
    const form=e.currentTarget, button=e.submitter||form;
    if(button.disabled)return;
    button.disabled=true;
    try{
      const data=form.tagName==="FORM"?Object.fromEntries(new FormData(form)):{};
      if(data.author)alias=data.author.trim();
      await fn(data);
    }finally{button.disabled=false;}
  });

  function evidence(e){
    const code=e.slot!==undefined;
    const move=k=>code?"输入 "+k:ui(k);
    return `${code?"题 ":""}${esc(e.key)}${code?" · 划分 "+(e.slot+1):""}　${esc(move(e.actual))} → ${esc(move(e.better))}（${refs[e.against]}）`;
  }
  function scores(i){
    const d=domain(i.challenge), code=d==="selector",shop=d==="shop",r=i.result;
    const n=v=>Number(v).toFixed(2)+(shop?"":"%");
    const delta=(r.score-r.base)*(shop?-1:1);
    const scale=shop?Math.max(1,+r.score,+r.base):100;
    const bar=(v,color)=>`<svg width="100%" height="6" aria-hidden="true"><rect width="100%" height="6" fill="#e1e5f2"/>
       <rect width="${Math.min(100,Math.max(0,100*v/scale))}%" height="6" fill="${color}"/></svg>`;
    return `<div class="co-scores">
      <div><small>${units[d]} · 投稿策略</small><strong>${n(r.score)}</strong>${bar(r.score,"#5551d6")}</div>
      <div><small>${code?"分歧优先":"自由摘要模拟"}</small><strong>${n(r.base)}</strong>${bar(r.base,"#099483")}</div>
      <div><small>${shop?(delta<0?"工期延长":"节省工期"):"差值 · 百分点"}</small><strong class="${delta<0?"ch-negative":"ch-positive"}">${shop?Math.abs(delta).toFixed(2):(delta>0?"+":"")+delta.toFixed(2)}</strong></div>
      <div><small>${code?"平均核验时间":"平均消息长度"}</small><strong>${Number(r.cost).toFixed(code?3:1)} <small>${code?"秒":"字节"}</small></strong></div>
    </div>`;
  }
  function headline(r){
    const i=r.item,s=pick(i.ref)?.item.strategy;
    return i.kind==="strategy"?esc(i.strategy.name):i.kind==="review"?esc(s.name):evidence(i.evidence);
  }
  function board(cid){
    const all=db.items, count=k=>all.filter(r=>r.item.kind===k).length;
    const versions=state.versions.filter(v=>v.receipt.challenge);
    const authors=new Set(all.map(r=>r.item.author.toLowerCase()));
    root.innerHTML=`<div class="titleline"><h1>社区贡献</h1>
       <div class="action-row">
       <a class="button secondary" href="#community/import">导入贡献包</a>
       <a class="button primary" href="#community/new/${cid}">＋ 提交策略</a></div></div>
      <section class="co-banner">
        <div><b>本地协作 · ${authors.size} 位署名者</b><h2>一次提交，多人复验</h2>
        <p>下载 JSON 贡献包发给组员。组员在自己的电脑上导入、复验，再把带回执的贡献包发回来。记录只保存在本机。</p>
        <details><summary>可选 · 预览本机审核流程</summary><p>另开终端运行 <code>python -m coop_lab.hub</code>，再打开<a class="ch-link" target="_blank" rel="noopener" href="http://127.0.0.1:8768/#${cid==="all"?"home":"c/"+cid}">本机协作区 ↗</a>。</p></details></div>
        <div class="co-numbers">${Object.entries(kinds).map(([k,label])=>`<button data-kind="${k}" aria-pressed="${filter===k}">
          <strong>${count(k)}</strong><b>${label}记录</b></button>`).join("")}</div></section>
      <div class="co-tools"><select id="co-task" aria-label="按研究挑战筛选"><option value="all">全部挑战</option>
        ${tasks.map(t=>`<option value="${t.id}" ${cid===t.id?"selected":""}>#${t.id} · ${esc(t.title)}</option>`).join("")}</select>
        <input type="search" aria-label="搜索贡献" id="co-find" value="${esc(word)}" placeholder="搜索署名、策略、题号或说明">
        <button class="secondary" id="co-reset">全部记录</button></div>
      <div id="co-feed"></div>
      <div class="section-title"><h2>从哪里开始</h2><span>${versions.length} 个本机挑战版本</span></div>
      <div class="co-guide">
       <a href="#challenges${cid==="all"?"":"/"+cid}"><span>01</span><b>参加挑战 ↗</b>保存策略，跑一次标准评测。</a>
       <a href="#community/import"><span>02</span><b>复现他人的策略 ↗</b>导入文件，核对源码，署名复验。</a>
       <a href="#counterexamples"><span>03</span><b>贡献一个反例 ↗</b>选择真实划分，解释何时失效。</a>
      </div>${foot}`;
    function update(){
      const match=all.filter(r=>{
        const i=r.item;
        return (cid==="all"||i.challenge===cid)&&(!filter||filter===i.kind)&&
          [i.author,i.note,i.strategy?.name,i.evidence?.key,pick(i.ref)?.item.strategy.name].join(" ").toLowerCase().includes(word.trim().toLowerCase());
      });
      $("co-feed").innerHTML=`<div class="ch-between"><b>${filter?kinds[filter]+"记录":"贡献记录"} · ${match.length}</b><small>按本机收录时间排序 · 当前列表中 ${match.filter(getReview).length} 条本机复验一致</small></div>
        ${match.map(r=>`<a class="co-row" href="${go(r.item)}"><b class="co-type ${r.item.kind}">${kinds[r.item.kind]}</b>
          <div><strong>${headline(r)}</strong><small>#${r.item.challenge} · ${esc(r.item.author)} · ${new Date(r.created*1000).toLocaleString("zh-CN",{hour12:false})}</small></div>
          <span>${status(r)}　↗</span></a>`).join("")||`<div class="co-empty">${all.length?"没有匹配的记录，可切换挑战或清空筛选。":"这里还没有贡献。可以从研究挑战开始，也可以导入组员发来的贡献包。"}</div>`}`;
    }
    root.querySelectorAll("[data-kind]").forEach(b=>b.onclick=()=>{
      filter=filter===b.dataset.kind?"":b.dataset.kind;
      root.querySelectorAll("[data-kind]").forEach(x=>x.setAttribute("aria-pressed",String(filter===x.dataset.kind)));
      update();
    });
    $("co-find").oninput=e=>{word=e.target.value;update();};
    $("co-task").onchange=e=>location.hash="community/"+e.target.value;
    $("co-reset").onclick=()=>{filter=word="";if(cid!=="all")location.hash="community/all";else board("all");};
    update();
  }

  async function launch(body){
    const job=await api("/api/community-prepare",body);
    await api("/api/control",{id:job.id,action:"start"});
    await refresh();
    if(body.ref)await open(pick(body.ref).item.challenge,body.ref);
    else if(location.hash==="#community/new/"+body.version)await open("new",body.version);
    else location.hash="community/new/"+body.version;
  }
  function submit(key){
    const scoped=tasks.some(t=>t.id===key);
    const versions=[...state.versions].reverse().filter(v=>v.receipt.challenge&&(!scoped||v.receipt.challenge===key));
    const current=versions.find(v=>v.id===key)||versions.find(v=>v.receipt.challenge===key)||versions[0];
    if(!current){
      root.innerHTML=head("提交策略")+`<div class="co-box"><h2>先保存一个挑战版本</h2>
       <p>从挑战进入工作台，上传或修改策略，调试通过后保存。这里可补跑标准对照。</p>
       <a class="button primary" href="#challenges${tasks.some(t=>t.id===key)?"/"+key:""}">前往挑战大厅 →</a></div>`;
      return;
    }
    const jobs=state.jobs.filter(j=>j.spec.version===current.id);
    const done=jobs.find(j=>db.ready.includes(j.id)),busy=jobs.find(j=>["running","queued"].includes(j.execution_status));
    const s=current.strategy,cid=current.receipt.challenge;
    root.innerHTML=head("提交策略","#community/"+cid)+`<section class="co-columns">
      <div class="co-box"><h2>选择挑战版本</h2><select id="co-version" aria-label="本机挑战版本">
        ${versions.map(v=>`<option value="${v.id}" ${v===current?"selected":""}>#${v.receipt.challenge} · ${esc(v.strategy.name)} · ${v.id.slice(-6)}</option>`).join("")}
      </select>
      <p>${plan[current.domain]} · API ¥0</p>${code(s)}
      ${done?`<p class="ch-positive">✓ 已完成标准对照 · ${done.id.slice(-6)} ${reportLink(done.id)}</p>`:
        busy?'<a class="ch-link" href="#queue">正在评测，查看进度 →</a>':
        '<p>尚无当前版本的标准离线报告。先跑完对照，系统会自动读取成绩。</p><button class="primary" id="co-trial">运行标准对照 · ¥0</button>'}
      </div>
      <form class="co-box" id="co-submit"><h2>写下你的做法</h2><fieldset ${done?"":"disabled"}>${nameField()}${noteField("试图解决什么问题，有什么局限？")}</fieldset>
      <p class="ch-hint">提交会保存源码、署名、这段说明和结果摘要。请检查是否含隐私或密钥。只保存到本机，随后可下载分享。</p>
      <button class="primary" ${done?"":"disabled"}>提交至本机社区</button></form></section>`;
    $("co-version").onchange=e=>location.hash="community/new/"+e.target.value;
    if($("co-trial"))$("co-trial").onclick=run(()=>launch({version:current.id}));
    $("co-submit").onsubmit=run(async data=>{
      const item=await api("/api/community-submit",{...data,job:done.id});
      location.hash=go(item);
    });
    if(busy&&!done)watch(busy.id);
  }

  function importForm(){
    root.innerHTML=head("导入贡献包")+`<section class="co-box co-narrow"><h2>从组员的工作区导入</h2>
       <p>选择平台导出的 JSON 文件，最多 2 MB。可先检查内容。导入仅登记材料，不运行其中的策略。</p>
       <input id="co-file" type="file" aria-label="选择贡献包" accept=".json,application/json">
       <button class="secondary" id="co-demo">预览排程示例 · 含复验和反例</button>
       <div id="co-import-preview" aria-live="polite"></div></section>`;
    const area=$("co-import-preview");
    $("co-demo").onclick=run(async()=>{
      $("co-file").value="";
      show(await api("/api/community-sample"));
    });
    $("co-file").onchange=guarded(async e=>{
      area.replaceChildren();
      const f=e.target.files[0];
      if(!f)return;
      if(f.size>2000000)throw Error("文件超过 2 MB。");
      show(JSON.parse(await f.text()));
    });
    function show(pack){
      const i=pack.items?.[0];
      if(!i||pack.format!=="coop-lab-contribution-1")throw Error("请选择社区贡献包，复验单或实验报告请在原页面查看。");
      area.innerHTML=`<h3>${esc(i.strategy?.name||"反例说明")}</h3>
        <p>挑战 #${esc(i.challenge)} · ${esc(i.author)} · 共 ${pack.items.length} 条记录</p>
        <details><summary>核对全部内容</summary><pre>${esc(pretty(pack))}</pre></details>
        <button class="primary" id="co-import">校验并导入</button>`;
      $("co-import").onclick=run(async()=>{
        const item=await api("/api/community-import",pack);
        location.hash=go(item);toast("已校验收录，重复记录自动合并。");
      });
    }
  }

  function exampleForm(source, options){
    return `<form id="co-example"><h2>贡献反例</h2>${source}
      ${options?`<select id="co-loss" name="evidence" aria-label="选择退步现场">${options.map(e=>`<option value="${e.hash}">${evidence(e)}</option>`).join("")}</select>`:""}
      ${nameField()}${noteField("这条策略在什么情况下失效？")}<button class="primary">提交反例</button></form>`;
  }
  function bindExample(fields){
    $("co-example").onsubmit=run(async data=>{
      const item=await api("/api/community-example",{...data,...fields});
      location.hash=go(item);
    });
  }
  async function caseForm(key,id){
    const [task,part]=key.split(":");
    const r=await api("/api/counterexample?"+query({key:task,slot:Number(part)-1}));
    if(id!==generation)return;
    const back=`#counterexamples/${r.key}/${r.slot+1}`;
    root.innerHTML=head("从反例库贡献","#community")+`<div class="co-box co-narrow">
      ${exampleForm(`<p><a class="ch-link" href="${back}">题 ${r.key} · 划分 ${r.slot+1} ↗</a>　同一沙箱复验</p>
      ${["diverse","largest"].map(k=>{const o=r.outcomes.find(x=>x.id===r[k]);return `<p>${refs[k]}　输入 ${o.id} → 稿 ${o.choice}　<b class="${o.passed?"ch-positive":"ch-negative"}">${o.passed?"通过":"未通过"}</b></p>`;}).join("")}`)}
      </div>`;
    bindExample({key:r.key,slot:r.slot});
  }
  async function download(ref){
    const pack=await api("/api/community-export?"+query({ref}));
    const a=document.createElement("a");
    a.download="coop-lab-"+pack.items[0].challenge+"-"+ref.slice(0,10)+".json";
    a.href=URL.createObjectURL(new Blob([JSON.stringify(pack)],{type:"application/json"}));
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  function detail(row){
    const i=row.item, parent=pick(i.ref),cid=i.challenge,d=domain(cid);
    const records=related(i.id), local=records.find(r=>r.job&&r.item.kind==="review");
    const pending=db.pending.filter(a=>a.ref===i.id);
    const busy=pending.find(a=>["queued","running"].includes(a.status));
    const isStrategy=i.kind==="strategy",e=i.evidence;
    const title=isStrategy?esc(i.strategy.name):i.kind==="example"?"反例 · "+esc(e.key):"独立复验";
    const showPair=(a,b)=>`<div class="co-match">${[["评测条件","design"],["逐题结果","decisions"],["得分","score"],["基线","base"],["成本","cost"],["质量","quality"]].map(([name,k])=>
      `<span class="${a[k]===b[k]?"ok":"warn"}">${a[k]===b[k]?"✓":"≠"} ${name}</span>`).join("")}</div>`;
    root.innerHTML=head("贡献详情","#community/"+cid)+`<div class="co-columns">
      <section class="co-box"><div class="ch-between"><a class="ch-link" href="#challenges/${cid}">#${cid} · ${domains[d]} ↗</a>
        <b class="co-type ${i.kind}">${status(row)}</b></div><h2>${title}</h2>
        <small>${esc(i.author)} · 本机收录于 ${new Date(row.created*1000).toLocaleString("zh-CN")}</small>
        ${parent?`<p>关联策略　<a class="ch-link" href="${go(parent.item)}">${esc(parent.item.strategy.name)} ↗</a></p>`:""}
        ${i.note?`<p class="co-note">${esc(i.note)}</p>`:""}
        ${i.result?`<p>${plan[d]} · ${row.job?"本机报告":local?"投稿人报告，复验对照见下方":"外部声明，待本地核对"}</p>
          ${scores(i)}
          ${i.result.quality!=="pass"?"<p>实验质量需复查，请检查交付或超时情况。</p>":""}
          <small>${d==="selector"?"按题等权 · 使用历史核验用时":"完整证据组 · 模拟接收者 · 每条最多 256 字节"}</small>`:""}
        ${i.strategy?code(i.strategy):""}
        ${i.strategy?.kind==="prompt"?'<p>离线规则无法判断提示词语义质量。</p>':""}
        ${i.kind==="review"?`<h3>与投稿结果对照 · ${modes[row.verdict]}</h3>${showPair(parent.item.result,i.result)}
         <p>${row.job?"本机已运行独立任务。":"这是导入的复验回执，只展示文件中记载的结果。"}</p>`:""}
        ${e?`<p>${evidence(e)}</p><p>${e.slot!=null?"原选稿未通过，换用对照输入后通过。":"落后 "+e.loss+(d==="shop"?" 个工期单位":" 个百分点")}</p>
          ${!i.ref?`<a class="ch-link" href="#counterexamples/${e.key}/${e.slot+1}">逐项回看验收 →</a>`:
            '<div id="co-proof" class="ch-hint">等待本机报告核对</div>'}`:""}
        <details><summary>内容编号与校验信息</summary><pre>${esc(pretty(i))}</pre></details>${reportLink(row.job)}
      </section>
      <section class="co-box"><h2>分享与复验</h2>
        <p>分享文件包含${i.ref||isStrategy?"策略源码、成绩摘要、关联回执和反例":"封存划分的选点对照及说明"}。请先检查公开内容。</p>
        <button class="secondary" id="co-export">下载贡献包 ↓</button>
        ${isStrategy?`<p>收到组员的回执后，在<a class="ch-link" href="#community/import">导入贡献包</a>中合并记录。</p>`:""}
        ${isStrategy?`<hr><h3>用本机评测器重跑</h3>
          <p>用另一位参与者的署名开启新的离线任务，比对评测条件、结果与成本。API ¥0。</p>
          ${busy?'<a class="ch-link" href="#queue">复验中 · 查看运行进度 →</a>':
            `<form id="co-repeat">${nameField()}<button class="primary">启动独立复验</button></form>`}
          ${pending.filter(x=>x.status!=="queued"&&x.status!=="running").map(x=>`<p><a class="ch-link" href="#queue">${esc(x.author)} · ${x.status==="succeeded"?"评测版本已变更":esc(ui(x.status))} ↗</a> ${esc(x.error||"")}</p>`).join("")}
          ${local?`<h3>最近一次本机复验 · ${modes[local.verdict]}</h3>${showPair(i.result,local.item.result)}
           <a class="ch-link" href="${go(local.item)}">查看复验记录 →</a>`:""}
          ${row.job||local?'<hr><div id="co-case-panel"><button id="co-mine" class="secondary">查找策略退步案例</button></div>':""}`:""}
      </section></div>
      ${isStrategy?`<div class="co-box co-log"><h2>关联复验与反例 · ${records.length}</h2>
        ${records.map(x=>`<a class="co-row" href="${go(x.item)}"><b class="co-type ${x.item.kind}">${kinds[x.item.kind]}</b>
          <div><strong>${esc(x.item.author)}</strong><small>${x.item.kind==="review"?x.job?"本机任务":modes[x.verdict]:evidence(x.item.evidence)}</small></div>
          <span>${status(x)}　↗</span></a>`).join("")||'<p>暂无关联记录。组员复验或补充反例后，导入对方回传的贡献包即可汇总。</p>'}</div>`:""}${foot}`;
    $("co-export").onclick=run(()=>download(i.id));
    if($("co-repeat")){
      if(alias===i.author)$("co-repeat").elements.author.value="";
      $("co-repeat").onsubmit=run(data=>launch({ref:i.id,...data}));
    }
    if($("co-mine"))$("co-mine").onclick=run(async()=>{
      const panel=$("co-case-panel");
      $("co-mine").textContent="核对真实退步现场…";
      let options;
      try{options=await api("/api/community-losses?"+query({ref:i.id}));}
      catch(err){if(panel.isConnected)$("co-mine").textContent="重试查找退步案例";throw err;}
      if(!panel.isConnected)return;
      panel.innerHTML=options.length?exampleForm(`<p>${new Set(options.map(x=>x.key)).size} 个任务中有 ${options.length} 项退步对照。${d==="selector"?"每题每种对照只列首个失败划分。":"只列完整证据下输给自由摘要或不交流的案例。"}</p>`,options):
        "<p>这批任务中未找到输给所选对照的案例。</p>";
      if(options.length)bindExample({ref:i.id});
    });
    if($("co-proof")){
      const proof=$("co-proof");
      api("/api/community-proof?"+query({ref:i.id})).then(data=>{
        if(!data.replayed){proof.textContent="本机结果未支持这条反例";return;}
        proof.innerHTML=`<b class="ch-positive">✓ 已在本机复现这个退步案例</b>
          <div class="co-scores">${data.pair.map((x,k)=>`<div><b>${k?refs[e.against]:"投稿策略"}</b>
            ${d==="selector"?`<strong>稿 ${x.choice} · ${x.passed?"通过":"未通过"}</strong>核验 ${x.seconds.toFixed(3)} 秒`:
              `<strong>${d==="shop"?"新单工期 "+(-x.score):x.score?"成功":"未成功"}</strong>${esc(ui(x.action))} · ${x.message_units} 字节
              <details open><summary>${d==="shop"?"旧单复盘消息":"实际消息"}</summary><pre>${esc(x.message||"无消息")}</pre></details>`}
          </div>`).join("")}</div>${reportLink(data.job)}`;
      }).catch(err=>proof.textContent=err.message);
    }
    if(busy)watch(busy.job);
  }
  function watch(job){
    const id=generation;
    async function tick(){
      if(id!==generation||root.hidden)return;
      try{
        const data=await api("/api/job?"+query({id:job}));
        if(id!==generation||root.hidden)return;
        if(["running","queued"].includes(data.job.execution_status))setTimeout(tick,1400);
        else{
          await refresh();
          if(id===generation&&!root.hidden)route();
        }
      }catch(err){toast(err.message);}
    }
    setTimeout(tick,1200);
  }
  async function open(key,slot){
    const id=++generation;
    root.innerHTML='<p role="status">核对本机报告和贡献记录…</p>';
    try{
      const [catalog,boardData]=await Promise.all([tasks||api("/api/challenges").then(x=>x.challenges),api("/api/community")]);
      if(id!==generation||root.hidden)return;
      tasks=catalog;db=boardData;
      if(key==="import")importForm();
      else if(key==="new")submit(slot);
      else if(key==="case")await caseForm(slot,id);
      else if(slot&&pick(slot))detail(pick(slot));
      else board(tasks.some(t=>t.id===key)?key:"all");
    }catch(err){
      if(id===generation)root.innerHTML=`<p>无法打开贡献记录 · ${esc(err.message)}</p><a class="ch-link" href="#community">返回社区 →</a>`;
    }
  }
  root.addEventListener("click",guarded(async e=>{
    const b=e.target.closest("[data-report]");
    if(b)await loadNative(b.dataset.report);
  }));
  return {open};
})();
