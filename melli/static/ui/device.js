import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy, fmtTime, useSsh } from './core.js';

const Field = ({ label, hint, children }) => html`<label class="field"><span class="fl">${label}</span>${children}${hint ? html`<span class="dim fh">${hint}</span>` : ''}</label>`;

/* Hardware, wake-up and scan behaviour of one machine. Saves on change, like the rest of the device page. */
export function DeviceHardware({ d, patch }) {
  const [presets, setPresets] = useState({});
  useEffect(() => { api('/api/hardware/presets').then(setPresets).catch(() => {}); }, []);
  const preset = presets[d.hardware];
  const num = (v) => (v === '' || v == null ? null : +String(v).replace(',', '.'));
  return html`<div class="card sec"><h3>Hardware und Aufwecken</h3>
    <p class="dim" style="margin:2px 0 12px">Die Hardware bestimmt die Stromschätzung in der Statistik. Aufwecken per Wake-on-LAN braucht die MAC-Adresse und eine aktivierte Option im BIOS.</p>
    <div class="fgrid">
      <${Field} label="Hardware" hint="Wähle eine Vorlage oder schreibe frei, z. B. „RTX 3090“."><input list="hwlist" defaultValue=${d.hardware || ''} placeholder="z. B. RTX 3090" onChange=${(e) => patch({ hardware: e.target.value })}/><datalist id="hwlist">${Object.keys(presets).map((k) => html`<option value=${k} key=${k}/>`)}</datalist><//>
      <${Field} label="Leerlauf (Watt)" hint=${preset ? `Vorlage: ${preset.idle_w} W` : 'leer = Vorlage'}><input type="number" min="0" defaultValue=${d.watts_idle ?? ''} onChange=${(e) => patch({ watts_idle: num(e.target.value) })}/><//>
      <${Field} label="Unter Last (Watt)" hint=${preset ? `Vorlage: ${preset.load_w} W` : 'leer = Vorlage'}><input type="number" min="0" defaultValue=${d.watts_load ?? ''} onChange=${(e) => patch({ watts_load: num(e.target.value) })}/><//>
      <${Field} label="Speicher für Modelle (GB)" hint="Grafikspeicher, beim Mac ca. ¾ des Arbeitsspeichers. Leer = aus Hardware schätzen. Für die Modell-Empfehlungen."><input type="number" min="0" step="1" defaultValue=${d.mem_gb ?? ''} placeholder="z. B. 24" onChange=${(e) => patch({ mem_gb: num(e.target.value) })}/><//>
      <${Field} label="MAC-Adresse"><input class="mono" defaultValue=${d.mac || ''} placeholder="aa:bb:cc:dd:ee:ff" onChange=${(e) => patch({ mac: e.target.value.trim().toLowerCase() || null })}/><//>
      <${Field} label="Prüfen"><select defaultValue=${d.scan_policy || 'auto'} onChange=${(e) => patch({ scan_policy: e.target.value })}><option value="auto">automatisch (empfohlen)</option><option value="immer">immer prüfen</option><option value="nie">nie prüfen</option></select><//>
      <${Field} label="Art"><select defaultValue=${d.device_class} onChange=${(e) => patch({ device_class: e.target.value })}><option value="rechner">Rechner</option><option value="mobil">Handy / Tablet</option><option value="iot">IoT-Gerät</option><option value="unbekannt">unbekannt</option></select><//></div>
    <${DevicePower} d=${d} patch=${patch}/>
    <${DeviceAgent} d=${d}/>
    <div class="row" style="margin-top:12px;gap:22px">
      <label class="row" style="gap:6px"><input type="checkbox" defaultChecked=${!!d.wol_enabled} onChange=${(e) => patch({ wol_enabled: e.target.checked })}/> Wake-on-LAN erlaubt</label>
      <label class="row" style="gap:6px"><input type="checkbox" defaultChecked=${!!d.auto_wake} onChange=${(e) => patch({ auto_wake: e.target.checked })}/> Bei Anfrage automatisch aufwecken <span class="dim">(bis 120 s warten)</span></label></div></div>`;
}

