import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy } from './core.js';
import { Section, useLoad } from './set-common.js';
import { Addresses } from './access.js';

/* Settings → Zustand: is everything fine (each line green or yellow, with a jump to the page that fixes it),
   and what you need to connect a tool. */

const ago = (t) => { const s = Math.max(0, Date.now() / 1000 - t); return s < 90 ? 'gerade eben' : s < 5400 ? `vor ${Math.round(s / 60)} Minuten` : s < 172800 ? `vor ${Math.round(s / 3600)} Stunden` : `vor ${Math.round(s / 86400)} Tagen`; };

/* The checks, shared with the overview (which only shows the yellow and red ones). The overview stays open for hours,
   so in `light` mode it asks only for health every minute and for the weekly report (an analysis) every 15 minutes. */
let reviewCache = { t: 0, v: null };
export function useChecks(devices, light = false) {
  const [d, setD] = useState(null);
  const load = async (force) => {
    const get = (p) => api(p).catch(() => null);
    const review = async () => { if (force || !reviewCache.v || Date.now() - reviewCache.t > 15 * 60000) reviewCache = { t: Date.now(), v: await get('/api/review?days=7') }; return reviewCache.v; };
    if (light) { const [health, rv] = await Promise.all([get('/api/health'), review()]); setD({ health, review: rv }); return; }
    const [health, about, rv, settings, channels, externals, cands] = await Promise.all([get('/api/health'), get('/api/about'), review(), get('/api/settings'), get('/api/channels'), get('/api/externals'), get('/api/hardware/candidates')]);
    setD({ health, about, review: rv, settings, channels, externals, cands });
  };
  useEffect(() => { load(!light); const t = setInterval(() => load(false), 60000); return () => clearInterval(t); }, []);
  if (!d) return [null, load];
  const out = [];
  const pool = (devices || []).filter((x) => x.state === 'active');
  const on = pool.filter((x) => x.status === 'online');
  out.push(!pool.length ? { tone: 'busy', icon: 'server', title: 'Noch keine Maschine im Pool', text: 'Sobald Melli einen Rechner mit LM Studio oder Ollama findet, erscheint er auf der Übersicht.', link: 'network', more: 'Netz & Suche' }
    : { tone: on.length ? (on.length < pool.length ? 'busy' : 'ok') : 'bad', icon: 'server', title: `${on.length} von ${pool.length} Maschinen erreichbar`, text: on.length < pool.length ? 'Die anderen sind aus oder antworten nicht.' : 'Alle Maschinen im Pool antworten.', href: '#devices', more: 'Geräte' });
  if (d.cands && d.cands.worth) out.push({ tone: '', icon: 'smartphone', title: `${d.cands.worth} Gerät${d.cands.worth === 1 ? '' : 'e'} könnte${d.cands.worth === 1 ? '' : 'n'} mitrechnen`, text: d.cands.items.filter((i) => i.group === 'show').slice(0, 3).map((i) => i.name).join(', ') + '. Noch ohne Modell-Server.', href: '#devices', more: 'Einrichten' });
  const h = d.health;
  if (h) {
    const ll = h.litellm || {};
    out.push(ll.error ? { tone: 'bad', icon: 'route', title: 'Schnittstelle bekommt die Modellliste nicht', text: 'Tools sehen vielleicht nicht alle Modelle. Meist hilft es, ein paar Minuten zu warten; bleibt es so, Melli neu starten.' }
      : { tone: ll.last_ok ? 'ok' : 'busy', icon: 'route', title: ll.last_ok ? 'Schnittstelle ist aktuell' : 'Schnittstelle wartet auf die erste Modellliste', text: ll.last_ok ? `Modellliste zuletzt ${ago(ll.last_ok)} übertragen.` : 'Das dauert nach dem Start meist nur Sekunden.' });
    const sc = h.scan || {}, every = (d.settings && d.settings.scan_interval) || 60;
    out.push(!sc.last_round ? { tone: 'busy', icon: 'radar', title: 'Netzsuche hat noch nicht gesucht', text: 'Die erste Runde startet kurz nach dem Start.', link: 'network', more: 'Netz & Suche' }
      : { tone: Date.now() / 1000 - sc.last_round > every * 3 + 60 ? 'busy' : 'ok', icon: 'radar', title: 'Netzsuche läuft', text: `Zuletzt ${ago(sc.last_round)} gesucht, alle ${every} Sekunden.`, link: 'network', more: 'Netz & Suche' });
  } else out.push({ tone: 'bad', icon: 'triangle-alert', title: 'Melli antwortet nicht auf die Zustandsabfrage', text: 'Seite neu laden. Hilft das nicht, Melli neu starten.' });
  const r = d.review;
  if (r) {
    const live = r.findings.filter((f) => !f.ignored && !f.fixed_maybe), high = live.filter((f) => f.severity === 'hoch');
    out.push({ tone: high.length ? 'busy' : 'ok', icon: 'activity', title: live.length ? `Wochenbericht: ${live.length} Hinweis${live.length === 1 ? '' : 'e'}${high.length ? `, ${high.length} wichtig` : ''}` : 'Wochenbericht: nichts aufgefallen',
      text: `${r.calls.toLocaleString('de-DE')} Anfragen in 7 Tagen, ${r.failed} fehlgeschlagen.`, link: 'review', more: 'Wochenbericht', high: high.length });
  }
  if (d.channels) out.push(d.channels.length ? { tone: 'ok', icon: 'bell', title: 'Benachrichtigungen eingerichtet', text: d.channels.map((c) => c.name).join(', '), link: 'notify', more: 'Benachrichtigungen' }
    : { tone: '', icon: 'bell', title: 'Keine Benachrichtigungen', text: 'Melli kann dir schreiben, wenn eine Maschine ausfällt. Freiwillig.', link: 'notify', more: 'Einrichten' });
  if (d.externals) {
    const ext = d.externals.filter((x) => x.rule !== 'lokal'), fb = !!((d.settings || {}).auto_opts || {}).allow_external;
    out.push(ext.length ? { tone: '', icon: 'cloud', title: `${ext.length} externe${ext.length === 1 ? 'r' : ''} Anbieter eingerichtet`, text: `Dafür können Daten das Haus verlassen: ${ext.map((x) => x.name).join(', ')}${fb ? '. „auto“ darf ausweichen.' : '.'}`, link: 'cloud', more: 'Cloud & Datenschutz' }
      : { tone: 'ok', icon: 'shield', title: 'Alles bleibt im Heimnetz', text: 'Kein externer Anbieter eingerichtet.', link: 'cloud', more: 'Cloud & Datenschutz' });
  }
  const a = d.about;
  if (a) out.push({ tone: '', icon: 'info', title: `Melli ${a.version}`, text: a.date ? `Stand ${new Date(typeof a.date === 'number' ? a.date * 1000 : a.date).toLocaleDateString('de-DE', { day: 'numeric', month: 'long', year: 'numeric' })}${a.subject ? `: „${a.subject}“` : ''}` : 'Stand unbekannt', link: 'about', more: 'Über Melli' });
  return [out, load];
}

