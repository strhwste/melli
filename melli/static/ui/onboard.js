import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, shortModel } from './core.js';
import { ShareGuide } from './access.js';

/* Issue #14: devices on the network that could compute but have no server yet, and a setup assistant for them.
   Melli only guesses the kind of device from its name, so every step lets you correct it. Only free, open-source servers. */

export const KINDS = [['android', 'Android-Handy oder -Tablet', 'smartphone'], ['iphone', 'iPhone', 'smartphone'], ['ipad', 'iPad', 'smartphone'],
  ['mac', 'Mac', 'laptop'], ['pc', 'Windows-PC', 'monitor'], ['pi', 'Linux oder Raspberry Pi', 'cpu']];
const ICON = { android: 'smartphone', iphone: 'smartphone', ipad: 'smartphone', phone: 'smartphone', mac: 'laptop', pc: 'monitor', pi: 'cpu', computer: 'server', tv: 'monitor', console: 'gamepad-2', router: 'wifi', unklar: 'circle-help' };
const PHONE = ['android', 'iphone', 'ipad', 'phone'];
const TONE = { gut: 'ok', geht: 'busy', nein: 'bad', unklar: '' };

export function useCandidates() {
  const [c, setC] = useState(null);
  const load = () => api('/api/hardware/candidates').then(setC).catch(() => setC({ items: [], worth: 0 }));
  useEffect(() => { load(); }, []);
  return [c, load];
}

/* The list on the Geräte page: worth a look first, the rest collapsed. */
export function Candidates({ c, load, onSetup }) {
  const [more, setMore] = useState(false);
  if (!c) return '';
  const show = c.items.filter((i) => i.group === 'show'), rest = c.items.filter((i) => i.group !== 'show');
  const ignore = async (i) => { try { await api('/api/hardware/ignore', { method: 'POST', body: { ids: i.ids } }); toast(`${i.name} wird nicht mehr vorgeschlagen`); load(); } catch (e) { toast(e.message); } };
  const row = (i) => html`<div class="cand" key=${i.id}>
    <span class="cand-ic"><${Icon} name=${ICON[i.kind] || 'server'} size=${20}/></span>
    <div class="sp" style="min-width:0"><b>${i.name}</b><div class="dim" style="font-size:13px">${i.label}${i.present ? '' : ' · gerade nicht im Netz'}${i.tailscale ? ' · Tailscale' : ''}</div></div>
    ${i.group === 'show' ? html`<button class="btn sm pri" onClick=${() => onSetup(i)}>Einrichten</button>` : i.group === 'unklar' ? html`<button class="btn sm" onClick=${() => onSetup(i)}>Einrichten</button>` : ''}
    <button class="btn sm ghost" onClick=${() => ignore(i)} title="Nicht mehr vorschlagen">Ignorieren</button></div>`;
  return html`<div style="margin-top:28px">
    <div class="row" style="align-items:baseline"><h2 class="sp" style="margin:0 0 12px">Gefunden, noch nicht eingerichtet</h2></div>
    <div class="card">${show.length ? show.map(row) : html`<div class="dim">Gerade kein Gerät, das sich lohnen könnte. Melli sucht weiter.</div>`}
      ${rest.length ? html`<button class="btn sm ghost" style="margin-top:10px" onClick=${() => setMore(!more)}><${Icon} name=${more ? 'chevron-down' : 'chevron-right'} size=${14}/> ${rest.length} weitere: Fernseher, Router, Unbekanntes</button>
        ${more ? html`<p class="dim" style="font-size:13px;margin:8px 0 0">Fernseher, Spielkonsolen und Router lassen sich nicht sinnvoll zum Rechnen nutzen. Smart-Home-Geräte zeigt Melli gar nicht erst.</p>${rest.map(row)}` : ''}` : ''}</div></div>`;
}

const Steps = ({ n, of, title }) => html`<div class="wiz-steps"><span class="dim">Schritt ${n} von ${of}</span><b>${title}</b><div class="wiz-bar"><i style=${'width:' + Math.round(100 * n / of) + '%'}></i></div></div>`;

function Assessment({ kind, ram, setRam }) {
  const [a, setA] = useState(null);
  useEffect(() => { let dead = false; api('/api/hardware/assess', { method: 'POST', body: { platform: kind, ram_gb: ram } }).then((r) => !dead && setA(r)).catch(() => {}); return () => { dead = true; }; }, [kind, ram]);
  const here = navigator.deviceMemory && /Android|iPhone|iPad/i.test(navigator.userAgent) ? navigator.deviceMemory : null;
  return html`<div>
    <p style="margin:0 0 8px">Wie viel Arbeitsspeicher (RAM) hat das Gerät?</p>
    <div class="chips">${[4, 6, 8, 12, 16].map((g) => html`<button key=${g} class=${'chipbtn' + (ram === g ? ' on' : '')} onClick=${() => setRam(g)}>${g} GB</button>`)}</div>
    <p class="dim" style="font-size:13px;margin:8px 0 0">${kind === 'android' ? 'Steht unter Einstellungen → Über das Telefon.' : 'Steht in den technischen Daten des Modells bei Apple.'}${here ? ` Tipp: Das Handy, auf dem du Melli gerade offen hast, meldet mindestens ${here} GB.` : ''}</p>
    ${a && ram ? html`<div class=${'verdict ' + (TONE[a.verdict] || '')}><b>${a.title}</b><div>${a.text}</div></div>` : ''}</div>`;
}

