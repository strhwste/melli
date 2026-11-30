import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, shortModel, fmtTime } from './core.js';

const RANGES = [['1h', '1 Std'], ['24h', '24 Std'], ['7d', '7 Tage'], ['30d', '30 Tage']];
const nf = new Intl.NumberFormat('de-DE');
const compact = (n) => n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace('.', ',') + ' Mio' : n >= 1e3 ? (n / 1e3).toFixed(n >= 1e4 ? 0 : 1).replace('.', ',') + ' Tsd' : nf.format(n);
const money = (v, cur) => v == null ? '–' : (Math.abs(v) < 10 ? v.toFixed(2) : nf.format(Math.round(v))).replace('.', ',') + ' ' + cur;
const dur = (ms) => ms == null ? '–' : ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(ms < 10000 ? 1 : 0).replace('.', ',') + ' s';
const hms = (s) => s < 60 ? s + ' s' : s < 3600 ? Math.round(s / 60) + ' min' : (s / 3600).toFixed(1).replace('.', ',') + ' Std';

function Kpi({ icon, label, value, sub, tone }) {
  return html`<div class="card kpi"><div class="row dim" style="gap:6px;font-size:12px"><${Icon} name=${icon} size=${14}/>${label}</div><b class=${'big ' + (tone || '')}>${value}</b><div class="dim" style="font-size:12px;min-height:18px">${sub || ''}</div></div>`;
}

// stacked bars over time: tokens in (muted) + tokens out (accent); hover title shows exact numbers
function Series({ series, range }) {
  const max = Math.max(1, ...series.map((s) => s.tin + s.tout));
  const fmt = (t) => new Date(t * 1000).toLocaleString('de-DE', range === '7d' || range === '30d' ? { day: '2-digit', month: '2-digit' } : { hour: '2-digit', minute: '2-digit' });
  return html`<div class="series" role="img" aria-label="Tokens über die Zeit">
    ${series.map((s, i) => html`<div class="bar-col" key=${i} title=${`${fmt(s.t)} · ${s.calls} ${s.calls === 1 ? 'Anfrage' : 'Anfragen'} · ${nf.format(s.tin)} rein · ${nf.format(s.tout)} raus`}>
      <div class="stk"><i class="o" style=${'height:' + (100 * s.tout / max) + '%'}></i><i class="n" style=${'height:' + (100 * s.tin / max) + '%'}></i></div></div>`)}
  </div><div class="row dim" style="justify-content:space-between;font-size:11px;font-family:var(--mono);margin-top:6px"><span>${fmt(series[0].t)}</span><span>jetzt</span></div>`;
}

const PALETTE = ['#8B9DFF', '#3DDC97', '#F5B946', '#B48CFF', '#F2555A', '#6b6b74'];
function SeriesClients({ sc, series, range }) {
  const tot = sc.buckets.map((b) => b.reduce((a, x) => a + x, 0)), max = Math.max(1, ...tot);
  const fmt = (t) => new Date(t * 1000).toLocaleString('de-DE', range === '7d' || range === '30d' ? { day: '2-digit', month: '2-digit' } : { hour: '2-digit', minute: '2-digit' });
  return html`<div><div class="series" role="img" aria-label="Tokens nach Absender">${sc.buckets.map((b, i) => html`<div class="bar-col" key=${i} title=${`${fmt(series[i].t)} · ` + b.map((v, j) => v ? `${sc.names[j]}: ${nf.format(v)}` : '').filter(Boolean).join(' · ')}>
      <div class="stk" style="justify-content:flex-start">${b.map((v, j) => html`<i key=${j} style=${`height:${100 * v / max}%;background:${PALETTE[j % PALETTE.length]};min-height:${v ? 2 : 0}px`}></i>`)}</div></div>`)}</div>
    <div class="row dim" style="gap:14px;font-size:12px;margin-top:12px">${sc.names.map((n, j) => html`<span key=${n}><i class="lg" style=${'background:' + PALETTE[j % PALETTE.length]}></i>${n}</span>`)}</div></div>`;
}

