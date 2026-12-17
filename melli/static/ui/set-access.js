import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy, shortModel, fmtTime } from './core.js';
import { nf, Field, Section, errMsg, useLoad } from './set-common.js';
import { PhoneSignIn, PasswordForm } from './access.js';
import { KidAccess } from './profiles.js';

/* ---------------------------------------------------------------- Anmelden & App */
export function SignIn({ logout }) {
  const [net] = useLoad(() => api('/api/network'));
  const secure = window.isSecureContext;
  return html`<div class="stack">
    <${Section} title="Auf dem Handy anmelden" sub="Statt das Passwort auf dem kleinen Bildschirm abzutippen."><${PhoneSignIn} net=${net}/><//>
    <${Section} title="Als App installieren" sub="Melli lässt sich wie eine App auf den Startbildschirm legen.">
      <div class="dim"><b>iPhone/iPad:</b> Teilen-Symbol → „Zum Home-Bildschirm“. <b>Android/Chrome:</b> Menü → „App installieren“.</div>
      ${secure ? html`<div class="pill ok" style="margin-top:10px"><${Icon} name="lock" size=${12}/> Diese Seite ist über https geöffnet, die Installation ist möglich.</div>` : html`<div class="attn busy" style="margin:12px 0 0"><${Icon} name="lock" size=${20}/><div class="sp"><b>Diese Seite ist gerade ohne https geöffnet</b><div class="dim">Android und Chrome bieten die Installation nur über eine sichere Adresse an. Öffne Melli über die https-Adresse (Einstellungen → Zustand). Das iPhone legt die Seite auch ohne https mit Icon ab.</div></div></div>`}<//>
    <${Section} title="Passwort ändern" sub="Das Passwort für diese Oberfläche."><${PasswordForm}/><//>
    <${Section} title="Abmelden" sub="Auf diesem Gerät abmelden. Andere Geräte bleiben angemeldet.">
      <button class="btn danger" onClick=${logout}><${Icon} name="log-out"/> Abmelden</button><//></div>`;
}

