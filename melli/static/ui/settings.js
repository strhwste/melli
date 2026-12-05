import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy, shortModel, fmtTime } from './core.js';
import { Addresses, PhoneSignIn, PasswordForm, SshGuide, ShareGuide } from './access.js';
import { KidAccess } from './profiles.js';
import { Skills } from './skills.js';
import { About, Review } from './about.js';

/* Settings live inside the app now (no more hidden classic page). Every section saves on its own and says so. */

const nf = new Intl.NumberFormat('de-DE');
const Field = ({ label, hint, children }) => html`<label class="field"><span class="fl">${label}</span>${children}${hint ? html`<span class="dim fh">${hint}</span>` : ''}</label>`;
const Section = ({ title, sub, children, actions }) => html`<div class="card sec"><div class="row" style="align-items:flex-start"><div class="sp"><h3>${title}</h3>${sub ? html`<p class="dim" style="margin:2px 0 0">${sub}</p>` : ''}</div>${actions || ''}</div><div class="secb">${children}</div></div>`;
const errMsg = (e) => toast(e.message || 'Fehler');

function useLoad(fn, deps = []) {
  const [v, setV] = useState(null);
  const load = async () => { try { setV(await fn()); } catch (e) { if (e.message !== 'login') errMsg(e); } };
  useEffect(() => { load(); }, deps);
  return [v, load, setV];
}

/* ---------------------------------------------------------------- Allgemein */
function General({ client, demo, setDemo, logout, openExplain, reload }) {
  const [show, setShow] = useState(false), key = client.api_key || '';
  const [net] = useLoad(() => api('/api/network'));
  const secure = window.isSecureContext;
  return html`<div class="stack">
    <${Section} title="Adressen" sub="Unter diesen Adressen erreichst du Melli und die Schnittstelle für deine Tools. Zum Kopieren antippen, mit „QR“ ans Handy.">
      <${Addresses} net=${net} client=${client}/><//>
    <${Section} title="Auf dem Handy anmelden" sub="Statt das Passwort auf dem kleinen Bildschirm abzutippen."><${PhoneSignIn} net=${net}/><//>
    <${Section} title="Schlüssel für deine Tools" sub="Trage in OpenCode, Claude Code & Co. die Adresse oben und diesen Schlüssel ein. Weitere Schlüssel (je Tool oder Person) legst du unter „Zugang“ an.">
      <div class="kv"><span class="dim">Standard-Schlüssel</span><code class="mono">${key ? (show ? key : key.slice(0, 7) + '••••••••••') : 'wird erzeugt …'}</code><button class="btn sm" onClick=${() => setShow(!show)}><${Icon} name=${show ? 'eye-off' : 'eye'} size=${13}/></button><button class="btn sm" onClick=${() => copy(key, 'Schlüssel kopiert')}><${Icon} name="copy" size=${13}/></button>
        <button class="btn sm" onClick=${async () => { if (!confirm('Neuen Standard-Schlüssel erzeugen? Tools mit dem alten Schlüssel verlieren den Zugang, bis du den neuen einträgst.')) return; try { await api('/api/keys/default/rotate', { method: 'POST' }); toast('Neuer Schlüssel erzeugt'); reload(); } catch (e) { toast(e.message); } }}><${Icon} name="refresh-cw" size=${13}/> Neu erzeugen</button></div><//>
    <${Section} title="Passwort ändern" sub="Das Passwort für diese Oberfläche."><${PasswordForm}/><//>
    <${Section} title="Als App installieren" sub="Melli lässt sich wie eine App auf den Startbildschirm legen.">
      <div class="dim"><b>iPhone/iPad:</b> Teilen-Symbol → „Zum Home-Bildschirm“. <b>Android/Chrome:</b> Menü → „App installieren“.</div>
      ${secure ? html`<div class="pill ok" style="margin-top:10px"><${Icon} name="lock" size=${12}/> Diese Seite ist über https geöffnet, die Installation ist möglich.</div>` : html`<div class="attn busy" style="margin:12px 0 0"><${Icon} name="lock" size=${20}/><div class="sp"><b>Diese Seite ist gerade ohne https geöffnet</b><div class="dim">Android und Chrome bieten die Installation nur über eine sichere Adresse an. Öffne Melli über die https-Adresse oben (Tailscale). Das iPhone legt die Seite auch ohne https mit Icon ab.</div></div></div>`}<//>
    <${Section} title="Über Melli">
      <div class="row" style="align-items:flex-start;gap:16px"><img src="/static/icons/icon-192.png" alt="" style="width:64px;height:64px;border-radius:14px;flex:none"/><div class="sp" style="line-height:1.6"><b>Warum „Melli“?</b> Benannt nach <b>Melli Beese</b> (1886–1925), der ersten Frau in Deutschland mit Flugzeugführerschein (1911), die später eine eigene Flugschule gründete. Wie eine Pilotin bringt Melli jede Anfrage sicher ans Ziel, und das Logo ist ihre <b>Rumpler Taube</b> von oben, mit den Maschinen deines Pools an Flügelspitzen und Heck. Als Abkürzung: <i>Multi-Endpoint LLM Load Interface</i>. Der Verbund heißt <b>Stinson</b>, nach Katherine Stinson, die 1913 als erste Frau Post flog, so wie dort Anfragen zwischen Instanzen hin und her fliegen.</div></div><//>
    <${Section} title="Anderes">
      <div class="row"><button class="btn" onClick=${openExplain}><${Icon} name="circle-help"/> Wie entscheidet Melli?</button>
        <label class="dim row" style="gap:6px"><input type="checkbox" checked=${demo} onChange=${(e) => setDemo(e.target.checked)}/> Demo-Anfragen zeigen (nur zur Ansicht)</label><span class="sp"></span>
        <button class="btn danger" onClick=${logout}><${Icon} name="log-out"/> Abmelden</button></div><//></div>`;
}

/* ---------------------------------------------------------------- Netz */
function Network({ reload }) {
  const [s, load] = useLoad(() => api('/api/settings'));
  const [f, setF] = useState(null);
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
    <div class="row" style="margin-top:14px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button><button class="btn" onClick=${async () => { toast('Netz wird geprüft …'); await api('/api/scan', { method: 'POST' }); reload(); }}><${Icon} name="radar"/> Jetzt suchen</button></div><//></div>`;
}