/* The Melli agent: installed over SSH, reports busy (games, listed programs, video), battery and GPU. */
function DeviceAgent({ d }) {
  const [busy, setBusy] = useState(''), [res, setRes] = useState(null);
  const sshOn = useSsh();
  if (!sshOn || d.device_class === 'mobil' || d.device_class === 'iot') return null;   // F22.7: installed over SSH
  const inst = d.agent_installed, seen = d.agent_seen, ago = seen ? Math.round(Date.now() / 1000 - seen) : null;
  const run = async (method) => {
    if (method === 'DELETE' && !confirm(`Melli-Agent von ${d.display_name} entfernen?`)) return;
    setBusy(method === 'DELETE' ? 'Entferne …' : 'Installiere … (bis zu einer Minute)'); setRes(null);
    try { const r = await api(`/api/devices/${d.id}/agent`, { method }); setRes(r); toast(r.note); } catch (e) { setRes({ ok: false, note: e.message }); toast(e.message); }
    setBusy('');
  };
  const state = d.agent_fresh ? html`<span class="pill ok">meldet sich</span> <span class="dim">vor ${ago} s · ${d.usage_state}${d.usage_reason ? ' (' + d.usage_reason + ')' : ''}</span>`
    : inst ? html`<span class="pill busy">installiert, meldet sich nicht</span> <span class="dim">${inst.started === 'läuft' ? (seen ? 'zuletzt ' + fmtTime(seen) : '') : 'startet bei der nächsten Anmeldung'}</span>`
    : html`<span class="pill">nicht installiert</span>`;
  return html`<div style="margin-top:14px;border-top:1px solid var(--line);padding-top:12px">
    <div class="row" style="gap:10px;flex-wrap:wrap"><${Icon} name="activity" size=${16}/><b>Melli-Agent</b><span class="sp">${state}</span></div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">Ein kleines Programm auf dem Rechner. Es meldet, ob ein Spiel, ein Programm aus der Liste (Steam, Blender, Resolve …) oder ein Video läuft, dazu Akku und Grafikkarte. Dann bekommt der Rechner keine Anfragen und wird nicht ausgeschaltet. Tippen oder Surfen erkennt es nicht.</p>
    <div class="row" style="margin-top:10px;gap:10px;flex-wrap:wrap">
      <button class="btn sm" disabled=${!!busy || !d.ssh_user} onClick=${() => run('POST')}><${Icon} name="download" size=${14}/> ${inst ? 'Agent aktualisieren' : 'Agent installieren'}</button>
      ${inst ? html`<button class="btn sm ghost" disabled=${!!busy} onClick=${() => run('DELETE')}><${Icon} name="trash-2" size=${14}/> Entfernen</button>` : ''}
      ${!d.ssh_user ? html`<span class="dim" style="font-size:13px">Braucht einen SSH-Nutzer (oben eintragen).</span>` : ''}
      ${busy ? html`<span class="dim">${busy}</span>` : res ? html`<span class=${'pill' + (res.ok ? ' ok' : ' bad')} style="white-space:normal">${res.note}</span>` : ''}</div></div>`;
}

