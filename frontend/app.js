/* EON dashboard - takes snapshots off the WebSocket and paints the ops view. */
'use strict';
const $ = (id) => document.getElementById(id);
let LAST = null;

/* --- connection --- */
function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(`${proto}://${location.host}/ws/stream`);
  ws.onopen = () => setConn(true);
  ws.onclose = () => { setConn(false); setTimeout(connect, 1500); };
  ws.onerror = () => ws.close();
  ws.onmessage = (e) => { try { render(JSON.parse(e.data)); } catch (_) {} };
}
function setConn(on) {
  const c = $('conn');
  c.className = 'conn ' + (on ? 'on' : 'off');
  c.textContent = on ? 'live' : 'reconnecting…';
}

/* --- helpers --- */
const fmt$ = (n) => '$' + Math.round(n).toLocaleString();
const fmtN = (n) => Math.round(n).toLocaleString();
async function post(url, body) {
  try {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}) });
    return await r.json();
  } catch (_) { return { ok: false }; }
}
function toast(msg) {
  const t = $('toast'); t.textContent = msg; t.classList.remove('hidden');
  clearTimeout(t._t); t._t = setTimeout(() => t.classList.add('hidden'), 2600);
}
function pulse(id) { const el = $(id); el.classList.remove('pulse'); void el.offsetWidth; el.classList.add('pulse'); }

/* --- drill-downs: every KPI opens the section it comes from --- */
const KPI_TARGET = {
  kpiSaved: '#costOut', kpiKwh: '#greenOut', kpiReclaimed: '#costOut',
  kpiPredicted: '#forecastOut', kpiPrevented: '#journalOut',
  kpiUtil: '#clusterMap', kpiRisk: '#incidents',
};
function flashTo(sel) {
  const el = sel && document.querySelector(sel);
  if (!el) return;
  const box = el.closest('.ai-card, .panel, .ask-panel') || el;
  box.scrollIntoView({ behavior: 'smooth', block: 'center' });
  box.classList.remove('flash'); void box.offsetWidth; box.classList.add('flash');
}

/* --- render --- */
function render(snap) {
  const prev = LAST; LAST = snap;
  // header
  const badge = $('modeBadge');
  badge.textContent = snap.mode; badge.className = 'badge ' + (snap.mode === 'LIVE' ? 'live' : 'sim');
  $('modeSub').textContent = snap.mode === 'LIVE' ? 'live cluster telemetry'
    : (snap.enact ? 'simulated telemetry · ENACT mode' : 'simulated telemetry · advisory');
  $('tickInfo').textContent = 'tick ' + snap.tick;
  $('modelInfo').textContent = 'model: ' + (snap.model_loaded ? 'loaded ✓' : 'heuristic');
  $('footMode').textContent = snap.mode;

  // KPIs
  const c = snap.counters;
  setKpi('kpiSaved', fmt$(c.dollars_saved_today), prev && c.dollars_saved_today !== prev.counters.dollars_saved_today);
  setKpi('kpiKwh', fmtN(c.kwh_saved));
  setKpi('kpiReclaimed', fmtN(c.gpus_reclaimed), prev && c.gpus_reclaimed !== prev.counters.gpus_reclaimed);
  setKpi('kpiPredicted', fmtN(c.failures_predicted), prev && c.failures_predicted !== prev.counters.failures_predicted);
  setKpi('kpiPrevented', fmtN(c.failures_prevented), prev && c.failures_prevented !== prev.counters.failures_prevented);
  setKpi('kpiUtil', Math.round(c.utilization * 100) + '%');
  setKpi('kpiRisk', fmt$(c.dollars_at_risk));

  renderIncidents(snap.incidents);
  renderCluster(snap);
  renderScheduler(snap);
}
function setKpi(id, val, doPulse) {
  const el = $(id); if (el.textContent !== val) el.textContent = val;
  if (doPulse) pulse(el.closest('.kpi').id || id);
}

