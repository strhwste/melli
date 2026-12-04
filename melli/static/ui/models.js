import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, shortModel } from './core.js';
import { OpenRouter } from './openrouter.js';

/* Models page (Issue #6): what runs in the pool, what lies on which disk, what is worth downloading. */
const TABS = [['pool', 'Im Pool'], ['storage', 'Gespeichert'], ['recommend', 'Empfehlungen'], ['openrouter', 'Lokal oder OpenRouter?']];
const gb = (n) => (n == null ? '–' : `${(+n).toLocaleString('de-DE', { maximumFractionDigits: 1 })} GB`);
const ctxK = (n) => (n ? `${Math.round(n / 1024)}k` : '–');
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '');
const SERVER = { lmstudio: 'LM Studio', ollama: 'Ollama' };

export function Models({ models }) {
  const [tab, setTab] = useState(() => { const t = location.hash.split('/')[1]; return TABS.some(([k]) => k === t) ? t : 'pool'; });
  const go = (t) => { setTab(t); history.replaceState(null, '', `#models/${t}`); };
  return html`<div><div class="page-h"><h1>Modelle</h1><span class="sp dim">${models.length} im Pool</span></div>
    <div class="seg" role="tablist" aria-label="Bereich" style="margin-bottom:14px;flex-wrap:wrap">${TABS.map(([k, l]) => html`<button role="tab" aria-selected=${tab === k} key=${k} onClick=${() => go(k)}>${l}</button>`)}</div>
    ${tab === 'pool' ? html`<${PoolList} models=${models}/>` : tab === 'storage' ? html`<${Storage}/>` : tab === 'recommend' ? html`<${Recommend}/>` : html`<${OpenRouter}/>`}</div>`;
}

function PoolList({ models }) {
  return html`<div class="card"><div class="log">${models.map((m) => html`<div class="li" key=${m.model} style="flex-wrap:wrap">
      <div class="sp" style="min-width:200px"><b>${shortModel(m.model)}</b><div class="dim mono" style="font-size:11px">${m.model}</div></div>
      <div>${m.devices.map((d) => html`<span key=${d.device} class=${'pill ' + (d.status !== 'online' ? 'bad' : d.loaded ? 'ok' : '')} style="margin-left:6px"><span class=${'dot ' + (d.status !== 'online' ? 'off' : d.loaded ? 'ok' : '')}></span>${d.device}${d.status !== 'online' ? ' · aus' : d.loaded ? ' · geladen' : ' · verfügbar'}</span>`)}</div></div>`)}
      ${models.length ? '' : html`<div class="empty">Noch keine Modelle. Nimm eine Maschine in den Pool auf.</div>`}</div></div>`;
}

/* ---------------------------------------------------------------- Gespeichert */
function Storage() {
  const [S, setS] = useState(null), [busy, setBusy] = useState(false);
  const load = async () => { setBusy(true); try { setS(await api('/api/models/storage')); } catch (e) { toast(e.message); } setBusy(false); };
  useEffect(() => { load(); }, []);
  if (!S) return html`<div class="card"><div class="empty">${busy ? 'Frage die Maschinen …' : 'Keine Daten.'}</div></div>`;
  return html`<div>
    <div class="row" style="margin-bottom:12px"><span class="sp">Zusammen <b>${gb(S.total_gb)}</b> an Modellen auf ${S.machines.length} Maschinen.</span>
      <button class="btn sm" disabled=${busy} onClick=${load}><${Icon} name="refresh-cw" size=${14}/> Neu abfragen</button></div>
    <div class="grid">${S.machines.map((m) => html`<div class="card" key=${m.id}>
      <div class="row"><${Icon} name="hard-drive"/><b class="sp">${m.name}</b><span class="pill">${gb(m.total_gb)}</span></div>
      <div class="dim" style="font-size:12px;margin:4px 0 8px">${m.hardware || 'Hardware unbekannt'}${m.disk_free_gb != null ? ` · ${gb(m.disk_free_gb)} frei (Bestandsaufnahme ${day(m.inventory_ts)})` : ''}</div>
      ${m.servers.map((s) => html`<div key=${s.server} style="margin-top:6px">
        <div class="dim" style="font-size:12px">${SERVER[s.server] || s.server}${s.live ? '' : s.ts ? ` · aus, Stand ${day(s.ts)}` : ' · aus, noch nie abgefragt'}${s.error ? ` · nicht erreichbar (${s.error})` : ''}</div>
        <div class="log">${[...s.models].sort((a, b) => (b.size_gb || 0) - (a.size_gb || 0)).map((x) => html`<div class="li" key=${x.id}>
          <span class="sp" title=${x.id}>${shortModel(x.id)}${x.loaded ? html` <span class="pill ok">geladen</span>` : ''}</span><span class="mono dim">${gb(x.size_gb)}</span></div>`)}
          ${s.models.length ? '' : html`<div class="empty">keine Modelle bekannt</div>`}</div></div>`)}</div>`)}</div>
    <p class="dim" style="font-size:12px;margin-top:10px">Freier Plattenplatz kommt aus der Bestandsaufnahme auf der Geräteseite (gemessen auf dem Systemlaufwerk).</p></div>`;
}

