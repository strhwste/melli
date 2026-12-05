import { render } from 'preact';
import { useState, useEffect, useRef, useCallback } from 'preact/hooks';
import { html, Icon, api, toast, AuthError } from './core.js';
import { Overview, Devices, DeviceDetail, Models, Explain } from './views.js';
import { Stats } from './stats.js';
import { Settings } from './settings.js';

const NAV = [['home', 'Übersicht', 'layout-dashboard'], ['stats', 'Statistik', 'activity'], ['devices', 'Geräte', 'server'], ['models', 'Modelle', 'boxes'], ['settings', 'Einstellungen', 'sliders-horizontal']];

function Login({ onDone }) {
  const [pw, setPw] = useState(''), [err, setErr] = useState(''), [busy, setBusy] = useState(false);
  const go = async (e) => { e.preventDefault(); setBusy(true); setErr(''); try { await api('/api/login', { method: 'POST', body: { password: pw } }); onDone(); } catch (x) { setErr(x instanceof AuthError ? '' : 'Das Passwort stimmt nicht.'); } setBusy(false); };
  return html`<div class="login"><img src="/static/icons/icon-192.png" alt=""/><h1>Melli</h1><div class="dim">Routes your LLM requests to whichever machine is awake.</div>
    <form onSubmit=${go}><input type="password" placeholder="Passwort" autocomplete="current-password" autofocus value=${pw} onInput=${(e) => setPw(e.target.value)} aria-label="Passwort"/>
      <button class="btn pri" style="justify-content:center;padding:11px" disabled=${busy || !pw}>Anmelden</button><div role="alert" style="color:var(--bad);min-height:20px;text-align:center">${err}</div></form></div>`;
}

// Demo traffic: purely client-side, to look at the flow without putting load on any machine.
function useDemo(on, devices, setFlow) {
  useEffect(() => {
    if (!on) return;
    const reqs = {}, names = devices.filter((d) => d.state === 'active' && d.status === 'online').map((d) => d.display_name);
    const targets = names.length ? names : ['Beispiel-PC', 'Beispiel-Mac'];
    const clients = ['OpenCode (Mac)', 'Claude Code', 'Skript'], models = ['qwen3.8-27b', 'gemma-4-26b', 'qwen3.8-flash'];
    let n = 0;
    const emit = () => { const now = Date.now() / 1000, inflight = {}; Object.values(reqs).forEach((r) => { if (r.state === 'running') inflight[r.device] = (inflight[r.device] || 0) + 1; });
      setFlow({ requests: Object.values(reqs).map((r) => ({ ...r, age: now - r.t0 })), inflight, slots: 1 }); };
    const spawn = () => {
      const id = 'demo' + ++n, c = clients[Math.floor(Math.random() * clients.length)], m = models[Math.floor(Math.random() * models.length)], d = targets[Math.floor(Math.random() * targets.length)];
      reqs[id] = { id, client: c, model: m, state: 'routing', t0: Date.now() / 1000, device: null }; emit();
      setTimeout(() => { reqs[id] = { ...reqs[id], state: 'running', device: d, reason: 'Modell geladen' }; emit(); }, 700);
      setTimeout(() => { reqs[id] = { ...reqs[id], state: 'done' }; emit(); }, 2600 + Math.random() * 2500);
      setTimeout(() => { delete reqs[id]; emit(); }, 9000);
    };
    spawn(); const t = setInterval(() => Math.random() < .8 && spawn(), 1500);
    return () => { clearInterval(t); setFlow({ requests: [], inflight: {}, slots: 1 }); };
  }, [on, devices.length]);
}

