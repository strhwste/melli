import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy, shortModel, fmtTime, useSsh } from './core.js';
import { nf, Field, Section, errMsg, useLoad } from './set-common.js';
import { Skills } from './skills.js';

/* ---------------------------------------------------------------- Melli selbst als MCP-Server */
function McpSelf({ onChange }) {
  const [s, load, setS] = useLoad(() => api('/api/mcp-self'));
  const [busy, setBusy] = useState(false), [open, setOpen] = useState(false);
  const put = async (body, msg) => {
    if (body.actions && !confirm('Die KI darf dann Rechner aufwecken, Modelle laden und entladen und Aufträge starten. Das kostet Strom und kann laufende Anfragen stören. Einschalten?')) return;
    setBusy(true);
    try { setS(await api('/api/mcp-self', { method: 'PUT', body })); toast(msg); onChange && onChange(); } catch (e) { errMsg(e); }
    setBusy(false);
  };
  if (!s) return null;
  const sw = (on, label, hint, body, disabled) => html`<label class="row" style="gap:10px;align-items:flex-start;padding:8px 0"><input type="checkbox" checked=${on} disabled=${busy || disabled} onChange=${(e) => put(body(e.target.checked), e.target.checked ? 'Eingeschaltet' : 'Ausgeschaltet')}/><div><b>${label}</b><div class="dim" style="font-size:13px">${hint}</div></div></label>`;
  const lesen = s.tools.filter((t) => t.level === 'lesen'), handeln = s.tools.filter((t) => t.level === 'handeln');
  const list = (ts) => html`<ul style="margin:4px 0 8px;padding-left:18px">${ts.map((t) => html`<li key=${t.name}><span class="mono">melli-${t.name}</span> <span class="dim">${t.description}</span></li>`)}</ul>`;
  return html`<${Section} title="Melli selbst als Werkzeug" sub="Dann kann die KI Melli fragen: Welche Rechner sind an? Was ist geladen? Was hat der Pool heute gekostet? Melli erscheint als Server „melli“ in der Liste unten, unter derselben Adresse.">
    ${s.error ? html`<p class="dim" style="color:var(--bad)">LiteLLM nicht erreichbar: ${s.error}</p>` : ''}
    ${sw(s.enabled, 'Melli als MCP-Server anbieten', 'Nur lesen: Zustand, Modelle, Auslastung, Statistik, Ereignisse, Modell-Empfehlung.', (v) => ({ enabled: v }))}
    ${sw(s.actions, 'Melli darf handeln', 'Zusätzlich: Rechner aufwecken, Modelle laden und entladen, neu suchen, Aufträge starten und abbrechen. Jede Aktion steht danach im Verlauf.', (v) => ({ actions: v }), !s.enabled)}
    <button class="btn sm" onClick=${() => setOpen(!open)}>${open ? 'Werkzeuge ausblenden' : 'Welche Werkzeuge?'}</button>
    ${open ? html`<div style="margin-top:8px"><b>Lesen</b>${list(lesen)}<b>Handeln</b>${s.actions ? '' : html` <span class="dim">(aus)</span>`}${list(handeln)}</div>` : ''}<//>`;
}

/* Only the tools that fit the question go to the model: switched per key, the limit applies to all. */
function ToolFilter() {
  const [keys, loadK] = useLoad(() => api('/api/keys'));
  const [s, loadS] = useLoad(() => api('/api/settings'));
  const setFilter = async (k, on) => { try { await api('/api/keys/' + encodeURIComponent(k.id) + '/toolfilter', { method: 'PUT', body: { on } }); toast(on ? 'Vorfiltern an' : 'Vorfiltern aus'); loadK(); } catch (e) { errMsg(e); } };
  const saveTopK = async (v) => { try { await api('/api/settings', { method: 'PUT', body: { tool_filter: { top_k: Math.min(64, Math.max(3, +v || 12)) } } }); toast('Gespeichert'); loadS(); } catch (e) { errMsg(e); } };
  const list = (keys || []).filter((k) => !k.partner);
  return html`<${Section} title="Werkzeuge vorfiltern" sub="Manche Programme schicken bei jeder Frage sehr viele Werkzeuge mit, Home Assistant zum Beispiel rund 70. Kleine Modelle verlieren dabei den Überblick. Ist „vorfiltern“ beim Schlüssel an, gehen nur die Werkzeuge ans Modell, die zur Frage passen.">
    <p class="dim" style="margin:0 0 8px;font-size:13px">Werkzeuge, die im Gespräch schon benutzt wurden, bleiben immer dabei. Dafür braucht es das Embedding-Modell aus <a href="#settings/models">Modellwahl → auto</a>. Fehlt es oder ist der Rechner aus, gehen alle Werkzeuge durch. Für Coding-Agenten wie OpenCode besser aus lassen.</p>
    ${list.map((k) => html`<label class="crow" key=${k.id} style="gap:10px"><input type="checkbox" checked=${k.toolfilter} onChange=${(e) => setFilter(k, e.target.checked)}/><span class="sp"><b>${k.alias || '–'}</b> <span class="mono dim" style="font-size:12px">${k.token || ''}</span></span></label>`)}
    ${keys && !list.length ? html`<div class="dim">Noch kein Schlüssel.</div>` : ''}
    <label class="field" style="max-width:320px;margin-top:12px"><span class="fl">Höchstens so viele Werkzeuge je Frage</span><input type="number" min="3" max="64" value=${(s?.tool_filter || {}).top_k || 12} onChange=${(e) => saveTopK(e.target.value)}/></label><//>`;
}