function Bars({ rows, label, value, fmt = nf.format, color }) {
  const max = Math.max(1, ...rows.map(value));
  return html`<div class="hbars">${rows.map((r, i) => html`<div class="hb" key=${i}><div class="hl" title=${label(r)}>${label(r)}</div><div class="hbar"><i style=${`width:${100 * value(r) / max}%;${color ? 'background:' + color(r) : ''}`}></i></div><div class="hv mono">${fmt(value(r))}</div></div>`)}</div>`;
}

/* The stored "why" is one string: device choice, then " · Auswahl: " and the per-model verdicts separated by " | ". Show it as short lines. */
const whyLines = (w) => { const [head, rest] = String(w).split(' · Auswahl: '); return html`<div>${head}</div>${rest ? html`<ul style="margin:6px 0 0;padding-left:18px">${rest.split(' | ').map((x) => html`<li key=${x}>${x}</li>`)}</ul>` : ''}`; };

/* Local vs. OpenRouter: what the same tokens would have cost there. Unmatched models get a picker with suggestions by size and context. */
function OpenRouter({ range, cur }) {
  const [d, setD] = useState(null), [err, setErr] = useState('');
  const load = async () => { try { setD(await api('/api/openrouter?range=' + range)); setErr(''); } catch (e) { setErr(e.message || 'nicht erreichbar'); } };
  useEffect(() => { setD(null); load(); }, [range]);
  if (err) return html`<div class="card dim">OpenRouter-Preise nicht abrufbar: ${err}</div>`;
  if (!d) return html`<div class="card dim">Lade OpenRouter-Preise …</div>`;
  const pick = async (model, id) => {
    const map = Object.fromEntries(d.models.filter((m) => m.match === 'manual' && m.model !== model).map((m) => [m.model, m.openrouter_id]));
    if (id) map[model] = id;
    try { await api('/api/settings', { method: 'PUT', body: { openrouter_map: map } }); await load(); } catch (e) { toast(e.message); }
  };
  const info = Object.fromEntries(d.catalog.map((c) => [c.id, c]));
  const p = (v) => v == null ? '–' : v.toFixed(v < 1 ? 3 : 2).replace('.', ',');
  const gb = (v) => v == null ? '–' : (v < 1 ? v.toFixed(2) : v % 1 ? v.toFixed(1) : v).toString().replace('.', ',') + ' B';
  const less = d.cheaper === 'local';
  return html`<div class="card" style="overflow-x:auto">
    <div class="row" style="gap:24px;flex-wrap:wrap;margin-bottom:12px">
      <div><div class="dim" style="font-size:12px">Bei OpenRouter</div><b class="big">${money(d.openrouter_cost, cur)}</b></div>
      <div><div class="dim" style="font-size:12px">Lokal (nur Strom)</div><b class="big">${money(d.local_energy_cost, cur)}</b></div>
      <div><div class="dim" style="font-size:12px">Günstiger</div><b class=${'big ' + (less ? 'ok' : '')}>${less ? 'lokal' : 'OpenRouter'}</b></div></div>
    ${d.unmatched ? html`<div class="attn busy" style="margin-bottom:12px"><${Icon} name="triangle-alert" size=${18}/><div class="sp dim">${d.unmatched} Modell${d.unmatched === 1 ? '' : 'e'} ohne Vergleich – unten eins aus den Vorschlägen wählen, sonst fehlt es in der Summe.</div></div>` : ''}
    ${d.energy_complete ? '' : html`<div class="dim" style="font-size:12px;margin-bottom:8px">Strom ist unvollständig (bei manchen Geräten fehlt die Hardware), lokal wirkt dadurch zu günstig.</div>`}
    <table class="tbl"><thead><tr><th>Lokales Modell</th><th class="r">Größe</th><th class="r">Kontext</th><th>Vergleichsmodell bei OpenRouter</th><th class="r">$/Mio rein / raus</th><th class="r">Kosten</th></tr></thead><tbody>
      ${d.models.map((m) => html`<tr key=${m.model}><td><b>${shortModel(m.model)}</b><div class="dim mono" style="font-size:11px">${compact(m.tin)} rein · ${compact(m.tout)} raus</div></td>
        <td class="r mono">${gb(m.params_b)}</td><td class="r mono">${m.ctx ? compact(m.ctx) : '–'}</td>
        <td><select value=${m.openrouter_id || ''} onChange=${(e) => pick(m.model, e.target.value)} aria-label=${'Vergleichsmodell für ' + m.model} style="max-width:260px">
          <option value="">${m.match === 'none' ? '– kein Vergleich –' : 'automatisch'}</option>
          ${m.suggestions.length ? html`<optgroup label="Vorschläge nach Größe und Kontext">${m.suggestions.map((id) => html`<option key=${id} value=${id}>${id} (${gb(info[id]?.params)}, ${compact(info[id]?.ctx || 0)})</option>`)}</optgroup>` : ''}
          <optgroup label="Alle Modelle">${d.catalog.map((c) => html`<option key=${c.id} value=${c.id}>${c.id}</option>`)}</optgroup></select>
          ${m.match === 'auto' ? html`<span class="pill" style="margin-left:6px">erkannt</span>` : m.match === 'manual' ? html`<span class="pill acc" style="margin-left:6px">gewählt</span>` : ''}</td>
        <td class="r mono">${m.openrouter_id ? p(m.in_per_m) + ' / ' + p(m.out_per_m) : '–'}</td><td class="r mono">${money(m.cost, cur)}</td></tr>`)}
      ${d.models.length ? '' : html`<tr><td colspan="6" class="empty">Keine lokalen Anfragen in diesem Zeitraum.</td></tr>`}</tbody></table>
    <div class="dim" style="font-size:12px;margin-top:10px">Preise live aus dem öffentlichen OpenRouter-Katalog (USD, Umrechnung über die Einstellung usd_rate). Vorschläge: nächstgelegene Parameterzahl, danach Kontextlänge; ist die Größe nicht im Namen, wird sie aus der Dateigröße geschätzt. Hardware und Wartung sind in „lokal“ nicht enthalten.</div></div>`;
}

