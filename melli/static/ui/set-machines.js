import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy, shortModel, fmtTime, useSsh, loadSsh, SSH_OFF_NOTE } from './core.js';
import { nf, Field, Section, errMsg, useLoad } from './set-common.js';
import { ShareGuide, SshGuide } from './access.js';

/* ---------------------------------------------------------------- Netz */
export function Network({ reload }) {
  const [s, load] = useLoad(() => api('/api/settings'));
  const [f, setF] = useState(null);
  const sshOn = useSsh();
  useEffect(() => { if (s) setF({ subnet: s.subnet || '', extra_ports: (s.extra_ports || []).join(', '), auto_accept: !!s.auto_accept, arp_poke: s.arp_poke !== false, scan_interval: s.scan_interval || 60, health_s: s.health_s || 10 }); }, [s]);
  if (!f) return html`<div class="dim">Lade …</div>`;
  const save = async () => {
    try {
      await api('/api/settings', { method: 'PUT', body: { subnet: f.subnet || null, extra_ports: f.extra_ports.split(',').map((x) => x.trim()).filter(Boolean).map(Number).filter((n) => n > 0 && n < 65536), auto_accept: f.auto_accept, arp_poke: f.arp_poke, scan_interval: +f.scan_interval || 60, health_s: +f.health_s || 10 } });
      toast('Gespeichert'); load();
    } catch (e) { errMsg(e); }
  };
  return html`<div class="stack"><${Section} title="Netz und Suche" sub="Wo und wie oft Melli nach Maschinen mit LM Studio, Ollama, llama.cpp oder vLLM sucht.">
    <div class="fgrid">
      <${Field} label="Subnetz" hint="Leer = automatisch das Netz dieses Rechners. Beispiel: 192.168.178.0/24"><input value=${f.subnet} onInput=${(e) => setF({ ...f, subnet: e.target.value })} placeholder="192.168.178.0/24"/><//>
      <${Field} label="Zusätzliche Ports" hint="Standard: 1234, 11434, 8080, 8000, 8880, 8188. Weitere kommagetrennt."><input value=${f.extra_ports} onInput=${(e) => setF({ ...f, extra_ports: e.target.value })} placeholder="9000, 5000"/><//>
      <${Field} label="Suche alle … Sekunden"><input type="number" min="15" value=${f.scan_interval} onInput=${(e) => setF({ ...f, scan_interval: e.target.value })}/><//>
      <${Field} label="Erreichbarkeit prüfen alle … Sekunden" hint="Wie schnell ein ausgeschalteter Rechner auffällt."><input type="number" min="3" value=${f.health_s} onInput=${(e) => setF({ ...f, health_s: e.target.value })}/><//></div>
    <label class="row" style="gap:8px;margin:10px 0"><input type="checkbox" checked=${f.arp_poke} onChange=${(e) => setF({ ...f, arp_poke: e.target.checked })}/> Netz leicht anstupsen (füllt die ARP-Tabelle, kein Port-Scan)</label>
    <label class="row" style="gap:8px"><input type="checkbox" checked=${f.auto_accept} onChange=${(e) => setF({ ...f, auto_accept: e.target.checked })}/> <span>Neue Maschinen <b>automatisch aufnehmen</b> <span class="dim">(nur in einem Netz, dem du vertraust)</span></span></label>
    <div class="row" style="margin-top:14px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button><button class="btn" onClick=${async () => { toast('Netz wird geprüft …'); await api('/api/scan', { method: 'POST' }); reload(); }}><${Icon} name="radar"/> Jetzt suchen</button></div><//>
    <${Section} title="Anleitungen" sub="Was auf den Rechnern selbst einmal eingestellt werden muss.">
      <details id="share"><summary style="cursor:pointer"><b>Modell-Server im Netzwerk freigeben</b> <span class="dim">· damit Melli LM Studio und Ollama auf deinen Rechnern findet und nutzen kann</span></summary><div style="margin-top:12px"><${ShareGuide}/></div></details>
      ${sshOn ? html`<details id="ssh" style="margin-top:12px"><summary style="cursor:pointer"><b>SSH einrichten</b> <span class="dim">· damit Melli Terminals öffnen und Maschinen einrichten kann</span></summary><div style="margin-top:12px"><${SshGuide}/></div></details>` : ''}<//>
    <${SshSwitch} s=${s} load=${load}/></div>`;
}