/* ---------------------------------------------------------------- MCP-Server (Werkzeuge für alle Clients) */
export function McpServers() {
  const [d, load] = useLoad(() => api('/api/mcp'));
  const [presets] = useLoad(() => api('/api/mcp/presets'));
  const [cat, loadCat] = useLoad(() => api('/api/mcp/catalog'));
  const [host, setHost] = useState(''), [starting, setStarting] = useState('');
  const sshOn = useSsh();
  const [online, setOnline] = useState(false), [q, setQ] = useState(''), [res, setRes] = useState(null), [searching, setSearching] = useState(false), [vals, setVals] = useState({});
  const blank = { name: '', url: '', transport: 'http', token: '' };
  const [f, setF] = useState(blank), [open, setOpen] = useState(null), [busy, setBusy] = useState(false);
  const pick = (p) => setF({ name: p.key === 'eigener' ? '' : p.key, url: p.url, transport: p.transport, token: '', hint: p.hint });
  const add = async () => {
    setBusy(true);
    try { await api('/api/mcp', { method: 'POST', body: { name: f.name, url: f.url, transport: f.transport, token: f.token || undefined } }); toast('Gespeichert'); setF(blank); setTimeout(load, 1500); load(); } catch (e) { errMsg(e); }
    setBusy(false);
  };
  const launch = async (key) => {
    const hid = host || cat?.hosts?.[0]?.id; if (!hid) return toast('Erst bei einer Maschine SSH einrichten');
    setStarting(key);
    try { const r = await api('/api/mcp/launch', { method: 'POST', body: { key, device_id: +hid } }); toast(r.note); load(); loadCat(); setTimeout(load, 30000); } catch (e) { errMsg(e); }
    setStarting('');
  };
  const search = async (cursor) => {
    setSearching(true);
    try { const r = await api('/api/mcp/registry?q=' + encodeURIComponent(q) + (online ? '&online=true' : '') + (cursor ? '&cursor=' + encodeURIComponent(cursor) : '')); setRes(cursor && res ? { servers: [...res.servers, ...r.servers], next: r.next } : r); } catch (e) { errMsg(e); }
    setSearching(false);
  };
  const install = async (sv, how, pk, rm) => {
    const body = how === 'remote' ? { kind: 'remote', name: sv.id, url: rm.url, remote_type: rm.type, headers: Object.fromEntries(rm.headers.map((h) => [h.name, vals[sv.id + h.name]]).filter(([, v]) => v)) }
      : { kind: pk.kind, name: sv.id, device_id: +(host || cat?.hosts?.[0]?.id), package: pk, description: sv.description, env: Object.fromEntries(pk.env.map((e) => [e.name, vals[sv.id + e.name] ?? e.default]).filter(([, v]) => v)) };
    if (how !== 'remote' && !body.device_id) return toast('Erst bei einer Maschine SSH einrichten');
    if (how !== 'remote' && !confirm(`„${sv.title}“ ist fremder Code aus dem Internet. Er läuft in einem Container auf ${(cat.hosts.find((h) => String(h.id) === String(body.device_id)) || {}).name || 'der Maschine'} und kann ins Internet. Nur installieren, wenn du dem Anbieter vertraust.`)) return;
    if (how === 'remote' && !confirm(`„${sv.title}“ läuft bei einem Anbieter im Internet. Alles, was ein Werkzeug dort verarbeitet, verlässt dein Netz. Trotzdem hinzufügen?`)) return;
    setStarting(sv.id);
    try { const r = await api('/api/mcp/install', { method: 'POST', body }); toast(r.note || 'Hinzugefügt'); load(); loadCat(); setTimeout(load, 60000); } catch (e) { errMsg(e); }
    setStarting('');
  };
  const del = async (sv) => { if (!confirm(`„${sv.name}“ entfernen? Die Werkzeuge verschwinden bei allen Clients.`)) return; try { await api('/api/mcp/' + sv.id, { method: 'DELETE' }); toast('Entfernt'); load(); } catch (e) { errMsg(e); } };
  const url = d?.gateway?.url || '';
  const pill = (st) => st === 'healthy' ? html`<span class="pill ok">erreichbar</span>` : st === 'unhealthy' ? html`<span class="pill bad">nicht erreichbar</span>` : html`<span class="pill">unbekannt</span>`;
  return html`<div class="stack"><${Section} title="Werkzeuge (MCP-Server) an einer Stelle" sub="Du trägst jeden MCP-Server nur einmal hier ein. Deine Tools (OpenCode, Claude Code, Hermes …) verbinden sich mit der einen Adresse unten und sehen alle Werkzeuge. Der Schlüssel bleibt in Melli und wird nirgends mehr angezeigt.">
      <div class="kv"><span class="dim">Adresse für deine Tools</span><code class="mono" style="overflow-wrap:anywhere">${url}</code><button class="btn sm" onClick=${() => { copy(url); toast('Kopiert'); }}>Kopieren</button></div>
      <details style="margin-top:10px"><summary class="dim" style="cursor:pointer">So trägst du sie in deinem Tool ein</summary>
        <p class="dim" style="margin:8px 0 4px">Als Schlüssel dient dein normaler Melli-Schlüssel (Einstellungen → Zustand).</p>
        <p style="margin:4px 0"><b>Claude Code</b></p><pre class="mono term-out">claude mcp add --transport http melli ${url} --header "Authorization: Bearer DEIN_SCHLÜSSEL"</pre>
        <p style="margin:4px 0"><b>OpenCode</b> (opencode.json)</p><pre class="mono term-out">${`"mcp": { "melli": { "type": "remote", "url": "${url}", "headers": { "Authorization": "Bearer DEIN_SCHLÜSSEL" } } }`}</pre></details><//>
    <${McpSelf} onChange=${() => { load(); setTimeout(load, 2000); }}/>
    <${ToolFilter}/>
    <${Section} title="Angemeldete Server" sub=${d ? `${d.servers.length} Server` : ''}>
      ${d && !d.servers.length ? html`<div class="dim">Noch keiner. Unten kannst du einen hinzufügen, zum Beispiel Home Assistant.</div>` : ''}
      ${(d?.servers || []).map((sv) => html`<div key=${sv.id} style="padding:10px 0;border-top:1px solid var(--line)"><div class="row" style="gap:10px;flex-wrap:wrap"><div class="sp" style="min-width:0"><b>${sv.name}</b> ${pill(sv.status)}<div class="dim mono" style="font-size:12.5px;overflow-wrap:anywhere">${sv.url}</div></div>
        <button class="btn sm" onClick=${() => setOpen(open === sv.id ? null : sv.id)}>${sv.tools.length} Werkzeuge</button>${sv.name === 'melli' ? html`<span class="dim" style="font-size:12.5px">Schalter oben</span>` : html`<button class="btn sm danger" onClick=${() => del(sv)}>Entfernen</button>`}</div>
        ${open === sv.id ? html`<ul style="margin:8px 0 0;padding-left:18px">${sv.tools.map((t) => html`<li key=${t.name}><span class="mono">${t.name}</span> <span class="dim">${t.description}</span></li>`)}${!sv.tools.length ? html`<li class="dim">Keine Werkzeuge gelesen${sv.status === 'unhealthy' ? ': Server nicht erreichbar oder Schlüssel falsch' : ''}.</li>` : ''}</ul>` : ''}</div>`)}<//>
    <${Section} title="Fertige Werkzeuge zum Starten" sub="Melli startet sie für dich in einem kleinen Container auf einer Maschine mit Docker und trägt sie hier ein. Beim Entfernen wird der Container wieder gelöscht.">
      ${!sshOn ? html`<div class="dim">SSH ist abgeschaltet (Einstellung bzw. MELLI_SSH=off). Melli kann dann keine Container auf Maschinen starten.</div>` : cat && !cat.hosts.length ? html`<div class="dim">Dafür braucht eine Maschine SSH-Zugang (Einstellungen → Netz & Suche → SSH einrichten).</div>` : html`<div class="row" style="gap:8px;margin-bottom:8px"><span class="dim">Starten auf</span><select value=${host} onChange=${(e) => setHost(e.target.value)}>${(cat?.hosts || []).map((h) => html`<option value=${h.id} key=${h.id}>${h.name}${h.pool_host ? ' (Pool-Rechner, empfohlen)' : ''}</option>`)}</select><span class="dim" style="font-size:12.5px">braucht Docker und SSH</span></div>`}
      ${(cat?.entries || []).map((c) => html`<div class="row" style="gap:10px;padding:8px 0;border-top:1px solid var(--line);flex-wrap:wrap" key=${c.key}><div class="sp" style="min-width:0"><b>${c.name}</b><div class="dim" style="font-size:13px">${c.text}</div></div>
        ${c.running ? html`<span class="pill ok">läuft</span>` : !sshOn ? '' : html`<button class="btn sm" disabled=${!!starting || !cat.hosts.length} onClick=${() => launch(c.key)}>${starting === c.key ? 'Startet …' : 'Starten'}</button>`}</div>`)}
      ${(cat?.ideas || []).length ? html`<details style="margin-top:10px"><summary class="dim" style="cursor:pointer">Weitere Ideen</summary>${cat.ideas.map((i) => html`<p style="margin:8px 0" key=${i.name}><b>${i.name}</b> <span class="dim">${i.text}</span></p>`)}</details>` : ''}<//>
    <${Section} title="Im MCP-Verzeichnis suchen" sub="Das offizielle Verzeichnis (registry.modelcontextprotocol.io) kennt tausende Server. Standardmäßig zeigt Melli nur Server, die bei dir laufen: npm- und Python-Pakete startet Melli in einem Container auf der oben gewählten Maschine. Nur die Suche selbst fragt das Verzeichnis im Internet ab.">
      <div class="row" style="gap:8px"><input class="sp" placeholder="z. B. memory, github, calendar" value=${q} onInput=${(e) => setQ(e.target.value)} onKeyDown=${(e) => e.key === 'Enter' && search()}/><button class="btn" disabled=${searching} onClick=${() => search()}>${searching ? 'Suche …' : 'Suchen'}</button></div>
      <label class="row" style="gap:8px;margin-top:8px"><input type="checkbox" checked=${online} onChange=${(e) => { setOnline(e.target.checked); setRes(null); }}/> <span class="dim">Auch Online-Dienste zeigen (laufen bei einem Anbieter, deine Daten verlassen das Heimnetz)</span></label>
      ${res && !res.servers.length ? html`<div class="dim" style="margin-top:10px">Nichts gefunden.</div>` : ''}
      ${(res?.servers || []).map((sv) => html`<div key=${sv.id} style="padding:10px 0;border-top:1px solid var(--line);margin-top:8px"><b>${sv.title}</b> <span class="dim mono" style="font-size:12px">${sv.id}</span><div class="dim" style="font-size:13px;margin:2px 0 6px">${sv.description}</div>
        ${sv.remotes.slice(0, 1).map((rm) => html`<div key=${rm.url}><div class="dim" style="font-size:12.5px">Online-Server: <span class="mono">${rm.url}</span></div>
          ${rm.headers.map((h) => html`<input type=${h.secret ? 'password' : 'text'} autocomplete="off" placeholder=${h.name + (h.required ? ' (nötig)' : '')} title=${h.description} value=${vals[sv.id + h.name] || ''} onInput=${(e) => setVals({ ...vals, [sv.id + h.name]: e.target.value })} style="margin:4px 6px 4px 0"/>`)}
          <button class="btn sm" disabled=${starting === sv.id} onClick=${() => install(sv, 'remote', null, rm)}>${starting === sv.id ? '…' : 'Hinzufügen'}</button></div>`)}
        ${!sv.remotes.length ? sv.packages.slice(0, 1).map((pk) => html`<div key=${pk.identifier}><div class="dim" style="font-size:12.5px">${pk.kind === 'npm' ? 'npm-Paket' : 'Python-Paket'} <span class="mono">${pk.identifier}</span></div>
          ${pk.env.map((e) => html`<input type=${e.secret ? 'password' : 'text'} autocomplete="off" placeholder=${e.name + (e.required ? ' (nötig)' : '')} title=${e.description} value=${vals[sv.id + e.name] ?? e.default ?? ''} onInput=${(ev) => setVals({ ...vals, [sv.id + e.name]: ev.target.value })} style="margin:4px 6px 4px 0"/>`)}
          <button class="btn sm" disabled=${starting === sv.id || !cat?.hosts?.length || !sshOn} onClick=${() => install(sv, 'package', pk)}>${starting === sv.id ? 'Startet …' : 'Starten'}</button></div>`) : ''}
        ${!sv.remotes.length && !sv.packages.length ? html`<div class="dim" style="font-size:12.5px">Lässt sich nicht automatisch installieren (zum Beispiel ein Docker-Image). Adresse oder Anleitung: ${sv.website || 'siehe Verzeichnis'}</div>` : ''}</div>`)}
      ${res?.next ? html`<div style="margin-top:10px"><button class="btn sm" disabled=${searching} onClick=${() => search(res.next)}>Mehr laden</button></div>` : ''}<//>
    <${Section} title="Server hinzufügen">
      <div class="row" style="gap:8px;flex-wrap:wrap;margin-bottom:12px">${(presets || []).map((p) => html`<button class="btn sm" key=${p.key} onClick=${() => pick(p)}>${p.name}${p.found ? html` <span class="pill ok">gefunden</span>` : ''}</button>`)}</div>
      ${f.hint ? html`<p class="dim" style="margin:0 0 10px">${f.hint}</p>` : ''}
      <div class="fgrid"><${Field} label="Name" hint="Kleinbuchstaben, wird Teil der Werkzeugnamen"><input value=${f.name} onInput=${(e) => setF({ ...f, name: e.target.value })} placeholder="z. B. homeassistant"/><//>
        <${Field} label="Adresse"><input class="mono" value=${f.url} onInput=${(e) => setF({ ...f, url: e.target.value })} placeholder="http://…"/><//>
        <${Field} label="Art"><select value=${f.transport} onChange=${(e) => setF({ ...f, transport: e.target.value })}><option value="http">HTTP (empfohlen)</option><option value="sse">SSE (älter)</option></select><//>
        <${Field} label="Schlüssel (optional)" hint="Wird als Bearer-Token mitgeschickt."><input type="password" autocomplete="off" value=${f.token} onInput=${(e) => setF({ ...f, token: e.target.value })}/><//></div>
      <div class="row" style="margin-top:12px"><button class="btn pri" disabled=${busy || !f.name || !f.url} onClick=${add}><${Icon} name="save"/> Hinzufügen</button></div><//>
    <${Skills}/></div>`;
}

