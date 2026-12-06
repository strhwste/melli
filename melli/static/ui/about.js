import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy } from './core.js';

const when = (d, opt = {}) => d ? new Date(typeof d === 'number' ? d * 1000 : d).toLocaleString('de-DE', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', ...opt }) : '';

/* Settings → Über Melli: which version runs, from when, and the last changes (newest first). */
export function About() {
  const [a, setA] = useState(null);
  useEffect(() => { api('/api/about').then(setA).catch(() => {}); }, []);
  if (!a) return html`<div class="card dim">…</div>`;
  return html`<div>
    <h2 style="margin-top:0">Über Melli</h2>
    <div class="card">
      <div class="row" style="gap:10px;align-items:baseline"><b style="font-size:20px">Melli ${a.version}</b>
        ${a.commit ? html`<a class="mono dim" href=${a.url} target="_blank" rel="noopener" title="Diese Änderung auf GitHub ansehen">${a.commit}</a>` : ''}</div>
      <div class="dim" style="margin-top:6px">${a.date ? `Stand ${when(a.date)}` : 'Stand unbekannt (ohne Build-Angabe gestartet)'}${a.ahead ? ` · dazu ${a.ahead} Änderung${a.ahead === 1 ? '' : 'en'} seit Version ${a.version}` : ''}</div>
      ${a.subject ? html`<div style="margin-top:6px">Letzte Änderung: „${a.subject}“</div>` : ''}
    </div>
    <${Restart}/>
    ${a.recent && a.recent.length ? html`<h2>Letzte Änderungen</h2><div class="card"><div class="log">
      ${a.recent.map((r) => html`<div class="li" key=${r.commit}><span class="tm">${when(r.ts, { year: undefined })}</span>
        <div><a class="mono dim" href=${'https://github.com/strhwste/melli/commit/' + r.commit} target="_blank" rel="noopener">${r.commit}</a> ${r.subject}</div></div>`)}
    </div></div>` : ''}
  </div>`;
}

/* Neustart: Melli ends itself, Docker starts it again. The page waits until Melli answers, then reloads. */
function Restart() {
  const [busy, setBusy] = useState(false);
  const go = async () => {
    if (!confirm('Melli jetzt neu starten? Die Seite ist dann etwa 10 Sekunden weg. Laufende Anfragen an die Modelle laufen weiter.')) return;
    setBusy(true);
    try { await api('/api/restart', { method: 'POST' }); } catch (e) { setBusy(false); toast(e.message); return; }
    await new Promise((r) => setTimeout(r, 3000));
    for (let i = 0; i < 60; i++) {
      try { const r = await fetch('/api/health', { cache: 'no-store' }); if (r.ok) { location.reload(); return; } } catch (e) { /* still starting */ }
      await new Promise((r) => setTimeout(r, 2000));
    }
    setBusy(false); toast('Melli antwortet noch nicht. Bitte in ein paar Minuten die Seite neu laden.');
  };
  return html`<h2>Neustart</h2><div class="card">
    <div class="dim">Wenn Melli hängt oder etwas komisch wirkt: einmal neu starten. Deine Einstellungen bleiben erhalten.
      Bleibt Melli länger als zwei Minuten stecken, startet es sich von allein neu, ebenso nach einem Neustart des Rechners.</div>
    <button class="btn" style="margin-top:10px" disabled=${busy} onClick=${go}>${busy ? 'Startet neu …' : 'Melli neu starten'}</button>
  </div>`;
}

/* Settings → Wochenbericht: what Melli noticed in the last 7 days. Two kinds: things Melli itself should do better (an issue on
   GitHub, drafted without names or request content, opened only by the user's click) and hints for the household that never
   leave the house (delete a model, check a machine's power settings). Old findings that went quiet are kept apart. */
export function Review() {
  const [r, setR] = useState(null), [open, setOpen] = useState(null), [showOld, setShowOld] = useState(false), [showIgn, setShowIgn] = useState(false);
  const load = () => api('/api/review?days=7').then(setR).catch(() => {});
  useEffect(() => { load(); }, []);
  if (!r) return html`<div class="card dim">…</div>`;
  const ign = async (f, on) => { try { await api('/api/review/ignore', { method: 'POST', body: { key: f.key, ignore: on } }); load(); } catch (e) { toast(e.message); } };
  const live = r.findings.filter((f) => !f.ignored && !f.fixed_maybe);
  const issues = live.filter((f) => f.action === 'issue'), hints = live.filter((f) => f.action !== 'issue');
  const old = r.findings.filter((f) => !f.ignored && f.fixed_maybe), hidden = r.findings.filter((f) => f.ignored);
  const tone = { hoch: 'bad', mittel: 'busy', niedrig: '' };
  const one = (f) => html`<div key=${f.key} style="padding:12px 0;border-top:1px solid var(--line)">
    <div class="row" style="gap:8px;flex-wrap:wrap"><b>${f.title}</b>
      <span class=${'pill ' + (f.fixed_maybe ? 'ok' : tone[f.severity])}>${f.fixed_maybe ? 'vielleicht behoben' : f.severity}</span></div>
    <div class="dim" style="margin-top:4px">${f.text}</div>
    <div class="dim" style="margin-top:4px;font-size:13px">Zuletzt ${when(f.last, { year: undefined })}${f.fixed_maybe ? html` · seit ${Math.floor(f.quiet_days)} Tag${Math.floor(f.quiet_days) === 1 ? '' : 'en'} nicht mehr, seitdem ${f.since_versions.length} neue Version${f.since_versions.length === 1 ? '' : 'en'}` : ''}</div>
    <div class="row" style="gap:8px;margin-top:8px;flex-wrap:wrap">
      ${f.issue ? html`<button class="btn" onClick=${() => setOpen(open === f.key ? null : f.key)}><${Icon} name="pencil" size=${15}/> Issue-Entwurf</button>` : ''}
      <button class="btn ghost" onClick=${() => ign(f, !f.ignored)}>${f.ignored ? 'Wieder zeigen' : 'Erledigt / ignorieren'}</button></div>
    ${f.issue && open === f.key ? html`<div class="card" style="margin-top:10px">
      <div class="dim" style="font-size:13px">So würde das Issue aussehen: nur Zahlen, keine Inhalte von Anfragen, Rechnernamen ersetzt. Melli schickt nichts selbst; „Auf GitHub öffnen“ zeigt den Entwurf dort, angelegt wird er erst mit deinem Klick.</div>
      <b style="display:block;margin-top:8px">${f.issue.title}</b>
      <pre style="white-space:pre-wrap;font-size:13px;margin:6px 0">${f.issue.body}</pre>
      <div class="row" style="gap:8px"><button class="btn" onClick=${() => copy(f.issue.title + '\n\n' + f.issue.body)}><${Icon} name="copy" size=${15}/> Kopieren</button>
        <a class="btn pri" href=${f.issue.url} target="_blank" rel="noopener"><${Icon} name="external-link" size=${15}/> Auf GitHub öffnen</a></div></div>` : ''}
  </div>`;
  const group = (title, sub, list) => list.length ? html`<h2>${title}</h2><div class="dim" style="margin:-6px 0 8px">${sub}</div><div class="card" style="padding-top:4px">${list.map(one)}</div>` : '';
  return html`<div>
    <h2 style="margin-top:0">Wochenbericht</h2>
    <div class="card">${r.calls.toLocaleString('de-DE')} Anfragen in den letzten 7 Tagen, ${r.failed} fehlgeschlagen${r.versions.length ? `, ${r.versions.length} neue Version${r.versions.length === 1 ? '' : 'en'} in der Zeit` : ''}.
      ${live.length ? '' : ' Nichts Aktuelles aufgefallen.'}</div>
    ${group('Verbesserungen an Melli', 'Hier sollte Melli selbst etwas anders machen. Daraus kann ein Issue auf GitHub werden.', issues)}
    ${group('Hinweise für dich', 'Bleibt hier im Haus: Dinge, die du an Rechnern oder Modellen ändern kannst.', hints)}
    ${old.length ? html`<button class="btn ghost" style="margin-top:14px" onClick=${() => setShowOld(!showOld)}>${showOld ? 'Ältere ausblenden' : `${old.length} ältere, seitdem nicht mehr aufgetreten`}</button>
      ${showOld ? html`<div class="card" style="margin-top:8px;padding-top:4px">${old.map(one)}</div>` : ''}` : ''}
    ${hidden.length ? html`<button class="btn ghost" style="margin-top:14px;margin-left:8px" onClick=${() => setShowIgn(!showIgn)}>${showIgn ? 'Erledigte ausblenden' : `${hidden.length} erledigt / ignoriert`}</button>
      ${showIgn ? html`<div class="card" style="margin-top:8px;padding-top:4px">${hidden.map(one)}</div>` : ''}` : ''}
  </div>`;
}
