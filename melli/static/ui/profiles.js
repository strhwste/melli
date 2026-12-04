import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy } from './core.js';

/* Access profiles (#5): a key for a child with its own rights. Built from LiteLLM's own features (melli/profiles.py). */

const Section = ({ title, sub, children }) => html`<div class="card sec"><div class="row" style="align-items:flex-start"><div class="sp"><h3>${title}</h3>${sub ? html`<p class="dim" style="margin:2px 0 0">${sub}</p>` : ''}</div></div><div class="secb">${children}</div></div>`;
const errMsg = (e) => toast(e.message || 'Fehler');

/* tools picked per server -> {server: [tool, …]} ; start: read-only tools ticked (or what the key already has) */
function initialTools(opts, have) {
  const out = {};
  for (const sv of opts.servers) out[sv.name] = have ? [...(have[sv.name] || [])] : sv.tools.filter((t) => t.read_only).map((t) => t.name);
  return out;
}

function RightsForm({ opts, start, onSave, onCancel, saveLabel, withName, reloadOpts }) {
  const [name, setName] = useState('');
  const [tools, setTools] = useState(() => initialTools(opts, start?.tools));
  const [guards, setGuards] = useState(() => start ? [...(start.guardrails || [])] : (opts.kid_guard ? [opts.kid_guard_name] : []));
  const [hint, setHint] = useState(start ? !!start.hint : true);
  const [open, setOpen] = useState(null), [busy, setBusy] = useState(false);
  const toggle = (sv, t, on) => setTools({ ...tools, [sv]: on ? [...new Set([...(tools[sv] || []), t])] : (tools[sv] || []).filter((x) => x !== t) });
  const makeGuard = async () => {
    setBusy(true);
    try { await api('/api/guardrails/kinderschutz', { method: 'POST' }); toast('Kinderschutz-Filter angelegt'); await reloadOpts(); setGuards([...new Set([...guards, opts.kid_guard_name])]); } catch (e) { errMsg(e); }
    setBusy(false);
  };
  const save = async () => { setBusy(true); try { await onSave({ alias: name.trim() || 'Kind', tools, guardrails: guards, hint }); } catch (e) { errMsg(e); } setBusy(false); };
  const n = Object.values(tools).reduce((a, l) => a + l.length, 0);
  return html`<div>
    ${withName ? html`<label class="field"><span class="fl">Name</span><input placeholder="z. B. Mia (Tablet)" value=${name} onInput=${(e) => setName(e.target.value)}/></label>` : ''}
    <h4 style="margin:14px 0 4px">Werkzeuge <span class="dim" style="font-weight:normal">(${n} erlaubt)</span></h4>
    <p class="dim" style="margin:0 0 6px;font-size:13px">Vorausgewählt ist, was nur liest (der Server sagt es selbst, oder der Name beginnt mit „get“, „list“, „search“ …). Alles, was schaltet, ändert oder löscht, ist aus, bis du es anhakst. Server, die später dazukommen, sieht dieser Zugang nicht.</p>
    ${opts.servers.length ? opts.servers.map((sv) => html`<div key=${sv.name} style="border-top:1px solid var(--line);padding:6px 0">
      <button class="btn ghost sm" onClick=${() => setOpen(open === sv.name ? null : sv.name)} aria-expanded=${open === sv.name}><${Icon} name=${open === sv.name ? 'chevron-down' : 'chevron-right'} size=${14}/> <b>${sv.name}</b> <span class="dim">${(tools[sv.name] || []).length} von ${sv.tools.length}</span></button>
      ${open === sv.name ? html`<div style="padding:4px 0 4px 22px">${sv.tools.map((t) => html`<label key=${t.name} class="row" style="gap:8px;align-items:flex-start;padding:2px 0"><input type="checkbox" checked=${(tools[sv.name] || []).includes(t.name)} onChange=${(e) => toggle(sv.name, t.name, e.target.checked)}/><span><span class="mono">${t.name}</span>${t.read_only ? html` <span class="pill ok" style="font-size:11px">liest nur</span>` : ''} <span class="dim" style="font-size:12.5px">${t.description}</span></span></label>`)}
        ${!sv.tools.length ? html`<div class="dim">Keine Werkzeuge gelesen (Server aus?).</div>` : ''}</div>` : ''}</div>`) : html`<div class="dim">Noch keine MCP-Server eingetragen (Modelle &amp; Routing → Werkzeuge).</div>`}
    <h4 style="margin:16px 0 4px">Schutz</h4>
    ${opts.kid_guard ? '' : html`<div class="row" style="gap:8px;margin:4px 0 8px"><button class="btn sm" disabled=${busy} onClick=${makeGuard}><${Icon} name="shield" size=${13}/> Kinderschutz-Filter anlegen</button><span class="dim" style="font-size:13px">Wortfilter von LiteLLM, läuft komplett bei dir.</span></div>`}
    ${opts.guardrails.map((g) => html`<label key=${g} class="row" style="gap:8px;align-items:flex-start;padding:3px 0"><input type="checkbox" checked=${guards.includes(g)} onChange=${(e) => setGuards(e.target.checked ? [...guards, g] : guards.filter((x) => x !== g))}/><span><b>${g}</b>${g === opts.kid_guard_name ? html` <span class="dim" style="font-size:13px">prüft Frage und Antwort auf Wörter zu Gewalt, Selbstverletzung, Waffen, Kinderschutz und deutsche Schimpfwörter. Die Listen sind überwiegend englisch, ein Wortfilter versteht keinen Zusammenhang.</span>` : ''}</span></label>`)}
    <label class="row" style="gap:8px;align-items:flex-start;padding:3px 0"><input type="checkbox" checked=${hint} onChange=${(e) => setHint(e.target.checked)}/><span><b>Kindgerechter Hinweis an das Modell</b> <span class="dim" style="font-size:13px">„${opts.hint}“</span></span></label>
    <p class="dim" style="font-size:13px;margin:8px 0 0">Ein Kinder-Zugang bleibt immer im Heimnetz („nur lokal“), auch wenn externe Anbieter eingetragen sind.</p>
    <div class="row" style="margin-top:12px;gap:8px"><button class="btn pri" disabled=${busy} onClick=${save}><${Icon} name="save"/> ${saveLabel}</button>${onCancel ? html`<button class="btn ghost" onClick=${onCancel}>Abbrechen</button>` : ''}</div></div>`;
}