/* ---------------------------------------------------------------- Hermes */
export function Hermes() {
  const [h, load] = useLoad(() => api('/api/hermes'));
  const [cat] = useLoad(() => api('/api/mcp/catalog'));
  const [host, setHost] = useState(''), [user, setUser] = useState('severin'), [pw, setPw] = useState(''), [busy, setBusy] = useState('');
  const sshOn = useSsh();
  const hosts = cat?.hosts || [];
  const run = async (what, fn) => { setBusy(what); try { const r = await fn(); if (r?.note) toast(r.note); load(); setTimeout(load, 20000); } catch (e) { errMsg(e); } setBusy(''); };
  const start = () => run('start', () => api('/api/hermes/start', { method: 'POST', body: { device_id: +(host || hosts[0]?.id), username: user, password: pw } }).then((r) => { setPw(''); return r; }));
  const act = (a, label) => run(a, () => api('/api/hermes/' + a, { method: 'POST' }).then(() => ({ note: label })));
  const remove = () => confirm('Hermes entfernen? Der Container und sein Schlüssel werden gelöscht. Sein Gedächtnis bleibt auf der Maschine liegen.') && run('remove', () => api('/api/hermes', { method: 'DELETE' }));
  const showKey = async () => { try { const r = await api('/api/hermes/api-key'); copy(r.key); toast('Schlüssel kopiert'); } catch (e) { errMsg(e); } };
  const dash = h?.device ? `http://${location.hostname}:${h.ports.dashboard}` : '';
  const apiUrl = h?.device ? `http://${h.device.ip}:${h.ports.api}/v1` : '';
  const state = { running: html`<span class="pill ok">läuft</span>`, exited: html`<span class="pill">gestoppt</span>`, restarting: html`<span class="pill bad">startet immer wieder neu</span>`, missing: html`<span class="pill bad">Container fehlt</span>` }[h?.state] || html`<span class="pill">unbekannt</span>`;
  if (!h) return html`<div class="dim">Lädt …</div>`;
  if (!h.set_up) return html`<div class="stack"><${Section} title="Hermes auf dem Pool-Rechner" sub="Hermes ist ein KI-Assistent mit Gedächtnis. Melli startet ihn einmal zentral. Er denkt mit deinen eigenen Modellen (Melli-Pool) und bekommt alle Werkzeuge aus „Werkzeuge (MCP)“. Von jedem Gerät öffnest du ihn danach einfach im Browser.">
      ${!sshOn ? html`<div class="dim">SSH ist abgeschaltet (Einstellung bzw. MELLI_SSH=off). Melli kann Hermes dann nicht starten.</div>` : !hosts.length ? html`<div class="dim">Dafür braucht eine Maschine SSH-Zugang (Einstellungen → Netz & Suche → SSH einrichten).</div>` : html`
      <div class="fgrid"><${Field} label="Läuft auf" hint="braucht Docker"><select value=${host} onChange=${(e) => setHost(e.target.value)}>${hosts.map((x) => html`<option value=${x.id} key=${x.id}>${x.name}${x.pool_host ? ' (Pool-Rechner, empfohlen)' : ''}</option>`)}</select><//>
        <${Field} label="Benutzername für Hermes" hint="damit meldest du dich im Browser an"><input value=${user} autocomplete="off" onInput=${(e) => setUser(e.target.value)}/><//>
        <${Field} label="Passwort für Hermes" hint="mindestens 10 Zeichen. Melli speichert es nicht, es geht direkt an Hermes."><input type="password" autocomplete="new-password" value=${pw} onInput=${(e) => setPw(e.target.value)}/><//></div>
      <p class="dim" style="margin:10px 0 0">Hermes bekommt höchstens ${h.memory_limit.replace('g', ' GB')} Arbeitsspeicher, damit der Rechner für alles andere frei bleibt. Beim ersten Start lädt Docker gut 3 GB herunter.</p>
      <div class="row" style="margin-top:12px"><button class="btn pri" disabled=${!!busy || pw.length < 10 || !user} onClick=${start}><${Icon} name="play"/> ${busy === 'start' ? 'Startet … (bis zu ein paar Minuten)' : 'Hermes starten'}</button></div>`}<//></div>`;
  return html`<div class="stack"><${Section} title="Hermes" sub=${`Läuft auf ${h.device.name}. Denkt mit dem Melli-Pool, Werkzeuge kommen aus „Werkzeuge (MCP)“.`} actions=${state}>
      <div class="kv"><span class="dim">Arbeitsspeicher</span><span>${h.memory || '–'} <span class="dim">von höchstens ${h.memory_limit.replace('g', ' GB')}</span></span></div>
      <div class="kv"><span class="dim">Anmeldung</span><span>${h.username || '–'}</span></div>
      ${!sshOn ? html`<div class="dim">SSH ist abgeschaltet (Einstellung bzw. MELLI_SSH=off). Stoppen, Aktualisieren und Entfernen gehen dann nicht.</div>` : h.error ? html`<div class="dim">${h.error}</div>` : ''}
      <div class="row" style="gap:8px;margin-top:12px;flex-wrap:wrap">
        <a class="btn pri" href=${dash} target="_blank" rel="noopener"><${Icon} name="external-link"/> Hermes öffnen</a>
        ${!sshOn ? '' : h.state === 'running' ? html`<button class="btn" disabled=${!!busy} onClick=${() => act('stop', 'Gestoppt')}>Stoppen</button>` : html`<button class="btn" disabled=${!!busy} onClick=${() => act('resume', 'Gestartet')}>Starten</button>`}
        ${sshOn ? html`<button class="btn" disabled=${!!busy} onClick=${() => act('update', 'Neueste Version läuft')}>${busy === 'update' ? 'Aktualisiert …' : 'Aktualisieren'}</button>
        <button class="btn danger" disabled=${!!busy} onClick=${remove}>Entfernen</button>` : ''}</div><//>
    <${Section} title="Von anderen Geräten" sub="Auf den Geräten muss nichts installiert werden.">
      <p style="margin:0 0 6px">Im Browser: <code class="mono">${dash}</code> <button class="btn sm" onClick=${() => { copy(dash); toast('Kopiert'); }}>Kopieren</button></p>
      <details><summary class="dim" style="cursor:pointer">In Open WebUI oder einer anderen Chat-App</summary>
        <p class="dim" style="margin:8px 0 4px">Als OpenAI-kompatible Verbindung eintragen. Hermes erscheint dann als Modell „hermes“.</p>
        <div class="kv"><span class="dim">Adresse</span><code class="mono">${apiUrl}</code><button class="btn sm" onClick=${() => { copy(apiUrl); toast('Kopiert'); }}>Kopieren</button></div>
        <div class="kv"><span class="dim">Schlüssel</span><span class="dim">wird nicht angezeigt</span><button class="btn sm" onClick=${showKey}>Kopieren</button></div></details><//></div>`;
}