/* F22.7: one switch for everything that runs commands on other machines over SSH or Ansible. */
function SshSwitch({ s, load }) {
  const sshOn = useSsh(), [busy, setBusy] = useState(false);
  const locked = Array.isArray(s?.locked_settings) && s.locked_settings.includes('ssh');
  const set = async (on) => {
    if (!on && !confirm('SSH abschalten? Melli öffnet dann keine Terminals mehr, führt keine Schnellaktionen und keine Einrichtung aus, installiert keinen Agent, fährt keine Rechner per SSH herunter und startet keine Dienste auf anderen Rechnern. Aufwecken bleibt.')) return;
    setBusy(true);
    try { await api('/api/settings', { method: 'PUT', body: { ssh: on ? 'on' : 'off' } }); await loadSsh(true); toast(on ? 'SSH ist eingeschaltet' : 'SSH ist abgeschaltet'); load(); } catch (e) { errMsg(e); }
    setBusy(false);
  };
  return html`<${Section} title="SSH" sub="Mit SSH öffnet Melli Terminals, führt Schnellaktionen und die Einrichtung aus, installiert den Agent, fährt Rechner herunter und startet Dienste auf anderen Rechnern.">
    <label class="row" style="gap:8px"><input type="checkbox" checked=${sshOn} disabled=${busy || locked} onChange=${(e) => set(e.target.checked)}/> <span>Melli darf per SSH auf andere Rechner zugreifen${locked ? html` <span class="dim">(von der Vorlage festgelegt)</span>` : ''}</span></label>
    ${!sshOn ? html`<p class="dim" style="margin:10px 0 0">${SSH_OFF_NOTE}</p>` : ''}<//>`;
}