function Guide({ kind, maxB }) {
  if (kind === 'android' || kind === 'phone') return html`<div class="guide">
    <p style="margin-top:0">Empfohlen: <b>OlliteRT</b>, eine kostenlose Open-Source-App (Apache-2.0), die das Handy zum Modell-Server macht. <span class="pill busy">noch ungetestet</span></p>
    <ol>
      <li>Auf dem Handy die neueste APK von <a href="https://github.com/NightMean/OlliteRT/releases/latest" target="_blank" rel="noopener">github.com/NightMean/OlliteRT</a> laden und installieren. Braucht Android 12 oder neuer. Android fragt einmal, ob Installationen aus dem Browser erlaubt sind.</li>
      <li>In der App ein Modell herunterladen${maxB ? `, höchstens etwa ${maxB} Milliarden Parameter` : ''} (z. B. Gemma E2B oder E4B).</li>
      <li>Beim Modell auf <b>Start Server</b> tippen und <b>Always On</b> einschalten.</li>
      <li>In den Android-Einstellungen für OlliteRT die <b>Akku-Optimierung ausschalten</b>, sonst schläft der Server ein.</li>
      <li>Handy ins selbe WLAN wie Melli und am besten ans Ladekabel.</li></ol>
    <details><summary class="dim" style="cursor:pointer">Für Technikfreunde: Termux mit Ollama</summary>
      <ol style="margin-top:8px"><li>Termux aus F-Droid installieren (nicht aus dem Play Store).</li>
        <li>In Termux: <code class="mono">pkg install ollama</code></li>
        <li><code class="mono">termux-wake-lock</code> und dann <code class="mono">OLLAMA_HOST=0.0.0.0 ollama serve</code></li>
        <li>In einem zweiten Fenster ein kleines Modell holen, z. B. <code class="mono">ollama pull gemma3:1b</code></li></ol>
      <p class="dim" style="font-size:13px">Noch nicht selbst geprüft.</p></details></div>`;
  if (kind === 'iphone' || kind === 'ipad') return html`<div class="guide">
    <p style="margin-top:0"><b>Ehrlich gesagt: lohnt sich meist nicht.</b> Im App Store gibt es keine kostenlose Open-Source-App, die einen Server für andere Geräte anbietet. Die freien Projekte (z. B. <a href="https://github.com/IC3TK/crucible-llm-server" target="_blank" rel="noopener">CrucibleLLM</a>) muss man selbst mit Xcode bauen oder über AltStore installieren, und iOS stoppt den Server, sobald die App nicht mehr vorne ist.</p>
    <p class="dim" style="margin:0">Wenn du es trotzdem versuchst: App offen lassen, Bildschirmsperre aus, ans Ladekabel. Danach unten prüfen.</p></div>`;
  return html`<div class="guide"><p style="margin-top:0">Am einfachsten mit <b>LM Studio</b> oder <b>Ollama</b> (beide kostenlos, Ollama ist Open Source). Wichtig ist, dass der Server im Heimnetz erreichbar ist:</p><${ShareGuide} os=${{ pc: 'win', mac: 'mac', pi: 'linux' }[kind]}/></div>`;
}

