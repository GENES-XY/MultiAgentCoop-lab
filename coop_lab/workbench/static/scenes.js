'use strict';

// Read-only views over the same reports that supply the audit tables.
(() => {
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '—').replace(/[&<>"']/g, c =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const option = (i, label) => `<option value="${i}">${esc(label)}</option>`;
  const signed = n => (n > 0 ? '+' : '') + n.toLocaleString('zh-CN', {maximumFractionDigits:3});

  function block(id, title) {
    $(id)?.remove();
    const el = document.createElement('div');
    el.id = id;
    el.className = 'scene-viz';
    el.innerHTML = `<div class="sv-heading">${title}</div>`;
    return el;
  }

  function cli(pair, armName, ui) {
    const el = block('sv-cli', '这一步，证据怎样变成了动作？');
    if (!pair) return;
    const rows = [pair.left, pair.right];
    const count = Math.max(...rows.map(r => r.steps.length));
    if (!count) return;
    $('difference').after(el);
    const select = Array.from({length:count}, (_, i) => option(i,
      `第 ${i+1} 步${pair.first_difference?.step===i+1 ? ' · 首次分叉' : ''}`));
    el.insertAdjacentHTML('beforeend', `
      <div class="sv-toolbar"><select aria-label="对照决策步骤">${select.join('')}</select>
      <span>按记录顺序对比，引用只表示提及过该证据。</span></div>
      <div class="sv-paths" aria-live="polite"></div>`);
    const picker = el.querySelector('select');
    picker.value = (pair.first_difference?.step ?? 1) - 1;
    function decide() {
      const index = Number(picker.value);
      el.querySelector('.sv-paths').innerHTML = rows.map((row, pos) => {
        const s = row.steps[index], name = esc(armName(row.arm));
        if (!s) return `<div class="sv-path"><b>${name}</b>无本步记录</div>`;
        const result = s.result;
        const verdict = !result ? '未执行新试验' : result.valid === false ? '校验失败'
          : result.uncertain || result.effective == null ? '收益不确定' : result.effective ? '达到标准' : '未达标准';
        const color = !result || result.uncertain || result.effective == null ? ''
          : result.valid === false || !result.effective ? 'sv-loss' : 'sv-win';
        const initial = s.proposal_action && s.proposal_action !== s.action
          ? `<span>初选 ${esc(ui(s.proposal_action))} → </span>` : '';
        return `<div class="sv-path">
          <b>${name}</b><div><small>明确引用</small>${esc(s.citations.join(' · ') || '未标明')}</div>
          <div><small>实际动作</small>${initial}${esc(ui(s.action))}</div>
          <div class="${color}"><small>执行结果</small>${verdict}</div>
          <button type="button" data-side="${pos}">查看本步理由 ↘</button></div>`;
      }).join('');
    }
    el.onclick = event => {
      const button = event.target.closest('[data-side]');
      if (!button) return;
      const side = button.dataset.side === '0' ? 'left' : 'right';
      $('trace-' + side).querySelectorAll('.step')[Number(picker.value)]?.scrollIntoView({block:'center'});
    };
    picker.onchange = decide;
    decide();
  }

  const routes = {hover:'机动', generic:'通用', turtle:'防守'};
  const record = row => row.own ?? row;
  const result = game => game.timeout ? '超时' : game.won ? '独胜' : '战败';

  function timeline(anchor, sets, names, pick) {
    const n = sets[0][1].length;
    const el = block(pick ? 'sv-panel' : 'sv-agent', '每轮打法和赛后分享');
    anchor.before(el);
    el.insertAdjacentHTML('beforeend', `
      <p>格内显示当轮打法和结果。● 赛后送达　× 已撤回　↗ 与上轮打法不同</p>
      <div class="sv-scroll"><table class="sv-rounds"><thead><tr><th scope="col">轮次</th>
      ${Array.from({length:n},(_,i)=>`<th scope="col">${i+1}</th>`).join('')}</tr></thead>
      <tbody>${sets.map(([key,rows])=>`<tr><th scope="row">${esc(names[key])}</th>${rows.map((x,i)=>{
        const game = record(x), changed = i > 0 && record(rows[i-1]).route !== game.route;
        const tip = `${names[key]} · 第 ${i+1} 轮 · ${routes[game.route]} · ${result(game)} · ${x.removed?'撤回':x.message.length?'已发送':'未发送'}`;
        return `<td><button type="button" title="${esc(tip)}" aria-label="${esc(tip)}" data-round="${i}"
          class="${game.timeout?'sv-expired':game.won?'sv-won':''}">
          ${routes[game.route]}${changed?'↗':''}<span>${result(game)} ${x.removed?'×':x.message.length?'●':''}</span>
        </button></td>`;
      }).join('')}</tr>`).join('')}</tbody></table></div>
      <div class="sv-now" aria-live="polite"></div>`);
    const scroller = el.querySelector('.sv-scroll');
    const buttons = el.querySelectorAll('[data-round]');
    function focus(i) {
      for (const b of buttons) b.setAttribute('aria-pressed', String(Number(b.dataset.round) === i));
      const cell = buttons[i], label = el.querySelector('th');
      const {left,right} = cell.getBoundingClientRect(), port = scroller.getBoundingClientRect();
      if (left < port.left + label.offsetWidth) scroller.scrollLeft += left - port.left - label.offsetWidth;
      else if (right > port.right) scroller.scrollLeft += right - port.right;
      const details = el.querySelector('.sv-now');
      details.innerHTML = `<b>第 ${i+1} 轮后</b>` + sets.map(([key,rows])=>{
        const x = rows[i];
        const decision = !x.next ? '结束' : x.next === record(x).route ? '保持' : '改选'+routes[x.next];
        return `<span>${esc(names[key])} · ${x.bytes} 字节 · ${decision}</span>`;
      }).join('');
      if (!pick) {
        details.insertAdjacentHTML('beforeend','<button type="button">看这轮的分享和决策 ↘</button>');
        details.querySelector('button').onclick=()=>{
          const target=$('agent-step-'+(i+1));
          target.open=true;
          target.scrollIntoView({block:'start'});
        };
      }
    }
    el.addEventListener('click', event => {
      const b = event.target.closest('[data-round]');
      if (b) (pick || focus)(Number(b.dataset.round));
    });
    return focus;
  }

  function panel(r,names) {
    const range = $('round-position');
    const focus = timeline($('panel-results').querySelector('table'),
      Object.keys(names).map(k=>[k,r.groups[k].trace]), names, i=>{
        range.value=i+1;
        range.dispatchEvent(new Event('input'));
      });
    const sync = ()=>focus(Number(range.value)-1);
    range.addEventListener('input',sync);
    for (const key of ['round-prev','round-next','round-diff']) $(key).addEventListener('click',sync);
    focus(0);
  }

  function agent(r,names) {
    const output = $('agent-output');
    const focus = timeline(output.querySelector('table'),Object.entries(r.branches),names);
    output.querySelectorAll('[data-reveal-round]').forEach(b =>
      b.addEventListener('click',()=>focus(Number(b.dataset.revealRound)-1)));
    focus((r.fork?.cut ?? r.intervention)-1);
  }

  // Both schedules use the same time axis and one color per work order.
  function pairedGantt(arms) {
    const schedules = arms.map(a=>a.result.schedule || []);
    if (!schedules.every(s=>s.length)) return '<p>没有两份完整的排程记录。</p>';
    const length = Math.max(...arms.map(a=>a.result.makespan));
    const machines = [...new Set(schedules.flat().map(x=>x.machine))].sort();
    const jobs = [...new Set(schedules.flat().map(x=>x.job))].sort();
    const colors = ['#4946da','#087e74','#d88129','#7f4c9d','#40759b','#c75369'];
    const x = t=> 88+680*t/length;
    const ticks = Array.from({length:5},(_,i)=>Math.round(i*length/4));
    return `<div class="sv-scroll"><svg class="sv-gantt" viewBox="0 0 800 ${machines.length*56+38}"
      role="img" aria-label="两种排法在相同时间轴上的机器占用，每台机器各两条排程">
      ${ticks.map(t=>`<text x="${x(t)}" y="17" text-anchor="middle">${t}</text>
        <path d="M ${x(t)} 25 v ${machines.length*56}" stroke="#e1e4ee"/>`).join('')}
      ${machines.map((m,j)=>`<text x="8" y="${j*56+57}">${esc(m)}</text>`).join('')}
      ${schedules.map((list,a)=>`
        ${machines.map((m,j)=>`<text x="63" y="${j*56+45+a*21}">${a?'B':'A'}</text>`).join('')}
        ${list.map(item=>{
          const width = (item.end-item.start)*680/length;
          const y = 30+machines.indexOf(item.machine)*56+a*21;
          return `<g><title>${esc(item.job)} · ${esc(item.machine)} · ${item.start}–${item.end}</title>
            <rect x="${x(item.start)}" y="${y}" width="${width}" height="19" rx="3"
            fill="${colors[jobs.indexOf(item.job)%colors.length]}"/>
            ${width>27?`<text x="${x(item.start)+width/2}" y="${y+14}" text-anchor="middle" fill="white">${esc(item.job)}</text>`:''}</g>`;
        }).join('')}`).join('')}
    </svg></div>`;
  }

  function shop(report,names,ui) {
    const pairs = report.comparisons?.map(c=>[c.reference,c.treatment]) || [['model_free','model_plugin']];
    const el = block('sv-shop','同一张新工单，两种排法');
    $('save-exchange').closest('p').after(el);
    el.insertAdjacentHTML('beforeend',`
      <div class="sv-toolbar">
        <select aria-label="选择排程案例">${report.rows.map((row,i)=>option(i,'案例 '+(i+1))).join('')}</select>
        <select aria-label="选择排程对照">${pairs.map(([a,b],i)=>option(i,names[a]+' / '+names[b])).join('')}</select>
      </div><div class="sv-chart" aria-live="polite"></div>`);
    const [which,comparison] = el.querySelectorAll('select');
    function paint() {
      const row = report.rows[which.value];
      const pair = pairs[comparison.value];
      const arms = pair.map(k=>row.arms[k]);
      const gap=arms[0].result.makespan-arms[1].result.makespan;
      const bytes=arms[1].bytes-arms[0].bytes;
      el.querySelector('.sv-chart').innerHTML=`
        <div class="sv-sides">${arms.map((a,i)=>`
          <div><small>${i?'B':'A'} · ${esc(names[pair[i]])} · ${esc(ui(a.rule))}</small>
          <b>${a.result.makespan}</b> 工期　${a.bytes} 字节
          ${a.delivery_valid===false || a.decision_valid===false?' · 异常回退':''}</div>`).join('')}</div>
        <p>B ${gap===0?'与 A 同时完工':`比 A ${gap>0?'早':'晚'} ${Math.abs(gap)} 个时间单位完工`}，消息${bytes===0?'等长':`${bytes>0?'多':'少'} ${Math.abs(bytes)} 字节`}。</p>
        ${pairedGantt(arms)}
        <p>每台机器的上、下两行分别对应 A 和 B。颜色区分工单，空白表示机器空闲。</p>`;
    }
    el.onchange=paint;
    paint();
  }

  function bar(value,max,ci) {
    const x=n=>100+n*94/(max||1);
    return `<svg viewBox="0 0 200 24" preserveAspectRatio="none" aria-hidden="true">
      <rect x="0" y="6" width="200" height="12" rx="3" fill="#eef0f6"/>
      <rect x="${x(Math.min(0,value))}" y="6" width="${Math.abs(x(value)-100)}" height="12" rx="3" fill="currentColor"/>
      <path d="M100 1v22" stroke="#8590a8"/>
      ${ci?`<path d="M${x(ci[0])} 7v10m0 -5H${x(ci[1])}m0 -5v10" stroke="#162a44" stroke-width="1.5"/>`:''}
    </svg>`;
  }

  function study(report,label) {
    const el=block('sv-study','效果和通信开销一起看');
    $('study-result').querySelector('.lead').after(el);
    const pairs=report.comparisons;
    const amount=c=>report.totals[c.left].units-report.totals[c.right].units;
    const maxDelta=Math.max(...pairs.flatMap(c=>[c.delta,...(c.ci||[])]).map(Math.abs));
    const maxCost=Math.max(...pairs.map(c=>Math.abs(amount(c))));
    const unit=report.live?'词元':'字节';
    el.insertAdjacentHTML('beforeend',`
      <p>第一组减第二组。效果向右表示更好，投递量向右表示多发。黑线是可估计的 95% 区间。</p>
      <div class="sv-compare"><b>选择一组查看逐例记录</b><b>效果 · ${esc(report.unit)}</b><b>投递差 · ${unit}</b></div>
      ${pairs.map((c,i)=>`<button class="sv-compare" type="button" data-pair="${i}">
        <span>${esc(label(c.left))}<small>对比 ${esc(label(c.right))}</small></span>
        <span class="sv-metric ${c.delta>0?'sv-win':c.delta<0?'sv-loss':''}">
          ${bar(c.delta,maxDelta,c.ci)}<b>${signed(c.delta)}</b></span>
        <span class="sv-metric">${bar(amount(c),maxCost)}<b>${signed(amount(c))}</b></span>
      </button>`).join('')}
      <p>投递量按本次实验累计。全流程用量、异常和费用见下方明细。</p>`);
    const choice=$('study-pair');
    function sync() {
      el.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(choice.value===b.dataset.pair)));
    }
    choice.addEventListener('change',sync);
    el.onclick=event=>{
      const b=event.target.closest('[data-pair]');
      if (!b) return;
      choice.value=b.dataset.pair;
      choice.dispatchEvent(new Event('change'));
      choice.scrollIntoView({block:'start'});
    };
    sync();
  }

  window.sceneCharts = {cli, shop, panel, agent, study};
})();