/* ---------------------------------------------------------------- Sprachdienste nur bei Bedarf */
const ODSTATE = { online: 'läuft', offline: 'aus', degraded: 'gestört' };
export function OnDemand() {
  const [list, load] = useLoad(() => api('/api/ondemand'));
  const [edit, setEdit] = useState({});
  const [busy, setBusy] = useState(null);
  const sshOn = useSsh();
  useEffect(() => { const t = setInterval(load, 15000); return () => clearInterval(t); }, []);
  if (!list) return html`<div class="dim">Lade …</div>`;
  const val = (r, k) => (edit[r.endpoint_id] || {})[k] ?? r[k];
  const set = (r, k, v) => setEdit({ ...edit, [r.endpoint_id]: { ...(edit[r.endpoint_id] || {}), [k]: v } });
  const auto = !list.length || list[0].autostop !== false;
  const setAuto = async (on) => {
    setBusy('auto');
    try {
      await api('/api/ondemand/autostop', { method: 'PUT', body: { enabled: on } });
      toast(on ? 'Melli schaltet Sprachdienste nach der Ruhezeit ohne Anfrage wieder aus.' : 'Sprachdienste bleiben jetzt an, bis du sie selbst ausschaltest.');
      load();
    } catch (e) { errMsg(e); }
    setBusy(null);
  };
  const save = async (r, enabled) => {
    setBusy(r.endpoint_id);
    try {
      const res = await api('/api/ondemand/' + r.endpoint_id, { method: 'PUT', body: { enabled, container: enabled ? (val(r, 'container') || r.last_container || '') : '', idle_min: +val(r, 'idle_min') || 10 } });
      toast(enabled ? `Gespeichert: ${res.container} startet bei Bedarf` : res.note || 'Ausgeschaltet');
      setEdit({ ...edit, [r.endpoint_id]: undefined }); load();
    } catch (e) { errMsg(e); }
    setBusy(null);
  };
  const kind = (t) => (t === 'whisper' ? 'Spracherkennung (Whisper)' : 'Sprachausgabe (TTS)');
  return html`<div class="stack"><${Section} title="Spracherkennung (STT) und Sprachausgabe (TTS) nur bei Bedarf" sub=${'Spracherkennung (Speech-to-Text) und Sprachausgabe (Text-to-Speech) brauchen Arbeitsspeicher, auch wenn niemand spricht. Melli kann sie ausgeschaltet lassen und erst starten, wenn eine Anfrage kommt. Die erste Anfrage dauert dann etwas länger (der Dienst muss erst hochfahren). ' + (auto ? 'Nach der Ruhezeit ohne Anfrage schaltet Melli ihn wieder aus.' : 'Das automatische Ausschalten ist aus: Die Dienste bleiben an, bis du sie selbst ausschaltest.')}>
    ${!list.length ? html`<div class="dim">Kein Sprachdienst im Pool gefunden.</div>` : ''}
    ${list.length ? html`<div class="crow" style="flex-wrap:wrap;gap:10px;margin-bottom:6px"><div class="sp" style="min-width:200px"><b>Automatisch ausschalten bei Inaktivität</b>
        <div class="dim" style="font-size:12px">Melli stoppt einen Dienst erst nach der Ruhezeit ohne Anfrage.</div></div>
      <label class="row" style="gap:6px"><input type="checkbox" checked=${auto} disabled=${busy === 'auto'} onChange=${(e) => setAuto(e.target.checked)}/> <span class="dim">nach Ruhezeit automatisch ausschalten</span></label></div>` : ''}
    ${list.map((r) => html`<div class="crow" key=${r.endpoint_id} style="flex-wrap:wrap;gap:10px"><${Icon} name="power"/>
      <div class="sp" style="min-width:200px"><b>${kind(r.type)}</b> auf ${r.device} <span class="dim">(Port ${r.port})</span>
        <div class="dim" style="font-size:12px">Jetzt: ${r.state && r.state.startsWith('Fehler') ? r.state : (r.state === 'startet' ? 'startet …' : ODSTATE[r.status] || r.status)}${r.enabled && r.idle_left_s != null && r.status === 'online' ? ` · geht in ${Math.ceil(r.idle_left_s / 60)} min aus, wenn keine Anfrage kommt` : ''}</div></div>
      ${!sshOn ? html`<span class="dim">SSH ist abgeschaltet, Melli kann ihn nicht starten oder stoppen</span>${r.enabled ? html`<button class="btn sm" disabled=${busy === r.endpoint_id} onClick=${() => save(r, false)}>„nur bei Bedarf“ beenden</button>` : ''}` : !r.ssh ? html`<span class="dim">braucht SSH-Zugang zum Rechner</span>` : html`
        <label class="row" style="gap:6px"><input type="checkbox" checked=${r.enabled} disabled=${busy === r.endpoint_id} onChange=${(e) => save(r, e.target.checked)}/> nur bei Bedarf</label>
        <label class="row" style="gap:6px">ausschalten nach <input style="width:64px" inputmode="numeric" value=${val(r, 'idle_min')} onInput=${(e) => set(r, 'idle_min', e.target.value)}/> min</label>
        <label class="row" style="gap:6px">Container <input class="mono" style="width:170px" value=${val(r, 'container') || r.last_container || ''} placeholder="über den Port suchen" onInput=${(e) => set(r, 'container', e.target.value)}/></label>
        ${r.enabled ? html`<button class="btn sm" disabled=${busy === r.endpoint_id} onClick=${() => save(r, true)}><${Icon} name="save" size=${13}/> Speichern</button>` : ''}`}</div>`)}
    <p class="dim" style="margin:10px 0 0">Melli findet den Docker-Container über den Port selbst. Ausschalten der Funktion lässt den Dienst so, wie er gerade ist.</p><//></div>`;
}

