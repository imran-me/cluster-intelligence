/* EON cluster bridge - the wire between the avatar and the decision engine.

   What it does:
   - opens its OWN read-only WebSocket to /ws/stream (same feed the dashboard uses),
   - reshapes each snapshot into cluster data EON's backpack + brain-shim can use,
   - nudges the avatar (emote + a line) when something worth reacting to happens
     (a GPU trending to failure, idle waste, a job saved, money reclaimed...).

   It's deliberately isolated: everything is wrapped so that if the API is down or the
   avatar isn't loaded yet, EON just stays quiet. It never sends anything to the server
   and never touches the dashboard's own code. Pure add-on. */
(function () {
  'use strict';

  const state = {
    snap: null,
    data: { gpus: [], nodes: [], incidents: [] },
    records: [],
    alerts: [],
    brainState: { state: 'idle', progress: 0, message: null, pointTo: null },
  };

  // ---- window.EonBrain: what main.js polls and the backpack fetches from ----
  // On the personal site this was a Firestore deadline-scanner. Here it's just a thin
  // view over the live cluster snapshot, so all the avatar plumbing works unchanged.
  window.EonBrain = {
    isOwner: () => true,                    // single-user dashboard, EON's always "in"
    getState: () => state.brainState,
    getAlerts: () => state.alerts,
    getRecords: () => state.records,
    getData: () => state.data,
    ensureData: async () => state.data,
    status: () => ({ learned: state.records.length, alerts: state.alerts.length }),
    createReminder: ({ title } = {}) => { announce('curious', `Noted: ${title}`, 4000, 0); return { ok: true }; },
    snooze: () => true, dismiss: () => true, markSeen: () => true,
    meditate: async () => runMeditation(),
  };

  // ---- tiny helpers to drive the avatar (never throw) ----
  const say = (msg, ttl) => { try { window.EON?.ai?.speak(msg, ttl); } catch {} };
  const emote = (e) => { try { window.EON?.emotion?.react(e, { priority: 3, speak: false }); } catch {} };

  let _lastSpoke = 0;
  function announce(e, msg, ttl = 6000, minGap = 7000) {
    const now = Date.now();
    if (now - _lastSpoke < minGap) return false;   // don't let him chatter
    _lastSpoke = now;
    emote(e); say(msg, ttl);
    return true;
  }

  // walk over to a GPU tile if it happens to be on screen - best effort only
  function walkToGpu(gpuId) {
    try {
      const tile = document.querySelector(`.gpu[data-gpu="${String(gpuId).replace(/["\\]/g, '\\$&')}"]`);
      if (!tile) return;
      const r = tile.getBoundingClientRect();
      if (!r.width || !window.EON?._screenToWorld || !window.EON?.nav) return;
      const w = window.EON._screenToWorld(r.left + r.width / 2, r.top + r.height / 2 - 40);
      window.EON.nav.goTo(w.x, w.y);
    } catch {}
  }

  function line(inc) {
    if (inc.type === 'failure') {
      const pct = /\((\d+)%\)/.exec(inc.title || '');
      return `⚠️ ${inc.target} is trending to failure${pct ? ` (${pct[1]}%)` : ''}. I'd migrate that job now.`;
    }
    if (inc.type === 'idle') return `💤 ${inc.title}. Want me to consolidate and reclaim it?`;
    if (inc.type === 'placement') return `🧭 ${inc.title}.`;
    return inc.title;
  }

  // ---- snapshot -> EON-friendly shapes ----
  function ingest(snap) {
    state.snap = snap;
    const gpus = (snap.gpus || []).map((g) => ({
      gpu_id: g.gpu_id, node: g.node, health: g.health,
      util: g.frame ? g.frame.sm_util : 0,
      temp: g.frame ? g.frame.temp_c : 0,
      risk: g.prediction ? g.prediction.risk : 0,
      lead: g.prediction ? g.prediction.lead_time : 'SAFE',
      idle: !!g.idle,
    }));
    const incidents = (snap.incidents || []).map((i) => ({
      id: i.id, type: i.type, title: i.title, target: i.target,
      why: i.why, lead_time: i.lead_time, urgency: i.score,
    }));
    state.data = { gpus, nodes: snap.nodes || [], incidents };
    state.alerts = incidents;

    const rec = [];
    gpus.forEach((g) => rec.push({ entity: 'gpus', id: g.gpu_id, label: `${g.gpu_id} (${String(g.health).toLowerCase()})`, deadlineAt: null, payload: g }));
    (snap.nodes || []).forEach((n) => rec.push({ entity: 'nodes', id: n.node, label: `${n.node} - ${Math.round((n.util || 0) * 100)}% util`, deadlineAt: null, payload: n }));
    incidents.forEach((i) => rec.push({ entity: 'incidents', id: i.id, label: i.title, deadlineAt: null, payload: i }));
    state.records = rec;
  }

  // ---- decide what, if anything, EON reacts to this tick ----
  const seen = new Set();
  let prev = { prevented: 0, saved: 0 };

  function baseline(snap) {
    const c = snap.counters || {};
    prev = { prevented: c.failures_prevented || 0, saved: c.dollars_saved_today || 0 };
    (snap.incidents || []).forEach((i) => seen.add(i.id));   // don't shout about pre-existing state
  }

  function reactTo(snap) {
    if (window.EON?.hidden) return;
    const c = snap.counters || {};
    if ((c.failures_prevented || 0) > prev.prevented) {
      announce('celebrating', 'Saved that job before the GPU dropped! 🎉');
    } else if ((c.dollars_saved_today || 0) > prev.saved + 1) {
      announce('proud', `Reclaimed about $${Math.round(c.dollars_saved_today)} of idle spend. 💰`);
    } else {
      // otherwise surface the most pressing NEW thing
      const fail = (snap.incidents || []).find((i) => i.type === 'failure' && !seen.has(i.id)
        && ['WATCH', 'SOON', 'IMMINENT'].includes(i.lead_time));
      const idle = (snap.incidents || []).find((i) => i.type === 'idle' && !seen.has(i.id));
      if (fail) {
        seen.add(fail.id);
        walkToGpu(fail.target);
        announce('confused', line(fail));
      } else if (idle) {
        seen.add(idle.id);
        announce('thinking', line(idle));
      }
    }
    prev = { prevented: c.failures_prevented || 0, saved: c.dollars_saved_today || 0 };
  }

  // ---- the "meditate" beat: think for a moment, then share the top insight ----
  // main.js drives the meditation aura/point animation off getState(); we just walk
  // it through meditating -> insight -> idle with a cluster message attached.
  function runMeditation() {
    state.brainState = { state: 'meditating', progress: 0.2, message: null, pointTo: null };
    setTimeout(() => { state.brainState = { state: 'reading-section', progress: 0.6, message: null, pointTo: null }; }, 500);
    setTimeout(() => {
      const top = state.snap && state.snap.incidents && state.snap.incidents[0];
      const msg = top ? line(top) : 'Cluster looks healthy - nothing on fire. 🌊';
      state.brainState = { state: 'insight', progress: 1, message: msg, pointTo: top ? top.target : null };
      setTimeout(() => { state.brainState = { state: 'idle', progress: 0, message: null, pointTo: null }; }, 4000);
    }, 1100);
    return { alerts: state.alerts.length, owner: true };
  }

  // ---- read-only hookup to the dashboard stream ----
  let _init = false;
  function connect() {
    let ws;
    try {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(`${proto}://${location.host}/ws/stream`);
    } catch { setTimeout(connect, 3000); return; }
    ws.onmessage = (e) => {
      let snap; try { snap = JSON.parse(e.data); } catch { return; }
      ingest(snap);
      if (!_init) { _init = true; baseline(snap); return; }
      try { reactTo(snap); } catch {}
    };
    ws.onclose = () => setTimeout(connect, 3000);
    ws.onerror = () => { try { ws.close(); } catch {} };
  }
  connect();
})();
