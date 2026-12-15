import { useEffect, useRef, useState } from 'preact/hooks';
import { html, Icon, api, toast, shortModel, clientLabel, deviceKind, deviceState, fmtTime, useSsh, SSH_OFF_NOTE } from './core.js';
import { Flow } from './flow.js';
import { DeviceHardware, DeviceInventory, DeviceSetup, DeviceModels } from './device.js';
import { SshGuide } from './access.js';
import { useChecks } from './set-start.js';
import { Candidates, SetupWizard, useCandidates } from './onboard.js';

const nfx = (n) => new Intl.NumberFormat('de-DE').format(n || 0);
const pool = (devices) => devices.filter((d) => d.state === 'active' || d.state === 'paused');
const loadedModels = (d) => (d.endpoints || []).flatMap((e) => (e.models || []).filter((m) => m.loaded));
const brokenModels = (d) => (d.endpoints || []).flatMap((e) => (e.models || []).filter((m) => m.broken));

/* ---------------------------------------------------------------- Übersicht */
export function Overview({ devices, proposals, flow, requests, reload, openDevice, openExplain }) {
  const p = pool(devices);
  const [checks] = useChecks(devices, true);
  // from the settings checks only what needs a look and is not already said above: the interface and the weekly report
  const notes = (checks || []).filter((c) => (c.icon === 'route' && c.tone === 'bad') || (c.icon === 'activity' && c.high));
  const online = p.filter((d) => d.status === 'online' && !['belegt', 'akku', 'nicht stören'].includes(d.usage_state) && d.state === 'active');
  const broken = p.flatMap((d) => brokenModels(d).map((m) => ({ d, m })));
  const active = (flow.requests || []).filter((r) => r.state !== 'done' && r.state !== 'failed').length;
  let tone = '', title = 'Alles läuft', sub = `${online.length} von ${p.length} Maschinen sind bereit.`;
  if (!p.length) { tone = 'warn'; title = 'Noch keine Maschine im Pool'; sub = 'Sobald Melli einen Rechner mit LM Studio oder Ollama findet, schlägt es ihn hier vor.'; }
  else if (!online.length) { tone = 'bad'; title = 'Gerade ist keine Maschine erreichbar'; sub = 'Anfragen bekommen eine klare Fehlermeldung, bis wieder ein Rechner antwortet.'; }
  else if (broken.length) { tone = 'warn'; title = 'Läuft, aber nicht überall'; sub = `${shortModel(broken[0].m.model_id)} antwortet auf ${broken[0].d.display_name} nicht.`; }
  else if (online.length < p.length) { tone = 'warn'; title = 'Läuft mit weniger Maschinen'; sub = `${p.length - online.length} von ${p.length} sind gerade aus oder belegt.`; }
  const models = new Set(p.flatMap((d) => (d.status === 'online' ? (d.endpoints || []).flatMap((e) => (e.models || []).map((m) => m.model_id)) : [])));

  const act = async (id, what) => { try { await api(`/api/proposals/${id}/${what}`, { method: 'POST' }); await reload(); } catch (e) { toast(e.message); } };

  // live log: running/finished requests of the last seconds first, then persisted history
  // jam detection: several requests in flight on one machine, the oldest already running for a while
  const busyReqs = (flow.requests || []).filter((r) => r.state === 'running' || r.state === 'waiting');
  const jams = Object.entries(busyReqs.reduce((m, r) => { (m[r.device] = m[r.device] || []).push(r); return m; }, {})).filter(([d, rs]) => d && d !== 'null' && rs.length >= 3 && Math.max(...rs.map((r) => r.age)) > 45)
    .map(([device, rs]) => ({ device, n: rs.length, oldest: Math.max(...rs.map((r) => r.age)), senders: Object.entries(rs.reduce((m, r) => { const k = r.client.split(' · ').slice(-1)[0]; m[k] = (m[k] || 0) + 1; return m; }, {})).map(([name, n]) => ({ name, n })) }));
  const live = (flow.requests || []).filter((r) => r.device).slice(-6).reverse();
  const hist = (requests || []).slice(0, 8);

  return html`<div>
    <div class="page-h"><h1>Übersicht</h1><span class="sp"></span><button class="btn ghost" onClick=${openExplain}><${Icon} name="circle-help"/> Wie entscheidet Melli?</button></div>
    <div class=${'hero ' + tone}><span class="dot-lg"></span>
      <div><h1>${title}</h1><p>${sub}</p></div>
      <div class="stats only-desktop"><div class="stat"><b>${active}</b><span>laufende Anfragen</span></div><div class="stat"><b>${models.size}</b><span>Modelle bereit</span></div></div>
    </div>

    <div style="margin-top:16px">
      ${jams.map((j) => html`<div class="attn busy" key=${'jam' + j.device}><${Icon} name="timer" size=${22}/>
        <div class="sp"><b>${j.device} staut sich: ${j.n} Anfragen, die älteste läuft seit ${j.oldest >= 120 ? Math.round(j.oldest / 60) + ' Min.' : Math.round(j.oldest) + ' s'}</b>
          <div class="dim">${j.senders.map((s) => `${s.name} (${s.n})`).join(' · ')}. Große Anfragen werden nacheinander abgearbeitet. Wenn das öfter passiert, kann „auto“ bei Stau ausweichen.</div></div>
        <a class="btn" href="#settings/jam">Stau-Schutz</a></div>`)}
      ${proposals.map((x) => html`<div class="attn" key=${x.device_id}><${Icon} name="radar" size=${22}/>
        <div class="sp"><b>Neue Maschine gefunden: ${x.name}</b><div class="dim">${x.server_type} · ${x.models} Modell${x.models === 1 ? '' : 'e'} · ${x.ip}</div></div>
        <button class="btn pri" onClick=${() => act(x.device_id, 'accept')}><${Icon} name="plus"/> Aufnehmen</button>
        <button class="btn ghost" onClick=${() => act(x.device_id, 'ignore')}>Später</button>
        <button class="btn ghost" title="Nie wieder vorschlagen" onClick=${() => act(x.device_id, 'ignore-forever')}><${Icon} name="x"/></button></div>`)}
      ${broken.map(({ d, m }) => html`<div class="attn bad" key=${d.id + m.model_id}><${Icon} name="triangle-alert" size=${22}/>
        <div class="sp"><b>${shortModel(m.model_id)} antwortet auf ${d.display_name} nicht</b><div class="dim">Melli nutzt dort vorerst eine andere Maschine. Tipp: Modell in LM Studio entladen und neu laden. <span class="mono">${m.broken.slice(0, 90)}</span></div></div>
        <button class="btn" onClick=${() => openDevice(d.id)}>Ansehen</button></div>`)}
      ${p.filter((d) => ['belegt', 'akku', 'nicht stören'].includes(d.usage_state)).map((d) => html`<div class="attn busy" key=${d.id}><${Icon} name=${deviceState(d).icon || 'moon'} size=${22}/>
        <div class="sp"><b>${d.display_name} ist gerade ${d.usage_state === 'akku' ? 'im Akkubetrieb' : 'in Benutzung'}</b><div class="dim">Es bekommt keine neuen Anfragen, bis es wieder frei ist.</div></div></div>`)}
      ${notes.map((c) => html`<div class=${'attn ' + (c.tone === 'bad' ? 'bad' : 'busy')} key=${'n' + c.title}><${Icon} name=${c.icon} size=${22}/>
        <div class="sp"><b>${c.title}</b><div class="dim">${c.text}</div></div>${c.link ? html`<a class="btn" href=${'#settings/' + c.link}>${c.more}</a>` : ''}</div>`)}
    </div>

    <h2>Live</h2>
    <${Flow} flow=${flow} devices=${devices} onOpen=${openDevice}/>

    <div class="row" style="align-items:baseline"><h2 class="sp">Was gerade passiert ist</h2>${live.length + hist.length ? html`<a class="dim" href="#stats" style="font-size:13px">Alle Anfragen in der Statistik</a>` : ''}</div>
    <div class="card"><div class="log">
      ${live.length + hist.length === 0 ? html`<div class="empty">Noch keine Anfragen. Sobald ein Tool Melli anspricht, siehst du hier jede Entscheidung mit Begründung. Adresse und Schlüssel für deine Tools: <a href="#settings/start">Einstellungen → Zustand</a>.</div>` : ''}
      ${live.map((r) => html`<div class="li" key=${r.id}><span class="tm">${r.state === 'running' ? 'jetzt' : r.state === 'waiting' ? 'wartet' : r.state === 'failed' ? 'Fehler' : 'fertig'}</span>
        <div><b>${clientLabel(r.client)}</b> fragt <span class="mono">${shortModel(r.model)}</span> <${Icon} name="arrow-right" size=${13} cls="dim"/> <b>${r.device}</b> <span class="dim">· ${r.reason || ''}</span></div></div>`)}
      ${hist.slice(0, Math.max(0, 6 - live.length)).map((r) => html`<div class="li" key=${'h' + r.id}><span class="tm">${fmtTime(r.ts)}</span>
        <div><span class="mono">${shortModel(r.model)}</span> <${Icon} name="arrow-right" size=${13} cls="dim"/> <b class=${r.external ? 'ext' : ''}>${r.external ? 'extern' : r.device}</b> <span class="dim">· ${r.reason === 'loaded' ? 'Modell war geladen' : 'Modell verfügbar'}</span></div></div>`)}
    </div></div>
  </div>`;
}

