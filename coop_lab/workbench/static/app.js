"use strict";
const $=id=>document.getElementById(id), esc=v=>String(v??"—").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const pretty=v=>JSON.stringify(v,null,2), money=v=>v==null?"未记录":"¥"+Number(v).toFixed(4), query=o=>new URLSearchParams(o).toString();
let state, report, activeRun="", polling, runGeneration=0, pairGeneration=0;
const labels={idle:"待启动",queued:"排队中",running:"运行中",pausing:"正在暂停",paused:"已暂停",cancelling:"正在取消",cancelled:"已取消",succeeded:"已完成",failed:"失败",complete:"完整",incomplete:"未完成",partial:"部分完成",none:"尚无结果",pending:"待检查",pass:"通过",needs_review:"需复查",frozen:"已冻结",prepare:"准备",execute:"执行",report:"生成报告",explore:"独立探索",summarize:"整理经验",decide:"自主决策",audit:"独立评分",unresolved:"待验证",supported:"已有支持证据",contradicted:"存在反例",inconclusive:"不确定",prompt:"提示词",python:"受限 Python",native:"原生场景",generic:"通用打法",hover:"机动打法",turtle:"防守打法",short:"最短工序优先",work:"剩余工作最多优先",ready:"最早可开工优先",long:"最长工序优先",stop:"停止试验",skip_metadata:"跳过元数据构建",skip_plugin:"停用可选插件",reuse_metadata:"复用元数据",defer_plugins:"延后插件加载",reuse_config:"复用配置",buffer_output:"缓冲输出",early_scan:"提前结束扫描",dedup_reads:"合并重复读取"};
const ui=value=>labels[value]??value??"未记录";
function armName(arm,name){
  const byVersion={"fixed-evidence-v6":{B:"自由复核强基线",M:"适用性与收益分开复核"},"scope-factorial-v5":{A:"无额外交接",B:"高质量自由摘要",C:"条件边界摘要",D:"自由摘要＋接收者复核",E:"条件边界摘要＋接收者复核"}};
  const known=byVersion[report?.version]?.[arm]||state?.strategies.find(s=>s.id===arm)?.name;
  return known?known+"（"+arm+"）":name&&name!==arm?name:"对照组 "+arm;
}
const nameOf=id=>state.strategies.find(s=>s.id===id)?.name||id;
function toast(msg){$("toast").textContent=msg;$("toast").hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$("toast").hidden=true,6000);}
async function api(path,body){const r=await fetch(path,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Lab-Token":state.csrf},body:JSON.stringify(body)});const value=await r.json();if(!r.ok)throw new Error(value.error||r.statusText);return value;}
const guarded=fn=>async e=>{try{await fn(e);}catch(err){toast(err.message);}};
function opts(items,selected){return items.map(i=>`<option value="${esc(i.id)}"${i.id===selected?" selected":""}>${esc(i.name||i.id)}</option>`).join("");}
function route(){
  let [page,key,slot]=location.hash.slice(1).split("/");
  if(!$(page)?.classList.contains("page"))page="overview";
  document.querySelectorAll(".page").forEach(p=>p.hidden=p.id!==page);
  labUI.open(page,key,slot);
  if(page==="microscope"&&state&&!report)loadReport().catch(e=>toast(e.message));
}
function badges(r){return `<span class="tag ${r.mode==="live"?"blue":"warn"}">${r.mode==="live"?"真实模型":"模拟模型"}</span> <small>${r.native?"真实本机执行":"模拟计时"}</small>`;}
async function refresh(){const previous=$("run").value;state=await api("/api/state");studyOptions();const supported=state.runs.filter(r=>r.supported);$("run").innerHTML=opts(supported.map(r=>({id:r.id,name:r.id.includes("deepseek-cli-v6")?"V6 · 固定证据复核 · "+r.id:r.id})),previous||supported.find(r=>r.id.includes("deepseek-cli-v6"))?.id);$("overview-stats").innerHTML=[[state.runs.length,"开发实验"],[state.runs.reduce((n,r)=>n+r.rows,0),"留档轨迹"],[state.versions.length+state.strategies.filter(s=>s.kind!=="builtin"&&!state.versions.some(v=>v.strategy.id===s.id)).length,"自定义策略版本"],[state.hypotheses.length,"研究假设"]].map(([n,s])=>`<div class="stat"><b>${n}</b><span>${s}</span></div>`).join("");
$("runs").innerHTML=state.runs.map(r=>`<tr><td>${esc(r.id)}<small>${esc(r.version)}</small></td><td>${badges(r)}</td><td>${r.rows}</td><td>${money(r.cost)}</td><td><span class="tag ${r.complete?"":"warn"}">${r.complete?"已封存":"未完成"}</span></td><td>${r.supported?`<button class="secondary" data-open-run="${esc(r.id)}">分析 ↗</button>`:"待适配"}</td></tr>`).join("")||'<tr><td colspan="6">暂无命令行轨迹。可到策略工作台配置一次离线实验。</td></tr>';
document.querySelectorAll("[data-open-run]").forEach(b=>b.onclick=guarded(async()=>{$("run").value=b.dataset.openRun;await loadReport();location.hash="microscope";}));
studioUI.library();
challengeUI.progress();
const checked=[...document.querySelectorAll("#arms input:checked")].map(e=>e.value);$("arms").innerHTML=state.strategies.map(s=>`<label><input type="checkbox" value="${esc(s.id)}" ${(checked.length?checked.includes(s.id):["free","boundary","self"].includes(s.id))?"checked":""}>${esc(s.name)}</label>`).join("");
const parent=$("fork-parent");
const available=state.jobs.filter(j=>j.spec.scenario==="rts-agent"&&j.execution_status==="succeeded");
parent.innerHTML='<option value="">选择已完成的自主决策作业</option>'+available.map(j=>
  `<option value="${esc(j.id)}" ${j.id===parent.value?"selected":""}>${j.spec.live?"真实模型":j.spec.fork?"分支":j.spec.panel?"历史":"原生"} · ${j.spec.rounds} 轮 · ${esc(j.spec.sender.name)} · ${esc(j.id)}</option>`).join("");
const mem=$("agent-memory");
mem.innerHTML='<option value="">滚动保留全部记录</option>'+opts(state.strategies.filter(s=>s.kind==="python"),mem.value);
$("memory-code").textContent=state.memory_example;
const engine=state.jobs.map(j=>j.spec.settings?.engine?.paths).find(Boolean);
if(engine)for(const field of ["exe","mp"])if(!$("agent-"+field).value)$("agent-"+field).value=engine[field];
const panel=$("panel-id"),policy=$("panel-strategy");
panel.innerHTML=state.rts_panels.map(x=>`<option value="${esc(x.id)}" ${panel.value===x.id?"selected":""}>${esc(x.map)} · ${x.rounds} 轮 · ${x.id.slice(0,8)}</option>`).join("")||'<option value="">请先导入原生对局面板</option>';
policy.innerHTML='<option value="">请选择 RTS 赛后策略</option>'+opts(state.strategies.filter(s=>s.kind==="python"),policy.value);
$("panel-code").textContent=state.rts_example;
const exchange=$("exchange-strategy");
exchange.innerHTML='<option value="">请选择已上传的策略</option>'+opts(state.strategies.filter(s=>s.kind==="python"),exchange.value);
const users=state.strategies.filter(s=>s.kind!=="builtin");for(const id of ["lineage-child","lineage-parents","diff-a","diff-b"]){const val=$(id).value;$(id).innerHTML=opts(users,val);}
$("experiment-hypothesis").innerHTML='<option value="">未关联</option>'+opts(state.hypotheses.map(h=>({id:h.id,name:h.title})),$("experiment-hypothesis").value);
$("lineage").innerHTML=state.lineage.map(x=>`<div class="lineage-row">${x.parents.map(nameOf).map(esc).join(" ＋ ")||"初始版本"} → <b>${esc(nameOf(x.strategy))}</b><small> · ${esc(x.note)}</small></div>`).join("");renderResearch();renderJobs();renderArchives();if(state.jobs.some(j=>["queued","running","pausing","cancelling"].includes(j.execution_status))&&!polling)polling=setInterval(()=>refresh().catch(e=>toast(e.message)),5000);else if(!state.jobs.some(j=>["queued","running","pausing","cancelling"].includes(j.execution_status))&&polling){clearInterval(polling);polling=null;}document.querySelectorAll("[data-native-job]").forEach(b=>b.onclick=guarded(async()=>{await loadNative(b.dataset.nativeJob);}));return state;}

async function loadReport(){const gen=++runGeneration;const id=$("run").value;$("export").hidden=true;if(!id){$("report-empty").hidden=false;$("report-empty").textContent="还没有可查看的本地实验。请先在策略工作台运行命令行实验，或到「实验探索」查看已收录的案例。";$("analysis").hidden=true;return;}const r=await api("/api/report?"+query({run:id}));if(gen!==runGeneration)return;report=r;activeRun=id;$("analysis").hidden=!!r.pending;$("report-empty").hidden=!r.pending;if(r.pending)return;$("export").hidden=false;$("export").href="/api/export?"+query({run:id});$("metrics").innerHTML=[[r.rows.length,"全部分配／记录轨迹"],[r.pairs.length||"—","原报告配对数"],[r.pairs.length?r.complete_pairs:"—","共同完成配对"],[r.mode==="live"?"真实模型":"模拟模型",r.native?"真实本机执行":"模拟计时"]].map(([v,l])=>`<div class="stat"><b>${esc(v)}</b><span>${l}</span></div>`).join("");
$("groups").innerHTML=r.groups.map(g=>`<tr><td>${esc(armName(g.arm,g.name))}</td><td>${g.success??"—"} / ${g.assigned??"—"}</td><td>${g.waste??"—"}</td><td>${g.missed??"—"} / ${g.opportunities??"—"}</td><td>${g.incomplete??"—"}</td><td>${money(g.cost)}</td></tr>`).join("");$("quality").innerHTML=r.issues.map(i=>`<p>${esc(i)}</p>`).join("")+`<p>原报告哈希 ${esc(r.source_hash.slice(0,16))}… · 费用为账本记录，模拟模式真实 API 费用为零。</p>`;$("raw-report").textContent=pretty(r.raw);
const cases=[...new Map(r.rows.map(row=>{let id=row.case_id+"|"+(row.repetition||1);return[id,{id,name:row.case_id+" · 重复 "+(row.repetition||1)}];})).values()];$("case").innerHTML=opts(cases,$("case").value);const arms=r.groups.map(g=>({id:g.arm,name:armName(g.arm,g.name)}));$("left").innerHTML=opts(arms,arms.find(a=>["B","free"].includes(a.id))?.id||arms[0]?.id);$("right").innerHTML=opts(arms,arms.find(a=>["M","E","boundary"].includes(a.id))?.id||arms[1]?.id);await loadPair();}
function keyFor(arm){const [c,rep]=$("case").value.split("|");const row=report.rows.find(r=>r.case_id===c&&(r.repetition||1)===Number(rep)&&r.arm===arm);return row?.trajectory_key|| (row?row.case_id+"/"+arm:null);}
async function loadPair(){const left=keyFor($("left").value),right=keyFor($("right").value);if(!left||!right){++pairGeneration;sceneCharts.cli(null);$("trace-left").replaceChildren();$("trace-right").replaceChildren();$("difference").textContent="该组合缺少共同轨迹。";return;}const gen=++pairGeneration;const run=activeRun;const r=await api("/api/compare?"+query({run,left,right}));if(gen!==pairGeneration||run!==activeRun)return;$("difference").textContent=r.first_difference?`首次动作差异 · 第 ${r.first_difference.step} 步：${esc(ui(r.first_difference.left??"结束"))} → ${esc(ui(r.first_difference.right??"结束"))} · ${r.first_difference.stage}`:"两组记录中的动作序列相同。可继续检查消息、公开理由及费用差异。";renderTrace("trace-left",r.left);renderTrace("trace-right",r.right);sceneCharts.cli(r,armName,ui);document.querySelectorAll("[data-call]").forEach(b=>b.onclick=guarded(async()=>{const calls=await api("/api/call?"+query({run:activeRun,key:b.dataset.call}));$("receipt-content").textContent=pretty(calls);$("receipt").showModal();}));}
function outcome(r){if(!r)return "未执行新试验";if(r.valid===false)return "功能校验失败";if(r.effective==null)return "收益不确定";return r.effective?"达到有效收益标准":"已确认未达到收益标准";}
function renderTrace(id,t){let message=t.message;let text=message?.text??message?.delivery??message?.packet;if(typeof text!=="string"&&text)text=pretty(text);const observations=t.view.observations||t.view.evidence||[];const cited=new Set(t.steps.flatMap(s=>s.citations));$(id).innerHTML=`<div class="job-header"><h2>${esc(armName(t.arm))}</h2><span class="tag ${t.status==="complete"?"":"warn"}">${esc(ui(t.status))}</span></div><small class="muted">${esc(t.key)}</small><h3>实际交付信息</h3><p class="muted small">以下消息、决策理由及展开的原始记录保留实验原文，便于核查。</p><div class="message">${esc(text|| (observations.length?"该协议直接提供共同证据，无独立摘要消息。":"没有额外交接消息；查看当步可见输入。"))}</div><div class="flow"><div>${observations.length} 条源记录</div><span>→</span><div>${cited.size} 个显式引用 ID</div></div><div>${[...cited].map(c=>`<span class="citation">${esc(c)}</span>`).join("")}</div><p class="muted small">显式引用是可观察事实，不等于已证明因果利用。</p><details><summary>共同证据与当前公开状态</summary><pre>${esc(pretty(t.view))}</pre></details>${t.steps.map(s=>`<div class="step"><div class="step-head"><b>第 ${s.index+1} 步 / ${esc(ui(s.action))}</b><span class="tag ${s.result?.effective===false?"warn":""}">${outcome(s.result)}</span></div>${s.proposal_action?`<div class="flow"><div>初选 ${esc(ui(s.proposal_action))}</div><span>→</span><div>复核 ${esc(ui(s.action))}</div></div>`:""}<p>${esc(s.reason||"未记录公开理由")}</p>${s.labels.map(l=>`<span class="tag warn">${esc(l.label)}</span>`).join(" ")}<details><summary>当时可见输入、选择与执行回执</summary><pre>${esc(pretty(s))}</pre></details><div class="toolbar">${s.proposal_request_key?`<button class="secondary small" data-call="${esc(s.proposal_request_key)}">初选原始调用</button>`:""}${s.request_key?`<button class="secondary small" data-call="${esc(s.request_key)}">决策原始调用</button>`:""}</div></div>`).join("")||'<p class="muted">没有已记录的决策步骤。</p>'}<details><summary>${esc(t.audit_label)}</summary><pre>${esc(pretty(t.audit))}</pre></details>`;}
function config(){return{arms:[...document.querySelectorAll("#arms input:checked")].map(e=>e.value),roots:Number($("roots").value),message_tokens:Number($("cap").value),repetitions:Number($("reps").value),suite:$("suite").value,native:$("native").value==="true",budgets:$("budgets").value.split(",").map(Number),hypothesis:$("experiment-hypothesis").value||null};}
function queueAfterFreeze(){
  $("queue-filter").value=$("queue-query").value="";
  labUI.paginate(true);
  location.hash="queue";
}
const scenarioName={selector:"自定义核验","rts-agent":"RTS 自主决策","rts-exchange":"RTS 赛后交流","rts-batch":"RTS 批量消融","shop-exchange":"两轮排程","shop":"排程基线","rts":"RTS 路线基线","study":"跨场景对照"};
function renderJobs(){$("jobs").innerHTML=state.jobs.map(j=>`<div class="card job"><div class="job-header"><h3>${esc(scenarioName[j.spec.scenario]||ui(j.spec.suite))} <small>${esc(j.id)}</small></h3><span class="tag ${j.execution_status==="succeeded"?"":"warn"}">${esc(ui(j.execution_status))}</span></div><div class="job-meta"><span>${esc(domains[j.spec.domain]||ui(j.spec.suite))} · ${j.spec.estimate.episodes} ${j.spec.scenario==="selector"?"个划分":"条轨迹"}</span><span>阶段 ${esc(ui(j.phase))}</span><span>覆盖 ${esc(ui(j.coverage))}</span><span>质量 ${esc(ui(j.quality_status))}</span><span>${j.spec.live?"真实 API · 上限 "+money(j.spec.estimate.hard_cap_cny):"API ¥0"}</span></div>${j.spec.live?`<p class="muted">真实模型需本地授权。跨场景任务可在「跨场景对照」中确认，此页可查看、暂停或取消。</p>`:""}${j.error?`<p class="error">${esc(j.error)}</p>`:""}<div class="toolbar">${!j.spec.live&&["idle","paused","failed"].includes(j.execution_status)?`<button class="primary" data-control="${j.execution_status==="idle"?"start":"resume"}" data-job="${j.id}">${j.execution_status==="idle"?"启动离线运行":"恢复"}</button>`:""}${["running","queued"].includes(j.execution_status)?`<button class="secondary" data-control="pause" data-job="${j.id}">暂停</button>`:""}${!["succeeded","cancelled"].includes(j.execution_status)?`<button class="secondary" data-control="cancel" data-job="${j.id}">取消</button>`:""}<button class="secondary" data-detail="${j.id}">事件与报告</button>${j.spec.scenario?`<button class="secondary" data-native-job="${j.id}">原生结果与回放 ↗</button>`:""}${(j.spec.scenario?[]:j.spec.units).map(u=>`<button class="quiet-button" data-unit="${u.id}">查看 ${u.cap} ${j.spec.live?"词元（token）":"字节"} / r${u.replicate} ↗</button>`).join("")}</div></div>`).join("")||'<div class="note">预检后冻结一份实验配置；已冻结的配置不会随表单修改。</div>';document.querySelectorAll("[data-control]").forEach(b=>b.onclick=guarded(async()=>{await api("/api/control",{id:b.dataset.job,action:b.dataset.control});await refresh();}));document.querySelectorAll("[data-detail]").forEach(b=>b.onclick=guarded(async()=>{$("job-detail").textContent=pretty(await api("/api/job?"+query({id:b.dataset.detail})));$("job-detail").parentElement.open=true;$("job-detail").parentElement.scrollIntoView({block:"center"});}));document.querySelectorAll("[data-unit]").forEach(b=>b.onclick=guarded(async()=>{if(!state.runs.some(r=>r.id===b.dataset.unit&&r.supported))throw new Error("该单元尚未生成完整报告。");$("run").value=b.dataset.unit;location.hash="microscope";await loadReport();}));labUI.paginate();}
function renderResearch(){$("hypotheses").innerHTML=state.hypotheses.map(h=>`<div class="card"><span class="tag">${esc(ui(h.assessment||"unresolved"))}</span><h2>${esc(h.title)}</h2><p>${esc(h.claim)}</p><p class="muted">主比较：${esc(h.primary)}</p><p class="muted">停止规则：${esc(h.stop_rule)}</p><small>${state.jobs.filter(j=>j.spec.hypothesis===h.id).length} 个关联实验</small></div>`).join("")||'<div class="note">把预期、反例和停止条件写在运行之前。</div>';$("pools").innerHTML=state.pools.map(p=>`<div class="card"><h3>${esc(p.run)} · ${esc(p.candidate)} 对比 ${esc(p.baseline)}</h3><p class="muted">${p.items.length} 个筛选案例 / ${p.total_pairs} 个来源配对 · ${esc(p.purpose)}</p>${p.items.map(i=>`<div class="pool-case"><span class="tag warn">${esc(i.tags.join(" · "))}</span> ${esc(i.case_id)} / r${i.repetition}</div>`).join("")}<details><summary>筛选依据与完整记录</summary><pre>${esc(pretty(p))}</pre></details></div>`).join("")||'<div class="note">在协作显微镜中选择两组，生成可追溯的开发探索池。</div>';}
function gantt(schedule){if(!Array.isArray(schedule)||!schedule.length)return"";const machines=[...new Set(schedule.map(s=>s.machine))],max=Math.max(...schedule.map(s=>s.end)),colors=["#2359da","#157c72","#bd7444","#7354b8"];return `<div class="archive-chart"><svg class="gantt" viewBox="0 0 850 ${machines.length*48+45}" role="img" aria-label="工单的真实排程时间线">${machines.map((m,i)=>`<text x="5" y="${i*48+32}">${esc(m)}</text>`).join("")}${schedule.map((s,i)=>`<rect x="${100+s.start/max*720}" y="${machines.indexOf(s.machine)*48+10}" width="${(s.end-s.start)/max*720}" height="30" rx="4" fill="${colors[i%4]}"><title>${esc(s.job)} / ${s.start}–${s.end}</title></rect>`).join("")}<text x="100" y="${machines.length*48+24}">0</text><text x="790" y="${machines.length*48+24}">${max}</text></svg></div>`;}
function renderArchives(){$("archives-list").innerHTML=state.archives.map(a=>`<div class="card"><span class="tag">${esc(a.scenario)} · 历史导入</span><h2>${esc(a.title)}</h2><p class="muted">${esc(a.evidence_label)}</p>${a.media?`<video controls preload="metadata" src="/api/media?${esc(query({file:a.media}))}"></video>`:""}${gantt(a.schedule)}<details><summary>原始报告与文件哈希</summary><pre>${esc(pretty(a))}</pre></details></div>`).join("")||'<div class="note">导入已有报告。录像先放入项目数据目录的 replays 文件夹，再填写相对路径。</div>';}

$("refresh").onclick=guarded(async()=>{await refresh();if(!$("community").hidden)route();});$("refresh-jobs").onclick=guarded(refresh);$("run").onchange=guarded(loadReport);for(const id of ["case","left","right"])$(id).onchange=guarded(loadPair);$("close-receipt").onclick=()=>$("receipt").close();
$("lineage-form").onsubmit=guarded(async e=>{e.preventDefault();await api("/api/lineage",{strategy:$("lineage-child").value,parents:[...$("lineage-parents").selectedOptions].map(x=>x.value),hypothesis:null,note:$("lineage-note").value});await refresh();toast("谱系已保存");});
$("diff-button").onclick=()=>{for(const [choice,target] of [["diff-a","diff-left"],["diff-b","diff-right"]])$(target).textContent=state.strategies.find(s=>s.id===$(choice).value)?.source||"请选择版本";};
$("preflight").onclick=guarded(async()=>{$("preflight-output").hidden=false;$("preflight-output").textContent=pretty(await api("/api/preflight",config()));});
$("experiment-form").onsubmit=guarded(async e=>{e.preventDefault();const j=await api("/api/freeze",{...config(),idempotency_key:crypto.randomUUID()});await refresh();queueAfterFreeze();toast("已冻结 "+j.id+"；点击启动开始离线运行");});
$("hypothesis-form").onsubmit=guarded(async e=>{e.preventDefault();await api("/api/hypotheses",{title:$("hyp-title").value,claim:$("hyp-claim").value,primary:$("hyp-primary").value,stop_rule:$("hyp-stop").value,assessment:$("hyp-assessment").value,run_ids:[]});await refresh();toast("假设已保存");});
$("mine").onclick=guarded(async()=>{await api("/api/mine",{run:activeRun,baseline:$("left").value,candidate:$("right").value});await refresh();location.hash="research";toast("已保留筛选来源及差异案例");});
$("archive-form").onsubmit=guarded(async e=>{e.preventDefault();const data=JSON.parse($("archive-json").value);await api("/api/archives",{title:$("archive-title").value,scenario:$("archive-scenario").value,report:data.report||data,media:$("archive-media").value||null,schedule:data.schedule||null});await refresh();toast("历史资料已导入");});
window.addEventListener("hashchange",route);
document.addEventListener("DOMContentLoaded",()=>refresh().then(()=>{studioUI.init();route();}).catch(e=>toast("连接失败："+e.message)));

function nativeConfig(){const scenario=$("native-scenario").value;if(scenario==="shop")return{scenario,cases:Number($("shop-cases").value),size:Number($("shop-size").value),seed:Number($("shop-seed").value)};return{scenario,exe:$("rts-exe").value,mp:$("rts-mp").value,map:$("rts-map").value,bases:$("rts-base").value==="both"?["small","advanced"]:[$("rts-base").value],rotations:$("rts-rotation").value==="all"?[0,1,2,3]:[0],minutes:Number($("rts-minutes").value),repetitions:Number($("rts-repetitions").value)};}
$("native-scenario").onchange=()=>{$("shop-settings").hidden=$("native-scenario").value!=="shop";$("rts-settings").hidden=$("native-scenario").value!=="rts";};
$("native-preflight").onclick=guarded(async()=>{$("native-preview").hidden=false;$("native-preview").textContent=pretty(await api("/api/native-preflight",nativeConfig()));});
$("native-form").onsubmit=guarded(async e=>{e.preventDefault();await api("/api/native-freeze",{...nativeConfig(),idempotency_key:crypto.randomUUID()});await refresh();queueAfterFreeze();toast("原生清单已冻结，点击启动离线运行");});
$("native-refresh").onclick=guarded(async()=>{
  await refresh();
  const panel=$("scene-picker").querySelector('[aria-pressed="true"]').dataset.panel;
  const types=panel==="shop"?["shop-exchange"]:["shop","rts"];
  const recent=state.jobs.find(j=>types.includes(j.spec.scenario)&&j.execution_status==="succeeded");
  if(recent)await loadNative(recent.id);
  else toast("这个场景还没有完成的报告。");
});
async function loadNative(id){const data=await api("/api/job?"+query({id}));const r=data.report;
  if(data.job.spec.scenario==="selector"){location.hash="selector-lab/"+id;return;}
  if(!r){toast("该实验尚未完成，可在运行管理中查看进度。");return;}
  const scenario=data.job.spec.scenario;
  if(scenario!=="study")location.hash="native-scenes";
  if(scenario!=="study")labUI.switchPanel(({"rts-batch":"fork","rts-agent":r.fork?"fork":"rts","rts-exchange":"rts","shop-exchange":"shop"})[scenario]||"baseline");
  if(data.job.spec.scenario==="study"){location.hash="study";renderStudy(r,id);return;}if(data.job.spec.scenario==="rts-batch"){renderBatch(r,id);return;}if(data.job.spec.scenario==="rts-agent"){renderAgent(r,id);return;}if(data.job.spec.scenario==="rts-exchange"){renderRTS(r,id);return;}if(data.job.spec.scenario==="shop-exchange"){renderExchange(r,id);$("native-results").scrollIntoView();return;}const shop=r.scenario==="shop";labUI.showResult("native-results","baseline");$("native-results").innerHTML=`<div class="card"><h2>${esc(shop?"排程规则对照":"三方 RTS 路线对照")}</h2><p class="muted">${esc(r.evidence_label)} · API ¥0</p><a class="button secondary" href="/api/native-export?${query({job:id})}">导出完整报告、日志与回放 ↓</a><table><thead><tr><th>固定策略</th><th>任务数</th><th>${shop?"平均完工时间（越低越好）":"独胜数 / 独胜率"}</th>${shop?"":"<th>超时数</th>"}</tr></thead><tbody>${r.groups.map(g=>`<tr><td>${esc(ui(g.arm))}</td><td>${g.cases}</td><td>${shop?g.mean_makespan.toFixed(2):g.sole_wins+" / "+(g.sole_win_rate*100).toFixed(1)+"%"}</td>${shop?"":`<td>${g.timeouts}</td>`}</tr>`).join("")}</tbody></table><p class="note">固定策略的开发测试：排程重复不算独立样本；RTS 超时及重复随机种子单独记录。当前结果用于工程检查，不据此判断统计显著性。</p></div>${r.rows.map(row=>`<details class="card"><summary>${esc(row.id)} · ${shop?"完工 "+row.result.makespan:row.result.timeout?"时间上限结束":"胜者 P"+row.result.winner}</summary>${shop?gantt(row.result.schedule):`<p>真实回放种子：${row.result.seed}。原始回放由官方游戏播放器打开。</p><div class="toolbar"><a class="button secondary" href="/api/native-artifact?${query({job:id,trial:row.id,kind:"replay"})}">下载原始 .wzrp 回放</a><a class="button secondary" href="/api/native-artifact?${query({job:id,trial:row.id,kind:"log"})}">下载原始对局日志</a></div>`}<pre>${esc(pretty(row))}</pre></details>`).join("")}`;$("native-results").scrollIntoView();}

$("shop-example").onclick=guarded(async()=>{
  const source='def organize(packet):\n    return {"instruction": "说明这条经验适用的条件", "evidence_ids": [packet["evidence"][0]["id"]]}';
  const saved=await api("/api/strategies",{name:"排程示例 · 首条同伴记录",kind:"python",source});
  await refresh();
  $("exchange-strategy").value=saved.id;
});
let watching;
$("exchange-form").onsubmit=guarded(async event=>{
  event.preventDefault();
  const button=event.submitter;
  button.disabled=true;
  try{
    const job=await api("/api/shop-exchange",{strategy:$("exchange-strategy").value,cases:Number($("exchange-cases").value)});
    if(button.value!=="run"){await refresh(); queueAfterFreeze();return;}
    await api("/api/control",{id:job.id,action:"start"});
    watching=job.id;
    $("exchange-status").textContent="已启动 · "+job.id;
    await refresh();
    while(watching===job.id){
      const data=await api("/api/job?"+query({id:job.id}));
      if(watching!==job.id)return;
      const status=data.job.execution_status;
      $("exchange-status").textContent=ui(status)+" · "+ui(data.job.phase)+" · "+job.id;
      if(status==="succeeded"){
        renderExchange(data.report,job.id);
        if(location.hash==="#native-scenes")$("native-results").scrollIntoView();
        return;
      }
      if(!["running","queued"].includes(status))return;
      await new Promise(resolve=>setTimeout(resolve,1200));
    }
  }finally{button.disabled=false;}
});

function pairedTable(report,names){
  if(!report.comparisons)return "";
  return `<h3>同一份工单，换一种交流方式会怎样？</h3>
  <p>节省时间 = 参照组工期 − 实验组工期。正数表示更快，异常回退也计入结果。</p>
  <table><thead><tr><th>实验组 / 参照组</th><th>平均节省</th><th>更快 / 持平 / 更慢</th><th>异常案例</th></tr></thead>
  <tbody>${report.comparisons.map(c=>`<tr><td>${names[c.treatment]} / ${names[c.reference]}</td>
  <td>${c.mean_saved.toFixed(2)}</td><td>${c.better} / ${c.ties} / ${c.worse}</td><td>${c.invalid}</td></tr>`).join("")}</tbody></table>
  <p class="note">无消息组保留相同的工单、自身记录和决策权限。每例只决策一次，差异可能受采样影响。离线结果只验证流程。</p>`;
}

function renderExchange(report,id){
  labUI.showResult("native-results","shop");
  const names={self:"独自复盘",best_record:"最佳历史记录",plugin:"插件选择记录",
               model_silent:"接收者无消息",model_free:"高质量自由摘要",model_plugin:"插件辅助摘要"};
  const failures=report.rows.reduce((sum,row)=>sum+Object.values(row.arms).filter(
    arm=>arm.delivery_valid===false||arm.decision_valid===false).length,0);
  const totals=Object.keys(report.rows[0].arms).map(key=>{
    const arms=report.rows.map(row=>row.arms[key]);
    const mean=arms.reduce((sum,arm)=>sum+arm.result.makespan,0)/arms.length;
    const bytes=arms.reduce((sum,arm)=>sum+arm.bytes,0);
    const calls=(report.calls||[]).filter(call=>call.arm===key);
    const tokens=calls.reduce((sum,call)=>sum+(call.usage?.prompt_tokens||0)+(call.usage?.completion_tokens||0),0);
    const cost=calls.reduce((sum,call)=>sum+call.charge,0);
    const usage=calls.length?` · ${report.mode==="离线模拟"?"模拟用量":"已知用量"} ${tokens} 词元 · ${report.mode==="离线模拟"?"模拟账本":"账本费用"} ${money(cost)}`:"";
    return `<li>${esc(names[key])} · 平均完工时间 ${mean.toFixed(2)} · 消息合计 ${bytes} 字节${usage}</li>`;
  }).join("");
  $("native-results").innerHTML=`<div class="card"><h2>两轮排程协作报告</h2>
    <p>${esc(report.mode)} · ${report.rows.length} 个共同案例 · API 费用 ${money(report.api_cny)} · 交付或决策异常 ${failures} 条</p>
    <p>策略 · ${esc(report.manifest.strategy.name)} <button id="save-exchange" class="secondary">下载配对报告 JSON</button></p>
    ${pairedTable(report,names)}<ul>${totals}</ul><p>完工时间越低越好。两种摘要拥有相同的消息上限与调用机会，实际用量单独统计。</p>
    <details><summary>模型调用与费用回执</summary><pre>${esc(pretty(report.calls||[]))}</pre></details></div>`+
    report.rows.map((row,index)=>`<details class="card"><summary>案例 ${index+1} · ${report.model_paired_deltas?.[index]===undefined?"查看记录":"相对自由摘要"+(report.model_paired_deltas[index]>0?"多用 ":"节省 ")+Math.abs(report.model_paired_deltas[index])+" 时间单位"}</summary>
      ${row.audit?`<p>原规则 · ${esc(ui(row.audit.own))}　新工单四条规则的最短工期 · ${row.audit.best}（仅事后核算）</p>
      <details><summary>查看工单、策略选择与各规则工期</summary><pre>${esc(pretty(row.audit))}</pre></details>`:""}
      <h3>第一轮 · 各方向试排</h3><ul>${Object.entries(row.round1).map(([rule,value])=>
        `<li>${esc(ui(rule))} · 完工时间 ${value.makespan}</li>`).join("")}</ul>
      <h3>第二轮 · 分享、决策与新工单结果</h3>${Object.entries(row.arms).map(([key,arm])=>
        `<div class="step"><h4>${esc(names[key])}</h4><p>实际消息 · ${arm.bytes} 字节</p>
        <pre>${esc(arm.message?.length?(typeof arm.message==="string"?arm.message:pretty(arm.message)):"没有收到消息")}</pre>
        <p>${arm.adopted?"更换规则":"保留原规则"} · ${esc(ui(arm.rule))} · ${esc(arm.reason)}</p>
        <p>完工时间 ${arm.result.makespan}${row.audit?" · 距最短工期 "+(arm.result.makespan-row.audit.best):""}${arm.delivery_valid===false?" · 消息未通过交付校验":""}</p>
        <details><summary>查看排程</summary>${gantt(arm.result.schedule)}</details></div>`).join("")}</details>`).join("");
  sceneCharts.shop(report,names,ui);
  $("save-exchange").onclick=()=>{
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([pretty(report)],{type:"application/json"}));
    link.download=id+".json";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  };
}
$("panel-example").onclick=guarded(async()=>{
  const saved=await api("/api/strategies",{name:"RTS · 分享获胜记录",kind:"python",source:state.rts_example});
  await refresh();
  $("panel-strategy").value=saved.id;
});
$("rts-study").onsubmit=guarded(async event=>{
  event.preventDefault();
  const button=event.submitter;
  button.disabled=true;
  const status=$("panel-status");
  try{
    status.textContent="正在冻结对局和策略…";
    const job=await api("/api/rts-exchange",{panel:$("panel-id").value,strategy:$("panel-strategy").value,
      timing:$("panel-time").value,start:$("panel-start").value,memory:Number($("panel-memory").value)});
    await api("/api/control",{id:job.id,action:"start"});
    await refresh();
    for(;;){
      const data=await api("/api/job?"+query({id:job.id}));
      status.textContent=job.id+" · "+ui(data.job.execution_status);
      if(data.job.execution_status==="succeeded"){renderRTS(data.report,job.id);break;}
      if(!["queued","running"].includes(data.job.execution_status)){status.textContent+=" "+(data.job.error||"");break;}
      await new Promise(resolve=>setTimeout(resolve,800));
    }
  }catch(error){status.textContent=error.message;throw error;}
  finally{button.disabled=false;}
});
function renderRTS(r,id){
  if($("agent-output").dataset.panel==="rts")$("agent-output").replaceChildren();
  $("panel-results").hidden=false;
  const names={custom:"所选时机",always:"同策略每轮尝试",silent:"只看自己",best:"每轮优先发胜局"};
  const timing={loss:"仅战败后",periodic:"每两轮",always:"每轮"};
  const route={generic:"通用",hover:"机动",turtle:"防守"};
  const base=x=>x.base==="small"?"小型":"高级";
  const outcome=x=>x.timeout?"超时":x.won?"独胜":"战败";
  const fact=x=>`第 ${x.round} 轮 · ${base(x)}开局 · 位置 ${x.rotation} · ${route[x.route]} · ${outcome(x)}`;
  const keys=Object.keys(names), target=$("panel-results");
  target.innerHTML=`<div class="card"><h2>${esc(r.strategy)} · ${timing[r.timing]}</h2>
    <p>共 ${r.rounds} 轮 · 记忆窗口 ${r.memory} 轮 · API ¥0</p>
    <table><thead><tr><th>对照</th><th>独胜 / 总轮</th><th>超时</th><th>发送次数</th><th>消息字节</th></tr></thead><tbody>
    ${keys.map(k=>{const g=r.groups[k];return `<tr><td>${names[k]}</td><td>${g.wins} / ${r.rounds}</td><td>${g.timeouts}</td><td>${g.sends}</td><td>${g.bytes}</td></tr>`;}).join("")}</tbody></table>
    <p>相对只看自己，所选策略独胜数变化 ${r.groups.custom.wins-r.groups.silent.wins} 场。相对每轮尝试，消息字节变化 ${r.groups.custom.bytes-r.groups.always.bytes}。</p>
    <p class="note">同一轮选同一路线会复用同一场比赛。跨轮决策相关，结果仅描述本次历史重放。字节只计实际发送的记录。</p>
    <div class="toolbar"><button class="secondary" id="round-prev">上一轮</button><b id="round-number"></b><button class="secondary" id="round-next">下一轮</button>
    <button class="secondary" id="round-diff">跳到下一处打法分叉</button></div>
    <input aria-label="回放轮次" id="round-position" type="range" min="1" max="${r.rounds}" value="1" class="wide">
    <div class="two-col" id="round-cards"></div></div>`;
  let i=0;
  function show(index){
    i=index;
    $("round-position").value=i+1;
    $("round-number").textContent="第 "+(i+1)+" / "+r.rounds+" 轮";
    $("round-prev").disabled=i===0;
    $("round-next").disabled=i===r.rounds-1;
    $("round-cards").innerHTML=keys.map(k=>{
      const x=r.groups[k].trace[i];
      const link=kind=>"/api/rts-artifact?"+query({job:id,round:i+1,route:x.route,kind});
      return `<article class="step"><h3>${names[k]} · ${route[x.route]} · ${outcome(x)}</h3>
      <p>${base(x)}开局 · 位置 ${x.rotation} · 种子 ${x.seed}</p>
      <p>赛后 · ${x.message.length?fact(x.message[0]):x.trigger?"触发但没有选出记录":x.next?"未触发":"结束"}（${x.bytes} 字节）</p>
      <p><b>${x.next?(x.next===x.route?"保留":"改选")+route[x.next]:"完成"}</b> · ${esc(x.reason)}</p>
      <details><summary>本轮可分享的记录</summary>${x.peers.map(m=>`<p>${fact(m)}</p>`).join("")}</details>
      <details><summary>同伴记忆 · ${x.memory.length} 条</summary>${x.memory.map(m=>`<p>${fact(m)}</p>`).join("")}</details>
      <a href="${link("wzrp")}">官方回放文件</a> · <a href="${link("log")}">终局日志</a></article>`;
    }).join("");
  }
  $("round-prev").onclick=()=>show(i-1);
  $("round-next").onclick=()=>show(i+1);
  $("round-position").oninput=e=>show(Number(e.target.value)-1);
  $("round-diff").onclick=()=>{
    for(let j=1;j<=r.rounds;j++){
      const n=(i+j)%r.rounds;
      if(new Set(keys.map(k=>r.groups[k].trace[n].route)).size>1)return show(n);
    }
    toast("本次各组打法始终相同");
  };
  sceneCharts.panel(r,names);
  show(0);
  if(location.hash==="#native-scenes")target.scrollIntoView();
}
function agentEstimate(){
  const dynamic=$("agent-mode").value==="dynamic", live=$("agent-receiver").value==="live";
  const n=Number($("agent-rounds").value);
  $("agent-engine").hidden=!dynamic;
  $("agent-rounds").max=dynamic?8:16;
  $("agent-cut").max=n-1;
  $("agent-estimate").textContent=(dynamic?"新开 "+3*n+" 场":"复用历史记录")+" · 最多 "+3*(n-1)+" 次逻辑决策 · "+(live?"只冻结。真实调用需管理员核价并在本机显式启动。":"不会调用付费 API");
  $("agent-submit").textContent=live?"冻结真实模型实验":"启动离线实验";
}
agentEstimate();
$("agent-form").oninput=agentEstimate;
$("agent-example").onclick=guarded(async()=>{
  const saved=await api("/api/strategies",{name:"记忆 · 只留胜局",kind:"python",source:state.memory_example});
  await refresh();
  $("agent-memory").value=saved.id;
});
$("agent-form").onsubmit=guarded(async e=>{
  e.preventDefault();
  const status=$("agent-progress"),button=$("agent-submit");
  button.disabled=true;
  try{
    const strategy=$("panel-strategy").value;
    if(!strategy)throw Error("请先在上方选择 RTS 发送策略");
    const job=await api("/api/rts-agent",{strategy,updater:$("agent-memory").value,panel:$("panel-id").value,
      mode:$("agent-mode").value,receiver:$("agent-receiver").value,rounds:Number($("agent-rounds").value),
      intervention:Number($("agent-cut").value),start:$("panel-start").value,timing:$("panel-time").value,
      memory:Number($("panel-memory").value),exe:$("agent-exe").value,mp:$("agent-mp").value,
      map:$("agent-map").value,base:$("agent-base").value,minutes:Number($("agent-min").value)});
    if(job.spec.live){
      status.textContent="已冻结 · "+job.id+" · 硬预算 "+money(job.spec.estimate.hard_cap_cny)+" · 未发出请求";
      await refresh();return;
    }
    await api("/api/control",{id:job.id,action:"start"});
    await refresh();
    for(;;){
      const data=await api("/api/job?"+query({id:job.id}));
      status.textContent=job.id+" · "+ui(data.job.execution_status)+(job.spec.settings?" · 已完成 "+data.events.filter(x=>x.kind==="game_end").length+" 场":"");
      if(data.job.execution_status==="succeeded"){renderAgent(data.report,job.id);break;}
      if(!["running","queued"].includes(data.job.execution_status)){status.textContent+=" "+(data.job.error||"");break;}
      await new Promise(resolve=>setTimeout(resolve,2000));
    }
  }catch(err){status.textContent=err.message;throw err;}
  finally{button.disabled=false;}
});
function renderAgent(r,id){
  if(!r.fork)$("panel-results").hidden=true;
  labUI.showResult("agent-output",r.fork?"fork":"rts");
  const names={original:"正常交流",silent:"只看自己",remove:"撤回一次",reference:"原轨迹",fork:"新分支"},routes={generic:"通用",hover:"机动",turtle:"防守"};
  const branches=Object.entries(r.branches),cut=(r.fork?.cut??r.intervention)-1,original=r.branches.original||r.branches.reference;
  const diff=original.findIndex((x,i)=>x.own.route!==(r.branches.remove||r.branches.fork)[i].own.route);
  if(r.fork&&r.live)names.reference="模型重算原消息";
  const effect=r.fork?forkAnalysis(r):!r.branches.remove[cut].removed?"该轮没有消息，撤回未生效，沿用原轨迹。":diff<0?"已撤回，后续打法未变。":"已撤回，首次打法分叉在第 "+(diff+1)+" 轮。";
  const output=$("agent-output");
  const total=(rows,fn)=>rows.reduce((s,x)=>s+Number(fn(x)),0);
  output.innerHTML=`<section class="card"><h2>${r.fork?"检查点分支对照":r.dynamic?"动态原生对局":"历史重放"} · ${r.live?"真实模型":"模拟接收者"}</h2>
  <p>发送策略 · ${esc(r.sender)}　记忆 · ${esc(r.updater)}　账本 ${money(r.api_cny)}</p>
  <table><thead><tr><th>组别</th><th>独胜 / 轮数</th><th>超时</th><th>投递字节</th><th>决策回退</th></tr></thead><tbody>
  ${branches.map(([k,a])=>`<tr><td>${names[k]}</td><td>${total(a,x=>x.own.won)} / ${a.length}</td><td>${total(a,x=>x.own.timeout)}</td><td>${total(a,x=>x.bytes)}</td><td>${total(a,x=>!x.valid)}</td></tr>`).join("")}</tbody></table>
  <p class="note">第 ${cut+1} 轮 · ${effect} 同路线复用同一场。不同路线的随机种子可能不同，模型采样也会影响差异。</p>
  ${r.fork?`<p>来源 · ${esc(r.fork.parent)} / ${names[r.fork.branch]} · 原始文件保持不变</p>
  <div class="two-col">${branches.map(([k,a])=>{
    const sample=a[cut],msg=sample.message.map(forkFact).join("、")||"无消息";
    return `<div class="step"><h3>${names[k]}</h3><p>${esc(msg)}</p>
    <p>更新后记忆 · ${esc(sample.memory.map(forkFact).join("、")||"空")}</p>
    <p>下轮 · ${routes[sample.next]}　${esc(sample.reason)}</p></div>`;
  }).join("")}</div>
  <div class="toolbar"><button id="fork-back" class="secondary">查看父实验</button><button id="fork-again" class="secondary">从此分支继续实验</button></div>
  <p class="muted">差值 = 新分支 − 原轨迹。点击轮次查看当轮对局和记忆。</p>
  <table><thead><tr><th>轮次</th><th>消息</th><th>记忆</th><th>下轮打法</th><th>独胜差</th><th>字节差</th></tr></thead><tbody>
  ${r.comparison.changes.map(c=>`<tr><td><button type="button" class="secondary" data-reveal-round="${c.round}">${c.round}</button></td><td>${c.message?"改变":"相同"}</td><td>${c.memory?"改变":"相同"}</td><td>${c.round===original.length?"结束":c.decision?"改变":"相同"}</td><td>${c.wins}</td><td>${c.bytes}</td></tr>`).join("")}</tbody></table>`:""}
  <button class="secondary" id="agent-download">下载逐轮报告</button>
  ${original.map((x,i)=>`<details id="agent-step-${i+1}" class="step" ${i===cut?"open":""}><summary>第 ${i+1} 轮 · ${x.own.base==="small"?"小型":"高级"}开局 · 位置 ${x.own.rotation} · ${branches.map(([k,a])=>names[k]+" "+routes[a[i].own.route]).join(" / ")}</summary>
  ${branches.map(([k,a])=>{
    const y=a[i], link=kind=>"/api/agent-artifact?"+query({job:id,round:i+1,route:y.own.route,kind});
    const facts=list=>list.map(m=>"第"+m.round+"轮"+routes[m.route]+(m.timeout?"超时":m.won?"获胜":"战败")).join("、")||"无";
    return `<article><h3>${names[k]} · ${routes[y.own.route]} · ${y.own.timeout?"超时":y.own.won?"获胜":"战败"}</h3>
    <p>${y.removed?"已撤回 "+facts(y.proposal):"收到 "+facts(y.message)}　记忆更新 · ${facts(y.before)} → ${facts(y.memory)}</p>
    <p>${y.shared_decision?"接收者输入相同，复用原决策。":""}下一轮 · ${routes[y.next]||"结束"}　${esc(y.reason)}</p>
    <a href="${link("wzrp")}">下载回放</a> · <a href="${link("log")}">终局日志</a>
    <details><summary>策略记录、接收者输入与回执编号</summary><pre>${esc(pretty(y))}</pre></details></article>`;
  }).join("")}</details>`).join("")}</section>`;
  if(r.fork){
    $("fork-back").onclick=guarded(async()=>loadNative(r.fork.parent));
    $("fork-again").onclick=guarded(async()=>{
      await refresh();
      $("fork-parent").value=id;
      $("fork-parent").dispatchEvent(new Event("change"));
      labUI.switchPanel("fork");$("fork-form").scrollIntoView();
    });
    output.querySelectorAll("[data-reveal-round]").forEach(b=>b.onclick=()=>{
      const step=$("agent-step-"+b.dataset.revealRound);
      step.open=true;
      step.scrollIntoView();
    });
  }
  sceneCharts.agent(r,names);
  $("agent-download").onclick=()=>{
    const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([pretty(r)],{type:"application/json"}));
    a.download=id+".json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  if(location.hash==="#native-scenes")output.scrollIntoView();
}

function forkAnalysis(r){
  const c=r.comparison,first=c.changes[0];
  const effect=!first.message?"投递内容相同。":!first.memory?"消息变化，但没有改变记忆。":!first.decision?"记忆变化，当轮决策相同。":"消息、记忆与下一步决策均改变。";
  return effect+(c.first_route?"首次打法分叉在第 "+c.first_route+" 轮。":"后续打法没有分叉。")+
    "分支减原轨迹，独胜变化 "+c.wins+" 场，投递变化 "+c.bytes+" 字节。";
}
let forkSource;
function forkFact(m){
  return "第 "+m.round+" 轮 · "+({generic:"通用",hover:"机动",turtle:"防守"})[m.route]+" · "+(m.timeout?"超时":m.won?"独胜":"战败");
}
function forkPreview(){
  const source=forkSource?.branches[$("fork-branch").value];
  if(!source)return;
  const row=source[Number($("fork-round").value)-1];
  $("fork-preview").textContent="自身战绩："+forkFact(row.own)+"。原消息："+(row.message.map(forkFact).join("、")||"无")+"。写入前记忆："+(row.before.map(forkFact).join("、")||"空")+"。原决策依据："+row.reason;
  $("fork-message").innerHTML='<option value="same">原样恢复 · 检查复现</option><option value="none">撤回 · 不投递</option>'+
    row.peers.map(m=>`<option value="${esc(m.id)}">改发 · ${esc(forkFact(m))}</option>`).join("");
}
$("fork-parent").onchange=guarded(async()=>{
  const id=$("fork-parent").value;
  forkSource=null;
  for(const field of ["fork-branch","fork-round","fork-message","fork-preview","fork-status"])$(field).textContent="";
  if(!id)return;
  const data=await api("/api/job?"+query({id}));
  if(id!==$("fork-parent").value)return;
  forkSource=data.report;
  studyMode();
  const labels={original:"正常交流",remove:"撤回一次",silent:"只看自己",fork:"重跑分支"};
  $("fork-branch").innerHTML=Object.keys(labels).filter(k=>forkSource.branches[k]).map(k=>`<option value="${k}">${labels[k]}</option>`).join("");
  $("fork-round").innerHTML=Array.from({length:data.job.spec.rounds-1},(_,i)=>`<option value="${i+1}">第 ${i+1} 轮结束后</option>`).join("");
  forkPreview();
});
$("fork-branch").onchange=forkPreview;
$("fork-round").onchange=forkPreview;
$("fork-open").onclick=guarded(async()=>{if(forkSource)await loadNative($("fork-parent").value);});
$("fork-form").onsubmit=guarded(async e=>{
  e.preventDefault();
  const batch=e.submitter===$("batch-run");
  const status=$("fork-status"),button=e.submitter;
  button.disabled=true;
  try{
    const common={parent:$("fork-parent").value,branch:$("fork-branch").value,receiver:$("study-mode").value};
    const job=batch?await api("/api/rts-batch",{...common,repeats:Number($("batch-reps").value)}):
      await api("/api/rts-fork",{...common,round:Number($("fork-round").value),replacement:$("fork-message").value});
    if(job.spec.live){
      status.textContent="仅已冻结 "+job.id+" · 最多 "+job.spec.estimate.logical_calls_max+" 次逻辑调用 · 预算上限 "+money(job.spec.estimate.hard_cap_cny)+" · 未启动";
      await refresh();return;
    }
    await api("/api/control",{id:job.id,action:"start"});
    await refresh();
    for(;;){
      const data=await api("/api/job?"+query({id:job.id}));
      status.textContent=job.id+" · "+ui(data.job.execution_status)+" "+(data.job.error||"");
      if(data.job.execution_status==="succeeded"){if(batch)renderBatch(data.report,job.id);else renderAgent(data.report,job.id);await refresh();break;}
      if(!["running","queued"].includes(data.job.execution_status))break;
      await new Promise(resolve=>setTimeout(resolve,1500));
    }
  }catch(err){status.textContent=err.message;throw err;}
  finally{button.disabled=false;}
});

function studyMode(){
  const live=$("study-mode").value==="live";
  $("fork-run").textContent=live?"仅冻结真实模型分支":"新建分支并离线重跑";
  $("batch-run").textContent=live?"仅冻结真实模型批量消融":"启动离线批量消融";
  const n=forkSource?Object.values(forkSource.branches)[0].length-1:0;
  $("batch-estimate").textContent=n+" 个检查点 · "+(n*Number($("batch-reps").value)*13)+" 次逻辑调用（重试另计）。每条摘要上限 256 "+(live?"词元。网页不会付费启动。":"字节。模拟结果只验证流程。");
}
$("study-mode").onchange=studyMode;
$("batch-reps").onchange=studyMode;
studyMode();

function renderBatch(r,id){
  labUI.showResult("agent-output","fork");
  const labels={full:"完整",no_result:"去结果",no_condition:"去开局与位置"};
  function name(key){
    if(key==="silent")return "不发新消息";
    const [mask,arm]=key.split("/");
    return labels[mask]+" · "+(arm==="free"?"自由摘要":"插件辅助");
  }
  const output=$("agent-output");
  const routes={generic:"通用",turtle:"防守",hover:"机动"};
  output.innerHTML=`<section class="card"><h2>同一检查点，换条消息会怎样？</h2>
    <p>${r.live?"真实模型":"离线模拟 · 只验证流程"} · ${r.rows.length/r.repeats} 个检查点 × ${r.repeats} 次重复 · API ${money(r.api_cny)}</p>
    <p class="note">同一遮蔽条件下，两组可见事实相同，各有一次摘要、一次接收决策和 ${r.cap} ${r.live?"词元":"字节"}的消息上限。插件组多一份组织建议。实际总用量可能不同。</p>
    <h3>配对结果</h3>
    <p>左组相对右组。增胜和失胜按独胜状态变化统计，包含回退和超时。净差另排除异常及超时，显示净胜差 / 剩余配对数。</p>
    <div class="hscroll"><table><thead><tr><th>左组 / 右组</th><th>改选</th><th>增胜 / 失胜</th><th>同输入改选</th><th>异常 / 超时</th><th>净差 / 对数</th></tr></thead><tbody>
    ${r.comparisons.map(c=>`<tr><td>${name(c.treatment)} / ${name(c.reference)}</td><td>${c.changed}</td><td>${c.gains} / ${c.losses}</td><td>${c.unstable??"—"}</td><td>${c.invalid} / ${c.timeouts}</td><td>${c.clean_delta??"—"} / ${c.clean_count??"—"}</td></tr>`).join("")}</tbody></table></div>
    <p>同输入改选提示采样或输出异常。遮蔽只作用于本轮同伴记录，过去记忆与自身战绩可能透露部分条件。重复和相邻轮次不能当作独立样本。</p>
    <h3>通信与全流程成本</h3>
    <table><thead><tr><th>组别</th><th>消息${r.live?"词元":"字节"}</th><th>尝试</th><th>已知词元</th><th>未知用量</th><th>${r.live?"账本":"模拟账本"}</th></tr></thead><tbody>
    ${Object.entries(r.totals||{}).map(([k,t])=>`<tr><td>${name(k)}</td><td>${t.units}</td><td>${t.attempts}</td><td>${t.tokens}</td><td>${t.unknown}</td><td>${money(t.charge)}</td></tr>`).join("")}</tbody></table>
    <button class="secondary" id="batch-download">下载配对分析与逐条记录</button>
    ${r.rows.map(row=>`<details class="step"><summary>第 ${row.round} 轮后 · 重复 ${row.replicate} · 自由摘要 ${routes[row.arms["full/free"].route]} / 插件辅助 ${routes[row.arms["full/plugin"].route]}</summary>
    ${Object.entries(row.arms).map(([k,a])=>`<article><h3>${name(k)} · ${routes[a.route]} · ${a.timeout?"超时":a.won?"独胜":"未独胜"}</h3><p>${esc(a.receiver_input.message||"无投递")} ${a.delivery_valid?"":"（交付失败）"}</p><p>${esc(a.reason)}</p><details><summary>接收输入、原始摘要与回执编号</summary><pre>${esc(pretty(a))}</pre></details></article>`).join("")}</details>`).join("")}</section>`;
  $("batch-download").onclick=()=>{
    const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([pretty(r)],{type:"application/json"}));
    a.download=id+".json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  if(location.hash==="#native-scenes")output.scrollIntoView();
}

const domains={selector:"代码核验",rts:"RTS",shop:"车间排程",cli:"CLI"};
function studyOptions(){
  const source=$("study-parent"),strategy=$("study-strategy"),history=$("study-history");
  const done=state.jobs.filter(j=>j.execution_status==="succeeded");
  source.innerHTML=opts(done.filter(j=>j.spec.scenario==="rts-agent").map(j=>({id:j.id,name:(j.spec.fork?"分支":j.spec.panel?"历史":"原生")+" · "+j.spec.rounds+" 轮 · "+j.id})),source.value);
  strategy.innerHTML=opts([{id:"boundary",name:"条件对照经验（内置）"},...state.strategies.filter(s=>s.kind!=="builtin").map(s=>({id:s.id,name:s.name+" · "+s.id.slice(-6)}))],strategy.value);
  history.innerHTML='<option value="">选择研究报告</option>'+opts(done.filter(j=>j.spec.scenario==="study").map(j=>({id:j.id,name:domains[j.spec.domain]+" · "+(j.spec.live?"真实模型":"模拟")+" · "+j.spec.sender.name+" · "+j.id})),history.value);
  const grid=$("grid-source");
  const previous=grid.value;
  grid.innerHTML='<option value="">全部新跑</option>'+done.filter(j=>j.spec.scenario==="study"&&j.spec.source?.minutes===60&&j.spec.source.rotations===1).map(j=>`<option value="${esc(j.id)}">复用已验证的 12 局 · ${esc(j.id)}</option>`).join("");
  grid.value=previous;
  const paths=done.find(j=>j.spec.scenario==="rts-agent"&&j.spec.settings?.engine)?.spec.settings.engine.paths;
  if(paths){$("map-exe").value ||= paths.exe;$("map-mp").value ||= paths.mp;}
  const pending=state.jobs.filter(j=>j.spec.scenario==="study"&&j.spec.live&&["idle","paused","failed"].includes(j.execution_status));
  const box=$("study-paid");
  box.hidden=!pending.length;
  box.innerHTML="<h3>真实模型 · 待确认</h3>"+pending.map((j,i)=>`<p>${domains[j.spec.domain]} · ${esc(j.spec.sender.name)} · ${esc(j.id)} · ${j.spec.estimate.logical_calls_max} 次逻辑请求 · 单任务上限 ${money(j.spec.estimate.hard_cap_cny)}</p>`+(state.capabilities.study_live?`<button data-paid="${i}" class="secondary">确认付费启动或恢复</button>`:"<p>当前服务关闭付费派发。需在本地启动服务时明确设置 --allow-study-live。</p>")).join("");
  box.querySelectorAll("[data-paid]").forEach(b=>b.onclick=guarded(async()=>{
    const j=pending[Number(b.dataset.paid)],cap=j.spec.estimate.hard_cap_cny;
    if(!confirm("将调用付费模型，单任务预算上限 "+money(cap)+"。确认启动 "+j.id+"？"))return;
    await api("/api/study-live",{id:j.id,confirm:j.id,cap,action:j.execution_status==="idle"?"start":"resume"});
    await refresh();await watchStudy(j);
  }));
  studyEstimate();
}
function studyEstimate(){
  const domain=$("study-domain").value,rts=domain==="rts",live=$("study-receiver").value==="live";
  const strategy=$("study-strategy");
  const version=state?.versions.find(v=>v.id===strategy.dataset.version);
  if(version&&(version.domain!==domain||version.strategy.id!==strategy.value))delete strategy.dataset.version;
  const split=domain==="cli"&&$("cli-time").value==="distributed";
  $("split-info").hidden=!split;
  const sample=rts&&$("map-select").value==="sample";
  const matrix=rts&&$("map-select").value==="matrix";
  const multi=matrix||rts&&$("map-select").value==="multi";
  $("grid-info").hidden=!matrix;$("rot-field").hidden=matrix;$("ordinary-maps").hidden=matrix;
  $("map-mode").hidden=!rts;$("map-fields").hidden=!multi;$("cli-mode").hidden=domain!=="cli";
  $("study-origin").hidden=!rts||multi||sample;
  $("study-count").hidden=rts;
  const prompt=state?.strategies.find(s=>s.id===$("study-strategy").value)?.kind==="prompt";
  $("strategy-caution").textContent=!live&&split?"分散证据的离线模拟按环境直接匹配，不读取策略偏好。要测试策略如何筛选证据，请选合成耗时。":!live&&prompt?"离线模式只检查提示词的交付流程，不会模拟模型对提示词的理解。要对比选取了哪些证据，可使用受限 Python 策略。":"";
  $("study-roots").disabled=rts;
  const n=sample?8:split?16*Number($("study-roots").value):matrix?8:multi?2*Number($("map-rot").value):rts?(state.jobs.find(j=>j.id===$("study-parent").value)?.spec.rounds||1)-1:Number($("study-roots").value)*(domain==="cli"?($("cli-time").value!=="fixture"?4:3):1);
  if(!state?.capabilities?.study_v7){
    $("study-start").disabled=true;
    $("study-estimate").textContent="当前服务版本较旧，请重新启动新版实验室。";
    return;
  }
  $("study-start").disabled=!n||(sample&&live);
  $("study-start").textContent=live?"冻结模型实验":"启动离线对照";
  $("study-estimate").textContent=sample&&live?"内置对局只支持离线模拟。使用真实模型请切换地图来源。":(sample?"两张地图 · 两组对手 · 两个出生位 · 历史胜负，模拟决策。":matrix?($("grid-source").value?"复用 12 局，补跑 12 局 · ":"24 场原生对局 · "):multi?n*6+" 场原生对局 · ":domain==="cli"&&$("cli-time").value!=="fixture"?(split?n/16*346:n*198+n/4*22)+" 次子进程启动（含预热） · ":"")+n+" 个案例 × 7 组 × "+$("study-reps").value+" 次重复，共 "+n*13*Number($("study-reps").value)+" 次逻辑请求。每条消息上限 256 "+(live?"词元，单独确认后才可启动。":"字节，全部模拟。");
}
$("study-overview").onclick=guarded(async()=>{
  await refresh();
  const groups=await api("/api/study-overview");
  $("study-table").innerHTML="<p>按策略、模型配置、代码版本、消息上限及重复数分组。各场景单独解读，不合并分数。词元顺序为待测 / 自由摘要。</p>"+Object.entries(groups).map(([hash,rows])=>{
    const spec=state.jobs.find(j=>j.id===rows[0].id)?.spec;
    return `<h3>${esc(spec?.sender.name)} · ${spec?.live?"真实模型":"离线模拟"} · ${esc(hash.slice(0,8))}</h3>
    <div class="hscroll"><table><thead><tr><th>场景</th><th>独立单元</th><th>主差值</th><th>95% 区间</th><th>敏感性剔除</th><th>已知词元</th><th>报告</th></tr></thead><tbody>
    ${rows.map(x=>`<tr><td>${domains[x.domain]} · ${x.mode}</td><td>${x.roots}</td><td>${x.delta.toFixed(3)} ${esc(x.unit)}</td><td>${x.ci?x.ci.map(v=>v.toFixed(3)).join(" 至 "):"样本不足"}</td><td>${x.excluded}</td><td>${x.tokens.join(" / ")}</td><td><button class="secondary" data-review="${esc(x.id)}">${esc(x.id.slice(-6))}</button></td></tr>`).join("")}</tbody></table></div>`;
  }).join("");
  $("study-table").querySelectorAll("[data-review]").forEach(b=>b.onclick=guarded(()=>loadNative(b.dataset.review)));
});
$("study-form").oninput=studyEstimate;
$("study-history").onchange=guarded(async e=>{if(e.target.value)await loadNative(e.target.value);});
$("study-form").onsubmit=guarded(async e=>{
  e.preventDefault();
  const status=$("study-status"),button=$("study-start");
  button.disabled=true;
  try{
    const j=await api("/api/study",{sample:$("map-select").value==="sample",multi:!["history","sample"].includes($("map-select").value),matrix:$("map-select").value==="matrix",archive:$("grid-source").value,distributed:$("cli-time").value==="distributed",exclusive:$("cli-time").value==="exclusive",exe:$("map-exe").value,mp:$("map-mp").value,rotations:Number($("map-rot").value),native_cli:$("cli-time").value!=="fixture",domain:$("study-domain").value,parent:$("study-parent").value,
      strategy:$("study-strategy").value,version:$("study-strategy").dataset.version,roots:Number($("study-roots").value),repeats:Number($("study-reps").value),receiver:$("study-receiver").value});
    if(j.spec.live){status.textContent=j.id+" 已冻结 · 上限 "+money(j.spec.estimate.hard_cap_cny)+" · 未启动";await refresh();return;}
    await api("/api/control",{id:j.id,action:"start"});
    await refresh();
    await watchStudy(j);
  }catch(err){status.textContent=err.message;throw err;}
  finally{studyEstimate();}
});
async function watchStudy(j){
    const status=$("study-status");
    for(;;){
      const data=await api("/api/job?"+query({id:j.id}));
      status.textContent=j.id+" · "+ui(data.job.execution_status)+" · "+ui(data.job.phase)+" "+(data.job.error||"");
      if(data.job.execution_status==="succeeded"){await refresh();renderStudy(data.report,j.id);break;}
      if(!["queued","running"].includes(data.job.execution_status))break;
      await new Promise(resolve=>setTimeout(resolve,2000));
    }
}
function strategyRoom(r){
  const cases=r.rows.filter(x=>x.rep===1);
  const roots=[...new Set(cases.map(x=>x.root))];
  const avg=xs=>xs.reduce((a,b)=>a+b,0)/xs.length;
  const grouped=fn=>avg(roots.map(k=>avg(cases.filter(x=>x.root===k).map(fn))));
  const fixed=Object.fromEntries(Object.keys(cases[0].alternatives).map(a=>[a,grouped(x=>x.alternatives[a])]));
  const best=Math.max(...Object.values(fixed));
  const oracle=grouped(x=>Math.max(...Object.values(x.alternatives)));
  return {fixed,best,oracle,gap:oracle-best};
}
function studyEvidence(r){
  const d=r.diagnostics;
  if(!d)return "";
  const cases=r.rows.filter(x=>x.rep===1);
  const report=[`<h3>实验能区分不同决策吗？</h3><p>在 ${d.cases} 个案例中，有 <strong>${d.separated} 个</strong>案例的动作在主指标上得分不同。每个案例只计算一次。</p>`];
  if(d.screen){
    const u=d.screen;
    const fmt=x=>x.toFixed(2);
    report.push(`<h3>${u.passed?"达到开发筛选门槛":"尚未达到开发筛选门槛"}</h3>
      <p>可见信息规则 ${fmt(u.visible)}% · 最佳固定 ${fmt(Math.max(...Object.values(u.fixed)))}% · 事后最优 ${fmt(u.oracle)}%</p>
      <p class="lead">${u.gap===0?"情景选择与最佳固定持平":`情景选择比最佳固定${u.gap>0?"高":"低"} ${fmt(Math.abs(u.gap))} 个百分点`}</p>
      <p>${r.source.exclusive?"只根据必需输出和缓存版本选择唯一合法优化，无合法动作则停止。任务特意构造，不能外推到真实项目。":"参考另一张地图相同出生位、相同对手的唯一获胜打法。没有唯一赢家时选择通用。两图互作参考，结果存在依赖。"} 该规则不调用模型，不代表通信收益。</p>
      <p>保守差值 ${fmt(u.lower)} 个百分点，要求至少 ${u.gate.min_gap}。对所有并列最佳固定策略都改善的单元有 ${u.positive} 个，要求至少 ${u.gate.min_positive}。${u.calibrated?"":"同程序计时校准未通过。"} 同一动作共用结果，未决或未定时取对情景规则最不利的情况。</p>
      <div class="hscroll"><table><thead><tr><th>场景</th><th>可见规则选择</th><th>已确认成功的动作</th></tr></thead><tbody>
      ${cases.map(x=>{
        const t=x.arms.silent.input.target;
        const context=t.opponents?[x.root,t.opponents.map(ui).join(" + "),"出生位 "+t.rotation].join(" · "):x.case;
        const wins=Object.keys(x.alternatives).filter(a=>x.alternatives[a]>0);
        return `<tr><td>${esc(context)}</td><td>${ui(x.visible)}</td><td>${wins.map(ui).join(" / ")||"无"}</td></tr>`;
      }).join("")}</tbody></table></div>`);
  }
  if(!d.separated)report.push('<p class="note">这批任务无法用主指标区分策略。差值为零不说明方法等效。</p>');
  const room=strategyRoom(r);
  report.push(`<p>事后逐例选最优，比全程固定最佳动作多 <strong>${room.gap.toFixed(2)} ${esc(r.unit)}</strong>。按独立单元等权，沿用主评分。这是样本内可选空间，包含随机波动，不能当作实际收益。</p>
    <details><summary>各固定动作得分</summary><p>${Object.entries(room.fixed).map(([a,v])=>esc(ui(a))+" "+v.toFixed(2)).join("　")}　逐例最优 ${room.oracle.toFixed(2)}</p></details>`);
  if(r.domain==="rts"){
    const games=cases.flatMap(x=>Object.values(x.audit).map(a=>a.record));
    report.push(`<p>评测局共 ${d.actions} 场，独胜 ${d.wins} 场，超时 ${d.timeouts} 场。超时保留为未决，不判负。</p>`);
    const limits=[-1,1].map(sign=>{
      const values=r.rows.map(x=>{
        const a=x.arms["full/plugin"],b=x.arms["full/free"];
        return {root:x.root,change:a.score-b.score+(a.action!==b.action&&(sign<0?b:a).timeout?sign*100:0)};
      });
      const roots=[...new Set(values.map(x=>x.root))];
      return (roots.reduce((s,k)=>{
        const group=values.filter(x=>x.root===k);
        return s+group.reduce((t,x)=>t+x.change,0)/group.length;
      },0)/roots.length).toFixed(2);
    });
    report.push(`<p>若未决比赛最终胜负未知，主差值的极端范围为 ${limits.join(" 至 ")} 个百分点。同一动作共用同一赛果。</p>`);
    if(r.source.minutes===60){
      const late=games.filter(x=>!x.timeout&&x.end_ms>1800000).length;
      report.push(`<p>其中 ${late} 场在第 30 分钟后才决出胜负。以下占比为第 10 分钟被测方单位数占三方总数，仅辅助观察局势。</p>
      <div class="hscroll"><table><thead><tr><th>地图 / 出生位 / 对手</th><th>打法</th><th>结局</th><th>游戏分钟</th><th>单位占比</th></tr></thead><tbody>
      ${cases.map(x=>Object.entries(x.audit).map(([k,v])=>{
        const g=v.record;
        return `<tr><td>${esc(x.root)} / ${x.arms.silent.input.target.rotation} ${x.arms.silent.input.target.opponents?.map(ui).join(" + ")||""}</td><td>${ui(k)}</td><td>${g.timeout?"未决":g.won?"独胜":"对手 "+g.winner+" 胜"}</td><td>${(g.end_ms/60000).toFixed(1)}</td><td>${g.share10==null?"—":g.share10.toFixed(1)+"%"}</td></tr>`;
      }).join("")).join("")}</tbody></table></div>`);
    }
  }
  if(d.split){
    const v=d.split, rates=v.rates;
    const diff=(x,y)=>(rates[x]-rates[y]).toFixed(2);
    report.push(`<h3>只知道一半信息，能选对吗？</h3>
      <p>检查员只看四个环境的记录，接收者只看目标环境。每种相同输入都对应四种等频正确动作。两边单独决策的期望上限均为 ${v.ceiling}%，假设各次独立且无额外信息。</p>
      <table><thead><tr><th>交接方式</th><th>正确决策率</th><th>相对不交流（百分点）</th></tr></thead><tbody>
      ${[["silent","不交流"],["full/free","高质量自由摘要"],["full/plugin","待测策略"]].map(([k,label])=>`<tr><td>${label}</td><td>${rates[k].toFixed(2)}%</td><td>${diff(k,"silent")}</td></tr>`).join("")}</tbody></table>
      <p>待测策略与自由摘要相差 ${diff("full/plugin","full/free")} 个百分点。${r.live?"":"模拟发送者在两组都用相同的环境映射，不能检验模型摘要能力。"}</p>
      <p>自由摘要 / 待测策略正确率 · 去掉检查结果 ${rates["no_result/free"]}% / ${rates["no_result/plugin"]}%，去掉环境标识 ${rates["no_condition/free"]}% / ${rates["no_condition/plugin"]}%。</p>
      <h3>完整启动时间 · ${v.calibrated?"校准通过":"校准未通过，仅作诊断"}</h3>
      <p>计算量为原任务的 ${r.source.workload_scale||1} 倍。每个任务根同程序对照 40 对，至少 27 对低于提速门槛才通过。每个唯一状态的每项优化测 10 对。共 ${v.trials} 项，${v.calibrated?v.effective+" 项确认提速":"校准未过，暂不判断提速"}，${v.uncertain} 项未定。计时不参与正确决策评分。</p>
      <details><summary>同程序校准记录</summary><pre>${esc(pretty(r.placebo))}</pre></details>`);
  }
  if(r.source.paired&&!d.split){
    report.push(r.source.no_site?"<p>标准库独立启动（-I -S），不加载第三方 Python 启动脚本。基线与候选使用相同参数。</p>":"<p>标准隔离启动（-I）。</p>");
    const checks=Object.values(r.placebo||{});
    if(checks.some(x=>!x.valid||x.effective!==false))report.push('<p class="note">同程序校准未通过。这批结果仅用于诊断，不能确认实际提速。</p>');
    report.push(`<details><summary>A/A 校准 · 同一程序对照，${checks.filter(v=>v.valid&&v.effective===false).length} / ${checks.length} 组确认未达收益门槛</summary><pre>${esc(pretty(r.placebo))}</pre></details>`);
    const targets=cases.flatMap(x=>Object.entries(x.audit).filter(([k])=>k!=="stop").map(([,v])=>v.record));
    if(r.source.phase){
      const measured=targets.filter(x=>x.work_only);
      const ms=measured.flatMap(x=>x.measurements.baseline.samples_ms);
      const work=measured.flatMap(x=>x.measurements.baseline.work_ms);
      const mean=values=>values.reduce((a,b)=>a+b,0)/values.length;
      if(ms.length)report.push(`<p>基线平均启动全程 ${mean(ms).toFixed(1)} ms，其中任务计算 ${mean(work).toFixed(1)} ms，进程启动、导入、读写及退出等共 ${(mean(ms)-mean(work)).toFixed(1)} ms。只看计算时有 ${measured.filter(x=>x.work_only.effective===true).length} 个有效动作。此诊断不参与主评分。</p>`);
    }
    report.push(`<p>有确认有效方案 ${d.viable} 例，所有优化均破坏输出 ${d.blocked} 例。目标动作未定 ${d.unknown} / ${d.actions}。</p>
    <p>同一批时间样本，比较原极差规则和配对规则。下表只统计输出正确的动作，不能据此判断标签准确率。</p>
    <table><thead><tr><th>阶段</th><th>正确输出</th><th>原规则未定</th><th>配对未定</th><th>明确结论相反</th></tr></thead><tbody>
    ${[["经验",Object.values(r.sources)],["评测",targets]].map(([label,all])=>{
      const ok=all.filter(t=>t.valid);
      return `<tr><td>${label}</td><td>${ok.length}</td><td>${ok.filter(x=>x.legacy_unknown).length}</td><td>${ok.filter(x=>x.uncertain).length}</td><td>${ok.filter(x=>!x.legacy_unknown&&!x.uncertain&&(x.legacy_speedup>=cases[0].arms.silent.input.target.min_speedup)!==x.effective).length}</td></tr>`;
    }).join("")}</tbody></table>`);
  }
  return report.join("");
}
function renderStudy(r,id){
  const target=$("study-result"),main=r.comparisons[0],n=Object.keys(main.roots).length;
  $("study-history").value=id;
  const number=x=>x==null?"—":x.toFixed(3);
  const label=k=>k==="silent"?"不发新消息":({full:"完整",no_result:"去结果",no_condition:"去条件"})[k.split("/")[0]]+" · "+(k.endsWith("free")?"自由摘要":"待测策略");
  const interval=c=>c.ci?c.ci.map(number).join(" 至 "):"聚类不足";
  const note={rts:"按地图聚合，同一路线复用同局。超时不计独胜。",shop:"按新旧工单对聚合，分数为负工期，差值为节省的工期。",cli:r.source.distributed?"选中唯一保持输出的优化或必要时停止均算正确。四种环境交叉组合不作为独立样本。":r.source.paired?"每根增加一个必须停止的案例。预热后交替运行十对，按每对节时比例的中位数评价。输出正确且至少九对达到门槛才记有效，未定单列。":r.source.native_cli?"按任务根聚合。启动耗时取 5 次中位数。主指标只计确认有效的优化，计时未定不计入无效试验。":"按任务根聚合，每根含三种条件。输出真实校验，时间为合成值。"}[r.domain];
  target.innerHTML=`<section class="card"><h2>${domains[r.domain]} · ${esc(r.strategy)}</h2>
    <p>${r.live?"真实模型":"离线模拟，仅作流程验收"} · ${n} 个聚类 · ${r.rows.length/r.repeats} 个案例 × ${r.repeats} 次重复 · API ${money(r.api_cny)}</p>
    ${!r.live&&r.manifest?.revision?.receipt?.challenge?`<a class="ch-link" href="#community/new/${esc(r.manifest.strategy_version)}">提交社区 →</a>`:""}
    <h3>主比较 · 待测策略减自由摘要</h3>
    <p class="lead">${number(main.delta)} ${esc(r.unit)}　95% 区间 · ${interval(main)}</p>
    <p>${note} 正值有利于待测策略。重复先在案例内平均，再按聚类等权平均。</p>
    ${r.source.native_cli&&!r.source.distributed?`<p>若未定动作均取最不利或最有利结果，主差值范围为 ${main.bounds.map(number).join(" 至 ")} 个百分点。此范围不代表置信区间。</p>`:""}
    ${r.source.maps?`<p>各地图独立采样 · ${Object.entries(main.roots).map(([k,v])=>esc(k)+" "+number(v)).join(" / ")} 个百分点。地图数有限，不能据此推断其他地图。</p>`:""}
    <div id="study-impact"></div>
    <p class="note">同输入改选 ${main.unstable} 次 · 动作改变 ${main.switches} 次 · 配对改善 / 变差 ${main.gains} / ${main.losses}。剔除异常或超时 ${main.excluded} 对后，差值 ${number(main.clean_delta)}（剩 ${main.clean_roots} 个聚类）。</p>
    <div class="hscroll"><table><thead><tr><th>左组减右组</th><th>平均差</th><th>95% 区间</th><th>原始 p</th><th>调整 p</th><th>改选</th><th>改善 / 变差</th></tr></thead><tbody>
    ${r.comparisons.map(c=>`<tr><td>${label(c.left)} / ${label(c.right)}</td><td>${number(c.delta)}</td><td>${interval(c)}</td><td>${number(c.p)}</td><td>${number(c.adjusted)}</td><td>${c.switches}</td><td>${c.gains} / ${c.losses}</td></tr>`).join("")}</tbody></table></div>
    <details><summary>统计口径和聚类明细</summary><p>少于六个聚类仅描述差值。其余按聚类重抽 2,000 次计算百分位区间。双侧符号翻转检验假定独立聚类的差值在零假设下符号对称。首行是预设主比较，后六项在本场景内做 Holm 校正。开发样本及模拟结果不能确证真实收益。</p><pre>${esc(pretty(main.roots))}</pre></details>
    ${studyEvidence(r)}
    <h3>通信与全流程成本</h3><div class="hscroll"><table><thead><tr><th>组别</th><th>投递${r.live?"词元":"字节"}</th><th>调用尝试</th><th>已知词元</th><th>未知用量</th><th>${r.live?"账本":"模拟账本"}</th>${r.domain==="cli"?"<th>无效尝试 / 错误停止 / 未定</th>":""}</tr></thead><tbody>
    ${Object.entries(r.totals).map(([k,t])=>`<tr><td>${label(k)}</td><td>${t.units}</td><td>${t.attempts}</td><td>${t.tokens}</td><td>${t.unknown}</td><td>${money(t.charge)}</td>${r.domain==="cli"?`<td>${r.rows.filter(x=>x.arms[k].wasted).length} / ${r.rows.filter(x=>x.arms[k].missed).length} / ${r.rows.filter(x=>x.arms[k].timing_unknown||x.arms[k].unknown||x.arms[k].stop_uncertain).length}</td>`:""}</tr>`).join("")}</tbody></table></div>
    <div class="toolbar"><button class="secondary" id="study-save">导出分析及逐例记录</button><button class="secondary" data-compare-job="${esc(id)}">对比其他版本</button><button class="quiet-button" data-revise="${esc(id)}">编辑副本</button></div>
    <p class="muted">导出可能包含策略源码、提示词及案例输入，分享前请检查内容。</p>
    ${r.source.native_cli&&!r.source.distributed?`<details><summary>来源任务计时与输出校验 · 基准和候选交替运行</summary><pre>${esc(pretty(r.sources))}</pre></details>`:""}
    <h3>逐例归因</h3><p>遮蔽只作用于新证据，已有信息可能透露条件。重新生成摘要后，差异可能同时来自内容、表达和采样。</p>
    <label>选择比较<select id="study-pair">${r.comparisons.map((c,i)=>`<option value="${i}">${label(c.left)} / ${label(c.right)}</option>`).join("")}</select></label>
    <div id="study-traces"></div></section>`;
  function traces(){
    const c=r.comparisons[Number($("study-pair").value)];
    influenceUI.render($("study-impact"),r,label,Number($("study-pair").value));
    $("study-traces").innerHTML=r.rows.map((row,i)=>{
      const d=c.changes[i];
      function gameKey(j,route){
        if(!r.source.opponents)return row.case+"-"+j+"-"+route;
        const [map,op,seat]=row.case.slice(4).split("-").map(Number);
        const i=j?map:1-map;
        return r.source.archive&&!op?`map${i}-s0-${seat}-${route}`:`grid${i}-${op}-${seat}-${route}`;
      }
      const files=r.source.maps?[0,1].map(j=>`<p>${j?"评测局":"经验局"} ${Object.keys(row.alternatives).map(route=>["log","replay"].map(kind=>`<a href="/api/study-artifact?${query({job:id,key:gameKey(j,route),kind})}">${ui(route)}${kind==="log"?"日志":"回放"}</a>`).join(" ")).join(" · ")}</p>`).join(""):"";
      return `<details class="step"><summary>${esc(row.case)} · 重复 ${row.rep} · ${d.same_input?"输入相同":"输入不同"} · ${d.changed?"改选":"动作相同"} · 差值 ${number(d.delta)} ${d.valid?"":" · 异常或超时"}</summary>
      <div class="two-col">${[c.left,c.right].map(k=>{
        const a=row.arms[k];
        return `<article><h3>${label(k)} · ${esc(a.action)}</h3><p>${esc(a.message||"未收到新消息")}</p><p>${esc(a.reason)} · 得分 ${a.score}</p><details><summary>输入与回执</summary><pre>${esc(pretty(a))}</pre></details></article>`;
      }).join("")}</div>${files}<p>事后全动作评分</p><pre>${esc(pretty(row.audit||row.alternatives))}</pre></details>`;
    }).join("");
  }
  sceneCharts.study(r,label);
  $("study-pair").onchange=traces;traces();
  $("study-save").onclick=()=>{
    const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([pretty(r.diagnostics?{...r,strategyRoom:strategyRoom(r)}:r)],{type:"application/json"}));
    a.download=id+".json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  if(location.hash==="#study")target.scrollIntoView();
}