/* ---------------------------------------------------------------- Benachrichtigungen */
const EVENTS = [['new_proposal', 'Neue Maschine gefunden'], ['device_offline_unexpected', 'Maschine unerwartet aus'], ['server_degraded', 'Server oder Modell gestört'], ['budget_80', 'Budget 80 %'], ['budget_100', 'Budget 100 %'], ['gpu_hot', 'GPU zu heiß'], ['auto_sleep', 'Maschine schlafen gelegt']];
export function Notify() {
  const [list, load] = useLoad(() => api('/api/channels'));
  const [f, setF] = useState({ name: '', url: '', events: EVENTS.map((e) => e[0]) });
  const add = async () => { if (!f.name || !f.url) return toast('Name und Adresse eintragen'); try { await api('/api/channels', { method: 'PUT', body: [...(list || []).map((c) => ({ name: c.name, events: c.events })), f] }); toast('Kanal gespeichert'); setF({ name: '', url: '', events: EVENTS.map((e) => e[0]) }); load(); } catch (e) { errMsg(e); } };
  const del = async (n) => { await api('/api/channels', { method: 'PUT', body: (list || []).filter((c) => c.name !== n).map((c) => ({ name: c.name, events: c.events })) }); load(); };
  return html`<div class="stack"><${Section} title="Benachrichtigungen" sub="Melli kann dir schreiben, wenn etwas auffällt. Nie mit Inhalten von Anfragen. Gleiche Meldungen höchstens alle 15 Minuten.">
    ${(list || []).map((c) => html`<div class="crow" key=${c.name}><${Icon} name="bell"/><div class="sp"><b>${c.name}</b> <span class="pill">${c.url_scheme}</span><div class="dim" style="font-size:12px">${(c.events || []).map((e) => (EVENTS.find((x) => x[0] === e) || [e, e])[1]).join(' · ')}</div></div>
      <button class="btn sm" onClick=${async () => { const r = await api(`/api/channels/${encodeURIComponent(c.name)}/test`, { method: 'POST' }); toast(r.sent ? 'Testnachricht gesendet' : 'Senden fehlgeschlagen'); }}>Test</button><button class="btn sm danger" onClick=${() => del(c.name)} aria-label="Entfernen"><${Icon} name="trash-2" size=${13}/></button></div>`)}
    ${list && !list.length ? html`<div class="dim">Noch kein Kanal.</div>` : ''}
    <${TelegramWizard} onDone=${load}/>
    <h4 style="margin:16px 0 8px">Anderen Kanal hinzufügen</h4>
    <div class="fgrid"><${Field} label="Name"><input value=${f.name} onInput=${(e) => setF({ ...f, name: e.target.value })} placeholder="ntfy"/><//><${Field} label="Apprise-Adresse" hint="z. B. ntfy://ntfy.sh/mein-thema oder tgram://token/chatid"><input value=${f.url} onInput=${(e) => setF({ ...f, url: e.target.value })}/><//></div>
    <div class="row" style="margin:8px 0">${EVENTS.map(([k, l]) => html`<label class="row dim" style="gap:5px" key=${k}><input type="checkbox" checked=${f.events.includes(k)} onChange=${(e) => setF({ ...f, events: e.target.checked ? [...f.events, k] : f.events.filter((x) => x !== k) })}/>${l}</label>`)}</div>
    <button class="btn pri" onClick=${add}><${Icon} name="save"/> Hinzufügen</button><//></div>`;
}