/* ---------------------------------------------------------------- Erklärung */
export function Explain({ onClose }) {
  const row = (ic, t, d, tag) => html`<div class="row" style="align-items:flex-start;margin:14px 0;gap:14px"><${Icon} name=${ic} size=${20} cls="dim"/><div class="sp"><b>${t}</b> ${tag ? html`<span class=${'pill ' + (tag === 'heute' ? 'ok' : tag === 'wird geprüft' ? 'acc' : 'busy')} style="margin-left:6px">${tag}</span>` : ''}<div class="dim">${d}</div></div></div>`;
  return html`<div class="veil" onClick=${onClose}><div class="sheet" onClick=${(e) => e.stopPropagation()} role="dialog" aria-label="Wie entscheidet Melli?">
    <div class="row"><h1 style="font:600 20px var(--sans);margin:0" class="sp">Wie entscheidet Melli?</h1><button class="btn ghost" onClick=${onClose} aria-label="Schließen"><${Icon} name="x"/></button></div>
    <p class="dim">Kurz: Melli schickt jede Anfrage an die Maschine, die sie am schnellsten und ohne Umstände beantworten kann.</p>
    <h2>So wird gewählt</h2>
    ${row('layers', '1. Wer hat das Modell?', 'Nur Maschinen, die online sind, nicht belegt oder im Akkubetrieb. Antwortet ein Modell zweimal hintereinander mit einem Fehler, nimmt Melli es dort für 5 Minuten aus dem Rennen.', 'heute')}
    ${row('zap', '2. Schon geladen schlägt „muss erst laden"', 'Ein Modell zu laden dauert Sekunden bis Minuten. Wer es schon im Speicher hat, antwortet sofort.', 'heute')}
    ${row('gauge', '3. Deine Priorität', 'Bei zwei geladenen Maschinen soll die mit höherer Priorität gewinnen (Gerät → Einstellungen). Ob das im echten Betrieb so ankommt, messe ich gerade mit zwei Maschinen nach.', 'wird geprüft')}
    ${row('users', '4. Gleichstand: wer hat am wenigsten zu tun?', 'Gleich gute Maschinen sollen Anfragen abwechselnd bekommen, die mit weniger laufenden Anfragen zuerst. Auch das ist gebaut, aber noch nicht live gemessen.', 'wird geprüft')}
    <h2>Warum nicht immer das größte Modell?</h2>
    <p class="dim">Weil größer nicht immer besser <i>für diese Aufgabe</i> ist. Ein großes Modell braucht mehr Speicher, ist langsamer pro Wort, und wenn es erst geladen werden muss, wartest du länger, als ein kleines für die ganze Antwort bräuchte. Es kann außerdem ein anderes Modell aus dem Grafikspeicher verdrängen, das gerade jemand nutzt.
    Für „Schreib mir kurz eine Mail" reicht ein kleines, für „Analysiere diesen Code" lohnt das große.</p>
    <h2>Strategien (je Alias einstellbar)</h2>
    ${row('rocket', 'Schnell', 'Standard. Geladene Modelle zuerst, dann Priorität, dann wer am wenigsten zu tun hat.', 'wird geprüft')}
    ${row('moon', 'Sparsam', 'Kleinstes passendes Modell, bevorzugt Maschinen, die ohnehin laufen. Gut für Hintergrundjobs.', 'wird geprüft')}
    ${row('sparkles', 'Qualität', 'Das größte Modell der Liste, auch wenn es erst geladen werden muss.', 'wird geprüft')}
    ${row('route', 'Feste Reihenfolge', 'Genau die Reihenfolge deiner Alias-Liste, für reproduzierbare Tests.', 'wird geprüft')}
    ${row('scale', 'Lastverteilung', 'Gleichmäßig über gleichwertige Maschinen, für viele parallele Agenten.', 'wird geprüft')}
    <h2>Laden und Entladen: ehrlich</h2>
    ${row('download', 'Heute', 'Melli wählt nur unter Maschinen, die das Modell schon anbieten. Ist es dort nicht geladen, lädt LM Studio/Ollama es beim ersten Aufruf selbst. Melli entlädt nichts von sich aus. Zu große Anfragen für den geladenen Kontext werden mit der Meldung „braucht X Token, verfügbar Y" abgelehnt.', 'heute')}
    ${row('cpu', 'Geplant', 'Melli soll Modelle gezielt laden, bei Platzmangel das am längsten ungenutzte entladen und für lange Anfragen mit größerem Kontext neu laden. Dafür braucht es echte Zahlen zum freien Grafikspeicher von jeder Maschine (der Melli-Agent liefert sie).', 'geplant')}
    <div class="row" style="justify-content:flex-end;margin-top:20px"><button class="btn pri" onClick=${onClose}>Verstanden</button></div>
  </div></div>`;
}