export function Stats({ devices, reload }) {
  const [range, setRange] = useState('24h'), [st, setSt] = useState(null), [calls, setCalls] = useState([]), [filter, setFilter] = useState({ client: '', model: '', device: '' }), [open, setOpen] = useState(null);
  const load = async () => {
    try {
      const q = new URLSearchParams({ limit: 60, ...Object.fromEntries(Object.entries(filter).filter(([, v]) => v)) });
      const [s, c] = await Promise.all([api('/api/stats?range=' + range), api('/api/calls?' + q)]); setSt(s); setCalls(c);
    } catch (e) { /* login handled globally */ }
  };
  useEffect(() => { load(); const t = setInterval(load, 8000); return () => clearInterval(t); }, [range, filter.client, filter.model, filter.device]);
  if (!st) return html`<div class="dim">Lade …</div>`;
  const k = st.kpi, cur = st.currency, empty = !k.calls;
  const missingHw = st.devices.filter((d) => d.kwh == null);

  return html`<div>
    <div class="page-h"><h1>Statistik</h1><span class="sp"></span>
      <div class="seg" role="tablist" aria-label="Zeitraum">${RANGES.map(([v, l]) => html`<button role="tab" aria-selected=${range === v} key=${v} onClick=${() => setRange(v)}>${l}</button>`)}</div></div>

    ${st.clamped ? html`<div class="attn busy" style="margin-bottom:14px"><${Icon} name="info" size=${18}/><div class="sp dim">Melli zeichnet erst seit <b style="color:var(--text)">${new Date(st.observed_since * 1000).toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}</b> auf. Die Zahlen gelten für diesen Zeitraum, für ${range === '30d' ? '30 Tage' : range === '7d' ? '7 Tage' : 'den gewählten Zeitraum'} gibt es noch nicht genug Daten.</div></div>` : ''}
    ${empty ? html`<div class="card empty" style="padding:28px;text-align:center"><${Icon} name="activity" size=${28} cls="dim"/><div style="margin-top:8px"><b>Noch keine Anfragen in diesem Zeitraum.</b></div><div class="dim">Sobald ein Tool Melli nutzt, erscheinen hier Tokens, Geschwindigkeit, Kontext und Kosten.</div></div>` : ''}

    <div class="grid kpis">
      <${Kpi} icon="send" label="Anfragen" value=${nf.format(k.calls)} sub=${k.calls ? `${Math.round(100 * k.ok / k.calls)} % erfolgreich` : ''}/>
      <${Kpi} icon="download" label="Tokens rein / raus" value=${html`<span>${compact(k.tin)}</span> <span class="dim">/</span> <span>${compact(k.tout)}</span>`} sub=${k.calls ? `Ø ${nf.format(Math.round(k.tin / Math.max(1, k.ok)))} rein pro Anfrage` : ''}/>
      <${Kpi} icon="gauge" label="Tempo" value=${k.tps ? k.tps.toString().replace('.', ',') + ' tok/s' : '–'} sub=${k.latency_ms ? 'Median, Antwort in ' + dur(k.latency_ms) : ''}/>
      <${Kpi} icon="scale" label=${`Gespart gegenüber ${st.ref_price.name.split('(')[0].trim()}`} tone="ok" value=${money(k.net_saved, cur)} sub=${`${money(k.saved_ref, cur)} API-Preis − ${money(k.energy_cost, cur)} Strom`}/>
      <${Kpi} icon="zap" label="Strom (geschätzt)" value=${k.energy_kwh ? k.energy_kwh.toString().replace('.', ',') + ' kWh' : '–'} sub=${k.energy_complete ? `${money(k.energy_cost, cur)} bei ${st.kwh_price.toString().replace('.', ',')} ${cur}/kWh` : 'unvollständig: Hardware fehlt bei manchen Geräten'}/>
    </div>

    <h2>Verlauf</h2>
    <div class="card"><${Series} series=${st.series} range=${range}/>
      <div class="row dim" style="gap:16px;font-size:12px;margin-top:10px"><span><i class="lg" style="background:var(--line2)"></i> Tokens rein</span><span><i class="lg" style="background:var(--accent)"></i> Tokens raus</span></div></div>

    ${st.series_clients && st.series_clients.names.length > 1 ? html`<h2>Verlauf nach Absender</h2><div class="card"><${SeriesClients} sc=${st.series_clients} series=${st.series} range=${range}/></div>` : ''}

    <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(340px,1fr));margin-top:0">
      <div><h2>Wer fragt</h2><div class="card">
        ${st.clients.length ? st.clients.map((c) => html`<div class="crow" key=${c.name + c.app} style="flex-direction:column;align-items:stretch;gap:8px">
          <div class="row" style="gap:10px;flex-wrap:nowrap"><div class="sp" style="min-width:0"><div style="font-weight:600;overflow:hidden;text-overflow:ellipsis">${c.name} ${c.app !== 'Unbekannt' ? html`<span class="pill acc" style="margin-left:6px">${c.app}</span>` : ''}</div>
            <div class="dim mono" style="font-size:12px;overflow-wrap:anywhere">${(c.ips || []).join(' · ') || 'unbekannt'} · ${c.calls} ${c.calls === 1 ? 'Anfrage' : 'Anfragen'}</div></div>
            <div class="mono" style="text-align:right;font-size:12px;flex:none"><div>${compact(c.tin)} rein</div><div class="dim">${compact(c.tout)} raus</div></div></div>
          <div class="share" title=${`${c.pct_calls} % der Anfragen · ${c.pct_tokens} % der Tokens`}><div class="bar"><i style=${'width:' + Math.max(2, c.pct_tokens) + '%'}></i></div><span class="mono dim">${Math.round(c.pct_tokens)} % der Tokens</span></div></div>`) : html`<div class="empty">Keine Anfragen.</div>`}
        <div class="dim" style="font-size:12px;margin-top:10px">Namen vergibst du unter Einstellungen → Zugang. Mit dem Header <span class="mono">X-Melli-Client: mein-tool</span> kann jedes Tool seinen Namen selbst mitschicken.</div></div></div>

      <div><h2>Warum diese Maschine?</h2><div class="card">
        ${st.reasons.length ? html`<${Bars} rows=${st.reasons} label=${(r) => r.reason} value=${(r) => r.n} fmt=${(n) => n + '×'}/>` : html`<div class="empty">Keine Anfragen.</div>`}
        <div class="dim" style="font-size:12px;margin-top:10px">„Modell geladen" heißt: die Maschine hatte das Modell schon im Speicher, Antwort ohne Wartezeit. „Klassifikator" zeigt, was <span class="mono">auto</span> aus der Anfrage gemacht hat.</div></div></div>
    </div>

    <h2>Geschwindigkeit je Modell und Gerät</h2>
    <div class="only-mobile">${st.models.map((m) => html`<div class="mcard" key=${m.model + m.device}><div class="mh"><span class="mt">${shortModel(m.model)}</span><span class="mono dim">${m.n}×</span></div>
      <div class="dim" style="font-size:14px">${m.device}${m.hardware ? html` <span class="pill">${m.hardware}</span>` : ''}</div>
      <div class="mm"><div><b>${m.tps ? m.tps.toString().replace('.', ',') : '–'}</b><span>Tokens/s</span></div><div><b>${dur(m.latency_ms)}</b><span>Antwortzeit</span></div><div><b>${dur(m.ttft_ms)}</b><span>bis 1. Token</span></div><div><b>${nf.format(m.ctx_avg)}</b><span>Ø Kontext</span></div><div><b>${nf.format(m.ctx_max)}</b><span>max. Kontext</span></div><div><b>${m.loaded_pct} %</b><span>schon geladen</span></div></div></div>`)}
      ${st.models.length ? '' : html`<div class="card empty">Keine Daten.</div>`}</div>
    <div class="card only-desktop" style="overflow-x:auto"><table class="tbl"><thead><tr><th>Modell</th><th>Gerät</th><th class="r">Anfragen</th><th class="r">Tempo</th><th class="r">Antwortzeit</th><th class="r">bis 1. Token</th><th class="r">Ø Kontext</th><th class="r">max. Kontext</th><th class="r">schon geladen</th></tr></thead><tbody>
      ${st.models.map((m) => html`<tr key=${m.model + m.device}><td><b>${shortModel(m.model)}</b></td><td>${m.device}${m.hardware ? html` <span class="pill">${m.hardware}</span>` : ''}</td><td class="r mono">${m.n}</td>
        <td class="r mono">${m.tps ? m.tps.toString().replace('.', ',') + ' tok/s' : '–'}</td><td class="r mono">${dur(m.latency_ms)}</td><td class="r mono">${dur(m.ttft_ms)}</td><td class="r mono">${nf.format(m.ctx_avg)}</td><td class="r mono">${nf.format(m.ctx_max)}</td><td class="r mono">${m.loaded_pct} %</td></tr>`)}
      ${st.models.length ? '' : html`<tr><td colspan="9" class="empty">Keine Daten.</td></tr>`}</tbody></table>
      <div class="dim" style="font-size:12px;margin-top:10px">Tempo = erzeugte Tokens pro Sekunde nach dem ersten Token (Median). Kontext = Tokens der Anfrage plus Antwort. Bei kurzen Antworten (unter 150 ms) fehlt das Tempo.</div></div>

    <h2>Lokal oder OpenRouter?</h2>
    <${OpenRouter} range=${range} cur=${cur}/>

    <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(340px,1fr));margin-top:0">
      <div><h2>Kontextgrößen</h2><div class="card"><${Bars} rows=${st.ctx} label=${(r) => r.label} value=${(r) => r.n} fmt=${(n) => n + '×'}/></div></div>
      <div><h2>Strom je Gerät (geschätzt)</h2><div class="card">
        ${st.devices.map((d) => html`<div class="crow" key=${d.device}><div class="sp"><b>${d.device}</b> ${d.hardware ? html`<span class="pill">${d.hardware}</span>` : html`<span class="pill busy">Hardware fehlt</span>`}
          <div class="dim mono" style="font-size:12px">arbeitet ${hms(d.active_s)} · Leerlauf ${hms(d.idle_s)}${d.idle_w != null ? ` · ${d.idle_w}/${d.load_w} W` : ''}</div>
          ${d.online_s ? html`<div class="stackbar" title="arbeitet gegen Leerlauf"><i style=${'width:' + (100 * d.active_s / d.online_s) + '%'}></i></div>` : ''}</div>
          <div class="mono" style="text-align:right;font-size:12px"><div>${d.kwh == null ? '–' : d.kwh.toString().replace('.', ',') + ' kWh'}</div><div class="dim">${money(d.cost, cur)}</div></div></div>`)}
        ${missingHw.length ? html`<div class="attn busy" style="margin:12px 0 0"><${Icon} name="triangle-alert" size=${18}/><div class="sp dim">Für ${missingHw.map((d) => d.device).join(', ')} ist keine Hardware gewählt. Sie fließen nicht in die Stromrechnung ein. Unter Geräte → Details einstellen.</div></div>` : ''}
        <div class="dim" style="font-size:12px;margin-top:10px">Schätzung aus typischen Leerlauf- und Lastwerten der Hardware, nicht gemessen. Mit einer Home-Assistant-Steckdose ließe sich das später messen.</div></div></div>
    </div>

    <h2>Letzte Anfragen</h2>
    <div class="row" style="margin-bottom:10px">
      <select value=${filter.client} onChange=${(e) => setFilter({ ...filter, client: e.target.value })} aria-label="Client filtern"><option value="">alle Clients</option>${st.clients.map((c) => html`<option value=${c.ip} key=${c.ip}>${c.name || c.ip}</option>`)}</select>
      <select value=${filter.device} onChange=${(e) => setFilter({ ...filter, device: e.target.value })} aria-label="Gerät filtern"><option value="">alle Geräte</option>${st.devices.map((d) => html`<option key=${d.device}>${d.device}</option>`)}</select>
      <select value=${filter.model} onChange=${(e) => setFilter({ ...filter, model: e.target.value })} aria-label="Modell filtern"><option value="">alle Modelle</option>${[...new Set(st.models.map((m) => m.model))].map((m) => html`<option key=${m} value=${m}>${shortModel(m)}</option>`)}</select></div>
    <div class="only-mobile">${calls.map((r) => html`<button class=${'mcard' + (r.ok ? '' : ' fail')} key=${r.id} onClick=${() => setOpen(open === r.id ? null : r.id)} style=${r.ok ? '' : 'border-left:3px solid var(--bad)'}>
      <div class="mh"><span class="mt">${r.client}</span><span class="mono dim" style="font-size:13px">${fmtTime(r.ts)}</span></div>
      <div style="margin-top:4px"><span class="mono">${shortModel(r.model_served)}</span> <${Icon} name="arrow-right" size=${13} cls="dim"/> <b>${r.device || '–'}</b></div>
      <div class="mm"><div><b>${nf.format(r.prompt_tokens)}</b><span>rein</span></div><div><b>${nf.format(r.completion_tokens)}</b><span>raus</span></div><div><b>${r.tps ? r.tps.toString().replace('.', ',') : '–'}</b><span>Tokens/s</span></div><div><b>${dur(r.duration_ms)}</b><span>Dauer</span></div></div>
      <div class="dim" style="font-size:13px;margin-top:8px">${r.ok ? r.reason : 'Fehler: ' + (r.error || '').slice(0, 90)}</div>
      ${open === r.id ? html`<div class="dim" style="font-size:13px;margin-top:10px;border-top:1px solid var(--line);padding-top:10px">${r.client_ip || '–'} · ${r.client_app}${r.why ? html`<br/>${r.why}` : ''}<br/>Kontext ${nf.format(r.prompt_tokens + r.completion_tokens)}${r.ctx_loaded ? ' von ' + nf.format(r.ctx_loaded) : ''}${r.ttft_ms ? ' · bis 1. Token ' + dur(r.ttft_ms) : ''}</div>` : ''}</button>`)}
      ${calls.length ? '' : html`<div class="card empty">Keine Anfragen.</div>`}</div>
    <div class="card only-desktop" style="overflow-x:auto;padding:0"><table class="tbl"><thead><tr><th>Zeit</th><th>Wer</th><th>Modell → Gerät</th><th class="r">rein</th><th class="r">raus</th><th class="r">Tempo</th><th class="r">Dauer</th><th>Warum</th></tr></thead><tbody>
      ${calls.map((r) => html`<tr key=${r.id} onClick=${() => setOpen(open === r.id ? null : r.id)} style="cursor:pointer" class=${r.ok ? '' : 'fail'}>
        <td class="mono dim">${fmtTime(r.ts)}</td><td>${r.client}</td><td><span class="mono">${shortModel(r.model_served)}</span> <${Icon} name="arrow-right" size=${12} cls="dim"/> <b>${r.device || '–'}</b>${r.hardware ? html` <span class="pill">${r.hardware}</span>` : ''}</td>
        <td class="r mono">${nf.format(r.prompt_tokens)}</td><td class="r mono">${nf.format(r.completion_tokens)}</td><td class="r mono">${r.tps ? r.tps.toString().replace('.', ',') : '–'}</td><td class="r mono">${dur(r.duration_ms)}</td>
        <td class="dim">${r.ok ? r.reason : html`<span style="color:var(--bad)">Fehler</span>`}</td></tr>
        ${open === r.id ? html`<tr key=${r.id + 'd'}><td colspan="8" class="detail"><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px 24px">
          <div><span class="dim">Client-IP</span><div class="mono">${r.client_ip || '–'}</div></div><div><span class="dim">App</span><div>${r.client_app}${r.client_tag ? ' (Header)' : ''}</div></div><div><span class="dim">Schlüssel</span><div class="mono">${r.key_alias || '–'}</div></div>
          <div><span class="dim">angefragtes Modell</span><div class="mono">${r.model_req}</div></div><div><span class="dim">bis 1. Token</span><div class="mono">${dur(r.ttft_ms)}</div></div><div><span class="dim">Kontext (geladen)</span><div class="mono">${r.ctx_loaded ? nf.format(r.ctx_loaded) : '–'}</div></div>
          <div><span class="dim">Kontext genutzt</span><div class="mono">${nf.format(r.prompt_tokens + r.completion_tokens)}${r.ctx_loaded ? ` (${Math.round(100 * (r.prompt_tokens + r.completion_tokens) / r.ctx_loaded)} %)` : ''}</div></div><div><span class="dim">Streaming / Tools</span><div>${r.stream ? 'ja' : 'nein'} / ${r.tools ? 'ja' : 'nein'}</div></div>
          ${r.error ? html`<div style="grid-column:1/-1"><span class="dim">Fehler</span><div class="mono" style="color:var(--bad)">${r.error}</div></div>` : ''}<div style="grid-column:1/-1"><span class="dim">Begründung</span><div>${r.reason || '–'}</div></div>${r.why ? html`<div style="grid-column:1/-1"><span class="dim">Wer stand zur Wahl</span><div>${whyLines(r.why)}</div></div>` : ''}</div></td></tr>` : ''}`)}
      ${calls.length ? '' : html`<tr><td colspan="8" class="empty">Keine Anfragen.</td></tr>`}</tbody></table></div>
  </div>`;
}