/* ---------------------------------------------------------------- Zugang: Clients + Schlüssel */
function Access() {
  const [clients, loadC] = useLoad(() => api('/api/clients'));
  const [keys, loadK] = useLoad(() => api('/api/keys'));
  const [s, loadS] = useLoad(() => api('/api/settings'));
  const [newKey, setNewKey] = useState(null), [alias, setAlias] = useState(''), [local, setLocal] = useState(false), [pat, setPat] = useState(null);
  useEffect(() => { if (s && pat === null) setPat((s.app_patterns || []).map((p) => p.join(' => ')).join('\n')); }, [s]);
  const rename = async (c, name) => { try { await api('/api/clients/' + encodeURIComponent(c.ip), { method: 'PUT', body: { name, note: c.note || '' } }); toast('Name gespeichert'); loadC(); } catch (e) { errMsg(e); } };
  const create = async () => { try { const r = await api('/api/keys', { method: 'POST', body: { alias: alias || 'client', local_only: local } }); setNewKey(r.key); setAlias(''); loadK(); } catch (e) { errMsg(e); } };
  const setFilter = async (k, on) => { try { await api('/api/keys/' + encodeURIComponent(k.id) + '/toolfilter', { method: 'PUT', body: { on } }); toast(on ? 'Vorfiltern an' : 'Vorfiltern aus'); loadK(); } catch (e) { errMsg(e); } };
  const saveTopK = async (v) => { try { await api('/api/settings', { method: 'PUT', body: { tool_filter: { top_k: Math.min(64, Math.max(3, +v || 12)) } } }); toast('Gespeichert'); loadS(); } catch (e) { errMsg(e); } };
  const del = async (k) => { if (!confirm(`Schlüssel „${k.alias || k.token}“ löschen? Tools, die ihn nutzen, verlieren den Zugang.`)) return; try { await api('/api/keys/' + encodeURIComponent(k.id), { method: 'DELETE' }); toast('Schlüssel gelöscht'); loadK(); } catch (e) { errMsg(e); } };
  const savePat = async () => {
    const list = pat.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => l.split('=>').map((x) => x.trim()));
    if (list.some((p) => p.length !== 2 || !p[0] || !p[1])) return toast('Jede Zeile: muster => Name');
    try { await api('/api/settings', { method: 'PUT', body: { app_patterns: list } }); toast('Gespeichert'); loadS(); } catch (e) { errMsg(e); }
  };
  return html`<div class="stack">
    <${Section} title="Wer fragt" sub="Melli erkennt Absender an der IP-Adresse. Gib einer IP einen Namen, dann erscheint er in Fluss, Protokoll und Statistik.">
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>IP</th><th>Name</th><th>erkannte Apps</th><th class="r">Anfragen</th><th>zuletzt</th></tr></thead><tbody>
        ${(clients || []).map((c) => html`<tr key=${c.ip}><td class="mono">${c.ip}</td><td><input defaultValue=${c.name} placeholder="Name vergeben" style="min-width:150px" onChange=${(e) => rename(c, e.target.value)}/></td>
          <td>${[...new Set(c.apps)].map((a) => html`<span class="pill acc" key=${a} style="margin-right:4px">${a}</span>`)}</td><td class="r mono">${nf.format(c.calls)}</td><td class="mono dim">${c.last ? fmtTime(c.last) : '–'}</td></tr>`)}
        ${clients && !clients.length ? html`<tr><td colspan="5" class="empty">Noch kein Client hat Melli genutzt.</td></tr>` : ''}</tbody></table></div><//>
    <${Section} title="Apps erkennen" sub="Aus dem User-Agent. Pro Zeile: Suchmuster (regulärer Ausdruck, Kleinbuchstaben) => Name. Von oben nach unten, die erste passende Zeile gewinnt. Tools können ihren Namen auch selbst mit dem Header X-Melli-Client mitschicken, der hat immer Vorrang.">
      <textarea rows="8" class="mono" style="width:100%" value=${pat ?? ''} onInput=${(e) => setPat(e.target.value)} placeholder="opencode => OpenCode"></textarea>
      <div class="row" style="margin-top:10px"><button class="btn pri" onClick=${savePat}><${Icon} name="save"/> Speichern</button><button class="btn ghost" onClick=${() => { setPat(''); api('/api/settings', { method: 'PUT', body: { app_patterns: null } }).then(() => { loadS(); toast('Zurückgesetzt'); }); }}>Auf Standard zurücksetzen</button></div><//>
    <${Section} title="API-Schlüssel" sub="Jedes Tool oder jede Person kann einen eigenen Schlüssel haben. Ein Schlüssel „nur lokal“ verlässt nie das Heimnetz, auch wenn ein Modell einen externen Anbieter nutzt.">
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>Name</th><th>Schlüssel</th><th>Art</th><th title="Nur die Werkzeuge, die zur Frage passen, gehen ans Modell">Werkzeuge vorfiltern</th><th>angelegt</th><th></th></tr></thead><tbody>
        ${(keys || []).map((k) => html`<tr key=${k.id}><td><b>${k.alias || '–'}</b></td><td class="mono dim">${k.token || '••••'}</td><td>${k.profile === 'kind' ? html`<span class="pill acc">Kind</span> ` : ''}${k.local_only ? html`<span class="pill ok"><${Icon} name="shield" size=${12}/> nur lokal</span>` : html`<span class="pill">normal</span>`}</td><td>${k.partner ? '' : html`<input type="checkbox" checked=${k.toolfilter} onChange=${(e) => setFilter(k, e.target.checked)} aria-label=${'Werkzeuge vorfiltern für ' + (k.alias || 'Schlüssel')}/>`}</td><td class="mono dim">${k.created ? new Date(k.created).toLocaleDateString('de-DE') : '–'}</td>
          <td class="r"><button class="btn sm danger" onClick=${() => del(k)} aria-label="Schlüssel löschen"><${Icon} name="trash-2" size=${13}/></button></td></tr>`)}
        ${keys && !keys.length ? html`<tr><td colspan="6" class="empty">Keine Schlüssel.</td></tr>` : ''}</tbody></table></div>
      <div class="row" style="margin-top:12px"><input placeholder="Name, z. B. hermes-desktop" value=${alias} onInput=${(e) => setAlias(e.target.value)}/><label class="row" style="gap:6px"><input type="checkbox" checked=${local} onChange=${(e) => setLocal(e.target.checked)}/> nur lokal</label><button class="btn pri" onClick=${create}><${Icon} name="key-round"/> Schlüssel anlegen</button></div>
      ${newKey ? html`<div class="attn" style="margin:12px 0 0"><${Icon} name="key-round" size=${20}/><div class="sp"><b>Neuer Schlüssel, nur jetzt sichtbar</b><div class="mono" style="word-break:break-all">${newKey}</div></div><button class="btn" onClick=${() => copy(newKey, 'Schlüssel kopiert')}><${Icon} name="copy" size=${14}/> Kopieren</button></div>` : ''}
      <p class="dim" style="margin:10px 0 0">Schlüssel tauschen: neuen anlegen, im Tool eintragen, den alten löschen. Normale Schlüssel sehen alle Werkzeuge (MCP), die Melli eingetragen hat.</p>
      <h4 style="margin:16px 0 4px">Werkzeuge vorfiltern</h4>
      <p class="dim" style="margin:0 0 8px;font-size:13px">Manche Programme schicken bei jeder Frage sehr viele Werkzeuge mit, Home Assistant zum Beispiel rund 70. Kleine Modelle verlieren dabei den Überblick. Ist „vorfiltern“ beim Schlüssel an, gehen nur die Werkzeuge ans Modell, die zur Frage passen. Werkzeuge, die im Gespräch schon benutzt wurden, bleiben immer dabei. Dafür braucht es das Embedding-Modell aus „Modelle &amp; Routing → auto“. Fehlt es oder ist der Rechner aus, gehen alle Werkzeuge durch. Für Coding-Agenten wie OpenCode besser aus lassen.</p>
      <label class="field" style="max-width:320px"><span class="fl">Höchstens so viele Werkzeuge je Frage</span><input type="number" min="3" max="64" value=${(s?.tool_filter || {}).top_k || 12} onChange=${(e) => saveTopK(e.target.value)}/></label><//>
    <${KidAccess} keys=${keys} reloadKeys=${loadK}/></div>`;
}

/* ---------------------------------------------------------------- Modelle & Routing */
const STRATS = [['schnell', 'Schnell'], ['sparsam', 'Sparsam'], ['qualitaet', 'Qualität'], ['fest', 'Feste Reihenfolge'], ['last', 'Lastverteilung'], ['auto', 'Automatisch (nach Anfrage)']];