function App() {
  const [authed, setAuthed] = useState(null);
  const [S, setS] = useState({ devices: [], proposals: [], models: [], client: {}, requests: [], actions: [] });
  const [flow, setFlow] = useState({ requests: [], inflight: {}, slots: 1 });
  const [view, setView] = useState(location.hash.replace('#', '').split('/')[0] || 'home');
  const [detail, setDetail] = useState(null), [explain, setExplain] = useState(false), [pal, setPal] = useState(false), [msg, setMsg] = useState('');
  const [demo, setDemo] = useState(location.hash === '#demo');
  const [ver, setVer] = useState('');
  useEffect(() => { fetch('/api/health').then((r) => r.json()).then((h) => setVer(h.version || '')).catch(() => {}); }, []);
  const sse = useRef(null);

  const reload = useCallback(async () => {
    try {
      const [devices, proposals, models, client, requests, actions] = await Promise.all([api('/api/devices'), api('/api/proposals'), api('/api/models'), api('/api/client-info'), api('/api/requests'), api('/api/actions')]);
      setS({ devices, proposals, models, client, requests, actions }); setAuthed(true);
    } catch (e) { if (e instanceof AuthError) setAuthed(false); }
  }, []);

  useEffect(() => { reload(); const f = () => setAuthed(false); window.addEventListener('melli:login', f);
    const t = (e) => { setMsg(e.detail); setTimeout(() => setMsg(''), 3200); }; window.addEventListener('melli:toast', t);
    return () => { window.removeEventListener('melli:login', f); window.removeEventListener('melli:toast', t); }; }, []);

  // live data: at most ~4 updates per second
  useEffect(() => {
    if (!authed) return;
    api('/api/flow').then(setFlow).catch(() => {});
    const es = new EventSource('/api/events'); sse.current = es; let pend = null, pf = null, lastFlow = null;
    const later = () => { if (pend) return; pend = setTimeout(() => { pend = null; reload(); }, 300); };
    es.addEventListener('flow', (e) => { lastFlow = JSON.parse(e.data); if (!pf) pf = setTimeout(() => { pf = null; if (!demo) setFlow(lastFlow); }, 120); });
    ['devices', 'status', 'proposal', 'request', 'jobs'].forEach((k) => es.addEventListener(k, later));
    return () => es.close();
  }, [authed, demo]);

  useDemo(demo, S.devices, setFlow);

  useEffect(() => { const k = (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPal((p) => !p); } else if (e.key === 'Escape') { setPal(false); setExplain(false); } }; addEventListener('keydown', k); return () => removeEventListener('keydown', k); }, []);
  useEffect(() => { const h = () => { const v = location.hash.replace('#', '').split('/')[0]; if (v && v !== 'demo') setView(v); }; addEventListener('hashchange', h); return () => removeEventListener('hashchange', h); }, []);

  const go = (v) => { setView(v); setDetail(null); history.replaceState(null, '', '#' + v); window.scrollTo({ top: 0 }); };
  const openDevice = (id) => { setDetail(id); setView('devices'); window.scrollTo({ top: 0 }); };
  const logout = async () => { await api('/api/logout', { method: 'POST' }).catch(() => {}); setAuthed(false); };
  const dev = S.devices.find((d) => d.id === detail);

  if (authed === null) return html`<div class="login"><div class="dim">…</div></div>`;
  if (!authed) return html`<${Login} onDone=${reload}/>`;

  const page = detail ? html`<${DeviceDetail} device=${dev} actions=${S.actions} back=${() => setDetail(null)} reload=${reload}/>`
    : view === 'devices' ? html`<${Devices} devices=${S.devices} openDevice=${openDevice} reload=${reload}/>`
    : view === 'stats' ? html`<${Stats} devices=${S.devices} reload=${reload}/>`
    : view === 'models' ? html`<${Models} models=${S.models}/>`
    : view === 'settings' || view === 'more' ? html`<${Settings} client=${S.client} models=${S.models} reload=${reload} demo=${demo} setDemo=${setDemo} logout=${logout} openExplain=${() => setExplain(true)}/>`
    : html`<${Overview} devices=${S.devices} proposals=${S.proposals} flow=${flow} requests=${S.requests} client=${S.client} reload=${reload} openDevice=${openDevice} openExplain=${() => setExplain(true)}/>`;
  const cur = detail ? 'devices' : view;
  const navBtn = ([k, l, i]) => html`<button class="nav" key=${k} aria-current=${cur === k ? 'page' : undefined} onClick=${() => go(k)}><${Icon} name=${i}/>${l}${k === 'home' && S.proposals.length ? html`<span class="badge">${S.proposals.length}</span>` : ''}</button>`;

  const cmds = [...NAV.map(([k, l]) => ({ t: 'Gehe zu ' + l, f: () => go(k) })),
    ...S.devices.filter((d) => d.state === 'active').flatMap((d) => [{ t: `${d.display_name} aufwecken`, f: async () => { try { await api(`/api/devices/${d.id}/wake`, { method: 'POST' }); toast('Weckruf gesendet'); } catch (e) { toast(e.message); } } }, { t: `${d.display_name} öffnen`, f: () => openDevice(d.id) }]),
    { t: 'Netz jetzt prüfen', f: async () => { await api('/api/scan', { method: 'POST' }); reload(); } }, { t: 'Wie entscheidet Melli?', f: () => setExplain(true) }, { t: demo ? 'Demo beenden' : 'Demo-Anfragen zeigen', f: () => setDemo(!demo) }];

  return html`<div class="shell">
    <aside class="side" aria-label="Navigation"><div class="brand"><img src="/static/icons/icon-192.png" alt=""/>Melli${ver ? html`<a class="pill ver" href="#settings/about" onClick=${() => setTimeout(() => location.reload(), 0)} title="Über Melli: Stand und letzte Änderungen">${ver}</a>` : ''}</div>
      ${NAV.filter(([k]) => k !== 'settings').map(navBtn)}
      <span class="sp"></span>${NAV.filter(([k]) => k === 'settings').map(navBtn)}</aside>
    <main>${page}</main>
    <nav class="tabs" aria-label="Navigation">${NAV.map(([k, l, i]) => html`<button key=${k} aria-current=${cur === k ? 'page' : undefined} onClick=${() => go(k)}><${Icon} name=${i} size=${22}/>${l}${k === 'home' && S.proposals.length ? html`<span class="badge">${S.proposals.length}</span>` : ''}</button>`)}</nav>
    ${explain ? html`<${Explain} onClose=${() => setExplain(false)}/>` : ''}
    ${pal ? html`<${Palette} cmds=${cmds} onClose=${() => setPal(false)}/>` : ''}
    ${msg ? html`<div class="toast" role="status">${msg}</div>` : ''}
  </div>`;
}