/* Telegram: guided setup in three steps. The bot token is used to find the chat and is then stored like any other channel (never shown again). */
function TelegramWizard({ onDone }) {
  const [token, setToken] = useState(''), [found, setFound] = useState(null), [busy, setBusy] = useState(false);
  const check = async () => { setBusy(true); try { setFound(await api('/api/telegram/discover', { method: 'POST', body: { token } })); } catch (e) { setFound(null); errMsg(e); } setBusy(false); };
  const connect = async (chat) => { try { await api('/api/telegram/connect', { method: 'PUT', body: { token, chat_id: String(chat.id) } }); toast('Telegram verbunden'); setToken(''); setFound(null); onDone(); } catch (e) { errMsg(e); } };
  return html`<div class="card" style="background:var(--bg);margin-top:14px"><b>Telegram verbinden</b>
    <ol class="dim" style="margin:8px 0 12px;padding-left:20px;line-height:1.7"><li>In Telegram <b>@BotFather</b> öffnen, <span class="mono">/newbot</span> senden und einen Namen wählen. Der BotFather schickt dir einen <b>Token</b>.</li><li>Deinem neuen Bot <b>eine Nachricht schreiben</b> (z. B. „hallo“), damit er dich kennt.</li><li>Den Token hier einfügen und „Bot prüfen“ drücken.</li></ol>
    <div class="row"><input type="password" autocomplete="off" placeholder="123456789:ABC…" value=${token} style="flex:1;min-width:220px" onInput=${(e) => setToken(e.target.value)}/><button class="btn pri" disabled=${busy || !token} onClick=${check}>${busy ? 'Prüfe …' : 'Bot prüfen'}</button></div>
    ${found ? html`<div style="margin-top:12px"><div class="pill ok"><${Icon} name="check" size=${12}/> Bot @${found.bot.username} gefunden</div>
      ${found.chats.length ? html`<div class="dim" style="margin:10px 0 6px">Wer soll die Meldungen bekommen?</div>${found.chats.map((c) => html`<div class="crow" key=${c.id}><div class="sp"><b>${c.name}</b> <span class="dim mono" style="font-size:12px">${c.type}</span></div><button class="btn sm pri" onClick=${() => connect(c)}>Verbinden</button></div>`)}`
        : html`<div class="attn busy" style="margin:12px 0 0"><${Icon} name="info" size=${18}/><div class="sp dim">Noch keine Nachricht an den Bot gefunden. Schreibe ihm in Telegram „hallo“ und drücke noch einmal „Bot prüfen“.</div></div>`}</div>` : ''}
    <p class="dim" style="font-size:12px;margin:10px 0 0">Melli spricht mit Telegram nur, wenn du hier auf „Bot prüfen“ drückst und später, wenn eine Meldung zu senden ist. Gesendet werden nie Inhalte von Anfragen.</p></div>`;
}