/* What the chosen strategy means, in plain words, and what it would pick with the machines that are online right now. */
function StrategyPanel({ strategy, models }) {
  const [p, setP] = useState(null);
  useEffect(() => { let dead = false; setP(null); api(`/api/strategies/preview?strategy=${strategy}&models=${encodeURIComponent(models)}`).then((r) => { if (!dead) setP(r); }).catch(() => {}); return () => { dead = true; }; }, [strategy, models]);
  if (!p) return html`<div class="dim" style="padding:10px 0">Lade Vorschau …</div>`;
  return html`<div class="card" style="background:var(--bg);margin:6px 0 14px"><div class="row" style="align-items:flex-start;gap:20px;flex-wrap:wrap">
    <div class="sp" style="min-width:240px"><b>${p.info.name}</b><div class="dim">${p.info.short}</div>
      <ul style="margin:8px 0 6px;padding-left:18px">${p.info.how.map((h) => html`<li key=${h}>${h}</li>`)}</ul><div class="dim" style="font-size:12px"><b>Wann sinnvoll:</b> ${p.info.when}</div></div>
    <div style="min-width:280px;flex:1.3"><div class="dim" style="font-size:12px;margin-bottom:6px">Vorschau: was jetzt gewählt würde${p.note ? ' · ' + p.note : ''}</div>
      ${p.rows.length ? html`<table class="tbl"><tbody>${p.rows.slice(0, 6).map((r) => html`<tr key=${r.rank + r.device + r.model}><td class="mono">${r.rank === 1 ? html`<span class="pill ok">1 · gewählt</span>` : r.rank}</td><td><b>${shortModel(r.model)}</b> <span class="dim">auf</span> ${r.device}${r.hardware ? html` <span class="pill">${r.hardware}</span>` : ''}<div class="dim" style="font-size:12px">${r.why}</div></td></tr>`)}</tbody></table>`
        : html`<div class="dim">Gerade ist kein passendes Modell online.</div>`}
      ${p.tiers ? html`<div class="dim" style="margin-top:10px;font-size:12px">So würde eingeordnet: ${['klein', 'mittel', 'gross'].map((k) => html`<span class="pill" key=${k} style="margin:2px 6px 2px 0">${{ klein: 'kleine Frage', mittel: 'mittlere Aufgabe', gross: 'schwere Aufgabe' }[k]} → ${p.tiers[k] ? shortModel(p.tiers[k]) : '–'}</span>`)}</div>` : ''}</div></div></div>`;
}
function Routing({ models }) {
  const [aliases, loadA] = useLoad(() => api('/api/aliases'));
  const [s, loadS] = useLoad(() => api('/api/settings'));
  const [rows, setRows] = useState(null), [ev, setEv] = useState(null), [emb, setEmb] = useState(null), [tiers, setTiers] = useState(null), [open, setOpen] = useState(null);
  useEffect(() => { if (aliases) setRows(aliases.map((a) => ({ ...a, models: a.models.join(', ') }))); }, [aliases]);
  useEffect(() => { if (s && emb === null) { setEmb(s.decision_embedding || { model: '', base_url: '' }); setTiers(s.auto_tiers || { klein: [], mittel: [], gross: [] }); } }, [s]);
  if (!rows || !s || !emb) return html`<div class="dim">Lade …</div>`;
  const saveAliases = async () => { try { await api('/api/aliases', { method: 'PUT', body: rows.filter((r) => r.name.trim()).map((r) => ({ name: r.name.trim(), models: r.models.split(',').map((x) => x.trim()).filter(Boolean), strategy: r.strategy || 'schnell' })) }); toast('Aliase gespeichert'); loadA(); } catch (e) { errMsg(e); } };
  const saveAuto = async () => { try { await api('/api/settings', { method: 'PUT', body: { decision_embedding: emb.model && emb.base_url ? emb : null, auto_tiers: tiers } }); toast('Gespeichert'); loadS(); } catch (e) { errMsg(e); } };
  const evaluate = async () => { setEv('…'); try { setEv(await api('/api/auto/evaluate', { method: 'POST' })); } catch (e) { setEv(null); errMsg(e); } };
  const names = (models || []).map((m) => m.model);
  const tier = (k, lbl) => html`<${Field} label=${lbl}><input value=${(tiers[k] || []).join(', ')} onInput=${(e) => setTiers({ ...tiers, [k]: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} placeholder="leer = Melli wählt nach Modellgröße" list="modelnames"/><//>`;
  return html`<div class="stack"><datalist id="modelnames">${names.map((n) => html`<option value=${n} key=${n}/>`)}</datalist>
    <${Section} title="Standard-Strategie" sub="Wie Melli unter mehreren passenden Maschinen wählt. Je Alias lässt sich das überschreiben.">
      <div class="row"><select value=${s.strategy_default || 'schnell'} onChange=${async (e) => { try { await api('/api/settings', { method: 'PUT', body: { strategy_default: e.target.value } }); toast('Gespeichert'); loadS(); } catch (x) { errMsg(x); } }}>${STRATS.map(([k, l]) => html`<option value=${k} key=${k}>${l}</option>`)}</select></div><${StrategyPanel} strategy=${s.strategy_default || 'schnell'} models=""/><//>
    <${Section} title="Aliase" sub="Ein Name wie „coder“ verweist auf eine geordnete Liste echter Modelle auf verschiedenen Maschinen." actions=${html`<button class="btn" onClick=${() => setRows([...rows, { name: '', models: '', strategy: 'schnell' }])}><${Icon} name="plus"/> Alias</button>`}>
      ${rows.map((r, i) => html`<div class="row" style="margin-bottom:8px" key=${i}><input placeholder="Name" value=${r.name} style="width:140px" onInput=${(e) => { const n = [...rows]; n[i] = { ...r, name: e.target.value }; setRows(n); }}/>
        <input placeholder="Modell 1, Modell 2, …" value=${r.models} class="sp" style="min-width:200px" list="modelnames" onInput=${(e) => { const n = [...rows]; n[i] = { ...r, models: e.target.value }; setRows(n); }}/>
        <select value=${r.strategy || 'schnell'} onChange=${(e) => { const n = [...rows]; n[i] = { ...r, strategy: e.target.value }; setRows(n); }}>${STRATS.map(([k, l]) => html`<option value=${k} key=${k}>${l}</option>`)}</select>
        <button class="btn sm" onClick=${() => setOpen(open === i ? null : i)} aria-expanded=${open === i}>${open === i ? 'Erklärung zu' : 'Erklärung'}</button>
        <button class="btn sm danger" onClick=${() => setRows(rows.filter((_, j) => j !== i))} aria-label="Alias entfernen"><${Icon} name="trash-2" size=${13}/></button></div>${open === i ? html`<${StrategyPanel} strategy=${r.strategy || 'schnell'} models=${r.models.split(',').map((x) => x.trim()).filter(Boolean).join(',')}/>` : ''}`)}
      ${rows.length ? '' : html`<div class="dim">Noch kein Alias.</div>`}<div class="row" style="margin-top:10px"><button class="btn pri" onClick=${saveAliases}><${Icon} name="save"/> Aliase speichern</button></div><//>
    <${AutoTuning} s=${s} reload=${loadS}/>
    <${AutoMode} s=${s} reload=${loadS} names=${(models || []).map((m) => m.model)}/>
    <${Privacy} reload=${loadS}/>
    <${Section} title="Automatische Modellwahl (auto)" sub="Der Name „auto“ lässt Melli das Modell aus der Anfrage wählen: kleine Fragen ans kleine Modell, Code ans große. Dafür braucht es ein kleines Embedding-Modell auf irgendeiner Maschine (z. B. nomic-embed), das ist schnell (rund 100 ms).">
      <div class="fgrid"><${Field} label="Embedding-Modell"><input value=${emb.model} onInput=${(e) => setEmb({ ...emb, model: e.target.value })} placeholder="text-embedding-nomic-embed-text-v1.5" list="modelnames"/><//>
        <${Field} label="Adresse des Servers"><input value=${emb.base_url} onInput=${(e) => setEmb({ ...emb, base_url: e.target.value })} placeholder="http://192.168.178.175:1234/v1"/><//></div>
      <h4 style="margin:14px 0 6px">Feste Zuordnung (optional)</h4><div class="fgrid">${tier('klein', 'Kleine Aufgaben')}${tier('mittel', 'Mittlere Aufgaben')}${tier('gross', 'Schwere Aufgaben')}</div>
      <div class="row" style="margin-top:12px"><button class="btn pri" onClick=${saveAuto}><${Icon} name="save"/> Speichern</button><button class="btn" disabled=${!emb.model} onClick=${evaluate}><${Icon} name="check"/> Trefferquote prüfen</button></div>
      ${ev === '…' ? html`<div class="dim" style="margin-top:8px">Prüfe …</div>` : ev ? html`<div class="attn ${ev.accuracy >= .8 ? '' : 'busy'}" style="margin:12px 0 0"><${Icon} name=${ev.accuracy >= .8 ? 'circle-check' : 'triangle-alert'} size=${20}/><div class="sp"><b>${Math.round(ev.accuracy * 100)} % richtig</b> bei ${ev.n} Testsätzen, Median ${ev.median_ms} ms<div class="dim">Ziel: mindestens 80 %. ${ev.rows.filter((r) => r.expected !== r.got).map((r) => `„${r.text.slice(0, 40)}“ → ${r.got} statt ${r.expected}`).join(' · ')}</div></div></div>` : ''}<//></div>`;
}