/* Plug from Home Assistant: live watts, how to wake, safe switch-off and what the machine needs for it. */
const KIND = { wake: 'Aufgeweckt', 'auto-wake': 'Aufgeweckt für Anfrage', 'wake-failed': 'Aufwecken fehlgeschlagen', 'wake-no-server': 'Aufgeweckt, aber kein Server', 'auto-off': 'Ausschalten', 'auto-off-failed': 'Nicht ausgeschaltet', suspend: 'Schlafen gelegt', 'suspend-failed': 'Nicht schlafen gelegt' };
function DevicePower({ d, patch }) {
  const sshOn = useSsh();
  const pn = d.power_now || {}, plug = !!d.ha_switch_entity, via = d.wake_via || 'wol';
  if (!d.ha_power_entity && !plug) return html`<div class="dim" style="margin-top:12px;font-size:13px"><${Icon} name="plug" size=${14}/> Hängt dieser Rechner an einer Steckdose mit Strommessung? Zuordnen unter Einstellungen → Strom & Kosten. Dann kann Melli ihn auch über die Steckdose einschalten und sicher ausschalten.</div>`;
  const off = async () => { if (!confirm(`${d.display_name} jetzt herunterfahren und danach die Steckdose ausschalten?\n\nLäuft er, fährt Melli ihn herunter (Windows zeigt 1 Minute vorher eine Meldung) und schaltet den Strom erst ab, wenn er aus ist. Ist er schon aus oder im Standby, geht die Steckdose sofort aus.`)) return; try { toast((await api(`/api/devices/${d.id}/switch-off`, { method: 'POST' })).note); } catch (e) { toast(e.message); } };
  const sudo = `${d.ssh_user || 'NUTZER'} ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /sbin/shutdown -h now`;
  const usesPlug = plug && via !== 'wol';
  return html`<div style="margin-top:14px;border-top:1px solid var(--line);padding-top:12px">
    <div class="row" style="gap:10px"><${Icon} name="plug" size=${16}/><span class="sp">Steckdose <span class="mono dim">${d.ha_switch_entity || d.ha_power_entity}</span>${pn.on != null ? html` <span class=${'pill' + (pn.on ? ' ok' : '')}>${pn.on ? 'an' : 'aus'}</span>` : ''}</span>
      ${d.ha_power_entity ? html`<b class="mono">${pn.w != null ? Math.round(pn.w) + ' W' : pn.error ? '' : '…'}</b>` : html`<span class="dim">misst keinen Strom</span>`}${pn.error ? html`<span class="pill bad" title=${pn.error}>kein Messwert</span>` : ''}</div>
    <div class="fgrid" style="margin-top:10px">
      <${Field} label="Aufwecken über" hint=${plug ? 'Mit Steckdose startet der Rechner, wenn im BIOS „Nach Stromausfall einschalten“ aktiv ist.' : 'Für die Steckdose erst eine Steckdose mit Schalter zuordnen.'}><select value=${via} onChange=${(e) => patch({ wake_via: e.target.value })}>
        <option value="wol">Wake-on-LAN</option><option value="plug" disabled=${!plug}>Steckdose einschalten</option><option value="both" disabled=${!plug}>Steckdose + Wake-on-LAN</option></select><//>
      <${Field} label="Ausschalten nach … Minuten ohne Anfrage" hint=${!d.switch_off_ok ? d.switch_off_why : !d.agent_fresh ? 'Braucht den Melli-Agent (unten): ohne ihn weiß Melli nicht, ob gerade ein Spiel oder Video läuft, und schaltet nie von selbst aus. Der Knopf geht trotzdem.' : 'Leer = nie. Nur ohne Spiel, Video oder Programm aus der Liste. Tippen oder Surfen sieht Melli nicht, Windows warnt aber 1 Minute vorher. Melli fährt herunter und schaltet die Steckdose erst bei fast null Watt aus.'}><input type="number" min="0" disabled=${!d.switch_off_ok} defaultValue=${d.sleep_after_min ?? ''} placeholder="nie" onChange=${(e) => patch({ sleep_after_min: e.target.value === '' ? null : +e.target.value })}/><//></div>
    <div class="row" style="margin-top:10px;gap:10px;flex-wrap:wrap">
      ${d.switch_off_ok ? html`<button class="btn sm" disabled=${!!d.switching_off} onClick=${off}><${Icon} name="power" size=${14}/> ${d.switching_off ? 'Läuft: ' + d.switching_off + ' …' : 'Jetzt sicher ausschalten'}</button>` : ''}
      ${d.power_last ? html`<span class="dim" style="font-size:13px">${KIND[d.power_last.kind] || d.power_last.kind} · ${fmtTime(d.power_last.ts)}${d.power_last.detail ? ': ' + d.power_last.detail : ''}</span>` : ''}</div>
    ${usesPlug || d.sleep_after_min ? html`<details style="margin-top:10px"><summary class="dim" style="cursor:pointer">Was der Rechner dafür braucht</summary><ol class="dim" style="font-size:13px;line-height:1.6;margin:8px 0 0 18px;padding:0">
      ${usesPlug ? html`<li><b>BIOS:</b> „Restore on AC Power Loss“ bzw. „Nach Stromausfall“ auf <b>Einschalten</b>. Sonst bleibt er nach „Steckdose an“ aus und nur Wake-on-LAN hilft.</li>` : ''}
      <li><b>Automatische Anmeldung</b> im Betriebssystem (Windows: <span class="mono">netplwiz</span>, Mac: Benutzer und Gruppen, Linux: Anmeldebildschirm). LM Studio startet sonst erst, wenn sich jemand anmeldet.</li>
      <li><b>LM Studio:</b> „Server beim Anmelden starten“ aktivieren (Ollama läuft unter Linux von selbst).</li>
      ${sshOn && (d.sleep_after_min || d.switch_off_ok) ? html`<li><b>Herunterfahren per SSH:</b> SSH-Nutzer ${d.ssh_user ? html`<span class="pill ok">${d.ssh_user}</span>` : html`<span class="pill busy">fehlt</span>`}. Windows braucht nichts weiter. Linux/Mac: Herunterfahren ohne Passwort erlauben, mit <span class="mono">sudo visudo -f /etc/sudoers.d/melli</span> diese Zeile eintragen:
        <div class="row" style="gap:8px;margin-top:4px"><code class="mono" style="font-size:12px;overflow-wrap:anywhere">${sudo}</code><button class="btn sm" onClick=${() => copy(sudo)}><${Icon} name="copy" size=${12}/></button></div></li>` : ''}
      <li>Beim ersten Aufwecken prüft Melli, ob alles klappt. Hat der Rechner Strom, aber kein Server antwortet, steht das oben.</li></ol></details>` : ''}</div>`;
}