/* ---------------------------------------------------------------- Verbund (Stinson) */
export function Federation() {
  const [d, load] = useLoad(() => api('/api/stinson/partners'));
  const [url, setUrl] = useState(''), [grants, setGrants] = useState({});
  if (!d) return html`<div class="dim">Lade …</div>`;
  const act = async (fn, ok) => { try { const r = await fn(); if (ok) toast(typeof ok === 'function' ? ok(r) : ok); load(); } catch (e) { errMsg(e); } };
  const explain = html`<details class="card" style="background:var(--bg);margin:12px 0"><summary style="cursor:pointer"><b>Wie funktioniert das, und wer muss erreichbar sein?</b></summary>
    <div style="margin-top:10px;line-height:1.65"><p style="margin:0 0 8px">Zwei Melli-Instanzen sprechen direkt miteinander: Beim Koppeln und für die Kapazitätsabfrage über die Oberfläche (Port 8770), für die eigentlichen Anfragen über die Schnittstelle (Port 4000). <b>Jede Seite muss die andere im Netz erreichen können.</b> Ein Partner sieht nur Modellnamen und „frei oder belegt“, nie Gerätedetails.</p>
      <p style="margin:0 0 8px"><b>Mit Tailscale:</b> Beide Instanzen im selben Tailscale-Netz, oder du <b>teilst den Melli-Rechner</b> mit dem Partner (Tailscale „Node sharing“). Der Partner braucht dafür Tailscale auf <i>seinem Melli-Rechner</i>, nicht auf jedem Gerät.</p>
      <p style="margin:0 0 8px"><b>Ohne Tailscale:</b> Jemand, der gar nichts davon installiert hat, ist privat nicht erreichbar. Möglich wäre „Tailscale Funnel“ (macht Melli öffentlich im Internet erreichbar) oder ein anderes VPN wie WireGuard. Ich rate vom Öffentlichmachen ab: Dein Pool wäre dann nur noch durch Schlüssel geschützt.</p>
      <p class="dim" style="margin:0">Stand: Dieses Zusammenspiel ist nur mit zwei simulierten Instanzen getestet, noch nie mit einem echten zweiten Melli.</p></div></details>`;
  return html`<div class="stack"><${Section} title="Verbund (Stinson)" sub="Mehrere Melli-Instanzen, etwa zu Hause und im Büro, teilen Modelle miteinander. Gekoppelt wird nur, wenn auf beiden Seiten derselbe 6-stellige Code bestätigt wird. Anfragen mit „nur lokal“-Schlüssel gehen nie an Partner.">
    ${explain}
    <div class="row"><span class="mono">Diese Instanz: ${d.me.name} · ${d.me.id}</span><span class="sp"></span><label class="row" style="gap:6px"><input type="checkbox" checked=${d.me.locked} onChange=${(e) => act(() => api('/api/stinson/settings', { method: 'PUT', body: { locked: e.target.checked } }), 'Gespeichert')}/> Verbund gesperrt</label></div>
    ${d.partners.map((p) => html`<div class="card" style="margin-top:12px;background:var(--bg)" key=${p.id}><div class="row"><b>${p.name}</b><span class="pill ${p.state === 'active' ? 'ok' : ''}">${p.state === 'active' ? 'gekoppelt' : 'wartet'}</span>
        ${p.state === 'pending' ? html`<span class="mono" style="font-size:22px;letter-spacing:5px;margin-left:8px">${p.code}</span><input placeholder="Code bestätigen" style="width:130px" onInput=${(e) => setGrants({ ...grants, ['c' + p.id]: e.target.value })}/><button class="btn pri" onClick=${() => act(() => api(`/api/stinson/partners/${p.id}/confirm`, { method: 'POST', body: { code: grants['c' + p.id] || '' } }), (r) => r.state === 'active' ? 'Gekoppelt' : 'Warte auf die andere Seite')}>Bestätigen</button>` : html`<span class="dim mono">teilt mit mir: ${(p.grant_in_models || []).join(', ') || 'nichts'}</span>`}
        <span class="sp"></span><button class="btn sm danger" onClick=${() => confirm('Kopplung lösen?') && act(() => api('/api/stinson/partners/' + p.id, { method: 'DELETE' }), 'Gelöst')}>Lösen</button></div>
      ${p.state === 'active' ? html`<div class="row" style="margin-top:10px"><input placeholder="Modelle teilen (kommagetrennt)" style="min-width:220px" class="sp" defaultValue=${((p.grant_out || {}).models || []).join(', ')} onInput=${(e) => setGrants({ ...grants, ['m' + p.id]: e.target.value })}/>
        <input placeholder="Zeitfenster 22-7" style="width:120px" onInput=${(e) => setGrants({ ...grants, ['w' + p.id]: e.target.value })}/><input type="number" placeholder="Anfr./min" style="width:100px" defaultValue=${(p.grant_out || {}).rpm || 10} onInput=${(e) => setGrants({ ...grants, ['r' + p.id]: e.target.value })}/>
        <select defaultValue=${p.trust} onChange=${(e) => setGrants({ ...grants, ['t' + p.id]: e.target.value })}><option value="fremd">fremd</option><option value="eigene">eigene Instanz</option></select>
        <button class="btn" onClick=${() => { const w = (grants['w' + p.id] || '').match(/(\d+)\s*-\s*(\d+)/); act(() => api(`/api/stinson/partners/${p.id}/grant`, { method: 'PUT', body: { models: (grants['m' + p.id] ?? ((p.grant_out || {}).models || []).join(',')).split(',').map((x) => x.trim()).filter(Boolean), rpm: +(grants['r' + p.id] || (p.grant_out || {}).rpm || 10), window: w ? [+w[1], +w[2]] : null, trust: grants['t' + p.id] || p.trust } }), 'Freigabe gespeichert'); }}>Freigabe speichern</button></div>` : ''}</div>`)}
    <div class="row" style="margin-top:14px"><input placeholder="http://partner:8770" style="min-width:260px" value=${url} onInput=${(e) => setUrl(e.target.value)}/><button class="btn" onClick=${() => act(() => api('/api/stinson/pair', { method: 'POST', body: { url } }), (r) => 'Code ' + r.code + ' auf beiden Seiten bestätigen')}>Koppeln</button></div><//></div>`;
}