/* ---------------------------------------------------------------- Strom & Kosten */
export function Power() {
  const [s, load] = useLoad(() => api('/api/settings'));
  const [presets] = useLoad(() => api('/api/hardware/presets'));
  const [f, setF] = useState(null);
  useEffect(() => { if (s) setF({ kwh_price: s.kwh_price ?? 0.35, currency: s.currency || '€', ref: s.ref_price || { name: 'Vergleichspreis (Beispielwert, bitte anpassen)', in: 3, out: 15 } }); }, [s]);
  if (!f) return html`<div class="dim">Lade …</div>`;
  const save = async () => { try { await api('/api/settings', { method: 'PUT', body: { kwh_price: +String(f.kwh_price).replace(',', '.'), currency: f.currency, ref_price: { name: f.ref.name, in: +String(f.ref.in).replace(',', '.'), out: +String(f.ref.out).replace(',', '.') } } }); toast('Gespeichert'); load(); } catch (e) { errMsg(e); } };
  return html`<div class="stack"><${Section} title="Kosten vergleichen" sub="Die Statistik zeigt, was dieselben Tokens bei einem Anbieter gekostet hätten, abzüglich deines Stroms. Trage hier den Anbieter und die Preise ein, die du sonst nutzen würdest.">
    <div class="fgrid"><${Field} label="Vergleich mit"><input value=${f.ref.name} onInput=${(e) => setF({ ...f, ref: { ...f.ref, name: e.target.value } })}/><//><${Field} label="Währung"><input value=${f.currency} style="width:80px" onInput=${(e) => setF({ ...f, currency: e.target.value })}/><//>
      <${Field} label=${`Preis pro 1 Mio. Tokens rein (${f.currency})`}><input value=${f.ref.in} onInput=${(e) => setF({ ...f, ref: { ...f.ref, in: e.target.value } })}/><//><${Field} label=${`Preis pro 1 Mio. Tokens raus (${f.currency})`}><input value=${f.ref.out} onInput=${(e) => setF({ ...f, ref: { ...f.ref, out: e.target.value } })}/><//>
      <${Field} label=${`Strompreis pro kWh (${f.currency})`}><input value=${f.kwh_price} onInput=${(e) => setF({ ...f, kwh_price: e.target.value })}/><//></div>
    <div class="attn busy" style="margin:12px 0 0"><${Icon} name="info" size=${18}/><div class="sp dim">Die vorgegebenen Preise sind nur Beispielwerte. Ersetze sie durch die aktuellen Preise deines Vergleichs-Anbieters, sonst ist die Ersparnis nicht aussagekräftig.</div></div>
    <div class="row" style="margin-top:12px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div><//>
    <${Section} title="Hardware und Stromverbrauch" sub="Wähle bei jedem Gerät (Geräte → Details) die Hardware. Melli schätzt den Strom aus Leerlauf- und Lastleistung. Das sind typische Richtwerte, keine Messung. Eigene Watt-Zahlen kannst du am Gerät eintragen.">
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>Hardware</th><th class="r">Leerlauf</th><th class="r">unter Last</th></tr></thead><tbody>${Object.entries(presets || {}).map(([k, v]) => html`<tr key=${k}><td>${k}</td><td class="r mono">${v.idle_w} W</td><td class="r mono">${v.load_w} W</td></tr>`)}</tbody></table></div><//>
    <${HaPlugs}/></div>`;
}

/* Plugs from Home Assistant: connection (same long-lived token as the MCP server) and which plug feeds which machine. */
const words = (t) => (t || '').toLowerCase().split(/[^a-z0-9äöüß]+/).filter((w) => w.length > 2 && !['steckdose', 'plug', 'switch', 'socket', 'power', 'leistung'].includes(w));
function guess(item, devs) {
  const w = new Set(words(`${item.device} ${item.name} ${item.entity_id}`));
  let best = null, score = 0;
  for (const d of devs) { const n = words(d.display_name).filter((x) => w.has(x)).length; if (n > score) { best = d; score = n; } }
  return best;
}
const fmtW = (w) => (w == null ? '–' : (w >= 100 ? Math.round(w) : Math.round(w * 10) / 10).toString().replace('.', ',') + ' W');

