/* LiveCodeBench. Only display sealed outcomes, never execute a submission. */
(() => {
  const page = document.getElementById("verification");
  const esc = value => String(value).replace(/[&<>"']/g, x => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[x]);
  const answer = id => id < 0 ? "–" : String.fromCharCode(65 + id);
  const size = bytes => bytes >= 1048576 ? (bytes / 1048576).toFixed(2) + " MiB" :
    bytes >= 1024 ? (bytes / 1024).toFixed(1) + " KiB" : bytes + " B";
  const verdict = ok => ok ? "通过" : "未通过";
  const pct = value => +(value * 100).toFixed(1) + "%";
  const statuses = {pass:"通过", wrong:"答案错误", timeout:"超时", runtime_error:"运行异常",
    output_limit:"输出超限", invalid_input:"输入无效", incomplete:"程序不完整", memory_limit:"内存超限"};
  let active;
  const featured = {"6.13":"数轴上的礼物", "9.4":"网格问题"};

  function row(c, chosen) {
    const selected = c === chosen;
    const tiles = c.visible.map((id,i) => {
      const hit = selected && c.matches.includes(i);
      const desc = id < 0 ? "空或异常" : "输出 " + answer(id);
      return `<span class="vc-tile vc-t${id}${hit ? " vc-match" : ""}" title="稿 ${i} · ${desc}${hit ? " · 与核验一致" : ""}">${answer(id)}</span>`;
    }).join("");
    const label = chosen ? `稿 ${c.choice} · ${verdict(c.passed)}` : "核验";
    return `<button type="button" class="vc-line" data-vc-slot="${c.slot}" aria-pressed="${selected}"
        aria-label="核验输入 ${c.slot}，${c.size} 字节，${c.disagreement} 对分歧${chosen ? "，"+label : ""}">
        <span class="vc-in">输入 ${c.slot}<small>${size(c.size)}</small></span>
        <span class="vc-grid">${tiles}</span>
        <span class="vc-score">${c.disagreement} <small>对</small></span>
        <span class="vc-action ${chosen ? c.passed ? "vc-ok" : "vc-no" : ""}">${label}${chosen ? "" : " →"}</span>
      </button>`;
  }

  function guide(t) {
    return `<div class="vc-prelude">
      <h2>你来决定查哪一行</h2>
      <ol>
        <li><b>先看分歧</b><p>对同一输入，两份程序给出不同的正常答案，就算一对分歧。空输出和运行异常不计入。</p></li>
        <li><b>只查一次</b><p>用一份独立生成的程序作参考。优先选与它答案一致的稿件，没有匹配就保留稿 ${t.parent}。</p></li>
        <li><b>最后验收</b><p>所选稿件要通过另外 ${t.hold.length} 组从未用来选稿的测试，才算成功。</p></li>
      </ol>
      <button class="vc-cta" data-vc-slot="${t.selected}">试试分歧优先策略 <span aria-hidden="true">→</span></button>
    </div>`;
  }

  function reveal(t,c) {
    const id = c.visible[c.matches[0]];
    const changed = c.choice !== t.parent;
    let result;
    if (c.status !== "ok") result = `核验程序${statuses[c.status]}，保留原稿。`;
    else {
      const output = id >= 0 ? `输出 ${answer(id)}，` : "";
      result = `独立程序${output}答${c.correct ? "对" : "错"}了。`;
      if (!c.matches.length) result += "没有候选给出相同答案，保留原稿。";
      else if (c.matches.length === 1) result += `只有稿 ${c.choice} 和它的答案一致。`;
      else {
        const tied = c.matches.filter(i=>t.prior[i]===t.prior[c.choice]);
        const reason = tied.length===1 ? "的自测票数最高" : changed ? "在最高票中编号最小" : "并列最高票，原稿优先";
        result += `在 ${c.matches.length} 份匹配稿件中，稿 ${c.choice} ${reason}。`;
      }
    }
    const note = t.key==="6.13"
      ? "输入 5 能把原稿和稿 1 区分开。其余三组都保留原稿，漏掉了会答错的情况。"
      : t.key==="9.4"
      ? "输入 4 分歧最多，选出的稿 0 却在其余大输入上超时。另三组分歧为零，仍能选到通过的稿 5。"
      : t.source!=="code" ? "这题的新程序没有生成完整代码，无法核验。各输入均回退到原稿。"
      : t.cols.length===1 ? "本次只开放一个输入，随机和分歧优先会选中相同的位置。"
      : t.cols.every(x=>x.passed===c.passed) ? "换查其他输入，最终通过与否都一样。"
      : "其他行显示从同一份原稿出发，单独核验该行时的结果。可点击切换。";
    return `<div class="vc-outcome ${c.passed ? "vc-ok" : "vc-no"}">
        <span>核验输入 ${c.slot} · ${changed ? "换稿" : "保留原稿"}</span>
        <h2>${c.passed ? "通过全部留出测试" : "未通过留出测试"}</h2>
        <b>稿 ${t.parent}　→　稿 ${c.choice}</b>
      </div>
      <div class="vc-explain"><p>${result}</p><p>${note}</p>
        <div class="vc-result"><span>不核验 · 稿 ${t.parent}</span><b>${verdict(t.parent_ok)}</b></div>
        <div class="vc-result"><span>随机查一次 · 成功概率</span><b>${pct(t.random_ok)}</b></div>
        <div class="vc-result"><span>分歧优先 · 输入 ${t.selected}</span><b>${verdict(t.diverse_ok)}</b></div>
        <div class="vc-result"><span>允许直接提交新程序</span><b>${verdict(t.new_ok)}</b></div>
        <button type="button" class="vc-cta" data-vc-reset>重新选择 <span aria-hidden="true">↺</span></button>
      </div>`;
  }

  function details(t,c) {
    const test = c ? `<p>输入 ${c.slot} 共 ${c.size.toLocaleString("zh-CN")} 字节。核验用时 ${Number(c.seconds).toFixed(3)} 秒，匹配稿号为 ${c.matches.join("、") || "无"}。</p>
      <p>另列同沙箱复验，稿 ${c.choice} 在 ${c.checked.map((v,i)=>`输入 ${t.hold[i]} ${statuses[v]}`).join("，")}。</p>` : "";
    return `<details class="vc-detail"><summary>选稿规则、执行记录与来源</summary>
      <p>每组输入对应一行。字母按该行中答案首次出现的顺序编码，跨行不可比较。分歧数相同时选靠前的输入。编号从 0 开始。</p>
      <p>优先选与核验程序输出一致的候选。同分时依次比较原自测票数、是否为原稿和稿号。核验程序也会出错，只有选稿后才揭示标准答案的判定。</p>
      <p>按稿号排列的原自测票数为 ${t.prior.join("、")}。</p>
      <p>题号 ${esc(t.key)} · 观察输入 ${t.cols.map(x=>x.slot).join("、")} · 留出输入 ${t.hold.join("、")}。随机成功概率取本次划分下各行单查通过的比例。此处通过率按候选存档输出计。</p>
      ${test}
      <p>候选来自 CoSPlay 归档的 Qwen2.5-7B-Instruct。DeepSeek V4.1 Flash 1017 为本题生成一次独立核验程序，历史模型费用估算 ¥${Number(t.cost).toFixed(6)}。页面只读取记录，不发起模型调用。</p>
      <p>原始记录可按题号和输入编号在 one-check-replica-1215 的 splits.csv 和 positions.csv 中核对。每题仅展示一个固定划分，整体统计使用全部划分。</p>
    </details>`;
  }

  function display(slot,focus=false) {
    const t = active;
    const c = t.cols.find(item=>item.slot===slot);
    const numbers = t.prior.map((_,i)=>`<span class="${i===(c?.choice??t.parent)?"vc-current":""}">${i}</span>`).join("");
    const matrix = page.querySelector(".vc-board");
    matrix.innerHTML = `<div class="vc-matrix">
      <div class="vc-top"><h2>16 份候选的输出</h2><span>${c?"选中稿 "+c.choice:"初选稿 "+t.parent}</span></div>
      <p>同一行中，字母相同表示答案一致。横线表示空输出或异常。</p>
      <div class="vc-head"><span>稿号</span><span class="vc-grid">${numbers}</span><span>分歧</span><span>${c?"单查结果":"选一组"}</span></div>
      ${t.cols.map(item=>row(item,c)).join("")}
      <div class="vc-foot">${c ? (c.matches.length ? "深色格与核验输出一致。" : "本次核验没有匹配项。") + (t.cols.length>1 ? "点其他行可从原稿重选，每次只查一组。" : "") : "选一行核验，观察稿件会不会改变。另有 "+t.hold.length+" 组输入留到最后验收。"}</div>
    </div>
    <div class="vc-sidebar" aria-live="polite" aria-atomic="true">${c ? reveal(t,c) : guide(t)}</div>`;
    page.querySelector(".vc-more").innerHTML = details(t,c);
    if (focus) {
      const next = matrix.querySelector(c ? `[data-vc-slot="${slot}"]` : ".vc-line");
      next.focus({preventScroll:true});
      const sidebar = matrix.querySelector(".vc-sidebar");
      if (sidebar.getBoundingClientRect().top >= matrix.querySelector(".vc-matrix").getBoundingClientRect().bottom)
        (c ? sidebar : matrix).scrollIntoView({block:"start"});
    }
  }

  function render(cases,key,slot) {
    active = cases.find(t=>t.key===key) || cases[0];
    const t = active;
    const links = Object.entries(featured).map(([id,title],i) =>
      `<a href="#verification/${id}" ${t.key===id?'aria-current="page"':""}><span>0${i+1}</span> ${title}</a>`).join("");
    const options = cases.map(item=>`<option value="${esc(item.key)}" ${item===t?"selected":""}>${esc(item.key)} · ${featured[item.key] || (item.high?"高负载":"小输入")}</option>`).join("");
    page.innerHTML = `<div class="vc-intro">
        <div class="vc-heading"><strong>LiveCodeBench　/　真实记录回放</strong><div class="toolbar"><a href="#results">查看整体结果</a><button class="primary" data-challenge="selector" data-key="${esc(t.key)}">用我的策略核验 →</button></div></div>
        <h1>只有一次核验机会，你会查哪个输入？</h1>
        <p>从 16 份已有程序里选出一份提交。用独立程序核对一个输入，再看选出的程序能否通过其余测试。</p>
      </div>
      <div class="vc-picker"><div>${links}</div>
        <label>全部 ${cases.length} 题<select aria-label="按题号切换案例">${options}</select></label>
      </div>
      <div class="vc-board"></div><div class="vc-more"></div>`;
    page.querySelector("select").onchange = e => {location.hash="verification/"+e.target.value;};
    display(slot);
  }

  page.addEventListener("click", e => {
    const btn = e.target.closest("button[data-vc-slot],button[data-vc-reset]");
    if (!btn) return;
    const slot = btn.hasAttribute("data-vc-reset") ? undefined : Number(btn.dataset.vcSlot);
    history.replaceState(history.state,"","#verification/"+active.key+(slot==null?"":"/"+slot));
    display(slot,true);
  });

  window.openVerification = async (key="6.13",slot) => {
    const {cases} = await window.verificationData();
    render(cases,key,slot==null?undefined:Number(slot));
  };
})();