/* Read-only look at the machine (F14.1). */
export function DeviceInventory({ d, onPick }) {
  const [r, setR] = useState(null), [busy, setBusy] = useState(false);
  if (!useSsh()) return null;                                                          // F22.7: reads over SSH
  const run = async () => { setBusy(true); try { setR(await api(`/api/devices/${d.id}/inventory`, { method: 'POST' })); } catch (e) { toast(e.message); } setBusy(false); };
  return html`<div class="card sec"><div class="row"><div class="sp"><h3>Inventur</h3><p class="dim" style="margin:2px 0 0">Liest nur: Betriebssystem, Prozessor, Speicher, Grafikkarte und welche Werkzeuge installiert sind. Ändert nichts.</p></div>
    <button class="btn" disabled=${busy || !d.ssh_user} onClick=${run}><${Icon} name="search" size=${14}/>${busy ? 'Lese …' : 'Inventur lesen'}</button></div>
    ${!d.ssh_user ? html`<div class="dim" style="margin-top:8px">Erst oben einen SSH-Nutzer eintragen.</div>` : ''}
    ${r ? html`<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px 24px;margin-top:14px">
      <div><span class="dim">System</span><div>${r.os}</div></div><div><span class="dim">Prozessor</span><div>${r.cpus} Kerne · ${r.cpu}</div></div><div><span class="dim">Arbeitsspeicher</span><div class="mono">${Math.round(r.mem_total_mb / 1024)} GB (frei ${Math.round(r.mem_available_mb / 1024 * 10) / 10} GB)</div></div>
      <div><span class="dim">Festplatte</span><div class="mono">${r.disk_total_gb} GB (frei ${r.disk_free_gb} GB)</div></div><div style="grid-column:1/-1"><span class="dim">Grafik</span>${(r.gpus || []).length || r.gpu ? html`<div>${[...(r.gpu ? [r.gpu.split(',')[0]] : []), ...(r.gpus || []).filter((g) => !(r.gpu || '').includes(g))].map((g) => html`<div class="row" style="gap:10px;margin:4px 0" key=${g}><span class="mono">${g}</span>${onPick ? html`<button class="btn sm" onClick=${() => onPick(g)}>Als Hardware übernehmen</button>` : ''}</div>`)}</div>` : html`<div>keine erkannt</div>`}</div>
      <div style="grid-column:1/-1"><span class="dim">Werkzeuge</span><div>${Object.entries(r.tools).map(([k, v]) => html`<span class=${'pill ' + (v ? 'ok' : '')} key=${k} style="margin:3px 6px 3px 0">${v ? '✓' : '✗'} ${k}</span>`)}</div></div>
      ${(r.notes || []).length ? html`<div style="grid-column:1/-1" class="dim">${r.notes.join(' · ')}</div>` : ''}</div>` : ''}</div>`;
}