/* How `auto` reads a request: fast (embedding, ~0.1 s) or smart (a small language model judges it, ~1-3 s, once per conversation). */
function AutoMode({ s, reload, names }) {
  const [mode, setMode] = useState(s.auto_mode === 'klug' ? 'klug' : 'schnell'), [dm, setDm] = useState(s.decision_model?.model || ''), [keep, setKeep] = useState(s.decision_keep !== false);
  const [decider, setDecider] = useState(undefined), [txt, setTxt] = useState(''), [res, setRes] = useState(null), [busy, setBusy] = useState(false);
  const loadDecider = () => api('/api/auto/decider').then((r) => setDecider(r.model)).catch(() => setDecider(null));
  useEffect(() => { loadDecider(); }, [s]);
  const chat = names.filter((n) => !/embed|rerank|whisper|tts|comfy/i.test(n));
  const save = async () => {
    try { await api('/api/settings', { method: 'PUT', body: { auto_mode: mode, decision_model: dm ? { model: dm } : null, decision_keep: keep } }); toast('Gespeichert'); reload(); } catch (e) { errMsg(e); }
  };
  const tryIt = async () => { setBusy(true); setRes(null); try { setRes(await api('/api/auto/try', { method: 'POST', body: { text: txt } })); } catch (e) { errMsg(e); } setBusy(false); };
  const opt = (k, title, sub) => html`<label class="row" style="gap:8px;margin:8px 0;align-items:flex-start"><input type="radio" name="automode" checked=${mode === k} onChange=${() => setMode(k)}/><span><b>${title}</b><div class="dim">${sub}</div></span></label>`;
  return html`<${Section} title="Wie gründlich soll „auto“ entscheiden?" sub="Gilt für den Namen „auto“ und für Aliase mit der Strategie „Automatisch“. Melli merkt sich die Wahl für die ganze Unterhaltung, entschieden wird nur bei der ersten Nachricht.">
    ${opt('schnell', 'Schnell (empfohlen)', 'Melli vergleicht die Anfrage mit Beispielen (Embedding-Modell unten). Rund 0,1 Sekunden.')}
    ${opt('klug', 'Klug', 'Ein kleines Sprachmodell liest die Anfrage und schätzt ein, wie schwer sie ist, mit kurzer Begründung. Dauert 1 bis 3 Sekunden. Braucht es länger als 3 Sekunden, entscheidet Melli wie bei „Schnell“.')}
    ${mode === 'klug' ? html`<div class="fgrid" style="margin-top:6px"><label class="field"><span class="fl">Welches Modell entscheidet?</span>
      <select value=${dm} onChange=${(e) => setDm(e.target.value)}><option value="">Automatisch: ein kleines, gerade geladenes Modell auf einer freien Maschine</option>${chat.map((n) => html`<option value=${n} key=${n}>${shortModel(n)}</option>`)}</select>
      <span class="dim fh">${decider === undefined ? 'Prüfe …' : decider ? html`Gerade würde <b>${shortModel(decider)}</b> entscheiden.` : 'Gerade ist kein passendes Modell geladen. Dann entscheidet Melli wie bei „Schnell“.'} Ein Chat-Modell lädt Melli dafür nie.</span></label></div>` : ''}
    <label class="row" style="gap:8px;margin:10px 0 0;align-items:flex-start"><input type="checkbox" checked=${keep} onChange=${(e) => setKeep(e.target.checked)}/><span class="sp" style="min-width:0"><b>Decision-Modell geladen halten</b><div class="dim">Ist ein Decision-Modell installiert (Seite Modelle → Empfehlungen), lädt Melli es selbst, sobald ein Rechner frei ist und es neben den anderen Modellen in den Speicher passt. Sonst würde LM Studio es beim nächsten Chat-Modell wieder hinauswerfen. Melli entlädt dafür nichts.</div></span></label>
    <div class="row" style="margin-top:10px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div>
    <h4 style="margin:16px 0 6px">Ausprobieren</h4>
    <div class="dim" style="margin-bottom:6px">Schreiben Sie eine Beispiel-Anfrage. Melli zeigt, welches Modell gewählt würde und warum. Es wird nichts gesendet und nichts gemerkt. (Erst speichern, wenn Sie die neue Einstellung testen wollen.)</div>
    <div class="row"><input class="sp" value=${txt} onInput=${(e) => setTxt(e.target.value)} onKeyDown=${(e) => { if (e.key === 'Enter' && txt.trim()) tryIt(); }} placeholder="z. B. Schreib mir ein Python-Programm, das …"/><button class="btn" disabled=${busy || !txt.trim()} onClick=${tryIt}><${Icon} name="play"/> ${busy ? 'Prüfe …' : 'Prüfen'}</button></div>
    ${res ? html`<div class="card" style="background:var(--bg);margin-top:10px">${res.model ? html`<div><b>${shortModel(res.model)}</b> <span class="dim">· ${res.ms} ms</span></div>` : html`<div><b>Kein Modell verfügbar</b></div>`}<div class="dim">${res.reason}</div></div>` : ''}<//>`;
}

/* Datenschutz for `auto`: what must never go to a cloud provider. Rules catch the clear cases, a decision model judges the rest; if unsure, local. */
function Privacy({ reload }) {
  const [d, setD] = useState(null), [txt, setTxt] = useState(''), [res, setRes] = useState(null), [busy, setBusy] = useState(false);
  useEffect(() => { api('/api/privacy/categories').then((r) => setD({ ...r, words: r.settings.words.join('\n') })).catch(errMsg); }, []);
  if (!d) return '';
  const st = d.settings, set = (k, v) => setD({ ...d, settings: { ...st, [k]: v } });
  const toggle = (k) => set('categories', st.categories.includes(k) ? st.categories.filter((c) => c !== k) : [...st.categories, k]);
  const save = async () => {
    try {
      await api('/api/settings', { method: 'PUT', body: { privacy: { ...st, words: d.words.split(/[\n,]/).map((w) => w.trim()).filter(Boolean) } } });
      toast('Gespeichert'); reload();
    } catch (e) { errMsg(e); }
  };
  const tryIt = async () => { setBusy(true); setRes(null); try { setRes(await api('/api/privacy/try', { method: 'POST', body: { text: txt } })); } catch (e) { errMsg(e); } setBusy(false); };
  return html`<${Section} title="Datenschutz: was bleibt im Haus?" sub="Bevor „auto“ eine Anfrage an einen Cloud-Anbieter (z. B. OpenRouter) gibt, prüft Melli, ob persönliche Daten drin sind. Dann bleibt sie bei Ihren Rechnern, auch wenn das Modell dort schwächer ist. Im Zweifel bleibt sie immer lokal.">
    <label class="row" style="gap:8px;margin:4px 0 10px;align-items:flex-start"><input type="checkbox" checked=${st.enabled} onChange=${(e) => set('enabled', e.target.checked)}/><span class="sp" style="min-width:0"><b>Prüfung einschalten</b><div class="dim">Ohne Prüfung geht nichts in die Cloud. Freigeben kann nur ein Decision-Modell, die festen Regeln und das Embedding-Modell können nur „privat“ erkennen.</div></span></label>
    <div class="dim" style="margin-bottom:6px">Was gilt für Sie als privat?</div>
    ${d.categories.map((c) => html`<label class="row" key=${c.key} style="gap:8px;margin:6px 0;align-items:flex-start"><input type="checkbox" checked=${st.categories.includes(c.key)} onChange=${() => toggle(c.key)}/><span class="sp" style="min-width:0"><b>${c.label}</b><div class="dim">${c.hint}</div></span></label>`)}
    <label class="field" style="margin-top:10px"><span class="fl">Wörter und Namen, die nie hinausgehen</span>
      <textarea rows="3" value=${d.words} onInput=${(e) => setD({ ...d, words: e.target.value })} placeholder="ein Eintrag pro Zeile, z. B. Vornamen der Kinder, Straße, Firmenname"></textarea>
      <span class="dim fh">Kommt eines davon in der Unterhaltung vor, bleibt sie lokal, ohne weitere Prüfung.</span></label>
    <div class="dim" style="margin-top:8px">Fest eingebaut: Kontonummern (IBAN), Kreditkarten, E-Mail-Adressen, Telefonnummern, Passwörter und Zugangsschlüssel. Alles andere beurteilt ein geladenes Decision-Modell (Seite Modelle → Empfehlungen). Ist keins geladen, bleibt alles lokal.</div>
    <div class="row" style="margin-top:10px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div>
    <h4 style="margin:16px 0 6px">Ausprobieren</h4>
    <div class="row"><input class="sp" value=${txt} onInput=${(e) => setTxt(e.target.value)} onKeyDown=${(e) => { if (e.key === 'Enter' && txt.trim()) tryIt(); }} placeholder="z. B. Mein Sohn hat seit gestern Fieber, was tun?"/><button class="btn" disabled=${busy || !txt.trim()} onClick=${tryIt}><${Icon} name="play"/> ${busy ? 'Prüfe …' : 'Prüfen'}</button></div>
    ${res ? html`<div class="attn ${res.private ? 'busy' : ''}" style="margin:10px 0 0"><${Icon} name=${res.private ? 'lock' : 'circle-check'} size=${20}/><div class="sp"><b>${res.private ? 'Bleibt im Haus' : 'Dürfte in die Cloud'}</b> <span class="dim">· ${res.ms} ms</span><div class="dim">${res.reason}</div></div></div>` : ''}
    <div class="dim" style="margin-top:6px">Gespeicherte Einstellungen gelten fürs Ausprobieren. Der Text geht nur an Ihr eigenes Decision-Modell.</div><//>`;
}