/* ---------------------------------------------------------------- Geräte */
export function Devices({ devices, openDevice, reload }) {
  const p = pool(devices);
  const [cands, loadCands] = useCandidates();
  const [setup, setSetup] = useState(null);      // null = closed, {} = choose a device, candidate = that one
  const wake = async (d) => { if (!confirm(`${d.display_name} aufwecken?`)) return; try { await api(`/api/devices/${d.id}/wake`, { method: 'POST' }); toast('Weckruf an ' + d.display_name + ' gesendet'); } catch (e) { toast(e.message); } };
  const scan = async (d) => { toast('Prüfe …'); try { const r = await api(`/api/devices/${d.id}/scan`, { method: 'POST' }); toast(r.found.length + ' Server gefunden'); await reload(); } catch (e) { toast(e.message); } };
  const stop = (f) => (e) => { e.stopPropagation(); f(); };
  return html`<div><div class="page-h"><h1>Geräte</h1><span class="sp"></span>
      <button class="btn" onClick=${async () => { toast('Netz wird geprüft …'); await api('/api/scan', { method: 'POST' }); await reload(); loadCands(); }}><${Icon} name="radar"/> Netz prüfen</button>
      <button class="btn pri" onClick=${() => setSetup({})}><${Icon} name="plus"/> Gerät einrichten</button></div>
    <div class="grid">${p.map((d) => {
      const st = deviceState(d), lm = loadedModels(d), all = (d.endpoints || []).flatMap((e) => e.models || []), idle = all.filter((m) => !m.loaded), g = d.gpu_stats && d.gpu_stats.mem_total ? d.gpu_stats : null;
      return html`<div class="card hov dev" key=${d.id} role="button" tabindex="0" onClick=${() => openDevice(d.id)} onKeyDown=${(e) => e.key === 'Enter' && openDevice(d.id)} aria-label=${d.display_name + ' öffnen'}>
        <div class="row" style="gap:10px"><span class="dev-ic"><${Icon} name=${deviceKind(d)} size=${18}/></span><div class="sp" style="min-width:0"><b class="dev-n">${d.display_name}</b>
          <div class="dim" style="font-size:12px">${d.hardware || (d.device_class === 'mobil' ? `Handy${d.mem_gb ? ` · ${d.mem_gb} GB für Modelle` : ''}` : html`<span title="Für die Stromschätzung unter Details eintragen">Hardware noch nicht gewählt</span>`)}${d.req_per_min ? ` · ${d.req_per_min} Anfr./min` : ''}</div></div>
          <span class=${'pill ' + st.tone}><span class=${'dot ' + st.tone}></span>${st.label}</span></div>
        ${g ? html`<div class="row dim" style="font-size:12px;margin:14px 0 4px"><span>Grafikspeicher</span><span class="sp"></span><span class="mono">${Math.round(g.mem_used / 1024)} / ${Math.round(g.mem_total / 1024)} GB</span></div><div class="bar"><i style=${'width:' + Math.round(100 * g.mem_used / g.mem_total) + '%'}></i></div>` : ''}
        <div style="margin-top:14px">${lm.map((m) => html`<span class=${'chip ' + (m.broken ? 'broken' : 'loaded')} key=${m.model_id} title=${m.broken || `geladen mit ${nfx(m.loaded_context)} Token Kontext${m.context_length ? ' (Modell kann bis ' + nfx(m.context_length) + ')' : ''}`}>● ${shortModel(m.model_id)}${m.loaded_context ? ' · ' + Math.round(m.loaded_context / 1000) + 'k' : ''}</span>`)}
          ${!lm.length && idle.length ? html`<span class="dim" style="font-size:13px">${idle.length} Modell${idle.length === 1 ? '' : 'e'} bereit, keins geladen</span>` : lm.length && idle.length ? html`<span class="dim" style="font-size:12px">+${idle.length} bereit</span>` : ''}
          ${!all.length ? html`<span class="dim" style="font-size:13px">Keine Modelle gemeldet</span>` : ''}</div>
        <div class="row dev-act"><span class="dim mono" style="font-size:11.5px">Priorität ${d.priority}${d.tailscale_ip ? ' · Tailscale' : ''}</span><span class="sp"></span>
          ${d.device_class === 'mobil' ? '' : html`<button class="btn sm ghost" onClick=${stop(() => wake(d))} title="Aufwecken" aria-label=${d.display_name + ' aufwecken'}><${Icon} name="zap" size=${15}/></button>`}
          <button class="btn sm ghost" onClick=${stop(() => scan(d))} title="Neu prüfen" aria-label=${d.display_name + ' neu prüfen'}><${Icon} name="refresh-cw" size=${15}/></button>
          <${Icon} name="chevron-right" size=${16} cls="dim"/></div></div>`;
    })}</div>
    ${p.length ? '' : html`<div class="card empty">Noch keine Geräte im Pool. Unten siehst du, was Melli im Netz gefunden hat.</div>`}
    <${Candidates} c=${cands} load=${loadCands} onSetup=${(i) => setSetup(i)}/>
    ${setup ? html`<${SetupWizard} cand=${setup.id ? setup : null} candidates=${(cands && cands.items) || []} onClose=${() => { setSetup(null); loadCands(); }} reload=${reload}/>` : ''}
  </div>`;
}