/* ---------------------------------------------------------------- Jobs */
export function Jobs() {
  const [jobs, load] = useLoad(() => api('/api/jobs'));
  useEffect(() => { const t = setInterval(load, 4000); return () => clearInterval(t); }, []);
  const [f, setF] = useState({ name: '', model: '', prompts: '' });
  const start = async () => { const ps = f.prompts.split('\n').map((x) => x.trim()).filter(Boolean); try { await api('/api/jobs', { method: 'POST', body: { name: f.name || 'Job', model: f.model, prompts: ps } }); toast(ps.length + ' Prompts eingereiht'); setF({ name: '', model: '', prompts: '' }); load(); } catch (e) { errMsg(e); } };
  return html`<div class="stack"><${Section} title="Batch-Jobs" sub="Viele Anfragen, die nach und nach auf freien Maschinen laufen. Sie pausieren von selbst, wenn keine Maschine frei ist, und machen danach weiter.">
    ${(jobs || []).map((j) => html`<div class="crow" key=${j.id}><div class="sp"><b>${j.name}</b> <span class="mono dim">${shortModel(j.model)}</span><div class="bar" style="margin-top:6px;max-width:320px"><i style=${'width:' + Math.round(100 * (j.done + j.failed) / Math.max(1, j.total)) + '%'}></i></div></div>
      <div class="mono dim" style="font-size:12px;text-align:right">${j.done}/${j.total}${j.failed ? ` · ${j.failed} Fehler` : ''}<br/>${j.status}${j.note ? ' · ' + j.note : ''}</div>${['running', 'paused'].includes(j.status) ? html`<button class="btn sm danger" onClick=${async () => { await api(`/api/jobs/${j.id}/cancel`, { method: 'POST' }); load(); }}>Abbrechen</button>` : ''}</div>`)}
    ${jobs && !jobs.length ? html`<div class="dim">Noch keine Jobs.</div>` : ''}
    <h4 style="margin:16px 0 8px">Neuer Job</h4><div class="fgrid"><${Field} label="Name"><input value=${f.name} onInput=${(e) => setF({ ...f, name: e.target.value })}/><//><${Field} label="Modell oder Alias"><input value=${f.model} onInput=${(e) => setF({ ...f, model: e.target.value })}/><//></div>
    <textarea rows="5" class="mono" style="width:100%;margin-top:8px" placeholder="Ein Prompt pro Zeile" value=${f.prompts} onInput=${(e) => setF({ ...f, prompts: e.target.value })}></textarea>
    <div class="row" style="margin-top:10px"><button class="btn pri" onClick=${start}><${Icon} name="play"/> Job starten</button></div><//></div>`;
}