/* Fine-tuning of `auto` and protection against jams: everything here is optional and explained. */
const FIT = { strikt: { undersize_weight: 5, oversize_weight: 1.5, label: 'Strikt: kleine Aufgaben nur an kleine, schwere nur an große Modelle' }, ausgewogen: { undersize_weight: 3, oversize_weight: 0.8, label: 'Ausgewogen (empfohlen)' }, tempo: { undersize_weight: 1.5, oversize_weight: 0.3, label: 'Tempo zuerst: nimm, was gerade frei ist' } };
function AutoTuning({ s, reload }) {
  const o = { max_queue: 2, overflow: true, load_missing: true, make_room: true, evict_idle_min: 15, allow_external: false, undersize_weight: 3, oversize_weight: 0.8, perf_aware: true, slow_s: 120, max_fail_rate: 0.5, ...(s.auto_opts || {}) }, lim = s.request_limits || {};
  const fitKey = Object.entries(FIT).find(([, v]) => v.undersize_weight === o.undersize_weight)?.[0] || 'ausgewogen';
  const wr = { enabled: false, max_wait_s: 120, ...(s.waitroom || {}) };
  const [f, setF] = useState({ max_queue: o.max_queue, overflow: o.overflow !== false, load: o.load_missing !== false, room: o.make_room !== false, idle: o.evict_idle_min, ext: !!o.allow_external, fit: fitKey, perf: o.perf_aware !== false, slow_s: o.slow_s, fail_pct: Math.round(o.max_fail_rate * 100), timeout_s: lim.timeout_s || '', cap: lim.max_tokens_cap || '', wr: wr.enabled, wr_s: wr.max_wait_s });
  const save = async () => {
    try {
      await api('/api/settings', { method: 'PUT', body: { auto_opts: { max_queue: Math.max(1, +f.max_queue || 2), overflow: f.overflow, load_missing: f.load, make_room: f.room, evict_idle_min: Math.min(240, Math.max(1, +f.idle || 15)), allow_external: f.ext, perf_aware: f.perf, slow_s: Math.max(10, +f.slow_s || 120), max_fail_rate: Math.min(1, Math.max(0.1, (+f.fail_pct || 50) / 100)), undersize_weight: FIT[f.fit].undersize_weight, oversize_weight: FIT[f.fit].oversize_weight },
        request_limits: { timeout_s: +f.timeout_s || null, max_tokens_cap: +f.cap || null }, waitroom: { enabled: f.wr, max_wait_s: Math.min(600, Math.max(10, +f.wr_s || 120)) } } });
      toast('Gespeichert'); reload();
    } catch (e) { errMsg(e); }
  };
  return html`<${Section} title="Auslastung und Schutz vor Stau" sub="Große Anfragen (zum Beispiel von Agenten mit 60.000 Token Kontext) belegen eine Maschine minutenlang, und LM Studio arbeitet sie nacheinander ab. Damit sich nichts staut, kann die Automatik ausweichen.">
    <div class="fgrid">
      <label class="field"><span class="fl">Ab wie vielen laufenden Anfragen gilt eine Maschine als voll?</span><input type="number" min="1" max="20" value=${f.max_queue} onInput=${(e) => setF({ ...f, max_queue: e.target.value })}/><span class="dim fh">Dann bekommt sie von „auto“ keine weiteren Anfragen, solange ein anderes bereites Modell frei ist.</span></label>
      <label class="field"><span class="fl">Wie wichtig ist die passende Modellgröße?</span><select value=${f.fit} onChange=${(e) => setF({ ...f, fit: e.target.value })}>${Object.entries(FIT).map(([k, v]) => html`<option value=${k} key=${k}>${v.label}</option>`)}</select></label></div>
    <label class="row" style="gap:8px;margin:12px 0"><input type="checkbox" checked=${f.overflow} onChange=${(e) => setF({ ...f, overflow: e.target.checked })}/> <span>Bei Stau auf ein <b>anderes bereites Modell ausweichen</b> <span class="dim">(kann ein kleineres sein: schneller, aber weniger stark. In „Wer stand zur Wahl“ steht immer, warum.)</span></span></label>
    <label class="row" style="gap:8px;margin:12px 0;align-items:flex-start"><input type="checkbox" checked=${f.load} onChange=${(e) => setF({ ...f, load: e.target.checked })}/> <span>„auto“ darf <b>ein passenderes Modell laden</b>, wenn alle geladenen für die Aufgabe zu klein sind <span class="dim">(nur wenn Melli die Aufgabe eingestuft hat, nur auf einem Rechner, der frei oder im Pool-Modus ist, gerade nichts zu tun hat und genug Speicher frei hat. Die erste Antwort dauert dann länger, im Live-Fluss steht „wird geladen“.)</span></span></label>
    ${f.load ? html`<label class="row" style="gap:8px;margin:12px 0 12px 24px;align-items:flex-start"><input type="checkbox" checked=${f.room} onChange=${(e) => setF({ ...f, room: e.target.checked })}/> <span>Dafür darf „auto“ <b>andere Modelle entladen</b>, wenn der Speicher sonst nicht reicht <span class="dim">(nie ein Modell, das in letzter Zeit benutzt wurde, etwa von Hermes oder einem Agenten, nie das Embedding-Modell von „Schnell“, das Decision-Modell erst ganz zuletzt. Nur wenn die Größen aller geladenen Modelle bekannt sind. Im Live-Fluss steht, was entladen wurde.)</span></span></label>
      ${f.room ? html`<div class="fgrid" style="margin-left:24px"><label class="field"><span class="fl">Als „in Benutzung“ gilt ein Modell, das in den letzten … Minuten gefragt wurde</span><input type="number" min="1" max="240" value=${f.idle} onInput=${(e) => setF({ ...f, idle: e.target.value })}/></label></div>` : ''}` : ''}
    <label class="row" style="gap:8px;margin:12px 0;align-items:flex-start"><input type="checkbox" checked=${f.ext} onChange=${(e) => setF({ ...f, ext: e.target.checked })}/> <span>„auto“ darf auf einen <b>externen Anbieter ausweichen</b>, wenn im Pool gar kein Modell verfügbar ist <span class="dim">(nur Anbieter aus „Externe Anbieter“, der erste alphabetisch. Dann verlassen Daten das Haus. Schlüssel „nur lokal“ und Kinder-Zugänge bleiben immer im Heimnetz. <b>Nur mit geladenem Decision-Modell:</b> es muss jede Anfrage als unbedenklich freigeben, sonst bleibt sie im Haus, siehe „Datenschutz“. Standard: aus.)</span></span></label>
    <label class="row" style="gap:8px;margin:12px 0;align-items:flex-start"><input type="checkbox" checked=${f.wr} onChange=${(e) => setF({ ...f, wr: e.target.checked })}/> <span><b>Wartezimmer</b>: eine Anfrage erst absenden, wenn auf der Maschine ein Platz frei ist <span class="dim">(statt sie bei LM Studio hinten anzustellen). Solange sie wartet, kann sie noch woanders hin, sobald dort etwas frei wird, bei „auto“ auch zu einem anderen geladenen Modell, aber nie zu einem kleineren, als die Aufgabe braucht. Im Live-Fluss steht, wer wartet und wohin es gehen würde. Melli lädt dafür kein Modell.</span></span></label>
    ${f.wr ? html`<div class="fgrid"><label class="field"><span class="fl">Höchstens so lange warten (Sekunden)</span><input type="number" min="10" max="600" value=${f.wr_s} onInput=${(e) => setF({ ...f, wr_s: e.target.value })}/><span class="dim fh">Danach wird die Anfrage trotzdem gesendet und reiht sich bei der Maschine ein. Manche Programme brechen ab, wenn lange nichts zurückkommt, darum nicht zu hoch.</span></label></div>` : ''}
    <label class="row" style="gap:8px;margin:12px 0"><input type="checkbox" checked=${f.perf} onChange=${(e) => setF({ ...f, perf: e.target.checked })}/> <span>Modelle <b>meiden, die oft ausfallen oder sehr lange brauchen</b> <span class="dim">(Melli misst das an den letzten 24 Stunden echter Anfragen, in „Wer stand zur Wahl“ steht, wer übergangen wurde.)</span></span></label>
    ${f.perf ? html`<div class="fgrid"><label class="field"><span class="fl">Als „sehr langsam“ gilt ab (Sekunden pro Antwort)</span><input type="number" min="10" value=${f.slow_s} onInput=${(e) => setF({ ...f, slow_s: e.target.value })}/></label>
      <label class="field"><span class="fl">Als „fällt oft aus“ gilt ab (% Fehler)</span><input type="number" min="10" max="100" value=${f.fail_pct} onInput=${(e) => setF({ ...f, fail_pct: e.target.value })}/><span class="dim fh">Erst ab drei Anfragen, und nur wenn es noch eine Alternative gibt.</span></label></div>` : ''}
    <h4 style="margin:16px 0 8px">Schutz vor endlosen Anfragen <span class="pill">optional</span></h4>
    <div class="fgrid"><label class="field"><span class="fl">Maximale Wartezeit je Anfrage (Sekunden)</span><input type="number" min="10" placeholder="leer = 600" value=${f.timeout_s} onInput=${(e) => setF({ ...f, timeout_s: e.target.value })}/><span class="dim fh">Danach bricht die Anfrage mit einem Fehler ab, statt die Maschine stundenlang zu blockieren.</span></label>
      <label class="field"><span class="fl">Antwortlänge begrenzen auf (Token)</span><input type="number" min="256" placeholder="leer = nicht begrenzen" value=${f.cap} onInput=${(e) => setF({ ...f, cap: e.target.value })}/><span class="dim fh">Gegen Denkmodelle, die ohne Limit endlos weiterschreiben. Gilt für alle Anfragen über Melli.</span></label></div>
    <div class="row" style="margin-top:14px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div><//>`;
}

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