/* ---------------------------------------------------------------- Empfehlungen: je Rechner */
const VERDICT = { ok: ['ok', 'passt'], zu_gross: ['bad', 'zu groß'], ueberholt: ['busy', 'überholt'], doppelt: ['busy', 'doppelt'], hilfsmodell: ['', 'Hilfsmodell'] };

function Recommend() {
  const [S, setS] = useState(null), [busy, setBusy] = useState(false), [dls, setDls] = useState([]);
  useEffect(() => { api('/api/models/recommend').then(setS).catch((e) => toast(e.message)); }, []);
  useEffect(() => {                                     // follow running downloads
    let stop = false;
    const tick = async () => { try { const d = await api('/api/models/downloads'); if (!stop) setDls(d); } catch {} if (!stop) setTimeout(tick, 3000); };
    tick(); return () => { stop = true; };
  }, []);
  const run = async (refresh) => {
    setBusy(true);
    try { setS(await api('/api/models/recommend', { method: 'POST', body: { refresh } })); } catch (e) { toast(e.message); }
    setBusy(false);
  };
  const download = async (mc, repo, quant, server) => {
    const body = { repo, quant, server };
    for (;;) {
      try { await api(`/api/devices/${mc.id}/download`, { method: 'POST', body }); toast(`Download auf ${mc.name} gestartet`); setDls(await api('/api/models/downloads')); break; }
      catch (e) { if (/Trotzdem/.test(e.message) && !body.confirm && confirm(e.message)) { body.confirm = true; continue; } toast(e.message); break; }
    }
  };
  const remove = async (mc, x) => {
    const body = { model: x.id, server: x.server };
    const ep = (mc.endpoints || {})[x.server];
    if (ep) body.endpoint_id = ep;
    for (;;) {
      try { await api(`/api/devices/${mc.id}/models/delete`, { method: 'POST', body }); toast(`${x.id} gelöscht`); run(false); break; }
      catch (e) { if (/Trotzdem/.test(e.message) && !body.confirm && confirm(e.message)) { body.confirm = true; continue; } toast(e.message); break; }
    }
  };
  if (!S) return html`<div class="card"><div class="empty">Lade …</div></div>`;
  const last = S.last && S.last.machines ? S.last : null;           // older result format (before „je Rechner“) is simply ignored
  const byId = Object.fromEntries((last ? last.machines : []).map((m) => [m.id, m]));
  return html`<div>
    <div class="row" style="margin-bottom:8px"><span class="sp dim" style="font-size:13px">Für jeden Rechner: was sich lohnt, was schon drauf ist und ob es noch passt. Modelle kommen von Hugging Face (nur eine allgemeine Suche geht raus), ausgewählt wird lokal. Dauert ein paar Minuten.</span>
      <button class="btn pri" disabled=${busy} onClick=${() => run(false)}><${Icon} name=${busy ? 'loader-circle' : 'sparkles'} cls=${busy ? 'spin' : ''}/> ${busy ? 'Prüfe …' : last ? 'Neu prüfen' : 'Empfehlungen holen'}</button>
      ${last ? html`<button class="btn ghost" disabled=${busy} title="Liste von Hugging Face neu laden statt aus dem Tagesspeicher" aria-label="Liste neu laden" onClick=${() => run(true)}><${Icon} name="refresh-cw"/></button>` : ''}</div>
    ${last ? html`<div class="dim" style="font-size:12px;margin-bottom:10px">Stand ${day(last.ts)} · Kontext und Größe sind Schätzungen, nicht auf deinen Geräten gemessen.</div>` : ''}
    ${dls.length ? html`<div class="card" style="margin-bottom:12px"><h3 style="margin:0 0 4px">Downloads</h3><div class="log">${dls.map((d) => html`<${DlRow} key=${d.id} d=${d}/>`)}</div></div>` : ''}
    ${S.machines.map((mc) => html`<${MachineCard} key=${mc.id} mc=${mc} r=${byId[mc.id]} last=${last} dls=${dls} busy=${busy} download=${download} remove=${remove}/>`)}
    ${S.machines.length ? '' : html`<div class="card"><div class="empty">Keine Maschine mit LM Studio oder Ollama im Pool.</div></div>`}</div>`;
}

