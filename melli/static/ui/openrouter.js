import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, shortModel } from './core.js';

const RANGES = [['24h', '24 Std'], ['7d', '7 Tage'], ['30d', '30 Tage']];
const nf = new Intl.NumberFormat('de-DE');
const compact = (n) => n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace('.', ',') + ' Mio' : n >= 1e3 ? (n / 1e3).toFixed(n >= 1e4 ? 0 : 1).replace('.', ',') + ' Tsd' : nf.format(n);
const money = (v, cur) => v == null ? '–' : (Math.abs(v) < 10 ? v.toFixed(2) : nf.format(Math.round(v))).replace('.', ',') + ' ' + cur;

/* Local vs. OpenRouter: what the same tokens would have cost there. Unmatched models get a picker with suggestions by size and context. */
export function OpenRouter() {
  const [range, setRange] = useState('30d'), [d, setD] = useState(null), [err, setErr] = useState('');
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
  const less = d.cheaper === 'local', cur = d.currency;
  return html`<div class="card" style="overflow-x:auto">
    <div class="seg" role="tablist" aria-label="Zeitraum" style="margin-bottom:12px">${RANGES.map(([v, l]) => html`<button role="tab" aria-selected=${range === v} key=${v} onClick=${() => setRange(v)}>${l}</button>`)}</div>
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