/* ---------------------------------------------------------------- Home Assistant */
export function HomeAssistant() {
  const [s, load] = useLoad(() => api('/api/settings'));
  const [f, setF] = useState(null), [pw, setPw] = useState('');
  useEffect(() => { if (s) setF({ mqtt_host: s.mqtt_host || '', mqtt_port: s.mqtt_port || 1883, mqtt_user: s.mqtt_user || '' }); }, [s]);
  if (!f) return html`<div class="dim">Lade …</div>`;
  const save = async () => { try { await api('/api/settings', { method: 'PUT', body: { mqtt_host: f.mqtt_host || null, mqtt_port: +f.mqtt_port || 1883, mqtt_user: f.mqtt_user || null } }); if (pw) await api('/api/secrets/mqtt', { method: 'PUT', body: { password: pw } }); setPw(''); toast('Gespeichert'); load(); } catch (e) { errMsg(e); } };
  return html`<div class="stack"><${Section} title="Home Assistant" sub="Per MQTT: Melli meldet je Maschine Status, geladene Modelle, Speicher und Anfragen pro Minute und bietet Aufwecken und, wo es sicher geht, Schlafen legen und Ausschalten an. Dazu kommt ein Gerät „Melli“ mit den Zahlen des ganzen Pools. Die Entitäten erscheinen automatisch. Für das Dashboard gibt es die Melli-Karte (Einstellungen → Marketplace in Home Assistant, eigenes Repository: strhwste/ha-melli-card). Dafür braucht der MQTT-Broker einen Benutzer für Melli.">
    <div class="fgrid"><${Field} label="MQTT-Server"><input value=${f.mqtt_host} onInput=${(e) => setF({ ...f, mqtt_host: e.target.value })} placeholder="192.168.178.55"/><//><${Field} label="Port"><input type="number" value=${f.mqtt_port} onInput=${(e) => setF({ ...f, mqtt_port: e.target.value })}/><//>
      <${Field} label="Benutzer"><input value=${f.mqtt_user} onInput=${(e) => setF({ ...f, mqtt_user: e.target.value })}/><//><${Field} label="Passwort" hint="Wird gespeichert, aber nie wieder angezeigt."><input type="password" autocomplete="off" value=${pw} onInput=${(e) => setPw(e.target.value)}/><//></div>
    <div class="row" style="margin-top:12px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div><//>
    <div class="card dim"><${Icon} name="plug" size=${14}/> Steckdosen mit Strommessung aus Home Assistant stellst du unter <a href="#settings/power">Strom & Kosten</a> ein. Home Assistant als Werkzeug für die KI trägst du unter <a href="#settings/mcp">Werkzeuge (MCP)</a> ein.</div></div>`;
}