const Check = ({ c }) => html`<div class="crow" style="gap:12px;align-items:flex-start">
  <span class=${'dot ' + (c.tone || '')} style="margin-top:7px"></span>
  <div class="sp" style="min-width:0"><b>${c.title}</b><div class="dim" style="font-size:13px">${c.text}</div></div>
  ${c.link || c.href ? html`<a class="btn sm" href=${c.href || '#settings/' + c.link}>${c.more}</a>` : ''}</div>`;

export function Start({ client, reload, devices }) {
  const [checks, loadChecks] = useChecks(devices);
  const [net] = useLoad(() => api('/api/network'));
  const [show, setShow] = useState(false), key = client.api_key || '';
  const bad = (checks || []).filter((c) => c.tone === 'bad' || c.tone === 'busy').length;
  return html`<div class="stack">
    <${Section} title="Zustand" sub=${checks ? (bad ? `${bad} Punkt${bad === 1 ? '' : 'e'} zum Anschauen. Der Rest ist in Ordnung.` : 'Alles in Ordnung.') : 'Prüfe …'}
      actions=${html`<button class="btn sm" onClick=${async () => { await loadChecks(true); reload(); toast('Neu geprüft'); }}><${Icon} name="refresh-cw" size=${13}/> Neu prüfen</button>`}>
      ${checks ? checks.map((c) => html`<${Check} c=${c} key=${c.title}/>`) : html`<div class="dim">Prüfe …</div>`}<//>
    <${Section} title="Tools verbinden" sub="Trage in OpenCode, Claude Code, Open WebUI & Co. eine Adresse für Tools und den Schlüssel ein. Zum Kopieren antippen, mit „QR“ ans Handy.">
      <${Addresses} net=${net} client=${client}/>
      <h4 style="margin:18px 0 4px">Schlüssel</h4>
      <div class="kv"><span class="dim">Standard-Schlüssel</span><code class="mono">${key ? (show ? key : key.slice(0, 7) + '••••••••••') : 'wird erzeugt …'}</code><button class="btn sm" onClick=${() => setShow(!show)} aria-label=${show ? 'Schlüssel verbergen' : 'Schlüssel zeigen'}><${Icon} name=${show ? 'eye-off' : 'eye'} size=${13}/></button><button class="btn sm" onClick=${() => copy(key, 'Schlüssel kopiert')} aria-label="Schlüssel kopieren"><${Icon} name="copy" size=${13}/></button>
        <button class="btn sm" onClick=${async () => { if (!confirm('Neuen Standard-Schlüssel erzeugen? Tools mit dem alten Schlüssel verlieren den Zugang, bis du den neuen einträgst.')) return; try { await api('/api/keys/default/rotate', { method: 'POST' }); toast('Neuer Schlüssel erzeugt'); reload(); } catch (e) { toast(e.message); } }}><${Icon} name="refresh-cw" size=${13}/> Neu erzeugen</button></div>
      <p class="dim" style="margin:10px 0 0">Eigene Schlüssel je Tool oder Person: <a href="#settings/keys">Schlüssel & Personen</a>. Werkzeuge (MCP) für alle Tools an einer Adresse: <a href="#settings/mcp">Werkzeuge (MCP)</a>.</p><//></div>`;
}
