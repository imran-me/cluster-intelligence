/* EON - ai-core.js
   Speech bubbles + a little memory. Persistence is local-only here (no backend):
   long-term memory in localStorage, cross-page pose continuity in sessionStorage.
   The specific cluster messages come from cluster-bridge.js; this file just handles
   the gentle ambient filler and the plumbing. */

// Low-key ambient lines - kept vague on purpose. Anything with real numbers
// (a GPU overheating, $ wasted, etc.) is spoken by the bridge, not from here.
const AMBIENT = [
  'Keeping an eye on the cluster.',
  'All quiet for now. 🌊',
  'Utilization looks reasonable.',
  'No fires at the moment.',
  'I\'m watching your GPUs.',
  'Everything nominal.',
  'Want me to scan for idle GPUs?',
  'Standing by.',
];

const MEM_KEY = 'eon-cluster-mem';

export class AiCore {
  constructor(ctx) {
    this.ctx = ctx;
    this.bubble = null;                      // { text, until }
    this._saveTimer = null;
    this.memory = {
      firstSeen: null, visits: 0, affection: 0,
      lastEmotion: 'happy', activities: 0,
    };
    this._lastAmbient = performance.now();
  }

  // -------------------- persistence (all local) --------------------
  async loadState() {
    try {
      const raw = localStorage.getItem(MEM_KEY);
      if (raw) Object.assign(this.memory, JSON.parse(raw) || {});
    } catch { /* first run / storage blocked - defaults are fine */ }
    // pose/position across page nav is per-tab, so it lives in sessionStorage
    try {
      const raw = sessionStorage.getItem('eon-live');
      if (raw) { const live = JSON.parse(raw); return { memory: this.memory, live: live.live, lastSeen: live.lastSeen }; }
    } catch { /* ignore */ }
    return (this.memory.visits || this.memory.firstSeen) ? { memory: this.memory } : null;
  }

  // snapshot so EON picks up where he left off on reload/nav
  collect() {
    const { nav, emotion, activity, character } = this.ctx;
    return {
      memory: this.memory,
      live: {
        emotion: emotion?.current ?? 'happy',
        phase: activity?.phase ?? 'active',
        idleElapsed: activity ? Math.max(0, performance.now() - activity.lastActive) : 0,
        stayHome: !!this.ctx.stayHome,
        pos: { x: nav?.x ?? 0, y: nav?.y ?? 0 },
        charState: character?.state ?? 'idle',
      },
      lastSeen: Date.now(),
      savedAt: new Date().toISOString(),
    };
  }

  saveState(immediate = false) {
    const state = this.collect();
    // continuity is synchronous so it survives a page swap
    try { sessionStorage.setItem('eon-live', JSON.stringify({ live: state.live, lastSeen: state.lastSeen })); } catch {}
    const persistMemory = () => {
      try { localStorage.setItem(MEM_KEY, JSON.stringify(state.memory)); } catch {}
    };
    clearTimeout(this._saveTimer);
    if (immediate) return persistMemory();
    this._saveTimer = setTimeout(persistMemory, 1500);   // debounce the writes
  }

  // -------------------- speech --------------------
  speak(text, ttl = 3200) {
    if (!this.ctx.config.features.speech) return;
    if (this.ctx.stayHome || this.ctx.focus) return;   // stay quiet when parked or in Focus
    this.bubble = { text, until: performance.now() + ttl };
  }

  // toss out a random ambient line now and then (never over a real message)
  maybeAmbient(now = performance.now()) {
    if (now - this._lastAmbient < 90 * 1000) return;   // ~90s min gap
    if (this.bubble && now < this.bubble.until) return;
    if (Math.random() > 0.5) return;                   // and only sometimes
    this._lastAmbient = now;
    const p = this.ctx.personality;
    // half the time a personality line, otherwise a vague cluster nicety
    const msg = (p && Math.random() < 0.5)
      ? p.line('idle')
      : AMBIENT[Math.floor(Math.random() * AMBIENT.length)];
    this.speak(msg);
  }

  // -------------------- memory / affection --------------------
  bumpAffection() {
    this.memory.affection = Math.min(100, (this.memory.affection || 0) + 1);
    this.memory.activities++;
    this.saveState();
  }

  // reserved for a future voice/chat backend; nothing wired yet
  async think() {
    return { ok: false, reply: 'Still learning - but I\'m here. 🌱', emotion: 'curious' };
  }
}