function Palette({ cmds, onClose }) {
  const [q, setQ] = useState(''), [i, setI] = useState(0), ref = useRef();
  useEffect(() => ref.current && ref.current.focus(), []);
  const list = cmds.filter((c) => c.t.toLowerCase().includes(q.toLowerCase()));
  const key = (e) => { if (e.key === 'ArrowDown') { setI(Math.min(list.length - 1, i + 1)); e.preventDefault(); } else if (e.key === 'ArrowUp') { setI(Math.max(0, i - 1)); e.preventDefault(); } else if (e.key === 'Enter' && list[i]) { onClose(); list[i].f(); } };
  return html`<div class="pal" onClick=${onClose}><div class="box" onClick=${(e) => e.stopPropagation()} role="dialog" aria-label="Befehle"><input ref=${ref} value=${q} onInput=${(e) => { setQ(e.target.value); setI(0); }} onKeyDown=${key} placeholder="Was möchtest du tun? (z. B. „aufwecken")" aria-label="Befehl suchen"/>
    <ul role="listbox">${list.map((c, n) => html`<li key=${c.t} role="option" aria-selected=${n === i} onClick=${() => { onClose(); c.f(); }}><${Icon} name="chevron-right" size=${14} cls="dim"/>${c.t}</li>`)}${list.length ? '' : html`<li class="dim">Nichts gefunden</li>`}</ul></div></div>`;
}

render(html`<${App}/>`, document.getElementById('app'));
if ('serviceWorker' in navigator && window.isSecureContext) navigator.serviceWorker.register('/sw.js').catch(() => {});