/* ---------------------------------------------------------------- MCP-Server (Werkzeuge für alle Clients) */
function McpServers() {
  const [d, load] = useLoad(() => api('/api/mcp'));
  const [presets] = useLoad(() => api('/api/mcp/presets'));
  const [cat, loadCat] = useLoad(() => api('/api/mcp/catalog'));
  const [host, setHost] = useState(''), [starting, setStarting] = useState('');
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
        <p class="dim" style="margin:8px 0 4px">Als Schlüssel dient dein normaler Melli-Schlüssel (Einstellungen → Zugang).</p>
        <p style="margin:4px 0"><b>Claude Code</b></p><pre class="mono term-out">claude mcp add --transport http melli ${url} --header "Authorization: Bearer DEIN_SCHLÜSSEL"</pre>
        <p style="margin:4px 0"><b>OpenCode</b> (opencode.json)</p><pre class="mono term-out">${`"mcp": { "melli": { "type": "remote", "url": "${url}", "headers": { "Authorization": "Bearer DEIN_SCHLÜSSEL" } } }`}</pre></details><//>
    <${McpSelf} onChange=${() => { load(); setTimeout(load, 2000); }}/>
    <${Section} title="Angemeldete Server" sub=${d ? `${d.servers.length} Server` : ''}>
      ${d && !d.servers.length ? html`<div class="dim">Noch keiner. Unten kannst du einen hinzufügen, zum Beispiel Home Assistant.</div>` : ''}
      ${(d?.servers || []).map((sv) => html`<div key=${sv.id} style="padding:10px 0;border-top:1px solid var(--line)"><div class="row" style="gap:10px;flex-wrap:wrap"><div class="sp" style="min-width:0"><b>${sv.name}</b> ${pill(sv.status)}<div class="dim mono" style="font-size:12.5px;overflow-wrap:anywhere">${sv.url}</div></div>
        <button class="btn sm" onClick=${() => setOpen(open === sv.id ? null : sv.id)}>${sv.tools.length} Werkzeuge</button>${sv.name === 'melli' ? html`<span class="dim" style="font-size:12.5px">Schalter oben</span>` : html`<button class="btn sm danger" onClick=${() => del(sv)}>Entfernen</button>`}</div>
        ${open === sv.id ? html`<ul style="margin:8px 0 0;padding-left:18px">${sv.tools.map((t) => html`<li key=${t.name}><span class="mono">${t.name}</span> <span class="dim">${t.description}</span></li>`)}${!sv.tools.length ? html`<li class="dim">Keine Werkzeuge gelesen${sv.status === 'unhealthy' ? ': Server nicht erreichbar oder Schlüssel falsch' : ''}.</li>` : ''}</ul>` : ''}</div>`)}<//>
    <${Section} title="Fertige Werkzeuge zum Starten" sub="Melli startet sie für dich in einem kleinen Container auf einer Maschine mit Docker und trägt sie hier ein. Beim Entfernen wird der Container wieder gelöscht.">
      ${cat && !cat.hosts.length ? html`<div class="dim">Dafür braucht eine Maschine SSH-Zugang (Einstellungen → SSH einrichten).</div>` : html`<div class="row" style="gap:8px;margin-bottom:8px"><span class="dim">Starten auf</span><select value=${host} onChange=${(e) => setHost(e.target.value)}>${(cat?.hosts || []).map((h) => html`<option value=${h.id} key=${h.id}>${h.name}${h.pool_host ? ' (Pool-Rechner, empfohlen)' : ''}</option>`)}</select><span class="dim" style="font-size:12.5px">braucht Docker und SSH</span></div>`}
      ${(cat?.entries || []).map((c) => html`<div class="row" style="gap:10px;padding:8px 0;border-top:1px solid var(--line);flex-wrap:wrap" key=${c.key}><div class="sp" style="min-width:0"><b>${c.name}</b><div class="dim" style="font-size:13px">${c.text}</div></div>
        ${c.running ? html`<span class="pill ok">läuft</span>` : html`<button class="btn sm" disabled=${!!starting || !cat.hosts.length} onClick=${() => launch(c.key)}>${starting === c.key ? 'Startet …' : 'Starten'}</button>`}</div>`)}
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
          <button class="btn sm" disabled=${starting === sv.id || !cat?.hosts?.length} onClick=${() => install(sv, 'package', pk)}>${starting === sv.id ? 'Startet …' : 'Starten'}</button></div>`) : ''}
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

/* ---------------------------------------------------------------- Sprachdienste nur bei Bedarf */
const ODSTATE = { online: 'läuft', offline: 'aus', degraded: 'gestört' };
function OnDemand() {
  const [list, load] = useLoad(() => api('/api/ondemand'));
  const [edit, setEdit] = useState({});
  const [busy, setBusy] = useState(null);
  useEffect(() => { const t = setInterval(load, 15000); return () => clearInterval(t); }, []);
  if (!list) return html`<div class="dim">Lade …</div>`;
  const val = (r, k) => (edit[r.endpoint_id] || {})[k] ?? r[k];
  const set = (r, k, v) => setEdit({ ...edit, [r.endpoint_id]: { ...(edit[r.endpoint_id] || {}), [k]: v } });
  const save = async (r, enabled) => {
    setBusy(r.endpoint_id);
    try {
      const res = await api('/api/ondemand/' + r.endpoint_id, { method: 'PUT', body: { enabled, container: enabled ? val(r, 'container') : '', idle_min: +val(r, 'idle_min') || 10 } });
      toast(enabled ? `Gespeichert: ${res.container} startet bei Bedarf` : res.note || 'Ausgeschaltet');
      setEdit({ ...edit, [r.endpoint_id]: undefined }); load();
    } catch (e) { errMsg(e); }
    setBusy(null);
  };
  const kind = (t) => (t === 'whisper' ? 'Spracherkennung (Whisper)' : 'Sprachausgabe (TTS)');
  return html`<div class="stack"><${Section} title="Sprachdienste nur bei Bedarf" sub="Spracherkennung und Sprachausgabe brauchen Arbeitsspeicher, auch wenn niemand spricht. Melli kann sie ausgeschaltet lassen und erst starten, wenn eine Anfrage kommt. Die erste Anfrage dauert dann etwas länger (der Dienst muss erst hochfahren). Nach der Ruhezeit ohne Anfrage schaltet Melli ihn wieder aus.">
    ${!list.length ? html`<div class="dim">Kein Sprachdienst im Pool gefunden.</div>` : ''}
    ${list.map((r) => html`<div class="crow" key=${r.endpoint_id} style="flex-wrap:wrap;gap:10px"><${Icon} name="power"/>
      <div class="sp" style="min-width:200px"><b>${kind(r.type)}</b> auf ${r.device} <span class="dim">(Port ${r.port})</span>
        <div class="dim" style="font-size:12px">Jetzt: ${r.state && r.state.startsWith('Fehler') ? r.state : (r.state === 'startet' ? 'startet …' : ODSTATE[r.status] || r.status)}${r.enabled && r.idle_left_s != null && r.status === 'online' ? ` · geht in ${Math.ceil(r.idle_left_s / 60)} min aus, wenn keine Anfrage kommt` : ''}</div></div>
      ${!r.ssh ? html`<span class="dim">braucht SSH-Zugang zum Rechner</span>` : html`
        <label class="row" style="gap:6px"><input type="checkbox" checked=${r.enabled} disabled=${busy === r.endpoint_id} onChange=${(e) => save(r, e.target.checked)}/> nur bei Bedarf</label>
        <label class="row" style="gap:6px">ausschalten nach <input style="width:64px" inputmode="numeric" value=${val(r, 'idle_min')} onInput=${(e) => set(r, 'idle_min', e.target.value)}/> min</label>
        ${r.enabled ? html`<span class="dim mono" style="font-size:12px">${r.container}</span><button class="btn sm" disabled=${busy === r.endpoint_id} onClick=${() => save(r, true)}><${Icon} name="save" size=${13}/> Speichern</button>` : ''}`}</div>`)}
    <p class="dim" style="margin:10px 0 0">Melli findet den Docker-Container über den Port selbst. Ausschalten der Funktion lässt den Dienst so, wie er gerade ist.</p><//></div>`;
}