/* ---------------------------------------------------------------- Schlüssel & Personen */
export function Keys() {
  const [clients, loadC] = useLoad(() => api('/api/clients'));
  const [keys, loadK] = useLoad(() => api('/api/keys'));
  const [s, loadS] = useLoad(() => api('/api/settings'));
  const [newKey, setNewKey] = useState(null), [alias, setAlias] = useState(''), [local, setLocal] = useState(false), [status, setStatus] = useState(false), [pat, setPat] = useState(null);
  useEffect(() => { if (s && pat === null) setPat((s.app_patterns || []).map((p) => p.join(' => ')).join('\n')); }, [s]);
  const rename = async (c, name) => { try { await api('/api/clients/' + encodeURIComponent(c.ip), { method: 'PUT', body: { name, note: c.note || '' } }); toast('Name gespeichert'); loadC(); } catch (e) { errMsg(e); } };
  const create = async () => { try { const r = await api('/api/keys', { method: 'POST', body: { alias: alias || 'client', local_only: local, status } }); setNewKey(r.key); setAlias(''); setStatus(false); loadK(); } catch (e) { errMsg(e); } };
  const del = async (k) => { if (!confirm(`Schlüssel „${k.alias || k.token}“ löschen? Tools, die ihn nutzen, verlieren den Zugang.`)) return; try { await api('/api/keys/' + encodeURIComponent(k.id), { method: 'DELETE' }); toast('Schlüssel gelöscht'); loadK(); } catch (e) { errMsg(e); } };
  const savePat = async () => {
    const list = pat.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => l.split('=>').map((x) => x.trim()));
    if (list.some((p) => p.length !== 2 || !p[0] || !p[1])) return toast('Jede Zeile: muster => Name');
    try { await api('/api/settings', { method: 'PUT', body: { app_patterns: list } }); toast('Gespeichert'); loadS(); } catch (e) { errMsg(e); }
  };
  return html`<div class="stack">
    <${Section} title="API-Schlüssel" sub="Jedes Tool oder jede Person kann einen eigenen Schlüssel haben. Ein Schlüssel „nur lokal“ verlässt nie das Heimnetz, auch wenn ein Modell einen externen Anbieter nutzt.">
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>Name</th><th>Schlüssel</th><th>Art</th><th>angelegt</th><th></th></tr></thead><tbody>
        ${(keys || []).map((k) => html`<tr key=${k.id}><td><b>${k.alias || '–'}</b></td><td class="mono dim">${k.token || '••••'}</td><td>${k.profile === 'kind' ? html`<span class="pill acc">Kind</span> ` : ''}${k.local_only ? html`<span class="pill ok"><${Icon} name="shield" size=${12}/> nur lokal</span>` : html`<span class="pill">normal</span>`}${k.status ? html` <span class="pill acc">Status lesen</span>` : ''}</td><td class="mono dim">${k.created ? new Date(k.created).toLocaleDateString('de-DE') : '–'}</td>
          <td class="r"><button class="btn sm danger" onClick=${() => del(k)} aria-label="Schlüssel löschen"><${Icon} name="trash-2" size=${13}/></button></td></tr>`)}
        ${keys && !keys.length ? html`<tr><td colspan="5" class="empty">Keine Schlüssel.</td></tr>` : ''}</tbody></table></div>
      <div class="row" style="margin-top:12px"><input placeholder="Name, z. B. hermes-desktop" value=${alias} onInput=${(e) => setAlias(e.target.value)}/><label class="row" style="gap:6px"><input type="checkbox" checked=${local} onChange=${(e) => setLocal(e.target.checked)}/> nur lokal</label><label class="row" style="gap:6px" title="Darf Tokens, Kosten und Ersparnis des Pools über /api/status abfragen"><input type="checkbox" checked=${status} onChange=${(e) => setStatus(e.target.checked)}/> Status lesen</label><button class="btn pri" onClick=${create}><${Icon} name="key-round"/> Schlüssel anlegen</button></div>
      ${newKey ? html`<div class="attn" style="margin:12px 0 0"><${Icon} name="key-round" size=${20}/><div class="sp"><b>Neuer Schlüssel, nur jetzt sichtbar</b><div class="mono" style="word-break:break-all">${newKey}</div></div><button class="btn" onClick=${() => copy(newKey, 'Schlüssel kopiert')}><${Icon} name="copy" size=${14}/> Kopieren</button></div>` : ''}
      ${(s?.preset_warnings || []).map((w) => html`<div class="attn" style="margin:12px 0 0" key=${w}><${Icon} name="triangle-alert" size=${18}/><div class="sp">${w}</div></div>`)}
      <p class="dim" style="margin:10px 0 0">„Status lesen“ erlaubt einem Programm, Tokens, Kosten und Ersparnis des Pools abzufragen (<span class="mono">/api/status</span>), ohne Namen und Inhalte. Schlüssel tauschen: neuen anlegen, im Tool eintragen, den alten löschen. Den Standard-Schlüssel erneuerst du unter „Zustand“. Ob ein Schlüssel die Werkzeuge vorfiltert, stellst du unter „Werkzeuge (MCP)“ ein.</p><//>
    <${KidAccess} keys=${keys} reloadKeys=${loadK}/>
    <${Section} title="Wer fragt" sub="Melli erkennt Absender an der IP-Adresse. Gib einer IP einen Namen, dann erscheint er in Fluss, Protokoll und Statistik.">
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>IP</th><th>Name</th><th>erkannte Apps</th><th class="r">Anfragen</th><th>zuletzt</th></tr></thead><tbody>
        ${(clients || []).map((c) => html`<tr key=${c.ip}><td class="mono">${c.ip}</td><td><input defaultValue=${c.name} placeholder="Name vergeben" style="min-width:150px" onChange=${(e) => rename(c, e.target.value)}/></td>
          <td>${[...new Set(c.apps)].map((a) => html`<span class="pill acc" key=${a} style="margin-right:4px">${a}</span>`)}</td><td class="r mono">${nf.format(c.calls)}</td><td class="mono dim">${c.last ? fmtTime(c.last) : '–'}</td></tr>`)}
        ${clients && !clients.length ? html`<tr><td colspan="5" class="empty">Noch kein Client hat Melli genutzt.</td></tr>` : ''}</tbody></table></div>
      <details style="margin-top:14px"><summary class="dim" style="cursor:pointer">Für Fortgeschrittene: Apps am User-Agent erkennen</summary>
        <p class="dim" style="margin:8px 0">Pro Zeile: Suchmuster (regulärer Ausdruck, Kleinbuchstaben) => Name. Von oben nach unten, die erste passende Zeile gewinnt. Tools können ihren Namen auch selbst mit dem Header X-Melli-Client mitschicken, der hat immer Vorrang.</p>
        <textarea rows="8" class="mono" style="width:100%" value=${pat ?? ''} onInput=${(e) => setPat(e.target.value)} placeholder="opencode => OpenCode"></textarea>
        <div class="row" style="margin-top:10px"><button class="btn pri" onClick=${savePat}><${Icon} name="save"/> Speichern</button><button class="btn ghost" onClick=${() => { setPat(''); api('/api/settings', { method: 'PUT', body: { app_patterns: null } }).then(() => { loadS(); toast('Zurückgesetzt'); }); }}>Auf Standard zurücksetzen</button></div></details><//></div>`;
}