/* ---------------------------------------------------------------- Gerätedetail + Terminal */
function loadScript(src) { return new Promise((res, rej) => { if (document.querySelector(`script[src="${src}"]`)) return res(); const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = rej; document.head.append(s); }); }
function loadCss(href) { if (!document.querySelector(`link[href="${href}"]`)) { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = href; document.head.append(l); } }

export function DeviceDetail({ device: d, actions, back, reload }) {
  const term = useRef(null), ws = useRef(null), box = useRef(null);
  const [out, setOut] = useState('');
  const sshOn = useSsh();
  useEffect(() => () => { try { ws.current && ws.current.close(); term.current && term.current.dispose(); } catch { /* gone */ } }, []);
  if (!d) return html`<div><button class="btn" onClick=${back}>← Zurück</button></div>`;
  const st = deviceState(d);
  const patch = async (body) => { try { await api('/api/devices/' + d.id, { method: 'PATCH', body }); toast('Gespeichert'); await reload(); } catch (e) { toast(e.message); } };
  const openTerm = async () => {
    try {
      const fp = await api(`/api/devices/${d.id}/ssh/fingerprint`);
      if (!fp.trusted) {
        if (!confirm(`Der SSH-Schlüssel von ${d.display_name} ist neu. Stimmt dieser Fingerabdruck?\n\n${fp.fingerprint}`)) return;
        await api(`/api/devices/${d.id}/ssh/trust`, { method: 'POST', body: { fingerprint: fp.fingerprint } });
      }
    } catch (e) { return toast(e.message); }
    loadCss('/static/vendor/xterm.css');
    await loadScript('/static/vendor/xterm.js'); await loadScript('/static/vendor/addon-fit.js');
    if (term.current) term.current.dispose(); box.current.innerHTML = '';
    const t = new window.Terminal({ fontFamily: 'JetBrains Mono, monospace', fontSize: 13, cursorBlink: true, theme: { background: '#000000', foreground: '#EDEDEF', cursor: '#8B9DFF' } });
    const fit = new window.FitAddon.FitAddon(); t.loadAddon(fit); t.open(box.current); fit.fit(); term.current = t;
    const w = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/terminal/' + d.id); w.binaryType = 'arraybuffer'; ws.current = w;
    w.onopen = () => w.send(JSON.stringify({ type: 'resize', cols: t.cols, rows: t.rows }));
    w.onmessage = (e) => t.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
    t.onData((x) => w.readyState === 1 && w.send(new TextEncoder().encode(x)));
    t.onResize(({ cols, rows }) => w.readyState === 1 && w.send(JSON.stringify({ type: 'resize', cols, rows })));
    w.onclose = () => t.write('\r\n[Verbindung getrennt]\r\n');
  };
  const run = async (a) => {
    const model = a.name.includes('Modell') ? prompt('Modellname') : undefined; if (a.name.includes('Modell') && !model) return;
    try { const r = await api(`/api/devices/${d.id}/actions/${encodeURIComponent(a.name)}`, { method: 'POST', body: model ? { model } : {} }); setOut(`Exit ${r.exit}\n${r.stdout}${r.stderr}`); } catch (e) { setOut(e.message); }
  };
  return html`<div>
    <div class="page-h"><button class="btn ghost" onClick=${back}>← Geräte</button><h1>${d.display_name}</h1><span class=${'pill ' + st.tone}><span class=${'dot ' + st.tone}></span>${st.label}</span></div>
    <div class="card"><div class="row">
      <label class="dim">Name <input value=${d.display_name} onChange=${(e) => patch({ display_name: e.target.value })} style="margin-left:6px"/></label>
      <label class="dim">Priorität <select value=${d.priority} onChange=${(e) => patch({ priority: +e.target.value })} style="margin-left:6px">${[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => html`<option value=${n}>${n}</option>`)}</select></label>
      <label class="dim"><input type="checkbox" checked=${d.state === 'active'} onChange=${(e) => patch({ state: e.target.checked ? 'active' : 'paused' })}/> im Pool aktiv</label>
      ${sshOn ? html`<label class="dim">SSH-Nutzer <input value=${d.ssh_user} onChange=${(e) => patch({ ssh_user: e.target.value })} style="width:120px;margin-left:6px"/></label>` : ''}
    </div><div class="dim mono" style="font-size:12px;margin-top:10px">${d.last_ip} · ${d.mac || 'keine MAC'}${d.tailscale_name ? ' · ' + d.tailscale_name : ''}</div></div>
    <div style="margin-top:16px"><${DeviceHardware} d=${d} patch=${patch}/></div>
    ${sshOn ? html`<h2>Schnellaktionen</h2>
    <div class="row">${actions.map((a) => html`<button class="btn" key=${a.name} onClick=${() => run(a)}>${a.name}</button>`)}</div>
    ${out ? html`<pre class="card mono" style="white-space:pre-wrap;margin-top:10px;font-size:12px">${out}</pre>` : ''}
    <h2>Terminal</h2>
    <details class="card" style="margin-bottom:12px"><summary style="cursor:pointer"><b>SSH einrichten</b> <span class="dim">· Anleitung für macOS, Windows und Linux</span></summary><div style="margin-top:12px"><${SshGuide} device=${d}/></div></details>
    <div class="row" style="margin-bottom:10px"><button class="btn pri" onClick=${openTerm} disabled=${!d.ssh_user}><${Icon} name="terminal"/> Terminal öffnen</button>${!d.ssh_user ? html`<span class="dim">Erst oben einen SSH-Nutzer eintragen.</span>` : ''}</div>
    <div id="term" ref=${box}></div>` : html`<p class="dim" style="margin-top:16px">${SSH_OFF_NOTE}</p>`}
    <h2>${sshOn ? 'Modelle, Einrichtung und Inventur' : 'Modelle'}</h2>
    <div class="stack"><${DeviceModels} d=${d}/><${DeviceSetup} d=${d}/><${DeviceInventory} d=${d} onPick=${(g) => patch({ hardware: g })}/></div>
  </div>`;
}

/* ---------------------------------------------------------------- Modelle */
export { Models } from './models.js';
