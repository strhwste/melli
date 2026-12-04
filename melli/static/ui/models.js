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

/* ---------------------------------------------------------------- Empfehlungen */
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
  const download = async (repo, quant, m, server) => {
    const body = { repo, quant, server };
    for (;;) {
      try { await api(`/api/devices/${m.device_id}/download`, { method: 'POST', body }); toast(`Download auf ${m.device} gestartet`); setDls(await api('/api/models/downloads')); break; }
      catch (e) { if (/Trotzdem/.test(e.message) && !body.confirm && confirm(e.message)) { body.confirm = true; continue; } toast(e.message); break; }
    }
  };
  if (!S) return html`<div class="card"><div class="empty">Lade …</div></div>`;
  const last = S.last;
  return html`<div>
    <h2 style="margin-top:0">Deine Hardware</h2>
    <div class="grid">${S.machines.map((m) => html`<div class="card" key=${m.id}>
      <div class="row"><${Icon} name="cpu"/><b class="sp">${m.name}</b><span class=${'pill ' + (m.budget.gb ? 'acc' : 'busy')}>${m.budget.gb ? `${gb(m.budget.gb)} für Modelle` : 'Speicher unbekannt'}</span></div>
      <div class="dim" style="font-size:12px;margin-top:4px">${m.hardware || 'Hardware nicht eingetragen'} · ${m.servers.map((s) => SERVER[s] || s).join(', ')}${m.online ? '' : ' · aus'}</div>
      <div class="dim" style="font-size:12px">${m.budget.source}</div></div>`)}</div>
    ${S.machines.length ? '' : html`<div class="card"><div class="empty">Keine Maschine mit LM Studio oder Ollama im Pool.</div></div>`}

    <div class="row" style="margin:18px 0 8px"><h2 class="sp" style="margin:0">Empfehlungen</h2>
      <button class="btn pri" disabled=${busy} onClick=${() => run(false)}><${Icon} name=${busy ? 'loader-circle' : 'sparkles'} cls=${busy ? 'spin' : ''}/> ${busy ? 'Suche und bewerte …' : last ? 'Neu bewerten' : 'Empfehlungen holen'}</button>
      ${last ? html`<button class="btn ghost" disabled=${busy} title="Liste von Hugging Face neu laden statt aus dem Tagesspeicher" onClick=${() => run(true)}><${Icon} name="refresh-cw"/></button>` : ''}</div>
    <p class="dim" style="margin:0 0 10px;font-size:13px">Melli holt beliebte, aktuelle Modelle von Hugging Face, prüft, auf welche deiner Maschinen sie passen, und lässt ein Modell aus deinem Pool je Einsatz auswählen. Die Auswahl läuft lokal; an Hugging Face geht nur eine allgemeine Suche. Das kann ein paar Minuten dauern.</p>
    ${busy && !last ? html`<div class="card"><div class="empty">Das dauert etwas …</div></div>` : ''}
    ${last ? html`<div class="dim" style="font-size:12px;margin-bottom:8px">${last.source === 'lokal' ? '✓ ' : ''}${last.note} · Stand ${day(last.ts)}</div>
      ${Object.entries(last.uses).map(([u, spec]) => html`<div class="card" key=${u} style="margin-bottom:12px">
        <h3 style="margin:0">${spec.label}</h3><div class="dim" style="font-size:12px;margin-bottom:6px">${spec.hint}</div>
        <div class="log">${(last.by_use[u] || []).map((r) => html`<${Pick} key=${r.repo} r=${r} m=${last.models[r.repo]} need=${spec.ctx} dls=${dls} download=${download}/>`)}
          ${(last.by_use[u] || []).length ? '' : html`<div class="empty">Nichts gefunden, das auf deine Hardware passt.</div>`}</div></div>`)}
      <p class="dim" style="font-size:12px">Kontext und Größe sind Schätzungen (Modell im Format ${'Q4_K_M'} plus Zwischenspeicher für den Kontext), nicht auf deinen Geräten gemessen.</p>` : ''}
    ${dls.length ? html`<h2>Downloads</h2><div class="card"><div class="log">${dls.map((d) => html`<${DlRow} key=${d.id} d=${d}/>`)}</div></div>` : ''}</div>`;
}

function Pick({ r, m, need, dls, download }) {
  if (!m) return '';
  return html`<div class="li" style="align-items:center">
    <div class="sp" style="min-width:220px"><b>${shortModel(m.repo)}</b> <span class="dim mono" style="font-size:11px">${m.repo}</span>
      ${m.installed ? html` <span class="pill ok">schon vorhanden</span>` : ''}
      <div style="font-size:13px">${r.why}</div>
      <div class="dim" style="font-size:12px">${m.params_b} Mrd. Parameter · ${gb(m.size_gb)}${m.size_exact ? '' : ' (geschätzt)'} · ${m.quant} · Stand ${m.updated}${m.vision ? ' · versteht Bilder' : ''}</div></div>
    <div class="row" style="gap:6px;flex-wrap:wrap;justify-content:flex-end">${m.fits.map((f) => {
      const run = dls.find((d) => d.device_id === f.device_id && d.repo === m.repo && d.status === 'downloading');
      return html`<span key=${f.device_id} class="row" style="gap:4px">
        <span class=${'pill ' + (f.ctx >= need ? 'ok' : 'busy')} title="geschätzter Kontext auf dieser Maschine">${f.device} · ~${ctxK(f.ctx)}</span>
        ${f.servers.map((s) => html`<button key=${s} class="btn sm" disabled=${!!run} title=${`Auf ${f.device} mit ${SERVER[s] || s} herunterladen`} aria-label=${`Auf ${f.device} mit ${SERVER[s] || s} herunterladen`} onClick=${() => download(m.repo, m.quant, f, s)}><${Icon} name="download" size=${13}/>${f.servers.length > 1 ? ' ' + (SERVER[s] || s) : ''}</button>`)}</span>`;
    })}</div></div>`;
}

function DlRow({ d }) {
  const pct = d.total ? Math.min(100, Math.round((d.done / d.total) * 100)) : null;
  const label = { downloading: 'lädt', completed: 'fertig', failed: 'fehlgeschlagen', paused: 'pausiert' }[d.status] || d.status;
  return html`<div class="li" style="align-items:center">
    <span class="sp"><b>${shortModel(d.repo)}</b> → ${d.device} <span class="dim">(${SERVER[d.server] || d.server})</span>${d.error ? html`<div class="dim" style="font-size:12px;color:var(--bad)">${d.error}</div>` : ''}</span>
    <span style="min-width:140px">${pct != null && d.status === 'downloading' ? html`<div class="bar"><i style=${`width:${pct}%`}></i></div>` : ''}</span>
    <span class=${'pill ' + (d.status === 'completed' ? 'ok' : d.status === 'failed' ? 'bad' : 'acc')}>${label}${pct != null && d.status === 'downloading' ? ` ${pct} %` : ''}</span></div>`;
}