export function KidAccess({ keys, reloadKeys }) {
  const [opts, setOpts] = useState(null), [mode, setMode] = useState(null), [newKey, setNewKey] = useState(null);     // mode: null | 'new' | key id
  const loadOpts = async () => { try { setOpts(await api('/api/profiles/options')); } catch (e) { if (e.message !== 'login') errMsg(e); } };
  useEffect(() => { loadOpts(); }, []);
  const kids = (keys || []).filter((k) => k.profile === 'kind');
  const create = async (b) => { const r = await api('/api/keys', { method: 'POST', body: { ...b, profile: 'kind' } }); setNewKey(r.key); setMode(null); reloadKeys(); toast('Kinder-Zugang angelegt'); };
  const update = (k) => async (b) => { await api('/api/keys/' + encodeURIComponent(k.id) + '/rights', { method: 'PUT', body: b }); setMode(null); reloadKeys(); toast('Rechte gespeichert'); };
  return html`<${Section} title="Zugänge für Kinder" sub="Ein eigener Schlüssel für ein Kind (oder jemanden, der nicht alles darf): nur ausgewählte Werkzeuge, ein Schutzfilter und ein kindgerechter Hinweis an das Modell. Die Oberfläche von Melli bleibt nur für dich.">
    ${kids.map((k) => html`<div key=${k.id} style="border-top:1px solid var(--line);padding:8px 0">
      <div class="row" style="gap:10px;flex-wrap:wrap"><div class="sp"><b>${k.alias}</b> <span class="pill acc">Kind</span>
        <div class="dim" style="font-size:13px">${Object.values(k.tools || {}).reduce((a, l) => a + l.length, 0)} Werkzeuge · ${k.guardrails.length ? 'Schutz: ' + k.guardrails.join(', ') : 'kein Schutzfilter'} · ${k.hint ? 'mit Hinweis' : 'ohne Hinweis'}</div></div>
        <button class="btn sm" onClick=${() => setMode(mode === k.id ? null : k.id)}><${Icon} name="sliders-horizontal" size=${13}/> Rechte</button></div>
      ${mode === k.id && opts ? html`<div style="margin-top:8px"><${RightsForm} opts=${opts} start=${k} onSave=${update(k)} onCancel=${() => setMode(null)} saveLabel="Rechte speichern" reloadOpts=${loadOpts}/></div>` : ''}</div>`)}
    ${newKey ? html`<div class="attn" style="margin:8px 0"><${Icon} name="key-round" size=${20}/><div class="sp"><b>Schlüssel für das Kind, nur jetzt sichtbar</b><div class="mono" style="word-break:break-all">${newKey}</div><div class="dim" style="font-size:13px">Im Programm auf dem Gerät des Kindes eintragen (z. B. eine Chat-App mit OpenAI-kompatibler Adresse).</div></div><button class="btn" onClick=${() => copy(newKey, 'Schlüssel kopiert')}><${Icon} name="copy" size=${14}/> Kopieren</button></div>` : ''}
    ${mode === 'new' && opts ? html`<${RightsForm} opts=${opts} withName onSave=${create} onCancel=${() => setMode(null)} saveLabel="Zugang anlegen" reloadOpts=${loadOpts}/>`
      : html`<div class="row" style="margin-top:10px"><button class="btn pri" disabled=${!opts} onClick=${() => setMode('new')}><${Icon} name="user-plus"/> Zugang für ein Kind anlegen</button></div>`}<//>`;
}