function HaPlugs() {
  const [info, loadInfo] = useLoad(() => api('/api/ha'));
  const [st, loadSt] = useLoad(() => api('/api/settings'));
  const [devs, loadDevs] = useLoad(() => api('/api/devices'));
  const [plugs, setPlugs] = useState(null), [err, setErr] = useState(''), [tok, setTok] = useState(''), [url, setUrl] = useState(null), [test, setTest] = useState(null), [more, setMore] = useState(false);
  useEffect(() => { if (info && url === null) setUrl(info.url || ''); }, [info]);
  const loadPlugs = async () => { setErr(''); try { setPlugs(await api('/api/ha/plugs')); } catch (e) { setPlugs(null); setErr(e.message); } };
  useEffect(() => { if (info && info.has_token) loadPlugs(); }, [info && info.has_token]);
  if (!info || !devs || !st) return html`<div class="dim">Lade …</div>`;
  const save = async () => { try { await api('/api/settings', { method: 'PUT', body: { ha_url: (url || '').trim() || null } }); if (tok.trim()) await api('/api/secrets/ha', { method: 'PUT', body: { token: tok.trim() } }); setTok(''); toast('Gespeichert'); await loadInfo(); setTest(await api('/api/ha/test', { method: 'POST' })); loadPlugs(); } catch (e) { errMsg(e); } };
  const check = async () => { setTest(null); try { setTest(await api('/api/ha/test', { method: 'POST' })); } catch (e) { errMsg(e); } };
  const machines = devs.filter((d) => ['active', 'paused'].includes(d.state) && d.device_class !== 'mobil' && d.device_class !== 'iot');
  const assign = async (item, did) => {
    const key = item.switch || item.power;
    try {
      for (const d of devs) if ((d.ha_switch_entity || d.ha_power_entity) === key && String(d.id) !== String(did)) await api(`/api/devices/${d.id}`, { method: 'PATCH', body: { ha_switch_entity: '', ha_power_entity: '' } });
      if (did) await api(`/api/devices/${did}`, { method: 'PATCH', body: { ha_switch_entity: item.switch || '', ha_power_entity: item.power || '' } });
      toast(did ? 'Zugeordnet. Die Watt-Werte kommen ab jetzt alle 30 Sekunden.' : 'Zuordnung entfernt'); await loadDevs(); loadPlugs();
    } catch (e) { errMsg(e); }
  };
  // one row per plug: switches with a power sensor, then power meters without a switch, then switches without a meter
  let items = [], rest = [];
  if (plugs) {
    const inSwitch = new Set(plugs.switches.flatMap((s) => s.power.map((p) => p.entity_id)));
    for (const s of plugs.switches) (s.power.length ? items : rest).push({ switch: s.entity_id, power: s.power[0] ? s.power[0].entity_id : '', w: s.power[0] ? s.power[0].w : null, on: s.state, name: s.name, device: s.device, area: s.area, entity_id: s.entity_id });
    for (const p of plugs.power) if (!inSwitch.has(p.entity_id)) items.push({ switch: '', power: p.entity_id, w: p.w, on: null, name: p.name, device: p.device, area: p.area, entity_id: p.entity_id });
  }
  const row = (it) => {
    const owner = plugs.assigned[it.switch || it.power], sug = !owner && guess(it, machines);
    return html`<div class="crow" key=${it.entity_id} style="flex-wrap:wrap;gap:10px">
      <div class="sp" style="min-width:180px"><div style="font-weight:600">${it.device || it.name}${it.on ? html` <span class=${'pill' + (it.on === 'on' ? ' ok' : '')}>${it.on === 'on' ? 'an' : it.on === 'off' ? 'aus' : it.on}</span>` : ''}</div>
        <div class="dim mono" style="font-size:12px">${it.area ? it.area + ' · ' : ''}${it.switch || it.power}</div></div>
      <div class="mono" style="min-width:70px;text-align:right">${it.power ? fmtW(it.w) : html`<span class="dim" title="Diese Steckdose misst keinen Strom">kein Messwert</span>`}</div>
      <select aria-label="Gehört zu" value=${owner ? String(owner.id) : ''} onChange=${(e) => assign(it, e.target.value)}><option value="">gehört zu keinem Rechner</option>${machines.map((d) => html`<option value=${String(d.id)} key=${d.id}>${d.display_name}</option>`)}</select>
      ${sug ? html`<button class="btn sm" onClick=${() => assign(it, sug.id)}>Vorschlag: ${sug.display_name}</button>` : ''}</div>`;
  };
  return html`<${Section} title="Steckdosen aus Home Assistant" sub="Hängt ein Rechner an einer Steckdose mit Strommessung, misst Melli den echten Verbrauch statt ihn zu schätzen. Ob Melli die Steckdose auch schalten darf (aufwecken, sicher ausschalten), stellst du beim jeweiligen Rechner ein.">
    <div class="fgrid">
      <${Field} label="Zugriffstoken" hint=${info.has_token ? 'Gespeichert. Nur ausfüllen, um ihn zu ersetzen.' : 'Derselbe langlebige Token wie beim MCP-Server „Home Assistant“ (Home Assistant → Profil → Sicherheit). Wird nie wieder angezeigt.'}><input type="password" autocomplete="off" value=${tok} placeholder=${info.has_token ? '••••••••' : ''} onInput=${(e) => setTok(e.target.value)}/><//>
      <${Field} label="Adresse" hint=${'Leer lassen = automatisch: ' + (info.url_auto || 'http://127.0.0.1:8123')}><input value=${url || ''} placeholder=${info.url_auto || 'http://127.0.0.1:8123'} onInput=${(e) => setUrl(e.target.value)}/><//>
      <${Field} label="Gilt als aus unter (Watt)" hint="Erst darunter schaltet Melli eine Steckdose ab. Hängen Bildschirm oder Lautsprecher mit dran, höher stellen."><input type="number" min="1" defaultValue=${st.plug_off_watts ?? 15} onChange=${async (e) => { try { await api('/api/settings', { method: 'PUT', body: { plug_off_watts: +e.target.value || 15 } }); toast('Gespeichert'); loadSt(); } catch (err) { errMsg(err); } }}/><//></div>
    <div class="row" style="margin-top:12px;gap:10px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button>${info.has_token ? html`<button class="btn" onClick=${check}><${Icon} name="plug"/> Verbindung testen</button>` : ''}
      ${test ? (test.ok ? html`<span class="pill ok">verbunden: ${test.name || 'Home Assistant'} ${test.version}</span>` : html`<span class="pill bad">${test.error}</span>`) : ''}</div>
    ${err ? html`<div class="attn busy" style="margin-top:12px"><${Icon} name="triangle-alert" size=${18}/><div class="sp dim">${err}</div></div>` : ''}
    ${plugs ? html`<div style="margin-top:16px"><div class="row"><h4 class="sp" style="margin:0">Steckdosen mit Strommessung</h4><button class="btn sm" onClick=${loadPlugs} aria-label="Neu laden"><${Icon} name="refresh-cw"/></button></div>
      ${items.length ? items.map(row) : html`<div class="dim" style="margin-top:6px">Home Assistant kennt keine Steckdose mit Strommessung.</div>`}
      ${rest.length ? html`<button class="btn sm" style="margin-top:10px" onClick=${() => setMore(!more)}>${more ? 'Weniger' : `Weitere Schalter ohne Strommessung (${rest.length})`}</button>${more ? rest.map(row) : ''}` : ''}</div>` : ''}<//>`;
}