/* --- incidents --- */
function renderIncidents(incs) {
  const box = $('incidents');
  const alerting = incs.filter(i => i.type === 'failure' && i.status === 'active');
  $('incCount').textContent = incs.length ? `${incs.length} open · ranked by urgency × consequence`
    : 'the few things that matter now';
  if (!incs.length) { box.innerHTML = '<div class="empty">All clear · cluster healthy</div>'; return; }

  box.innerHTML = incs.map(i => {
    const lead = (i.lead_time || '').toLowerCase();
    const chip = i.type === 'failure'
      ? `<span class="chip ${lead}">${i.lead_time || 'RISK'}</span>`
      : `<span class="chip ${i.type}">${i.type}</span>`;
    const rec = i.recommended_action
      ? `<div class="rec">▶ recommended: <b>${i.recommended_action.type}</b> ${i.recommended_action.target} - ${i.recommended_action.reason}</div>` : '';
    const spark = (i.evidence && i.evidence[0] && i.evidence[0].values.length)
      ? `<canvas class="inc-spark" data-vals="${i.evidence[0].values.join(',')}" data-color="${i.type==='idle'?'#38bdf8':'#ef4444'}"></canvas>` : '';
    const btns = [];
    if (i.recommended_action) btns.push(`<button class="btn mini" data-enact="${i.id}"><svg class="ic"><use href="#i-bolt"/></svg>Enact</button>`);
    if (i.target && i.target.includes('/')) btns.push(`<button class="btn mini ghost" data-show="${i.target}">Inspect</button>`);
    btns.push(`<button class="btn mini ghost" data-op="ack" data-id="${i.id}">Ack</button>`);
    btns.push(`<button class="btn mini ghost" data-op="snooze" data-id="${i.id}">Snooze</button>`);
    btns.push(`<button class="btn mini ghost" data-op="dismiss" data-id="${i.id}">Dismiss</button>`);
    return `<div class="inc ${i.type}" data-inc="${i.id}">
      <div class="inc-top">${chip}<span class="inc-title">${i.title}</span><span class="inc-score">score ${i.score}</span></div>
      <div class="inc-why">${hl(i.why)}</div>${rec}${spark}
      <div class="inc-actions">${btns.join('')}</div></div>`;
  }).join('');

  box.querySelectorAll('canvas.inc-spark').forEach(cv => {
    sparkline(cv, cv.dataset.vals.split(',').map(Number), cv.dataset.color);
  });
}
function hl(s) { return (s || '').replace(/(\d+%|\~[^ ,]+|\$\d[\d,]*)/g, '<b>$1</b>'); }

/* --- cluster map --- */
function renderCluster(snap) {
  const map = $('clusterMap');
  const alerting = new Set(snap.incidents.filter(i => i.type === 'failure' && i.status === 'active').map(i => i.target));
  const byNode = {};
  snap.gpus.forEach(g => { (byNode[g.node] = byNode[g.node] || []).push(g); });
  const nodes = snap.nodes || [];
  const hMap = { HEALTHY: 'h', DEGRADING: 'd', CRITICAL: 'c', FAILED: 'f' };
  map.innerHTML = nodes.map(n => {
    const gpus = (byNode[n.node] || []).map(g => {
      const cls = hMap[g.health] || 'h';
      const util = g.frame ? g.frame.sm_util : 0;
      const idx = g.gpu_id.split('/').pop().replace('gpu', '');
      const alert = alerting.has(g.gpu_id) ? ' alert' : '';
      const idle = g.idle ? ' idle' : '';
      return `<div class="gpu ${cls}${idle}${alert}" data-gpu="${g.gpu_id}" title="${g.gpu_id}">
        <span class="lab">${idx}</span><span class="fill" style="height:${Math.round(util*100)}%"></span></div>`;
    }).join('');
    return `<div class="node ${n.cordoned?'cordoned':''}">
      <div class="node-h"><b>${n.node}</b>${n.cordoned?'<span class="cord">cordoned</span>':''}
        <span class="nutil">${Math.round(n.util*100)}% util · ${n.idle_gpus} idle</span></div>
      <div class="gpus">${gpus}</div></div>`;
  }).join('');
  $('nodeSummary').textContent = `${nodes.length} nodes · ${snap.gpus.length} GPUs`;
}

/* --- scheduler --- */
function renderScheduler(snap) {
  const box = $('scheduler');
  const pls = snap.placements || [];
  if (!pls.length) { box.innerHTML = '<div class="empty small">No pending jobs. Submit one ↑</div>'; return; }
  box.innerHTML = pls.map(p => {
    const job = (snap.jobs || []).find(j => j.id === p.job_id) || {};
    const cands = (p.candidates || []).slice(0, 5).map(cd => {
      const w = Math.max(0, Math.min(100, cd.score * 100));
      const best = cd.node === p.recommended_node ? ' best' : '';
      const ref = cd.refused ? ' refused' : '';
      return `<div class="cand${best}${ref}"><span class="node">${cd.node}</span>
        <span class="bar"><i style="width:${cd.refused?100:w}%"></i></span>
        <span>${cd.refused ? 'refused' : cd.score}</span></div>`;
    }).join('');
    return `<div class="job"><div class="job-h"><b>${p.job_id}</b>
      <span>${job.gpus||'?'} GPUs · ${job.hours||'?'}h · P${job.priority||'?'}</span>
      <span class="rec-node">${p.recommended_node ? '→ '+p.recommended_node : 'no fit'}</span></div>
      <div class="inc-why">${hl(p.reason)}</div><div class="cands">${cands}</div></div>`;
  }).join('');
}