function MachineCard({ mc, r, last, dls, busy, download, remove }) {
  const running = (repo) => dls.find((d) => d.device_id === mc.id && d.repo === repo && d.status === 'downloading');
  return html`<div class="card" style="margin-bottom:14px">
    <div class="row"><${Icon} name="cpu"/><b class="sp">${mc.name}</b><span class=${'pill ' + (mc.budget.gb ? 'acc' : 'busy')}>${mc.budget.gb ? `${gb(mc.budget.gb)} für Modelle` : 'Speicher unbekannt'}</span></div>
    <div class="dim" style="font-size:12px;margin-top:4px">${mc.hardware || 'Hardware nicht eingetragen'} · ${mc.servers.map((s) => SERVER[s] || s).join(', ')}${mc.online ? '' : ' · aus'} · ${mc.budget.source}</div>
    ${!mc.budget.gb ? html`<div class="empty">Trag beim Gerät „Speicher für Modelle“ ein (beim Mac etwa ¾ des Arbeitsspeichers), dann kann Melli hier empfehlen.</div>`
    : !r ? html`<div class="empty">${busy ? 'wird geprüft …' : last ? 'Neu prüfen, um diesen Rechner zu sehen.' : 'Noch nicht geprüft.'}</div>`
    : html`
      <div class="dim" style="font-size:12px;margin:6px 0 2px">${r.source === 'lokal' ? '✓ ' : ''}${r.note}</div>
      ${Object.entries(last.uses).map(([u, spec]) => html`<div key=${u} style="margin-top:10px">
        <div><b>${spec.label}</b> <span class="dim" style="font-size:12px">${spec.hint}</span></div>
        <div class="log">${(r.by_use[u] || []).map((p) => { const m = last.models[p.repo]; if (!m) return ''; const run = running(p.repo); return html`<div class="li" key=${p.repo} style="align-items:center">
          <div class="sp" style="min-width:200px"><b>${shortModel(m.repo)}</b> ${m.decision ? html`<span class="pill acc" title="Eigener Modelltyp für Entscheidungen, nur LM Studio (/v1/systemone)">Decision-Modell</span> ` : ''}${p.installed ? html`<span class="pill ok">schon drauf</span>` : ''}
            <div style="font-size:13px">${p.why}</div>
            <div class="dim" style="font-size:12px">${m.params_b} Mrd. Parameter · ${gb(m.size_gb)}${m.size_exact ? '' : ' (geschätzt)'} · ~${ctxK(p.ctx)} Kontext · Stand ${m.updated}${m.vision ? ' · versteht Bilder' : ''}</div></div>
          <div class="row" style="gap:6px">${p.installed ? '' : mc.servers.filter((s) => !m.decision || s === 'lmstudio').map((s) => html`<button key=${s} class="btn sm" disabled=${!!run || !mc.online} title=${mc.online ? `Mit ${SERVER[s] || s} herunterladen` : 'Rechner ist aus'} onClick=${() => download(mc, m.repo, m.quant, s)}><${Icon} name="download" size=${13}/> ${SERVER[s] || s}</button>`)}</div></div>`; })}
          ${(r.by_use[u] || []).length ? '' : html`<div class="empty">Nichts gefunden, das hier passt.</div>`}</div></div>`)}
      <div style="margin-top:14px"><b>Schon drauf</b> <span class="dim" style="font-size:12px">passt das noch?</span>
        <div class="log">${r.installed.map((x) => { const [cls, label] = VERDICT[x.verdict] || ['', x.verdict]; return html`<div class="li" key=${x.server + x.id} style="align-items:center">
          <span class="sp"><span title=${x.id}>${shortModel(x.id)}</span> <span class="dim" style="font-size:12px">${SERVER[x.server] || x.server} · ${gb(x.size_gb)}${x.uses_30d ? ` · ${x.uses_30d}× in 30 Tagen` : ''}</span>
            ${x.note ? html`<div class="dim" style="font-size:12px">${x.note}</div>` : ''}</span>
          <span class=${'pill ' + cls}>${label}</span>
          ${x.delete ? (x.server === 'ollama' ? html`<button class="btn sm danger" disabled=${!mc.online} title=${mc.online ? 'Von der Platte löschen' : 'Rechner ist aus'} onClick=${() => remove(mc, x)}><${Icon} name="trash-2" size=${13}/> Löschen</button>`
            : html`<span class="dim" style="font-size:12px" title="LM Studio bietet kein Löschen über die Schnittstelle">Löschempfehlung: in LM Studio unter „Meine Modelle“</span>`) : ''}</div>`; })}
          ${r.installed.length ? '' : html`<div class="empty">Keine Modelle bekannt (Rechner war noch nie an, während Melli nachgesehen hat).</div>`}</div></div>
      <div style="margin-top:14px"><b>Sprache (Whisper)</b>
        <div class="li" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:8px 2px">
          <span class="sp">${shortModel(r.speech.recommended.id)} <span class="dim" style="font-size:12px">${gb(r.speech.recommended.size_gb)} · ${r.speech.recommended.why}</span>
            ${r.speech.installed.length ? html`<div class="dim" style="font-size:12px">vorhanden: ${r.speech.installed.map(shortModel).join(', ')}</div>` : ''}</span>
          ${r.speech.has_it ? html`<span class="pill ok">schon drauf</span>`
            : r.speech.has_server ? html`<button class="btn sm" disabled=${!mc.online || !!running(r.speech.recommended.id)} onClick=${() => download(mc, r.speech.recommended.id, '', 'whisper')}><${Icon} name="download" size=${13}/> Whisper</button>`
            : html`<span class="dim" style="font-size:12px">Auf diesem Rechner läuft noch kein Whisper-Server.</span>`}</div>
        ${(r.speech.newer || []).length ? html`<div class="dim" style="font-size:12px">Neuere Sprachmodelle, die der Whisper-Server ${r.speech.from_server ? 'hier' : ''} noch nicht laden kann: ${r.speech.newer.map((n) => `${shortModel(n.id)} (${n.why})`).join(' · ')}. Sie brauchen eine eigene Laufzeit auf dem Rechner.</div>` : ''}</div>`}</div>`;
}

function DlRow({ d }) {
  const pct = d.total ? Math.min(100, Math.round((d.done / d.total) * 100)) : null;
  const label = { downloading: 'lädt', completed: 'fertig', failed: 'fehlgeschlagen', paused: 'pausiert' }[d.status] || d.status;
  return html`<div class="li" style="align-items:center">
    <span class="sp"><b>${shortModel(d.repo)}</b> → ${d.device} <span class="dim">(${SERVER[d.server] || d.server})</span>${d.error ? html`<div class="dim" style="font-size:12px;color:var(--bad)">${d.error}</div>` : ''}</span>
    <span style="min-width:140px">${pct != null && d.status === 'downloading' ? html`<div class="bar"><i style=${`width:${pct}%`}></i></div>` : ''}</span>
    <span class=${'pill ' + (d.status === 'completed' ? 'ok' : d.status === 'failed' ? 'bad' : 'acc')}>${label}${pct != null && d.status === 'downloading' ? ` ${pct} %` : ''}</span></div>`;
}
