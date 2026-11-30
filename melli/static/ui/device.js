import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast } from './core.js';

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
      <${Field} label="MAC-Adresse"><input class="mono" defaultValue=${d.mac || ''} placeholder="aa:bb:cc:dd:ee:ff" onChange=${(e) => patch({ mac: e.target.value.trim().toLowerCase() || null })}/><//>
      <${Field} label="Prüfen"><select defaultValue=${d.scan_policy || 'auto'} onChange=${(e) => patch({ scan_policy: e.target.value })}><option value="auto">automatisch (empfohlen)</option><option value="immer">immer prüfen</option><option value="nie">nie prüfen</option></select><//>
      <${Field} label="Art"><select defaultValue=${d.device_class} onChange=${(e) => patch({ device_class: e.target.value })}><option value="rechner">Rechner</option><option value="mobil">Handy / Tablet</option><option value="iot">IoT-Gerät</option><option value="unbekannt">unbekannt</option></select><//></div>
    <div class="row" style="margin-top:12px;gap:22px">
      <label class="row" style="gap:6px"><input type="checkbox" defaultChecked=${!!d.wol_enabled} onChange=${(e) => patch({ wol_enabled: e.target.checked })}/> Wake-on-LAN erlaubt</label>
      <label class="row" style="gap:6px"><input type="checkbox" defaultChecked=${!!d.auto_wake} onChange=${(e) => patch({ auto_wake: e.target.checked })}/> Bei Anfrage automatisch aufwecken <span class="dim">(bis 120 s warten)</span></label></div></div>`;
}

/* Read-only look at the machine (F14.1). */
export function DeviceInventory({ d, onPick }) {
  const [r, setR] = useState(null), [busy, setBusy] = useState(false);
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
  useEffect(() => { api('/api/setup/bausteine').then(setBs).catch(() => {}); }, []);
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