/* --- sparkline: hand-rolled on a canvas, no chart lib --- */
function sparkline(canvas, values, color) {
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height, pad = 6;
  ctx.clearRect(0, 0, W, H);
  if (!values.length) return;
  const min = Math.min(...values), max = Math.max(...values), rng = (max - min) || 1;
  const x = (i) => pad + i * (W - 2 * pad) / Math.max(1, values.length - 1);
  const y = (v) => H - pad - (v - min) / rng * (H - 2 * pad);
  // filled area under the curve (color + '22' = ~13% alpha)
  ctx.beginPath(); ctx.moveTo(x(0), H);
  values.forEach((v, i) => ctx.lineTo(x(i), y(v)));
  ctx.lineTo(x(values.length - 1), H); ctx.closePath();
  ctx.fillStyle = color + '22'; ctx.fill();
  // the line on top
  ctx.beginPath();
  values.forEach((v, i) => i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v)));
  ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke();
  // dot on the latest value
  ctx.beginPath(); ctx.arc(x(values.length - 1), y(values[values.length - 1]), 2.6, 0, 7);
  ctx.fillStyle = color; ctx.fill();
}

/* --- GPU detail drawer --- */
async function openGpu(id) {
  try {
    const r = await fetch('/api/gpu/' + id);
    if (!r.ok) return;
    const d = await r.json();
    $('dTitle').textContent = id;
    const p = d.prediction, f = d.frame;
    $('dPred').innerHTML = p
      ? `Risk <b>${Math.round(p.risk*100)}%</b> · lead-time <b>${p.lead_time}</b> · anomaly <b>${Math.round(p.anomaly_score*100)}%</b><br>
         now: <b>${f.temp_c}°C</b> · util <b>${Math.round(f.sm_util*100)}%</b> · power <b>${Math.round(f.power_w)}W</b> ·
         ECC <b>${f.ecc_sbe}</b>${f.xid_error!=null?` · XID <b>${f.xid_error}</b>`:''}${f.throttled?' · <b>throttled</b>':''}`
      : 'no prediction yet';
    sparkline($('cTemp'), d.series.temp_c, '#ef4444');
    sparkline($('cUtil'), d.series.sm_util, '#22c55e');
    sparkline($('cPower'), d.series.power_w, '#38bdf8');
    sparkline($('cEcc'), d.series.ecc_sbe, '#fbbf24');
    $('drawer').classList.remove('hidden');
  } catch (_) {}
}

/* --- events (one delegated click handler) --- */
document.addEventListener('click', async (e) => {
  // resolve to the nearest actionable element so clicks on an inner <svg> icon still register
  const t = e.target.closest('[data-sim],[data-enact],[data-op],[data-show]') || e.target;
  if (t.dataset.sim) {
    t.disabled = true; setTimeout(() => t.disabled = false, 500);
    // buttons may carry a JSON body (job size, idle count...) and a repeat count (cascades)
    const body = t.dataset.body ? JSON.parse(t.dataset.body) : {};
    const rep = Math.max(1, +t.dataset.repeat || 1);
    let r; for (let i = 0; i < rep; i++) r = await post('/api/sim/' + t.dataset.sim, body);
    const msgs = {
      inject_failure: rep > 1 ? `${rep} failures injected - watch the radar` : (r.gpu_id ? `Failure injected on ${r.gpu_id}` : 'No candidate GPU'),
      inject_idle: `Idle injected on ${(r.gpus||[]).length} GPUs`,
      inject_bottleneck: 'Bottleneck injected - see Cluster Doctor',
      submit_job: `Submitted ${r.job?r.job.id:'job'}${body.gpus?` · ${body.gpus} GPUs`:''}`,
      reset: 'Reset to the demo scenario' };
    toast(msgs[t.dataset.sim] || 'done');
  } else if (t.dataset.enact) {
    const r = await post(`/api/incidents/${t.dataset.enact}/enact`, {});
    toast(r.ok ? (r.message || 'enacted') : 'enact failed');
  } else if (t.dataset.op) {
    await post(`/api/incidents/${t.dataset.id}/${t.dataset.op}`, {});
    toast(t.dataset.op + 'ed');
  } else if (t.dataset.show) {
    openGpu(t.dataset.show);
    const tile = document.querySelector(`.gpu[data-gpu="${t.dataset.show}"]`);
    if (tile) { tile.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
  } else if (t.dataset.gpu || t.closest('.gpu')) {
    const g = t.dataset.gpu || t.closest('.gpu').dataset.gpu;
    if (g) openGpu(g);
  } else if (t.id === 'drawerClose' || t.id === 'drawer') {
    $('drawer').classList.add('hidden');
  } else if (t.closest('.kpi')) {
    // click any headline number -> jump to the section that number comes from
    const vid = t.closest('.kpi').querySelector('.kpi-v')?.id;
    flashTo(KPI_TARGET[vid]);
  }
});

connect();
/* if the socket never delivers a frame, do a one-shot REST poll so the UI isn't blank */
setTimeout(async () => { if (!LAST) { try { render(await (await fetch('/api/state')).json()); } catch (_) {} } }, 2500);