/* One-click setup with Ansible: always a dry run first, applying needs the machine's name typed in (F14, N15). */
export function DeviceSetup({ d }) {
  const [bs, setBs] = useState({}), [sel, setSel] = useState({ opencode_config: true }), [out, setOut] = useState(''), [busy, setBusy] = useState(false);
  const sshOn = useSsh();
  useEffect(() => { api('/api/setup/bausteine').then(setBs).catch(() => {}); }, [sshOn]);
  if (!sshOn) return null;                                                             // F22.7: Ansible goes over SSH
  const chosen = Object.keys(sel).filter((k) => sel[k]);
  const ROOT = ['tmux', 'ollama', 'wol', 'firewall', 'sleep_sudo', 'tailscale'];
  const run = async (opts) => {
    if (!chosen.length) return toast('Wähle mindestens einen Baustein');
    const body = { bausteine: chosen, ...opts };
    if (!body.check) { const c = prompt(`Zur Bestätigung den Gerätenamen eingeben: ${d.display_name}`); if (c === null) return; body.confirm = c; }
    if (chosen.some((k) => ROOT.includes(k))) { const pw = prompt('sudo-Passwort (wird nicht gespeichert, nur für diesen Lauf):'); if (pw) body.sudo_password = pw; }
    setBusy(true); setOut('…');
    try {
      const r = await fetch(`/api/devices/${d.id}/setup`, { method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
      if (!r.ok) { const j = await r.json().catch(() => ({})); setOut(j.detail || String(r.status)); setBusy(false); return; }
      const rd = r.body.getReader(), dec = new TextDecoder(); let acc = '';
      for (;;) { const { done, value } = await rd.read(); if (done) break; acc += dec.decode(value); setOut(acc); }
    } catch (e) { setOut(e.message); }
    setBusy(false);
  };
  return html`<div class="card sec"><h3>Einrichtung</h3>
    <p class="dim" style="margin:2px 0 12px">Richtet diese Maschine für den Pool ein. Erst ein Probelauf, der zeigt, was sich ändern würde. GPU-Treiber, CUDA und Systemupdates werden nie angefasst.</p>
    <div>${Object.entries(bs).map(([k, l]) => html`<label class="row" style="gap:8px;margin:6px 0" key=${k}><input type="checkbox" checked=${!!sel[k]} onChange=${(e) => setSel({ ...sel, [k]: e.target.checked })}/> <span>${l}</span></label>`)}</div>
    <div class="row" style="margin-top:12px"><button class="btn" disabled=${busy || !d.ssh_user} onClick=${() => run({ check: true })}><${Icon} name="search" size=${14}/> Probelauf</button>
      <button class="btn pri" disabled=${busy || !d.ssh_user} onClick=${() => run({ check: false })}><${Icon} name="wrench" size=${14}/> Ausführen</button>
      <button class="btn danger" disabled=${busy || !d.ssh_user} onClick=${() => run({ check: false, remove: true })}>Entfernen</button></div>
    ${out ? html`<pre class="mono term-out">${out}</pre>` : ''}</div>`;
}

/* Load / unload models by hand. Busy machines warn first, because loading stalls what already runs there. */
export function DeviceModels({ d }) {
  const [data, setData] = useState(null), [busy, setBusy] = useState(''), [err, setErr] = useState('');
  const load = async () => { try { setData(await api(`/api/devices/${d.id}/models`)); setErr(''); } catch (e) { setErr(e.message); } };
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, [d.id]);
  const act = async (srv, m, action) => {
    const key = srv.endpoint_id + m.id; setBusy(key);
    const body = { endpoint_id: srv.endpoint_id, model: m.id };
    for (;;) {
      try { await api(`/api/devices/${d.id}/models/${action}`, { method: 'POST', body }); toast(action === 'load' ? `${m.name} geladen` : `${m.name} entladen`); break; }
      catch (e) { if (/Trotzdem fortfahren/.test(e.message) && !body.confirm && confirm(e.message)) { body.confirm = true; continue; } if (!/Trotzdem fortfahren/.test(e.message)) toast(e.message); break; }
    }
    setBusy(''); load();
  };
  const loadedGb = data ? data.servers.flatMap((s) => s.models).filter((m) => m.loaded).reduce((a, m) => a + m.size_gb, 0) : 0;
  return html`<div class="card sec"><div class="row"><div class="sp"><h3>Modelle auf dieser Maschine</h3><p class="dim" style="margin:2px 0 0">Laden und Entladen von Hand. Melli lädt nie von selbst Modelle auf deinen Rechnern.</p></div></div>
    ${err ? html`<div class="dim" style="margin-top:8px">${err}</div>` : ''}
    ${data && data.running ? html`<div class="pill warn" style="margin-top:10px">Gerade laufen ${data.running} Anfragen. Laden oder Entladen bremst sie aus.</div>` : ''}
    ${data ? html`<p class="dim" style="margin:10px 0 0">Geladen: <b>${Math.round(loadedGb * 10) / 10} GB</b> Modellgewicht. Der Grafikspeicher (VRAM) kommt noch dazu für den Kontext. Ein weiteres großes Modell passt nur, wenn Platz bleibt, sonst entlädt LM Studio selbst oder meldet einen Fehler.</p>` : ''}
    ${(data?.servers || []).map((srv) => html`<div key=${srv.endpoint_id} style="margin-top:12px"><div class="dim" style="margin-bottom:4px">${srv.server_type === 'lmstudio' ? 'LM Studio' : srv.server_type === 'ollama' ? 'Ollama' : srv.server_type}</div>
      ${srv.error ? html`<div class="dim">${srv.error}</div>` : ''}
      ${srv.models.filter((m) => m.kind !== 'embedding' || m.loaded).concat(srv.models.filter((m) => m.kind === 'embedding' && !m.loaded)).map((m) => html`<div class="row" style="gap:10px;padding:8px 0;border-top:1px solid var(--line);flex-wrap:wrap" key=${m.id}>
        <div class="sp" style="min-width:0"><div style="overflow-wrap:anywhere">${m.name}</div><div class="dim" style="font-size:12.5px">${m.size_gb} GB${m.kind === 'embedding' ? ' · Embedding' : ''}${m.loaded && m.ctx_loaded ? ` · Kontext ${m.ctx_loaded.toLocaleString('de-DE')}` : ''}</div></div>
        ${m.loaded ? html`<span class="pill ok">geladen</span><button class="btn sm" disabled=${busy === srv.endpoint_id + m.id} onClick=${() => act(srv, m, 'unload')}>${busy === srv.endpoint_id + m.id ? '…' : 'Entladen'}</button>`
          : html`<button class="btn sm" disabled=${busy === srv.endpoint_id + m.id} onClick=${() => act(srv, m, 'load')}>${busy === srv.endpoint_id + m.id ? 'Lädt …' : 'Laden'}</button>`}</div>`)}</div>`)}
    ${!data && !err ? html`<div class="dim" style="margin-top:10px">Lese …</div>` : ''}</div>`;
}
