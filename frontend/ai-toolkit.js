/* Ask EON + AI Toolkit. Ask EON is a natural-language console over /api/ai/ask - it answers
   from the live cluster and runs real actions on commands ("fix the risky GPU"). The five tool
   cards + Decision Journal drive the /api/ai/* endpoints. Independent of app.js; read-only except
   the things the user explicitly triggers (ask-command, simulate, deploy). */
'use strict';
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  const money = (n) => '$' + Math.round(n).toLocaleString();
  const ICON = (id) => `<svg class="ic"><use href="#${id}"/></svg>`;
  async function get(p) { try { return await (await fetch(p)).json(); } catch { return null; } }
  async function post(p, b) {
    try { return await (await fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) })).json(); }
    catch { return null; }
  }

  /* ---------------- Ask EON ---------------- */
  const log = $('askLog'), input = $('askInput'), sendBtn = $('askSend'), srcTag = $('askSource');
  let busy = false;

  function bubble(role, inner) {
    const row = document.createElement('div');
    row.className = 'ask-msg ' + role;
    row.innerHTML = `<span class="ask-ava" aria-hidden="true">${ICON(role === 'user' ? 'i-send' : 'i-ask')}</span>
      <div class="ask-bubble${role === 'eon' ? ' thinking' : ''}">${inner}</div>`;
    log.appendChild(row);
    log.scrollTop = log.scrollHeight;
    return row.querySelector('.ask-bubble');
  }

  async function ask(q) {
    q = (q || '').trim();
    if (!q || busy) return;
    busy = true; input.value = '';
    bubble('user', esc(q));
    const pending = bubble('eon', 'Thinking…');
    const r = await post('/api/ai/ask', { question: q });
    if (!r) { pending.textContent = "I couldn't reach the cluster brain - is the server running?"; busy = false; return; }
    pending.classList.remove('thinking');
    const did = r.acted ? '<div class="did">action taken</div>' : '';
    const src = r.source === 'claude' ? 'answered by Claude' : 'rule-based · offline';
    pending.innerHTML = `${esc(r.answer)}${did}<div class="ask-src">${src}</div>`;
    log.scrollTop = log.scrollHeight;
    if (r.acted) loadJournal();               // a command changed state - refresh the journal
    busy = false;
  }

  if (sendBtn) sendBtn.onclick = () => ask(input.value);
  if (input) input.addEventListener('keydown', (e) => { if (e.key === 'Enter') ask(input.value); });
  document.querySelectorAll('.chip-btn').forEach((b) => { b.onclick = () => ask(b.dataset.ask); });

  /* ---------------- tool cards ---------------- */
  function renderWhatif(d) {
    if (!d) { $('whatifOut').innerHTML = '<div class="ai-empty">couldn\'t reach the brain</div>'; return; }
    const deltas = (d.deltas || []).map((x) => {
      const v = x.pct !== undefined ? (x.pct >= 0 ? '+' : '') + x.pct + '%' : x.value;
      return `<div class="delta ${x.good ? 'good' : 'bad'}"><div class="dl">${esc(x.label)}</div><div class="dv">${esc(v)}</div></div>`;
    }).join('');
    const loss = d.estimated_loss !== undefined ? ` &middot; <b>${money(d.estimated_loss)}</b> at risk` : '';
    $('whatifOut').innerHTML =
      `<div style="display:flex;gap:8px;align-items:center;margin-bottom:6px">
         <b style="color:#fff;font-size:12.5px">${esc(d.scenario)}</b>
         <span class="verdict ${esc(d.verdict)}" style="margin-left:auto">${esc(d.verdict)}</span></div>
       <div class="deltas">${deltas}</div>
       <div class="ai-expl">${esc(d.explanation)}${loss}</div>`;
  }

  function renderDoctor(d) {
    if (!d || !d.diagnoses) return;
    if (!d.diagnoses.length) { $('doctorOut').innerHTML = '<div class="ai-empty">No bottlenecks - everything nominal.</div>'; return; }
    $('doctorOut').innerHTML = d.diagnoses.slice(0, 3).map((x) =>
      `<div class="dx ${esc(x.severity)}"><div class="dx-top">
         <span class="dx-title">${esc(x.title)}</span><span class="dx-conf">${x.confidence}%</span></div>
         <div class="dx-cause">${esc(x.root_cause)}</div>
         <div class="dx-fix">&#10003; ${esc((x.fixes || ['monitor'])[0])}</div></div>`).join('');
  }

  function renderCost(d) {
    if (!d) return;
    const recs = (d.recommendations || []).map((r) =>
      `<div class="cost-rec">${esc(r.text)} &mdash; save <b>${money(r.save_month)}/mo</b></div>`).join('');
    const waste = d.idle_gpus
      ? `<div class="cost-waste"><b>${d.idle_gpus}</b> idle GPU(s) burning <b>$${d.idle_hourly}/hr</b> for nothing</div>` : '';
    $('costOut').innerHTML =
      `<div class="cost-row">
         <div class="cost-tile"><div class="cv">${money(d.spent_today)}</div><div class="cl">today</div></div>
         <div class="cost-tile"><div class="cv">${money(d.projected_tomorrow)}</div><div class="cl">tomorrow</div></div>
         <div class="cost-tile"><div class="cv">${money(d.projected_month)}</div><div class="cl">this month</div></div>
       </div>${waste}${recs}`;
    const btns = $('reclaimBtns'); if (btns) btns.style.display = d.idle_gpus ? 'flex' : 'none';
  }

  function renderAuto(d) {
    if (!d) { $('autoOut').innerHTML = '<div class="ai-empty">couldn\'t plan that</div>'; return; }
    const dep = d.placeable ? `<button class="btn mini" id="autoDeploy">${ICON('i-bolt')} Deploy</button>` : '';
    $('autoOut').innerHTML =
      `<div class="plan"><div class="plan-row">
         <span><b>${esc(d.model)}</b></span><span>${d.gpus} GPUs</span>
         <span>${d.node ? 'on <b>' + esc(d.node) + '</b>' : '<b style="color:#ffb3b3">no fit</b>'}</span>
         <span>batch <b>${d.batch_size}</b></span><span>P<b>${d.priority}</b></span><span>ETA <b>${d.eta_hours}h</b></span>
       </div><div class="why">${esc(d.reason)}</div>${dep}</div>`;
    if (d.placeable) $('autoDeploy').onclick = async () => {
      const r = await post('/api/ai/schedule', { request: d.request, deploy: true });
      $('autoOut').innerHTML =
        `<div class="plan"><span class="plan-badge">Deployed ${esc(d.model)} · ${d.gpus} GPUs</span>
         <div class="why" style="margin-top:8px">Queued as ${r && r.deployed ? esc(r.deployed.id) : 'a job'} &mdash; watch the Scheduler panel.</div></div>`;
    };
  }

  let topRiskGpu = null;
  function renderForecast(d) {
    if (!d) return;
    const btns = $('radarBtns');
    if (!d.forecast || !d.forecast.length) {
      $('forecastOut').innerHTML = `<div class="ai-empty">All ${d.total || ''} GPUs healthy &mdash; nothing trending to failure.</div>`;
      topRiskGpu = null; if (btns) btns.style.display = 'none';
      return;
    }
    topRiskGpu = d.forecast[0].gpu_id;
    if (btns) btns.style.display = 'flex';
    $('forecastOut').innerHTML = d.forecast.slice(0, 6).map((x) =>
      `<div class="fc ${esc(x.level)}"><span class="fg">${esc(x.gpu_id)}</span>
         <span class="fp">${x.risk_pct}%</span><span class="fe">${esc(x.eta)}</span>
         <span class="fr">${esc(x.reason)}</span></div>`).join('');
  }

  /* ---------------- Decision Journal ---------------- */
  function ago(ts) {
    const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (s < 60) return s + 's ago';
    if (s < 3600) return Math.floor(s / 60) + 'm ago';
    return Math.floor(s / 3600) + 'h ago';
  }
  function jrType(action) {
    const a = (action || '').toLowerCase();
    if (a.startsWith('migrate') || a.startsWith('drain') || a.startsWith('cordon')) return 'failure';
    if (a.startsWith('consolidate') || a.startsWith('scale')) return 'idle';
    return '';
  }
  let jrEntries = [], jrFilter = 'all', jrQuery = '';
  function paintJournal() {
    let list = jrEntries;
    if (jrFilter !== 'all') list = list.filter((e) => (e.action || '').toLowerCase().startsWith(jrFilter));
    if (jrQuery) { const q = jrQuery.toLowerCase(); list = list.filter((e) => JSON.stringify(e).toLowerCase().includes(q)); }
    if (!list.length) { $('journalOut').innerHTML = '<div class="ai-empty">No matching decisions.</div>'; return; }
    $('journalOut').innerHTML = list.slice(0, 8).map((e) => {
      const reflect = e.confidence >= 75 ? 'Would decide the same again' : 'Would reconsider next time';
      const lesson = e.lesson ? `<div class="jr-lesson">&ldquo;${esc(e.lesson)}&rdquo;</div>` : '';
      return `<div class="jr ${jrType(e.action)}">
         <div class="jr-act">${esc(e.action)}</div>
         <div class="jr-out">${esc(e.outcome)}</div>${lesson}
         <div class="jr-meta">${ago(e.ts)} &middot; confidence ${e.confidence}% &middot; ${reflect}</div></div>`;
    }).join('');
  }
  function renderJournal(d) {
    if (!d) return;
    srcTag.textContent = d.llm ? 'Claude-powered · live' : 'rule-based · offline-ready';
    if (!d.entries || !d.entries.length) { jrEntries = []; $('journalOut').innerHTML = '<div class="ai-empty">No decisions logged yet - enact an incident or ask EON to fix one.</div>'; return; }
    jrEntries = d.entries;
    paintJournal();
  }
  // journal filter + search wiring
  if ($('jrSearch')) $('jrSearch').addEventListener('input', (e) => { jrQuery = e.target.value.trim(); paintJournal(); });
  document.querySelectorAll('.jr-f').forEach((b) => b.onclick = () => {
    document.querySelectorAll('.jr-f').forEach((x) => x.classList.toggle('active', x === b));
    jrFilter = b.dataset.jf; paintJournal();
  });
  async function loadJournal() { renderJournal(await get('/api/ai/journal')); }

  /* ---------------- Green & Cost Scheduler ---------------- */
  function renderGreen(d) {
    if (!d) return;
    const n = (d.deferrable_jobs || []).length;
    const hh = (h) => String(h).padStart(2, '0') + ':00';
    $('greenOut').innerHTML =
      `<div class="green-row">
         <div class="green-tile"><div class="cv">${d.pct_cost_saved}%</div><div class="cl">cost saved</div></div>
         <div class="green-tile"><div class="cv">${d.pct_co2_saved}%</div><div class="cl">CO&#8322; saved</div></div>
         <div class="green-tile"><div class="cv">${hh(d.best_hour)}</div><div class="cl">best window</div></div>
       </div>
       <div class="ai-expl">${esc(d.note)}</div>`;
    const btns = $('greenBtns'); if (btns) btns.style.display = n ? 'flex' : 'none';
  }
  async function loadGreen() { renderGreen(await get('/api/ai/green')); }

  /* ---------------- Negotiation Engine ---------------- */
  function renderNeg(d) {
    if (!d) return;
    if (d.decisions) {            // a resolve just ran
      $('negOut').innerHTML = d.decisions.map((x) =>
        `<div class="neg ${x.verdict === 'run now' ? 'win' : 'defer'}">
           <span class="neg-v">${x.verdict === 'run now' ? 'RUN NOW' : 'DEFER'}</span>
           <span class="neg-n">${esc(x.name)}</span>
           <div class="neg-r">${esc(x.reason)}</div></div>`).join('');
      return;
    }
    $('negOut').innerHTML = `<div class="neg-free">${d.free_gpus} GPUs free &middot; ${(d.requests || []).length} jobs waiting</div>` +
      (d.requests || []).map((r) =>
        `<div class="neg queued"><span class="neg-n">${esc(r.name)}</span>
           <span class="neg-s">P${r.priority} &middot; ${r.gpus} GPU &middot; score ${r.score}</span></div>`).join('');
  }
  async function loadNeg() { renderNeg(await get('/api/ai/negotiate')); }

  /* ---------------- Compute Memory ---------------- */
  function renderMemory(d) {
    if (!d) return;
    let body = `<div class="ai-expl">${esc(d.hint)}</div>`;
    if (d.last) body += `<div class="mem-last">last: <b>${esc(d.last.action)}</b> &rarr; ${esc(d.last.outcome)}</div>`;
    $('memOut').innerHTML = body;
    const btns = $('memBtns'); if (btns) btns.style.display = (d.problem && d.found) ? 'flex' : 'none';
  }
  async function loadMemory() { renderMemory(await get('/api/ai/memory')); }

  /* ---------------- Curiosity Engine ---------------- */
  function renderCuriosity(d) {
    if (!d) return;
    if (!d.insights || !d.insights.length) {
      $('curOut').innerHTML = '<div class="ai-empty">Watching&hellip; EON explores the twin when utilization is low.</div>';
      return;
    }
    $('curOut').innerHTML = d.insights.slice(0, 4).map((i) =>
      `<div class="cur"><span class="cur-s">${esc(i.scenario)}</span><div class="cur-t">${esc(i.text)}</div></div>`).join('');
  }
  async function loadCuriosity() { renderCuriosity(await get('/api/ai/curiosity')); }

  /* ---------------- button wiring for the new cards + radar/reclaim ---------------- */
  const radarFix = $('radarFix'), radarAsk = $('radarAsk');
  if (radarFix) radarFix.onclick = async () => {
    const r = await post('/api/ai/ask', { question: 'fix the risky gpu' });
    if (r) { bubble('user', 'Auto-fix the risky GPU'); const b = bubble('eon', esc(r.answer)); b.classList.remove('thinking'); }
    refresh();
  };
  if (radarAsk) radarAsk.onclick = () => { if (topRiskGpu) ask(`Why is ${topRiskGpu} at risk?`); };

  const reclaimBtn = $('reclaimBtn');
  if (reclaimBtn) reclaimBtn.onclick = async () => {
    const r = await post('/api/ai/ask', { question: 'reclaim idle gpus' });
    if (r) { bubble('user', 'Reclaim idle GPUs'); const b = bubble('eon', esc(r.answer)); b.classList.remove('thinking'); }
    refresh();
  };

  const greenSchedule = $('greenSchedule');
  if (greenSchedule) greenSchedule.onclick = async () => {
    const r = await post('/api/ai/green/schedule', {});
    if (r) $('greenOut').innerHTML = `<div class="ai-expl"><b>Scheduled ${(r.scheduled || []).length} job(s)</b> to the ${String(r.best_hour).padStart(2, '0')}:00 window &mdash; saving <b>$${Math.round(r.cost_saved)}</b> and <b>${Math.round(r.co2_saved_kg)} kg CO&#8322;</b>.</div>`;
    loadJournal();
  };

  const negResolve = $('negResolve');
  if (negResolve) negResolve.onclick = async () => { renderNeg(await post('/api/ai/negotiate', {})); loadJournal(); };

  const memApply = $('memApply');
  if (memApply) memApply.onclick = async () => { await post('/api/ai/memory/apply', {}); refresh(); };

  /* clicks: what-if scenarios */
  document.addEventListener('click', async (e) => {
    const wf = e.target.closest('[data-whatif]');
    if (wf) { $('whatifOut').innerHTML = '<div class="ai-empty">Simulating&hellip;</div>'; renderWhatif(await post('/api/ai/whatif', JSON.parse(wf.dataset.whatif))); }
  });

  /* auto scheduler */
  const planBtn = $('autoPlan'), reqInput = $('autoReq');
  async function doPlan() {
    const q = reqInput.value.trim(); if (!q) return;
    $('autoOut').innerHTML = '<div class="ai-empty">Planning&hellip;</div>';
    renderAuto(await post('/api/ai/schedule', { request: q }));
  }
  if (planBtn) planBtn.onclick = doPlan;
  if (reqInput) reqInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') doPlan(); });

  /* the always-on cards (live). Green & Negotiation are deliberately NOT on this timer: their
     cards show the result of a Schedule/Resolve action, and a periodic re-fetch would wipe it.
     They load once here and re-render themselves after their own action. */
  async function refresh() {
    renderDoctor(await get('/api/ai/doctor'));
    renderCost(await get('/api/ai/cost'));
    renderForecast(await get('/api/ai/forecast'));
    loadMemory();
    loadCuriosity();
    loadJournal();
  }
  refresh();
  loadGreen();
  loadNeg();
  setInterval(refresh, 4500);
})();