/* ---------------------------------------------------------------- Hermes */
function Hermes() {
  const [h, load] = useLoad(() => api('/api/hermes'));
  const [cat] = useLoad(() => api('/api/mcp/catalog'));
  const [host, setHost] = useState(''), [user, setUser] = useState('severin'), [pw, setPw] = useState(''), [busy, setBusy] = useState('');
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
      ${!hosts.length ? html`<div class="dim">Dafür braucht eine Maschine SSH-Zugang (Einstellungen → SSH einrichten).</div>` : html`
      <div class="fgrid"><${Field} label="Läuft auf" hint="braucht Docker"><select value=${host} onChange=${(e) => setHost(e.target.value)}>${hosts.map((x) => html`<option value=${x.id} key=${x.id}>${x.name}${x.pool_host ? ' (Pool-Rechner, empfohlen)' : ''}</option>`)}</select><//>
        <${Field} label="Benutzername für Hermes" hint="damit meldest du dich im Browser an"><input value=${user} autocomplete="off" onInput=${(e) => setUser(e.target.value)}/><//>
        <${Field} label="Passwort für Hermes" hint="mindestens 10 Zeichen. Melli speichert es nicht, es geht direkt an Hermes."><input type="password" autocomplete="new-password" value=${pw} onInput=${(e) => setPw(e.target.value)}/><//></div>
      <p class="dim" style="margin:10px 0 0">Hermes bekommt höchstens ${h.memory_limit.replace('g', ' GB')} Arbeitsspeicher, damit der Rechner für alles andere frei bleibt. Beim ersten Start lädt Docker gut 3 GB herunter.</p>
      <div class="row" style="margin-top:12px"><button class="btn pri" disabled=${!!busy || pw.length < 10 || !user} onClick=${start}><${Icon} name="play"/> ${busy === 'start' ? 'Startet … (bis zu ein paar Minuten)' : 'Hermes starten'}</button></div>`}<//></div>`;
  return html`<div class="stack"><${Section} title="Hermes" sub=${`Läuft auf ${h.device.name}. Denkt mit dem Melli-Pool, Werkzeuge kommen aus „Werkzeuge (MCP)“.`} actions=${state}>
      <div class="kv"><span class="dim">Arbeitsspeicher</span><span>${h.memory || '–'} <span class="dim">von höchstens ${h.memory_limit.replace('g', ' GB')}</span></span></div>
      <div class="kv"><span class="dim">Anmeldung</span><span>${h.username || '–'}</span></div>
      ${h.error ? html`<div class="dim">${h.error}</div>` : ''}
      <div class="row" style="gap:8px;margin-top:12px;flex-wrap:wrap">
        <a class="btn pri" href=${dash} target="_blank" rel="noopener"><${Icon} name="external-link"/> Hermes öffnen</a>
        ${h.state === 'running' ? html`<button class="btn" disabled=${!!busy} onClick=${() => act('stop', 'Gestoppt')}>Stoppen</button>` : html`<button class="btn" disabled=${!!busy} onClick=${() => act('resume', 'Gestartet')}>Starten</button>`}
        <button class="btn" disabled=${!!busy} onClick=${() => act('update', 'Neueste Version läuft')}>${busy === 'update' ? 'Aktualisiert …' : 'Aktualisieren'}</button>
        <button class="btn danger" disabled=${!!busy} onClick=${remove}>Entfernen</button></div><//>
    <${Section} title="Von anderen Geräten" sub="Auf den Geräten muss nichts installiert werden.">
      <p style="margin:0 0 6px">Im Browser: <code class="mono">${dash}</code> <button class="btn sm" onClick=${() => { copy(dash); toast('Kopiert'); }}>Kopieren</button></p>
      <details><summary class="dim" style="cursor:pointer">In Open WebUI oder einer anderen Chat-App</summary>
        <p class="dim" style="margin:8px 0 4px">Als OpenAI-kompatible Verbindung eintragen. Hermes erscheint dann als Modell „hermes“.</p>
        <div class="kv"><span class="dim">Adresse</span><code class="mono">${apiUrl}</code><button class="btn sm" onClick=${() => { copy(apiUrl); toast('Kopiert'); }}>Kopieren</button></div>
        <div class="kv"><span class="dim">Schlüssel</span><span class="dim">wird nicht angezeigt</span><button class="btn sm" onClick=${showKey}>Kopieren</button></div></details><//></div>`;
}

