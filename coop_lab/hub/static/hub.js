"use strict";
const $=id=>document.getElementById(id);
const labels={strategy:"策略",review:"复验",example:"反例",pending:"待审核",public:"已公开",returned:"退回修改",queued:"排队中",running:"评测中",failed:"评测中断",
  matched:"复验一致",different:"结果有差异",incompatible:"评测条件不同",needs_review:"质量待核对",
  "full/free":"自由摘要模拟",silent:"不交流",diverse:"分歧优先",largest:"最大输入优先",
  short:"最短工序优先",work:"剩余工作最多优先",ready:"最早可开工优先",long:"最长工序优先",
  hover:"机动",turtle:"防守",generic:"通用",stop:"停止试验",skip_metadata:"跳过元数据构建",skip_plugin:"停用可选插件",reuse_metadata:"复用元数据",defer_plugins:"延后插件加载",reuse_config:"复用配置",buffer_output:"缓冲输出",early_scan:"提前结束扫描",dedup_reads:"合并重复读取"};
const info={selector:["代码核验","311 题 · 21,128 个划分","通过率"],shop:["车间排程","6 对工单 · 七组对照","平均工期"],
  rts:["即时战略","8 个历史现场 · 七组对照","独胜率"],cli:["CLI 排障","18 个合成计时现场 · 七组对照","有效优化率"]};
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const when=t=>new Date(t*1000).toLocaleString("zh-CN",{hour12:false});
const link=(to,title,style="")=>`<a class="${style}" href="#${to}">${title}</a>`;
const task=id=>board.tasks.find(x=>x.id===id);
const post=id=>board.records.find(x=>x.id===Number(id));
const visible=()=>board.records.filter(x=>x.status==="public");
const owner=p=>board.me?.name===p.owner;
const eligible=p=>board.me?.reviewer&&!owner(p)&&(!p.parent||!owner(post(p.parent)));
const badge=s=>`<span class="badge ${s}">${labels[s]}</span>`;
const title=p=>p.kind==="strategy"?esc(p.data.strategy.name):p.kind==="review"?"复验 · "+esc(post(p.parent)?.data.strategy.name):"反例 · "+scene(p.data.evidence);
const scene=e=>esc(e.key)+(e.slot==null?"":" · 划分 "+(e.slot+1));
const move=k=>typeof k==="number"?"输入 "+k:esc(labels[k]||k);
let board, timer, messageTimer, serial=0, signup=false;
async function api(path,body){
  const response=await fetch("/api/"+path,body?{method:"POST",headers:{"Content-Type":"application/json","X-Coop-Hub":"1"},body:JSON.stringify(body)}:{});
  const result=await response.json().catch(()=>({}));
  if(!response.ok)throw Error(result.error||(response.status===429?"访问频繁，请稍后重试。":"请求未完成，请稍后重试。"));
  return result;
}
function notify(msg){
  $("notice").textContent=msg;$("notice").hidden=false;
  clearTimeout(messageTimer);messageTimer=setTimeout(()=>$("notice").hidden=true,4800);
}
function account(register=false){
  if(board.github){
    sessionStorage.setItem("after-github",location.hash);
    location.assign("/api/github");
    return;
  }
  signup=register;
  $("auth-error").textContent="";
  $("credentials").elements.password.value="";
  $("credentials").elements.password.autocomplete=register?"new-password":"current-password";
  $("auth-title").textContent=register?"注册参与者账号":"登录协作区";
  $("sign").textContent=register?"创建账号":"登录";
  $("switch").textContent=register?"已有账号，去登录":"注册新账号";
  $("hint").textContent=register?"账号名将用于公开署名。请使用昵称和专用密码，不要输入外部服务的凭据。":"登录后可提交策略、独立复跑和贡献反例。";
  if(!$("access").open)$("access").showModal();
}
$("close").onclick=()=>$("access").close();
$("switch").onclick=()=>account(!signup);
$("credentials").onsubmit=async e=>{
  e.preventDefault();$("sign").disabled=true;
  try{
    await api(signup?"register":"login",Object.fromEntries(new FormData(e.target)));
    e.target.reset();$("access").close();
    await render();
  }catch(error){$("auth-error").textContent=error.message;}
  finally{$("sign").disabled=false;}
};
function nav(page){
  const me=board.me;
  $("tabs").innerHTML=[["home","挑战进展"],["mine","我的贡献"],...(me?.reviewer?[["queue","审核台"]]:[])].map(([key,name])=>
    link(key,name,page===key?"selected":"")).join("");
  $("account").innerHTML=me?`<b>${me.login?"@"+esc(me.login):esc(me.name)}${me.reviewer?" · 审核员":""}</b><button data-action="logout">退出</button>`:
    board.github?'<button data-action="login" class="solid">用 GitHub 登录</button>':
    '<button data-action="login" class="text">登录</button><button data-action="register" class="solid">注册参与</button>';
  $("mode").textContent=(board.https?"HTTPS":"本机 HTTP")+"　·　"+(board.github?"GitHub 认证　·　"+(board.worker_ready?"独立沙箱在线":"独立沙箱离线"):"本机预览，仅限可信策略");
}
function quota(){
  const q=board.quota;
  if(!q)return "";
  const usage=(name,n,max)=>`<div><label>${name} <b>${n} / ${max}</b><progress value="${n}" max="${max}"></progress></label></div>`;
  return `<section class="quota" aria-label="我的资源用量">
   <div><b>我的用量</b><small>署名　${esc(board.me.name)}</small></div>
   ${usage("24 小时贡献",q.posts,q.post_limit)}${usage("24 小时评测",q.runs,q.run_limit)}${usage("排队和运行",q.active,q.active_limit)}
   <small>策略、复验和反例都算贡献。策略通过审核或发起复验时计入评测，中断也计次。</small></section>`;
}
function icon(id){
  const paths={"001":"M4 6h17M4 13h11M4 20h6M18 20l3 3 6-9","002":"M3 7h5q5 0 7 7t7 7h5m-5-5 5 5-5 5M3 21h5q3 0 4-3m5-9q1-2 5-2h5m-5-5 5 5-5 5",
    "003":"M4 6h12M11 14h14M5 22h7m6 0h7","004":"M3 23l7-10 3 5 5-11 9 16zM18 7V2h6v4h-6","005":"M3 5l9 9-9 9m12-1h11"};
  return `<span class="symbol s${id}"><svg viewBox="0 0 30 28" width="26" height="26" fill="none" stroke="currentColor" stroke-width="${id==="003"?4:2}" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[id]}"/></svg></span>`;
}
function metric(n,label){return `<div><strong>${n}</strong><small>${label}</small></div>`;}
function phase(p){
  return p.disputed?"有差异待核对":!p.strategies?"等首份策略":!p.reproduced?"等待复验":
    p.reproduced<p.strategies?"部分已复现":"已复现";
}
function record(p){
  return link("p/"+p.id,`<span class="type ${p.kind}">${labels[p.kind]}</span><span class="grow"><b>${title(p)}</b>
    <small>#${p.cid}　${esc(p.owner)} · ${when(p.created)}</small></span>
    ${badge(p.status==="public"&&p.kind==="review"?p.data.verdict:p.status)}<span aria-hidden="true">↗</span>`,"record");
}
function home(){
  const all=visible(),counts=Object.values(board.progress);
  return `<section class="hero">
    <div><span class="eyebrow">COOP LAB　 /　 公开协作</span><h1>一起验证多智能体策略</h1>
      <p>从一个研究问题出发，提交做法，复现他人的结果，也试着找到让它失效的案例。</p>
      <div class="row">${link("c/003","从工单排程开始 →","btn solid")}${link("demo","看一次完整复验","btn")}${link("guide","参与指南","text")}</div></div>
    <svg class="network" viewBox="0 0 360 172" aria-hidden="true">
     <g fill="none" stroke="#abaaf4" stroke-width="2"><path d="M10 86h34c42 0 42-54 86-54h86c42 0 44 54 86 54h48M44 86h258M44 86c42 0 42 54 86 54h86c42 0 44-54 86-54" />
     <path stroke="#0a9984" stroke-width="3" d="M44 86c42 0 42 54 86 54h86c42 0 44-54 86-54"/></g>
     <g stroke="#fff" stroke-width="5" fill="#5750d8"><circle cx="44" cy="86" r="12"/><circle cx="142" cy="32" r="12"/><circle cx="206" cy="86" r="12"/><circle fill="#0a9984" cx="142" cy="140" r="12"/><circle cx="302" cy="86" r="22"/></g>
     <path d="M293 86l6 6 12-13" stroke="#fff" stroke-width="3" fill="none"/></svg>
    </section>
    <div class="stats">${metric(new Set(all.map(p=>p.owner)).size,"公开贡献者")}${metric(all.filter(p=>p.kind==="strategy").length,"已公开策略")}
      ${metric(counts.reduce((s,x)=>s+x.reproduced,0),"复验一致的策略")}${metric(counts.reduce((s,x)=>s+x.examples,0),"退步对照")}</div>
    <div class="spread heading"><h2>研究挑战 <small>${board.tasks.length} 项</small></h2><button data-action="refresh">刷新进展 ↻</button></div>
    <div class="paper directory">${board.tasks.map(t=>{
      const p=board.progress[t.id];
      return link("c/"+t.id,`${icon(t.id)}<span class="grow"><small>#${t.id}　${info[t.domain][0]}　·　${t.level}</small>
        <b>${t.title}</b></span><span class="cycle">${["strategies","reproduced","examples"].map((k,i)=>`<span class="${p[k]?"on":""}">${p[k]} ${["策略","复现","反例"][i]}</span>`).join("")}</span>
        <span class="stage">${phase(p)}</span><span class="arrow">→</span>`,"challenge");
    }).join("")}</div>
    <p class="muted">只统计已公开的贡献。复现按策略去重，反例按策略和现场对照去重。</p>
    ${all.length?'<h2 class="heading">最近公开</h2><div class="paper">'+all.sort((a,b)=>b.history.at(-1).created-a.history.at(-1).created).slice(0,5).map(record).join("")+'</div>':""}`;
}
const crumb=(t)=>`<div class="crumb">${link("home","挑战进展")}　/　${link("c/"+t.id,"#"+t.id+" "+info[t.domain][0])}</div>`;
function challenge(t){
  const p=board.progress[t.id],rows=visible().filter(x=>x.cid===t.id);
  return `${crumb(t)}
   <section class="paper pad intro"><div class="row">${icon(t.id)}<div class="grow"><small>${info[t.domain][1]}　·　${t.level}</small><h1>${t.title}</h1></div></div>
   <p>${t.question}</p><p class="goal">${t.goal}</p>
   <div class="row">${link("new/"+t.id,"＋ 提交策略","btn solid")}${link("guide","如何复验与贡献反例","btn")}</div></section>
   <div class="stats">${metric(p.authors,"参与者")}${metric(p.strategies,"公开策略")}${metric(p.reproduced+" / "+p.strategies,"已复现 / 策略数")}${metric(p.examples,"退步对照")}</div>
   <div class="spread heading"><h2>协作记录</h2><small>${p.reviews} 份复验 · ${p.disputed} 个策略需核对</small></div>
   <div class="filters"><input id="search" type="search" aria-label="搜索协作记录" placeholder="搜索策略、贡献者或题号">
     <select id="category" aria-label="贡献类型"><option value="">所有类型</option><option value="strategy">策略</option><option value="review">复验</option><option value="example">反例</option></select></div>
   <div id="list" class="paper">${rows.length?rows.map(record).join(""):'<div class="empty">这里还没有公开记录。可以用示例规则提交首个策略，等待另一位参与者复验。</div>'}</div>`;
}
function mine(queue){
  const rows=board.records.filter(p=>queue?p.status==="pending"&&eligible(p):owner(p));
  return `<div class="heading"><h1>${queue?"审核台":"我的贡献"}</h1>
   <p>${queue?"请检查源码、做法和证据。审核意见将写入记录。与你有关的稿件由另一位审核员处理。":"仅你和审核员能看到未公开的投稿。退回或中断后，可在原记录中重新提交。"}</p></div>
   ${queue?"":quota()}<div class="paper">${rows.map(record).join("")||'<div class="empty">'+(queue?"暂无需要你处理的稿件。":"还没有投稿。"+link("home","选择一个研究挑战 →"))+'</div>'}</div>`;
}
function demo(pack){
  const root=pack.items[0],r=pack.items.find(x=>x.kind==="review"),example=pack.items.find(x=>x.kind==="example"),e=example.evidence;
  const verdict=root.result.design!==r.result.design?"incompatible":Object.keys(root.result).some(k=>root.result[k]!==r.result[k])?"different":r.result.quality==="pass"?"matched":"needs_review";
  return `${crumb(task(root.challenge))}<div class="paper pad prose"><span class="eyebrow">离线示例　/　不计入公开进展</span>
    <h1>策略复现了，为什么还会输？</h1>
    <h2>01　投稿策略</h2><p>${esc(root.note)}</p>
    <details><summary>查看示例源码</summary><pre>${esc(root.strategy.source)}</pre></details>
    ${scores(task(root.challenge),root.result)}
    <h2>02　另一个工作区独立运行</h2><p>把同一份源码交给新的工作区，重新完成全部对照，再比较结果。</p>
    ${compare({data:{item:r,verdict}},{data:{item:root}})}
    <h2>03　反例 · ${scene(e)}</h2><p>${esc(example.note)} 这份工单多用了 <b class="down">${e.loss} 个工期单位</b>。</p>
    <p class="goal">复验检查的是结果能否重现。比较基线和退步现场，才能判断这条策略是否值得采用。</p>
    ${link("c/"+root.challenge,"参加排程挑战 →","btn solid")}</div>`;
}
function guide(){
  return `<div class="crumb">${link("home","← 挑战进展")}</div><div class="paper pad prose"><h1>如何一起做研究</h1>
    <h2>01　选一个挑战，提交规则</h2><p>账号名会成为公开署名。可以使用提供的模板，上传 .py 或 .txt，也可以读取本地工作台导出的贡献包。这里只读取策略和说明，平台重新评测。请注明借鉴来源并确认你有权公开。</p>
    <h2>02　审核与评测</h2><p>审核员检查来源和源码，通过后才用离线评测器运行。退回意见见「我的贡献」。修改后可以提交新版，原始记录保留。</p>
    <h2>03　独立复跑</h2><p>打开他人策略，点击「独立复验」。系统用相同条件和新的任务目录复跑，比对六项结果。需要换一台电脑核对时，可下载贡献包，导入个人工作台重新运行。</p>
    <h2>04　用反例推进问题</h2><p>在策略详情查看退步现场，说明可能的失效条件。反例和复验都要经过独立审核才计入进展。支持从公开策略提交改进版。</p>
    <h2>如何读进展</h2><p>离线通信采用规则模拟，代码核验复用历史输入。同环境复验只检查结果能否重现。若有不一致的公开回执，平台将该策略列为待核对。没有找到退步案例也不能证明策略普遍有效。</p>
    <h2>身份与执行环境</h2>
    <p>${board.github?"用 GitHub 登录后，系统按 GitHub 数字 ID 生成固定署名。审核权限由站点维护者单独授予。每次评测使用独立断网容器，最多 1 核、512 MiB 内存、240 秒。":"当前是本机预览。站内账号仅在本实例生效，评测在本机子进程中执行，请只接收可信来源的策略。"}</p>
    <p>登录后在「我的贡献」查看用量。评测额度按过去 24 小时滚动计算，策略计入作者，独立复验计入发起人。</p>
    ${board.github?"":'<details><summary>本机维护者如何开通审核台？</summary><p>先注册审核账号，再在服务端同一目录执行以下命令并重新登录。若使用自定义目录，加上相同的 --root 参数。</p><pre>python -m coop_lab.hub reviewer --user "审核账号名"</pre></details>'}
    ${link("home","查看五项研究挑战 →","btn solid")}</div>`;
}
const note=(label,value="")=>`<label>${label}<textarea name="note" required maxlength="500" rows="3" placeholder="公开说明，最多 500 字">${esc(value)}</textarea></label>`;
function submission(t,prior){
  const data=prior?.data,s=data?.strategy,code=t.domain==="selector";
  return `${crumb(t)}<h1>${prior?"提交改进版":"提交策略"}</h1><p>${t.title}　·　${info[t.domain][1]}</p>${quota()}
   <form class="paper pad" id="submit"><div class="spread"><b>署名　${esc(board.me.name)}</b>${prior?link("p/"+prior.id,"来自记录 "+prior.id+" ↗"):""}</div>
    <div class="filters"><label class="grow">策略名称<input required name="name" maxlength="80" placeholder="例如，根据工期分享经验" value="${esc(s?.name)}"></label>
    <label>语言<select name="language"><option value="python">受限 Python</option>${!code?'<option value="prompt" '+(s?.kind==="prompt"?"selected":"")+'>提示词</option>':""}</select></label></div>
    <label>策略内容<textarea name="source" class="source" required spellcheck="false" rows="10">${esc(s?.source??board.templates[t.domain])}</textarea></label>
    <div class="row"><label class="btn">从文件读取<input type="file" id="file" accept=".py,.txt,.json" hidden></label><small id="read">可读取 .py、贡献包 JSON${code?"":"、提示词 .txt"}，只取源码和说明。</small></div>
    ${note("做法、来源和已知局限",data?.note)}
    <p class="muted">审核通过后公开源码并重新评测，API ¥0。${code?"只允许根据可见输入选择一个核验位置。":"消息上限为 256 字节。离线接收者按规则行动，无法评估提示词的语义效果。"}请先移除任何个人资料或凭据。</p>
    ${!board.has_reviewer?'<p class="goal">当前还没有审核员。可先投稿，待维护者按<a href="#guide" target="_blank" rel="noopener">参与指南</a>指定审核员后再处理。</p>':""}
    <button class="solid">提交审核 →</button>
   </form>`;
}
function scores(t,r){
  const code=t.domain==="selector",shop=t.domain==="shop",scale=shop?Math.max(1,+r.score,+r.base):100;
  const delta=(r.score-r.base)*(shop?-1:1);
  return `<div class="spread"><h3>${info[t.domain][2]} · ${shop?"越短越好":"越高越好"}</h3>
    <b class="${delta<0?"down":"up"}">${shop?(delta<0?"多用 ":"节省 ")+(Math.abs(delta)).toFixed(2)+" 工期单位":(delta>0?"+":"")+delta.toFixed(2)+" 个百分点"}</b></div>
   ${[["投稿策略",r.score],[code?"分歧优先":"自由摘要模拟",r.base]].map(([name,n],i)=>`<div class="metric"><span>${name}</span>
     <svg width="100%" height="10" aria-hidden="true"><rect width="100%" height="10" rx="4" fill="#edf0f7"/><rect width="${100*n/scale}%" height="10" rx="4" fill="${i?"#17917e":"#524add"}"/></svg>
     <b>${Number(n).toFixed(2)}${shop?"":"%"}</b></div>`).join("")}
   <p class="muted">${info[t.domain][1]}　·　${code?"历史平均核验时间 "+Number(r.cost).toFixed(3)+" 秒":"完整证据组 · 平均消息 "+Number(r.cost).toFixed(1)+" 字节"}
    ${r.quality!=="pass"?badge("needs_review"):""}</p>`;
}
function compare(p,parent){
  const a=parent.data.item.result,b=p.data.item.result;
  return `<h3>逐项核对　${badge(p.data.verdict)}</h3><div class="checks">${Object.entries({design:"评测条件",decisions:"逐题结果",score:"得分",base:"基线",cost:"成本",quality:"质量"}).map(([k,label])=>
    `<b class="${a[k]===b[k]?"up":"down"}">${a[k]===b[k]?"✓":"≠"} ${label}</b>`).join("")}</div>
    <details><summary>查看两份回执</summary><pre>${esc(JSON.stringify({"原始评测":a,"独立复验":b},null,2))}</pre></details>`;
}
function witness(t,e,pair){
  const code=t.domain==="selector", shop=t.domain==="shop";
  return `<p class="muted">${scene(e)}　·　${code?"投稿策略未通过，基线通过":"落后 "+e.loss+(shop?" 个工期单位":" 个百分点")}</p>
   <div class="pair">${pair.map((x,i)=>`<section><small>${i?labels[e.against]:"投稿策略"}</small>
    <h3>${code?"输入 "+x.id+" → 稿 "+x.choice:move(x.action)}</h3>
    <b>${code?(x.passed?"通过":"未通过")+" · "+x.seconds.toFixed(3)+" 秒":(shop?"新单工期 "+(-x.score):x.score?"成功":"未成功")+" · "+x.message_units+" 字节"}</b>
    ${code?"":`<details><summary>${shop?"旧单复盘消息":"实际消息"}</summary><pre>${esc(x.message||"无消息")}</pre></details>`}</section>`).join("")}</div>`;
}
function counter(t,p,pick){
  const data=p.data,losses=data.losses,cur=pick??losses[0]?.hash;
  if(!cur)return '<p>当前对照未检出退步。</p>';
  return `<label>选择退步现场<select id="sample" name="evidence">${losses.map(e=>`<option value="${e.hash}" ${e.hash===cur?"selected":""}>${scene(e)} · 对照${labels[e.against]}</option>`).join("")}</select></label>
    <div id="pair">${witness(t,losses.find(e=>e.hash===cur),data.proofs[cur])}</div>`;
}
function cooperate(p,t){
  const related=visible().filter(r=>r.parent===p.id||r.prior===p.id);
  const review=board.records.find(r=>r.parent===p.id&&owner(r)&&r.kind==="review"&&!["returned","failed"].includes(r.status));
  const losses=p.data.losses;
  return `<section class="paper pad"><h2>独立复验</h2>
    <p>使用同一套评测器和原始源码，在新目录从头运行。复验成功说明结果可以重现，策略是否更好要看与基线的差值。</p>
    ${owner(p)?'<small>等待其他参与者复验。</small>':review?link("p/"+review.id,"我的复验 · "+labels[review.status]+" →","btn"):
      board.me?`${quota()}<form id="repeat">${note("这次想核对什么？","核对原始评测的决策、得分和成本。")}<button class="solid" ${board.worker_ready?"":"disabled"}>启动独立复验 · ¥0</button></form>`:'<button class="solid" data-action="login">登录后复验</button>'}
    </section>
    <section class="paper pad"><h2>检查反例 <small>${losses.length} 项退步对照</small></h2>
      <p>${t.domain==="selector"?"每题每个基线只展示首个退步划分。":"同一任务可能同时输给自由摘要模拟组和不交流组。"}</p>
      <form id="case">${counter(t,p)}
      ${!losses.length?"":board.me?note("这条策略在什么情况下失效？")+'<button class="solid">提交反例</button>':'<button type="button" data-action="login">登录后贡献反例</button>'}</form></section>
    <h2 class="heading">关联贡献</h2><div class="paper">${related.map(record).join("")||'<div class="empty">等待复验、反例或改进版。</div>'}</div>`;
}
function detail(p){
  const t=task(p.cid),parent=post(p.parent),d=p.data,s=d.strategy;
  const retry=owner(p)&&["returned","failed"].includes(p.status);
  const published=p.status==="public";
  const check=p.status==="pending"&&eligible(p);
  return `${crumb(t)}<div class="columns"><div>
    <section class="paper pad"><div class="row"><span class="type ${p.kind}">${labels[p.kind]}</span>${badge(p.status)}<small>记录 ${p.id}　·　${esc(p.owner)}</small></div>
      <h1>${title(p)}</h1>
      ${parent?link("p/"+parent.id,"原策略 · "+title(parent)+" ↗"):""}
      ${p.prior?link("p/"+p.prior,"查看前一版 ↗"):""}<p class="note">${esc(d.note)}</p>
      ${d.item?scores(t,d.item.result):""}
      ${d.verdict?compare(p,parent):""}
      ${d.evidence?witness(t,d.evidence,parent.data.proofs[parent.data.losses.find(e=>Object.entries(d.evidence).every(([k,v])=>v===e[k])).hash]):""}
      ${s?`<details ${p.status==="pending"?"open":""}><summary>查看策略源码 · ${s.kind==="prompt"?"提示词":"受限 Python"}</summary><pre>${esc(s.source)}</pre></details>`:""}
      ${published&&s?`<div class="row"><button data-action="download">下载贡献包 ↓</button>${link("new/"+t.id+"/"+p.id,"基于此策略改进 →","btn")}</div>`:""}
      ${retry?(s?link("new/"+t.id+"/"+p.id,"修改后重新提交 →","btn solid"):`<form id="retry">${note("修改说明",d.note)}<button class="solid">重新提交</button></form>`):""}
      ${["queued","running"].includes(p.status)?'<p role="status">离线任务已登记，完成后本页自动更新。</p>':""}
    </section>${published&&s?cooperate(p,t):""}</div>
    <aside>${check?`<form class="paper pad" id="review"><h2>审核这份贡献</h2><p>${s?"通过后启动标准离线评测，完成后公开源码和报告。":"核对原始记录和对照后再决定是否公开。"}请注明判断依据。</p>
      <label>审核意见<textarea required name="reason" rows="4" maxlength="500"></textarea></label>
      <div class="row"><button value="approve" class="solid" ${s&&!board.worker_ready?"disabled":""}>${s?"通过并评测":"通过并公开"}</button><button value="return">退回修改</button></div></form>`:""}
     <section class="paper pad"><h2>贡献历程</h2><ol>${p.history.map(x=>`<li><b>${x.actor?esc(x.actor):"评测器"} · ${x.reason&&x.status!=="returned"?"审核通过 · ":""}${labels[x.status]}</b><small>${when(x.created)}</small>${x.reason?`<p>${esc(x.reason)}</p>`:""}</li>`).join("")}</ol>
      ${!published?"<small>仅投稿人和审核员可见。</small>":""}
      ${p.status==="pending"&&!board.has_reviewer?link("guide","等待指定审核员 · 查看开通方法 →"):""}</section></aside></div>`;
}
const parts=()=>location.hash.slice(1).split("/");
function bind(t,p){
  if($("search")){
    const filter=()=>{
      const word=$("search").value.toLowerCase().trim(),kind=$("category").value;
      $("list").innerHTML=visible().filter(r=>r.cid===t.id&&(!kind||r.kind===kind)&&
       [r.owner,title(r),r.data.note,post(r.parent)?.data.strategy.name].join(" ").toLowerCase().includes(word)).map(record).join("")||'<div class="empty">没有匹配的公开记录。</div>';
    };
    $("search").oninput=filter;$("category").onchange=filter;
  }
  if($("sample"))$("sample").onchange=e=>{
    const key=e.target.value;
    $("pair").innerHTML=witness(t,p.data.losses.find(x=>x.hash===key),p.data.proofs[key]);
  };
  if($("file"))$("file").onchange=async e=>{
    const file=e.target.files[0],form=$("submit").elements;
    if(!file)return;
    try{
      if(file.size>2000000)throw Error("文件不能超过 2 MB。");
      const raw=await file.text();
      let source=raw,kind=file.name.endsWith(".txt")?"prompt":"python",name=file.name,note="";
      if(file.name.endsWith(".json")){
        const pack=JSON.parse(raw),i=pack.items?.[0];
        if(pack.format!=="coop-lab-contribution-1"||!i?.strategy||i.challenge!==t.id)throw Error("请选择同一挑战的策略贡献包。");
        ({source,kind,name}=i.strategy);note=i.note;
      }
      if(kind==="prompt"&&t.domain==="selector")throw Error("代码核验仅接受 Python。");
      if(new TextEncoder().encode(source).length>16000)throw Error("源码不能超过 16,000 字节。");
      form.source.value=source;form.name.value=name;form.language.value=kind;form.note.value=note;
      $("read").textContent="已读取 "+file.name+"，请核对源码和署名。";
    }catch(err){notify(err.message);}
  };
}
async function render(){
  const id=++serial;
  clearTimeout(timer);
  try{
    const result=await api("board");
    if(id!==serial)return;
    board=result;
    if(board.github&&board.me&&sessionStorage.getItem("after-github")){
      const back=sessionStorage.getItem("after-github");
      sessionStorage.removeItem("after-github");
      if(/^#(new|p|c|mine|queue)(\/\d+)*$/.test(back)&&location.hash!==back){location.hash=back;return;}
    }
    const [route,key,prior]=parts(),page=route||"home",p=post(key);
    const t=task(page==="p"?p?.cid:key);
    nav(["queue","mine"].includes(page)?page:"home");
    if(!board.me&&["queue","mine","new"].includes(page)){
      $("stage").innerHTML='<div class="paper empty"><h2>使用账号参与协作</h2><p>你的投稿和复验会记录在此账号下。</p><button class="solid" data-action="login">登录或注册</button></div>';
      if(!board.github)account();
      return;
    }
    let html;
    if(page==="login-failed")html='<section class="paper pad"><h1>GitHub 登录未完成</h1><p>授权已取消、已过期或未通过核对。请在同一浏览器重新登录。</p><button class="solid" data-action="login">重新登录</button></section>';
    if(page==="home")html=home();
    if(page==="guide")html=guide();
    if(page==="demo"){
      const sample=await api("demo");
      if(id!==serial)return;
      html=demo(sample);
    }
    if(page==="c"&&t)html=challenge(t);
    if(page==="mine"||page==="queue"&&board.me?.reviewer)html=mine(page==="queue");
    if(page==="new"&&t&&(!prior||post(prior)?.cid===key&&post(prior).kind==="strategy"))html=submission(t,post(prior));
    if(page==="p"&&p)html=detail(p);
    const warning=board.worker_ready?"":'<div class="paper pad" role="status"><b>独立沙箱暂时离线</b>　可浏览和投稿，评测和新复验暂时停用。<button data-action="refresh">刷新状态</button></div>';
    $("stage").innerHTML=warning+(html||'<div class="paper empty">记录未公开或不可见。'+link("home","返回进展")+'</div>');
    bind(t,p);
    document.title=($("stage").querySelector("h1")?.textContent||"公开研究挑战")+" · Coop Lab";
    if(page==="p"&&["queued","running"].includes(p?.status))timer=setTimeout(render,1400);
  }catch(err){notify(err.message);}
}
function go(key){
  if(location.hash==="#"+key)return render();
  location.hash=key;
}
$("stage").onsubmit=async e=>{
  e.preventDefault();
  const f=e.target,button=e.submitter,[page,key,prior]=parts(),p=post(key),body=Object.fromEntries(new FormData(f));
  if(f.dataset.busy)return;
  f.dataset.busy="1";button.disabled=true;
  try{
    if(f.id==="review"){
      await api("moderate",{id:p.id,as_user:board.me.name,decision:button.value,...body});await render();notify("审核意见已记录。");return;
    }
    if(page==="new")Object.assign(body,{cid:key,kind:"strategy",prior:prior?Number(prior):null});
    else if(f.id==="retry")Object.assign(body,{kind:p.kind,parent:p.parent,cid:p.cid,prior:p.id,
      evidence:post(p.parent)?.data.losses.find(x=>Object.entries(p.data.evidence||{}).every(([k,v])=>x[k]===v))?.hash});
    else Object.assign(body,{cid:p.cid,parent:p.id,kind:f.id==="case"?"example":"review"});
    const r=await api("submit",{...body,as_user:board.me.name});
    await go("p/"+r.id);notify(body.kind==="review"?"已提交独立复验。":"已提交，等待审核。");
  }catch(err){notify(err.message);}
  finally{delete f.dataset.busy;button.disabled=false;}
};
document.addEventListener("click",async e=>{
  const action=e.target.closest("[data-action]")?.dataset.action;
  try{
    if(action==="register"||action==="login")account(action==="register");
    if(action==="refresh")await render();
    if(action==="logout"){await api("logout",{});$("notice").hidden=true;await go("home");}
    if(action==="download"){
      const id=Number(parts()[1]),bundle=await api("package/"+id),a=document.createElement("a");
      a.download="coop-lab-hub-"+id+".json";a.href=URL.createObjectURL(new Blob([JSON.stringify(bundle)],{type:"application/json"}));
      a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1500);
    }
  }catch(err){notify(err.message);}
});
window.addEventListener("hashchange",()=>{window.scrollTo(0,0);render();});
render();
