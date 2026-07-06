/* Simulation Lab - build-your-own-world controls + the live scoreboard, recommendations, burst
   graph, scenarios, stress tests and workload generator. Isolated from app.js / ai-toolkit.js;
   talks to /api/lab/* and the new /api/ai/* modules. Only polls while the Lab tab is open. */
'use strict';
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  const money = (n) => '$' + Math.round(n).toLocaleString();
  const num = (n) => Math.round(n).toLocaleString();
  async function get(p) { try { return await (await fetch(p)).json(); } catch { return null; } }
  async function post(p, b) { try { return await (await fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) })).json(); } catch { return null; } }

  /* ---------- tab switching ---------- */
  let labActive = false, timer = null;
  document.querySelectorAll('.tab').forEach((t) => {
    t.onclick = () => {
      document.querySelectorAll('.tab').forEach((x) => x.classList.toggle('active', x === t));
      const tab = t.dataset.tab;
      document.querySelectorAll('.tab-panel').forEach((pnl) => pnl.classList.toggle('active', pnl.id === 'tab-' + tab));
      labActive = tab === 'lab';
      if (labActive) { syncWorld(); refresh(); if (!timer) timer = setInterval(() => labActive && refresh(), 3000); }
    };
  });

  /* ---------- world builder (Launch Simulation) ---------- */
  const fillRange = (el) => { const pct = (el.value - el.min) / (el.max - el.min) * 100; el.style.background = `linear-gradient(90deg,var(--accent) ${pct}%,var(--line2) ${pct}%)`; };
  const wbUsers = $('wbUsers'), wbGpus = $('wbGpus');
  if (wbUsers) wbUsers.oninput = () => { $('wbUsersV').textContent = num(+wbUsers.value); fillRange(wbUsers); };
  if (wbGpus) wbGpus.oninput = () => { $('wbGpusV').textContent = wbGpus.value; fillRange(wbGpus); };
  if (wbUsers) fillRange(wbUsers); if (wbGpus) fillRange(wbGpus);

  if ($('wbLaunch')) $('wbLaunch').onclick = async () => {
    const cfg = {
      users: +wbUsers.value, gpu_inventory: +wbGpus.value,
      company: $('wbCompany').value, workload: $('wbWorkload').value, traffic: $('wbTraffic').value,
      budget: $('wbBudget').value, carbon: $('wbCarbon').value, failure_rate: $('wbFailure').value,
      label: `${$('wbCompany').value} · ${num(+wbUsers.value)} users · ${$('wbWorkload').value}`,
    };
    $('wbStatus').textContent = 'Launching…';
    const r = await post('/api/lab/launch', cfg);
    if (r && r.ok) $('wbStatus').textContent = 'LIVE · ' + (r.world.label || 'custom world');
    refresh(); syncControls(r && r.world);
  };
  if ($('wbReset')) $('wbReset').onclick = async () => {
    await post('/api/sim/reset', {}); $('wbStatus').textContent = 'Seeded demo · world not launched'; refresh();
  };

  /* ---------- live controls ---------- */
  const CONTROLS = [
    ['jobs_per_sec', 'Jobs / sec', 0, 20, 0.5], ['training_pct', 'Training %', 0, 100, 1],
    ['urgent_pct', 'Urgent %', 0, 100, 1], ['deadline_pct', 'Deadline %', 0, 100, 1],
    ['gpu_heavy_pct', 'GPU-heavy %', 0, 100, 1], ['memory_heavy_pct', 'Memory-heavy %', 0, 100, 1],
    ['cpu_heavy_pct', 'CPU-heavy %', 0, 100, 1], ['large_dataset_pct', 'Large dataset %', 0, 100, 1],
    ['huge_jobs_pct', 'Huge jobs %', 0, 100, 1], ['temperature', 'Temp bias °C', -10, 30, 1],
    ['electricity_cost', 'Electricity ×', 0.3, 3, 0.1], ['carbon_cost', 'Carbon ×', 0.3, 3, 0.1],
    ['failure_chance', 'Failure chance', 0, 0.3, 0.01], ['power_limit', 'Power limit %', 30, 100, 1],
    ['network_delay', 'Network delay ms', 0, 300, 5], ['packet_loss', 'Packet loss %', 0, 20, 1],
    ['budget_pressure', 'Budget pressure %', 0, 100, 1], ['user_growth', 'User growth %/day', 0, 100, 1],
  ];
  const box = $('labControls');
  if (box) box.innerHTML = CONTROLS.map(([k, l, mn, mx, st]) =>
    `<div class="ctrl"><div class="ctrl-h"><span>${l}</span><b id="cv-${k}">${mn}</b></div>
       <input type="range" data-key="${k}" min="${mn}" max="${mx}" step="${st}" value="${mn}"></div>`).join('');
  if (box) box.querySelectorAll('input[type=range]').forEach((el) => {
    fillRange(el);
    el.oninput = () => { $('cv-' + el.dataset.key).textContent = el.value; fillRange(el); };
    el.onchange = () => post('/api/lab/control', { key: el.dataset.key, value: +el.value });
  });
  function syncControls(world) {
    if (!world || !box) return;
    box.querySelectorAll('input[type=range]').forEach((el) => {
      const v = world[el.dataset.key]; if (v == null) return;
      el.value = v; $('cv-' + el.dataset.key).textContent = v; fillRange(el);
    });
  }
  async function syncWorld() { const r = await get('/api/lab/world'); if (r) { syncControls(r.world); if (r.world.active) $('wbStatus').textContent = 'LIVE · ' + (r.world.label || 'custom world'); } }

  /* ---------- scenarios + stress (populated from the API) ---------- */
  async function loadCatalog() {
    const c = await get('/api/lab/scenarios'); if (!c) return;
    $('scenarioGrid').innerHTML = c.scenarios.map((s) =>
      `<button class="lab-chip" data-scenario="${esc(s.name)}" title="${esc(s.detail)}">${esc(s.name)}</button>`).join('');
    $('floodGrid').innerHTML = c.floods.map((n) =>
      `<button class="lab-chip flood" data-flood="${n}">+${n >= 1000 ? (n / 1000) + 'k' : n}</button>`).join('');
    $('stressGrid').innerHTML = c.stress.map((n) =>
      `<button class="lab-chip danger" data-stress="${esc(n)}">${esc(n)}</button>`).join('');
  }
  document.addEventListener('click', async (e) => {
    const sc = e.target.closest('[data-scenario]'), fl = e.target.closest('[data-flood]'), st = e.target.closest('[data-stress]');
    if (sc) { sc.textContent = '…'; await post('/api/lab/scenario', { name: sc.dataset.scenario }); await syncWorld(); sc.textContent = sc.dataset.scenario; refresh(); }
    else if (fl) { await post('/api/lab/stress', { jobs: +fl.dataset.flood }); refresh(); }
    else if (st) { await post('/api/lab/stress', { event: st.dataset.stress }); await syncWorld(); refresh(); }
  });

  /* ---------- workload generator ---------- */
  let lastWg = null;
  if ($('wgGen')) $('wgGen').onclick = async () => {
    lastWg = {
      company_type: $('wgCompany').value, model_type: $('wgModel').value,
      mode: $('wgMode').value, dataset_size: +$('wgDataset').value,
    };
    $('wgOut').innerHTML = '<div class="ai-empty">Decoding…</div>';
    const w = await post('/api/ai/workload', lastWg);
    if (!w) { $('wgOut').innerHTML = '<div class="ai-empty">couldn\'t generate</div>'; return; }
    const dna = Object.entries(w.dna).map(([k, v]) =>
      `<div class="dna"><span class="dn">${esc(k)}</span><span class="dt ${esc(v.tag)}">${esc(v.tag)}</span></div>`).join('');
    const e = w.estimates;
    $('wgOut').innerHTML =
      `<div class="wg-dna">${dna}</div>
       <div class="wg-est">
         <div class="e"><div class="ev">${e.runtime_h}h</div><div class="el">runtime</div></div>
         <div class="e"><div class="ev">${money(e.cost)}</div><div class="el">est. cost</div></div>
         <div class="e"><div class="ev">${e.confidence}%</div><div class="el">confidence</div></div>
         <div class="e"><div class="ev">${e.complexity}</div><div class="el">complexity</div></div>
         <div class="e"><div class="ev">${e.difficulty}</div><div class="el">difficulty</div></div>
         <div class="e"><div class="ev">${w.summary.gpu_req}</div><div class="el">GPUs</div></div>
       </div>
       <button class="btn mini place-btn" id="wgPlace"><svg class="ic"><use href="#i-world"/></svg>Place with EON</button>`;
    $('wgPlace').onclick = placeWorkload;
  };

  /* ---------- Cluster Intelligence + Economic + Packing (placement) ---------- */
  async function placeWorkload() {
    const params = lastWg || {};
    $('placeOut').innerHTML = '<div class="ai-empty">Evaluating clusters…</div>';
    const p = await post('/api/ai/place', params);
    if (!p) { $('placeOut').innerHTML = '<div class="ai-empty">couldn\'t place</div>'; return; }
    const eco = p.economic, pk = p.packing;
    const crit = Object.entries(p.criteria).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([k, v]) =>
      `<div class="cbar"><span class="cn">${esc(k)}</span><span class="ct"><i style="width:${v}%"></i></span><span class="cx">${v}</span></div>`).join('');
    $('placeOut').innerHTML =
      `<div class="place-head"><b>${esc(p.best_node)}</b> · ${esc(p.best_cluster)} · GPU ${esc(p.best_gpu)}</div>
       <div class="place-reason">${esc(p.reason)}</div>
       <div class="place-row">
         <div class="place-tile"><div class="pv">${money(eco.money_saved)}</div><div class="pl">money saved</div></div>
         <div class="place-tile"><div class="pv">${eco.gpu_saved}</div><div class="pl">GPUs saved</div></div>
         <div class="place-tile"><div class="pv">${pk.util_before}→${pk.util_after_node}%</div><div class="pl">packing</div></div>
       </div>${crit}`;
    renderSimilar(await post('/api/ai/similar', params));
  }
  function renderSimilar(d) {
    if (!d) return;
    if (!d.found) { $('similarOut').innerHTML = `<div class="ai-empty">${esc(d.hint || 'No similar workloads yet.')}</div>`; return; }
    $('similarOut').innerHTML =
      `<div class="sim-head">Found <b>${d.found}</b> similar · ${d.match_pct}% match · ${d.success_rate}% success</div>
       <div class="sim-row">
         <div class="place-tile"><div class="pv">${esc(String(d.previous_cluster))}</div><div class="pl">prev cluster</div></div>
         <div class="place-tile"><div class="pv">${money(d.previous_cost)}</div><div class="pl">prev cost</div></div>
         <div class="place-tile"><div class="pv">${d.success_rate}%</div><div class="pl">success</div></div>
       </div>
       <div class="sim-strat">${esc(d.strategy)}</div>`;
  }

  /* ---------- Decision Replay (animated) ---------- */
  let replayTimer = null;
  if ($('replayPlay')) $('replayPlay').onclick = async () => {
    if (replayTimer) { clearInterval(replayTimer); replayTimer = null; $('replayPlay').textContent = '▶ Replay'; }
    const d = await get('/api/ai/replay');
    if (!d || !d.events.length) { $('replayOut').innerHTML = '<div class="ai-empty">No decisions to replay yet - act on an incident first.</div>'; return; }
    const ev = d.events;
    $('replayOut').innerHTML = ev.map((e, i) =>
      `<div class="rev ${esc(e.kind)}" data-i="${i}"><div class="rev-k">${esc(e.kind)}</div>
         <div class="rev-t">${esc(e.title)}</div><div class="rev-o">${esc(e.outcome)}</div></div>`).join('');
    $('replayPlay').textContent = '⏸ Playing';
    let i = 0;
    const step = () => {
      $('replayOut').querySelectorAll('.rev').forEach((el) => el.classList.toggle('active', +el.dataset.i === i));
      const cur = $('replayOut').querySelector(`.rev[data-i="${i}"]`);
      if (cur) cur.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      $('replayBar').firstElementChild.style.width = ((i + 1) / ev.length * 100) + '%';
      i++;
      if (i >= ev.length) { clearInterval(replayTimer); replayTimer = null; $('replayPlay').textContent = '▶ Replay'; }
    };
    step();
    replayTimer = setInterval(step, 900);
  };

  /* ---------- metrics · recommendations · burst (live) ---------- */
  function renderMetrics(m) {
    if (!m) return;
    $('metricsWorld').textContent = m.world;
    const cell = (v, l, cls = '') => `<div class="metric ${cls}"><div class="mv">${v}</div><div class="ml">${l}</div></div>`;
    $('metricsGrid').innerHTML =
      cell(m.cluster_iq, 'Cluster IQ', 'hero') +
      `<div class="metric"><div class="mv"><span class="mood ${m.cluster_mood}">${m.cluster_mood}</span></div><div class="ml">Cluster Mood</div></div>` +
      cell(money(m.business_impact), 'Business Impact', 'good') +
      cell(money(m.money_saved), 'Money Saved', 'good') +
      cell(m.energy_saved_kwh + ' kWh', 'Energy Saved', 'good') +
      cell(m.carbon_saved_kg + ' kg', 'Carbon Saved', 'good') +
      cell(num(m.jobs_completed), 'Jobs Completed') +
      cell(num(m.jobs_delayed), 'Jobs Delayed', m.jobs_delayed > 0 ? 'warn' : '') +
      cell(num(m.queue), 'Queue', m.queue > 500 ? 'warn' : '') +
      cell(m.prevented_failures, 'Prevented', 'good') +
      cell(m.avg_latency_ms + 'ms', 'Avg Latency', m.avg_latency_ms > 120 ? 'warn' : '') +
      cell(m.utilization_pct + '%', 'Utilization') +
      cell(m.automation_score + '%', 'Automation') +
      cell(m.customer_satisfaction + '%', 'Satisfaction', m.customer_satisfaction < 50 ? 'bad' : '') +
      cell(m.operational_efficiency + '%', 'Efficiency');
  }
  function renderRec(d) {
    if (!d || !d.recommendations) return;
    $('recOut').innerHTML = d.recommendations.map((r) => {
      const nums = [];
      if (r.savings) nums.push('save ' + money(r.savings) + '/shift');
      if (r.perf_gain) nums.push('+' + r.perf_gain + '% throughput');
      return `<div class="rec ${esc(r.kind)}"><div class="rec-top"><span class="rec-act">${esc(r.action)}</span><span class="rec-conf">${r.confidence}%</span></div>
        <div class="rec-why">${esc(r.reason)}</div>${nums.length ? `<div class="rec-num">${nums.join(' · ')}</div>` : ''}</div>`;
    }).join('');
  }
  function drawBurst(d) {
    if (!d || !d.series) return;
    const cv = $('burstChart'); if (!cv) return;
    const ctx = cv.getContext('2d'), W = cv.width, H = cv.height, pad = 8;
    ctx.clearRect(0, 0, W, H);
    const S = d.series, n = S.length;
    const x = (i) => pad + i * (W - 2 * pad) / (n - 1);
    const line = (key, color, max) => {
      ctx.beginPath();
      S.forEach((s, i) => { const y = H - pad - (s[key] / max) * (H - 2 * pad); i ? ctx.lineTo(x(i), y) : ctx.moveTo(x(i), y); });
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke();
    };
    const maxJobs = Math.max(1, ...S.map((s) => s.jobs)), maxQ = Math.max(1, ...S.map((s) => s.queue));
    // queue as faint area
    ctx.beginPath(); ctx.moveTo(x(0), H - pad);
    S.forEach((s, i) => ctx.lineTo(x(i), H - pad - (s.queue / maxQ) * (H - 2 * pad)));
    ctx.lineTo(x(n - 1), H - pad); ctx.closePath(); ctx.fillStyle = 'rgba(194,116,10,.12)'; ctx.fill();
    line('jobs', '#2563eb', maxJobs);
    line('gpu_pct', '#0e9f6e', 100);
    line('queue', '#c2740a', maxQ);
    if (d.next_peak) $('burstPeak').textContent = 'peak ' + d.next_peak.label + ' · ' + num(d.next_peak.jobs) + ' jobs';
  }

  async function refresh() {
    if (!labActive) return;
    renderMetrics(await get('/api/ai/metrics'));
    renderRec(await get('/api/ai/recommend'));
    drawBurst(await get('/api/ai/burst'));
  }

  loadCatalog();
})();