/* ---------------------------------------------------------------- Externe Anbieter */
function Providers() {
  const [list, load] = useLoad(() => api('/api/externals'));
  const [f, setF] = useState({ name: '', litellm_model: '', api_base: '', api_key: '', rule: 'lokal-sonst-extern' });
  const save = async () => { if (!f.name || !f.litellm_model) return toast('Name und Modell eintragen'); try { await api('/api/externals/' + encodeURIComponent(f.name), { method: 'PUT', body: { litellm_model: f.litellm_model, api_base: f.api_base, api_key: f.api_key || undefined, rule: f.rule } }); toast('Gespeichert'); setF({ ...f, name: '', litellm_model: '', api_key: '' }); load(); } catch (e) { errMsg(e); } };
  return html`<div class="stack"><${Section} title="Externe Anbieter" sub="Standardmäßig aus. Nur Modelle, bei denen du hier etwas einträgst, können Daten nach außen geben. API-Schlüssel werden gespeichert, aber nie wieder angezeigt.">
    ${(list || []).map((x) => html`<div class="crow" key=${x.name}><${Icon} name="cloud" cls="ext"/><div class="sp"><b>${x.name}</b> <span class="dim mono">→ ${x.litellm_model}</span><div class="dim" style="font-size:12px">${{ 'lokal-sonst-extern': 'Erst lokal, bei Ausfall extern', extern: 'Immer extern', lokal: 'Nur lokal (aus)' }[x.rule]}</div></div>
      <button class="btn sm danger" onClick=${async () => { if (confirm(`Anbieter für ${x.name} entfernen?`)) { await api('/api/externals/' + encodeURIComponent(x.name), { method: 'DELETE' }); load(); } }} aria-label="Entfernen"><${Icon} name="trash-2" size=${13}/></button></div>`)}
    ${list && !list.length ? html`<div class="dim">Keine externen Anbieter. Alles bleibt in deinem Netz.</div>` : ''}
    <h4 style="margin:16px 0 8px">Anbieter hinzufügen</h4>
    <div class="fgrid"><${Field} label="Für dieses Modell/Alias"><input value=${f.name} onInput=${(e) => setF({ ...f, name: e.target.value })} placeholder="coder"/><//><${Field} label="Anbieter-Modell" hint="Format von LiteLLM, z. B. openai/gpt-4o oder anthropic/…"><input value=${f.litellm_model} onInput=${(e) => setF({ ...f, litellm_model: e.target.value })}/><//>
      <${Field} label="Adresse (optional)"><input value=${f.api_base} onInput=${(e) => setF({ ...f, api_base: e.target.value })} placeholder="nur für eigene OpenAI-kompatible Dienste"/><//><${Field} label="API-Schlüssel"><input type="password" autocomplete="off" value=${f.api_key} onInput=${(e) => setF({ ...f, api_key: e.target.value })}/><//>
      <${Field} label="Regel"><select value=${f.rule} onChange=${(e) => setF({ ...f, rule: e.target.value })}><option value="lokal-sonst-extern">Erst lokal, sonst extern</option><option value="extern">Immer extern</option><option value="lokal">Nur lokal</option></select><//></div>
    <div class="row" style="margin-top:10px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div><//></div>`;
}

/* ---------------------------------------------------------------- Strom & Kosten */
function Power() {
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
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>Hardware</th><th class="r">Leerlauf</th><th class="r">unter Last</th></tr></thead><tbody>${Object.entries(presets || {}).map(([k, v]) => html`<tr key=${k}><td>${k}</td><td class="r mono">${v.idle_w} W</td><td class="r mono">${v.load_w} W</td></tr>`)}</tbody></table></div><//></div>`;
}

/* ---------------------------------------------------------------- Benachrichtigungen */
const EVENTS = [['new_proposal', 'Neue Maschine gefunden'], ['device_offline_unexpected', 'Maschine unerwartet aus'], ['server_degraded', 'Server oder Modell gestört'], ['budget_80', 'Budget 80 %'], ['budget_100', 'Budget 100 %'], ['gpu_hot', 'GPU zu heiß'], ['auto_sleep', 'Maschine schlafen gelegt']];
function Notify() {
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
function Federation() {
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
function Jobs() {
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
function HomeAssistant() {
  const [s, load] = useLoad(() => api('/api/settings'));
  const [f, setF] = useState(null), [pw, setPw] = useState('');
  useEffect(() => { if (s) setF({ mqtt_host: s.mqtt_host || '', mqtt_port: s.mqtt_port || 1883, mqtt_user: s.mqtt_user || '' }); }, [s]);
  if (!f) return html`<div class="dim">Lade …</div>`;
  const save = async () => { try { await api('/api/settings', { method: 'PUT', body: { mqtt_host: f.mqtt_host || null, mqtt_port: +f.mqtt_port || 1883, mqtt_user: f.mqtt_user || null } }); if (pw) await api('/api/secrets/mqtt', { method: 'PUT', body: { password: pw } }); setPw(''); toast('Gespeichert'); load(); } catch (e) { errMsg(e); } };
  return html`<div class="stack"><${Section} title="Home Assistant" sub="Per MQTT: Melli meldet je Maschine Status, geladene Modelle, Speicher und Anfragen pro Minute und bietet einen Aufwecken-Schalter an. Die Entitäten erscheinen automatisch. Dafür braucht der MQTT-Broker einen Benutzer für Melli.">
    <div class="fgrid"><${Field} label="MQTT-Server"><input value=${f.mqtt_host} onInput=${(e) => setF({ ...f, mqtt_host: e.target.value })} placeholder="192.168.178.55"/><//><${Field} label="Port"><input type="number" value=${f.mqtt_port} onInput=${(e) => setF({ ...f, mqtt_port: e.target.value })}/><//>
      <${Field} label="Benutzer"><input value=${f.mqtt_user} onInput=${(e) => setF({ ...f, mqtt_user: e.target.value })}/><//><${Field} label="Passwort" hint="Wird gespeichert, aber nie wieder angezeigt."><input type="password" autocomplete="off" value=${pw} onInput=${(e) => setPw(e.target.value)}/><//></div>
    <div class="row" style="margin-top:12px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div><//>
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

/* ---------------------------------------------------------------- shell of the settings area */
const TABS = [['general', 'Allgemein', 'sliders-horizontal'], ['network', 'Netz', 'radar'], ['access', 'Zugang', 'users'], ['routing', 'Modelle & Routing', 'route'], ['providers', 'Externe Anbieter', 'cloud'],
  ['power', 'Strom & Kosten', 'zap'], ['ssh', 'SSH einrichten', 'terminal'], ['share', 'Modell-Server freigeben', 'network'], ['notify', 'Benachrichtigungen', 'bell'], ['federation', 'Verbund', 'share-2'], ['jobs', 'Jobs', 'list-checks'], ['ha', 'Home Assistant', 'house'], ['mcp', 'Werkzeuge (MCP)', 'wrench'], ['hermes', 'Hermes', 'bot'], ['ondemand', 'Sprache bei Bedarf', 'power'], ['review', 'Wochenbericht', 'activity'], ['about', 'Über Melli', 'info']];

export function Settings(props) {
  const [tab, setTab] = useState(location.hash.split('/')[1] || 'general');
  const go = (t) => { setTab(t); history.replaceState(null, '', '#settings/' + t); };
  const body = { general: () => html`<${General} ...${props}/>`, network: () => html`<${Network} reload=${props.reload}/>`, access: () => html`<${Access}/>`, routing: () => html`<${Routing} models=${props.models}/>`,
    providers: () => html`<${Providers}/>`, power: () => html`<${Power}/>`, share: () => html`<${Section} title="Modell-Server im Netzwerk freigeben" sub="Damit Melli LM Studio und Ollama auf deinen Rechnern findet und nutzen kann."><${ShareGuide}/><//>`, ssh: () => html`<${Section} title="SSH einrichten" sub="Damit Melli Terminals öffnen und Maschinen einrichten kann."><${SshGuide}/><//>`, notify: () => html`<${Notify}/>`, federation: () => html`<${Federation}/>`, jobs: () => html`<${Jobs}/>`, ha: () => html`<${HomeAssistant}/>`, mcp: () => html`<${McpServers}/>`, hermes: () => html`<${Hermes}/>`, ondemand: () => html`<${OnDemand}/>`, review: () => html`<${Review}/>`, about: () => html`<${About}/>` }[tab] || (() => null);
  return html`<div><div class="page-h"><h1>Einstellungen</h1></div>
    <div class="settings-grid"><nav class="subnav" aria-label="Einstellungen">${TABS.map(([k, l, i]) => html`<button key=${k} aria-current=${tab === k ? 'page' : undefined} onClick=${() => go(k)}><${Icon} name=${i} size=${16}/><span>${l}</span></button>`)}</nav>
      <div class="settings-body">${body()}</div></div></div>`;
}