/* The assistant: kind → (phones: memory and verdict) → set up the server → Melli looks for it → into the pool. */
export function SetupWizard({ cand, candidates, onClose, reload }) {
  const [dev, setDev] = useState(cand || null);
  const [kind, setKind] = useState(cand && KINDS.some(([k]) => k === cand.kind) ? cand.kind : cand && cand.kind === 'phone' ? 'android' : cand && cand.kind === 'computer' ? 'pc' : '');
  const [ram, setRam] = useState(cand?.profile?.ram_gb || null), [maxB, setMaxB] = useState(null);
  const [step, setStep] = useState(cand ? 1 : 0), [res, setRes] = useState(null), [busy, setBusy] = useState(false);
  const phone = PHONE.includes(kind);
  useEffect(() => { if (phone && ram) api('/api/hardware/assess', { method: 'POST', body: { platform: kind, ram_gb: ram } }).then((a) => setMaxB(a.max_b)).catch(() => {}); }, [kind, ram]);
  const of = phone ? 4 : 3, at = (s) => (phone ? s : s === 1 ? 1 : s - 1);
  const check = async () => {
    setBusy(true); setRes(null);
    try { setRes(await api(`/api/hardware/${dev.id}/check`, { method: 'POST', body: { kind, ram_gb: phone ? ram : undefined } })); } catch (e) { toast(e.message); }
    setBusy(false);
  };
  const accept = async () => { try { await api(`/api/hardware/${dev.id}/accept`, { method: 'POST' }); toast(`${dev.name} rechnet jetzt mit`); reload && reload(); onClose(); } catch (e) { toast(e.message); } };
  const nav = (back, next, label = 'Weiter', disabled = false) => html`<div class="row wiz-nav">${back ? html`<button class="btn ghost" onClick=${() => setStep(back)}>Zurück</button>` : ''}<span class="sp"></span>${next ? html`<button class="btn pri" disabled=${disabled} onClick=${() => setStep(next)}>${label}</button>` : ''}</div>`;
  let body;
  if (step === 0) body = html`<h3>Welches Gerät?</h3>
    ${(candidates || []).filter((i) => i.group !== 'nein').map((i) => html`<button class="wiz-pick" key=${i.id} onClick=${() => { setDev(i); setKind(KINDS.some(([k]) => k === i.kind) ? i.kind : i.kind === 'computer' ? 'pc' : 'android'); setRam(i.profile?.ram_gb || null); setStep(1); }}>
      <${Icon} name=${ICON[i.kind] || 'server'} size=${18}/><span class="sp"><b>${i.name}</b> <span class="dim">${i.label}</span></span><${Icon} name="chevron-right" size=${16}/></button>`)}
    ${candidates && !candidates.length ? html`<p class="dim">Melli hat gerade kein neues Gerät im Netz gefunden.</p>` : ''}
    <p class="dim" style="font-size:13px;margin-top:14px">Nicht dabei? Das Gerät muss im selben WLAN sein und einmal online gewesen sein. Läuft dort schon ein Server, erscheint es nach der nächsten Suche als Vorschlag auf der Übersicht.</p>`;
  else if (step === 1) body = html`<${Steps} n=${1} of=${of} title="Was ist das für ein Gerät?"/>
    <p class="dim" style="margin-top:0">Melli rät das am Namen „${dev.name}“. Stimmt es nicht, wähl das Richtige.</p>
    <div class="chips">${KINDS.map(([k, l, i]) => html`<button key=${k} class=${'chipbtn' + (kind === k ? ' on' : '')} onClick=${() => setKind(k)}><${Icon} name=${i} size=${15}/> ${l}</button>`)}</div>
    ${nav(cand ? null : 0, phone ? 2 : 3, 'Weiter', !kind)}`;
  else if (step === 2) body = html`<${Steps} n=${2} of=${of} title="Lohnt es sich?"/><${Assessment} kind=${kind} ram=${ram} setRam=${setRam}/>${nav(1, 3, 'Weiter', !ram)}`;
  else if (step === 3) body = html`<${Steps} n=${at(3)} of=${of} title="Server einrichten"/><${Guide} kind=${kind} maxB=${maxB}/>${nav(phone ? 2 : 1, 4, 'Ist eingerichtet')}`;
  else body = html`<${Steps} n=${at(4)} of=${of} title="Verbinden"/>
    <p style="margin-top:0">Melli schaut jetzt auf <b>${dev.name}</b> nach dem Server.</p>
    <button class="btn pri" disabled=${busy} onClick=${check}><${Icon} name=${busy ? 'loader-circle' : 'radar'} size=${16}/> ${busy ? 'Suche …' : res ? 'Nochmal prüfen' : 'Jetzt prüfen'}</button>
    ${res && res.found.length ? html`<div class="verdict ok"><b>Gefunden</b><div>${res.found.map((f) => `Server auf Port ${f.port}`).join(', ')}${res.found[0].models.length ? ': ' + res.found.flatMap((f) => f.models).slice(0, 4).map(shortModel).join(', ') : ', noch ohne Modell'}</div></div>
      <div class="row wiz-nav"><span class="sp"></span><button class="btn pri" onClick=${accept}><${Icon} name="plus" size=${16}/> In den Pool aufnehmen</button></div>
      ${phone ? html`<p class="dim" style="font-size:13px">Handys bekommen eine niedrige Priorität: Melli nimmt sie, wenn die großen Rechner belegt oder aus sind.</p>` : ''}`
    : res ? html`<div class="verdict busy"><b>Noch nichts gefunden</b><div>Geprüft: Port ${res.ports.join(', ')}. Läuft der Server? Ist das Gerät im selben WLAN und wach? Bei Handys: Bildschirm kurz einschalten und nochmal prüfen.</div></div>` : ''}
    ${nav(3, null)}`;
  return html`<div class="veil" onClick=${onClose}><div class="sheet wiz" onClick=${(e) => e.stopPropagation()} role="dialog" aria-label="Gerät einrichten">
    <div class="row" style="margin-bottom:12px"><h1 class="sp" style="font:600 20px var(--sans);margin:0">Gerät einrichten${dev ? html` <span class="dim" style="font-weight:400">· ${dev.name}</span>` : ''}</h1><button class="btn ghost" onClick=${onClose} aria-label="Schließen"><${Icon} name="x"/></button></div>
    ${body}</div></div>`;
}
