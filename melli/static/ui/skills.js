import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy } from './core.js';

/* Skills (#5): LiteLLM's skill catalog, shown and filled from Melli (melli/skills.py). Claude Code installs from it. */

const errMsg = (e) => toast(e.message || 'Fehler');
const toB64 = (file) => new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1] || ''); r.onerror = bad; r.readAsDataURL(file); });

export function Skills() {
  const [d, setD] = useState(null), [err, setErr] = useState('');
  const [g, setG] = useState({ name: '', repo: '', path: '', description: '' }), [busy, setBusy] = useState(false);
  const load = () => api('/api/skills').then((r) => { setD(r); setErr(''); }).catch((e) => setErr(e.message || 'Fehler'));
  useEffect(() => { load(); }, []);
  const upload = async (file) => {
    if (!file) return;
    setBusy(true);
    try { const r = await api('/api/skills/upload', { method: 'POST', body: { filename: file.name, data: await toB64(file) } }); toast(`„${r.name || file.name}“ hochgeladen`); load(); } catch (e) { errMsg(e); }
    setBusy(false);
  };
  const addGit = async () => {
    setBusy(true);
    try { await api('/api/skills/git', { method: 'POST', body: g }); toast('Eingetragen'); setG({ name: '', repo: '', path: '', description: '' }); load(); } catch (e) { errMsg(e); }
    setBusy(false);
  };
  const del = async (s) => { if (!confirm(`„${s.name}“ aus dem Katalog nehmen? Wer ihn schon installiert hat, behält ihn.`)) return; try { await api('/api/skills/' + encodeURIComponent(s.name), { method: 'DELETE' }); toast('Entfernt'); load(); } catch (e) { errMsg(e); } };
  const cmd = d ? `claude plugin marketplace add ${d.marketplace}` : '';
  return html`<div class="card sec"><div class="row" style="align-items:flex-start"><div class="sp"><h3>Skills für alle</h3>
      <p class="dim" style="margin:2px 0 0">Anleitungen und Arbeitsweisen (SKILL.md), die alle Agenten im Haus nutzen können. LiteLLM führt den Katalog, Claude Code installiert daraus.</p></div></div><div class="secb">
    ${err ? html`<div class="dim">${err}</div>` : !d ? html`<div class="dim">Lädt …</div>` : !d.mode ? html`<div class="dim">Diese LiteLLM-Version hat noch keinen Skill-Katalog. Nach einem Update von LiteLLM erscheint er hier.</div>` : html`
      <div class="kv"><span class="dim">Katalog für Claude Code</span><code class="mono" style="overflow-wrap:anywhere">${cmd}</code><button class="btn sm" onClick=${() => copy(cmd)}>Kopieren</button></div>
      <p class="dim" style="font-size:13px;margin:6px 0 0">Danach einen Skill mit <span class="mono">claude plugin install NAME@litellm</span> holen (oder in Claude Code mit <span class="mono">/plugin</span> aussuchen).</p>
      <div style="margin-top:12px">${d.skills.length ? d.skills.map((s) => html`<div key=${s.name} class="row" style="gap:10px;padding:8px 0;border-top:1px solid var(--line);flex-wrap:wrap"><div class="sp" style="min-width:0"><b>${s.name}</b>${s.version ? html` <span class="dim">${s.version}</span>` : ''}${s.public ? '' : html` <span class="pill" title="Taucht im Katalog nur mit Schlüssel auf">nicht öffentlich</span>`}<div class="dim" style="font-size:13px">${s.description}</div>
          ${s.source?.repo || s.source?.url ? html`<div class="dim mono" style="font-size:12px;overflow-wrap:anywhere">${s.source.repo || s.source.url}${s.source.path ? ' · ' + s.source.path : ''}</div>` : ''}</div>
          <button class="btn sm" onClick=${() => copy(`claude plugin install ${s.name}@litellm`)}>Befehl kopieren</button><button class="btn sm danger" onClick=${() => del(s)}>Entfernen</button></div>`) : html`<div class="dim">Noch keine Skills im Katalog.</div>`}</div>
      ${d.mode === 'hub' ? html`<h4 style="margin:16px 0 4px">Skill hochladen</h4><p class="dim" style="margin:0 0 6px;font-size:13px">Eine ZIP-Datei mit einem Ordner, in dem eine SKILL.md liegt (bis 10 MB).</p>
        <label class="btn sm" style="cursor:pointer"><${Icon} name="upload" size=${13}/> ZIP wählen<input type="file" accept=".zip,application/zip" style="display:none" disabled=${busy} onChange=${(e) => { upload(e.target.files[0]); e.target.value = ''; }}/></label>` : ''}
      <h4 style="margin:16px 0 4px">Aus einem Git-Repository eintragen</h4>
      <p class="dim" style="margin:0 0 6px;font-size:13px">Das Repository muss ein Claude-Code-Plugin sein (mit Ordner skills/). Claude Code lädt es beim Installieren selbst, Melli prüft den Inhalt nicht. Nur eintragen, wem du vertraust.</p>
      <div class="fgrid"><label class="field"><span class="fl">Name</span><input placeholder="z. B. haus-regeln" value=${g.name} onInput=${(e) => setG({ ...g, name: e.target.value })}/></label>
        <label class="field"><span class="fl">Repository</span><input class="mono" placeholder="org/repo oder https://…git" value=${g.repo} onInput=${(e) => setG({ ...g, repo: e.target.value })}/></label>
        <label class="field"><span class="fl">Unterordner (optional)</span><input class="mono" placeholder="plugins/haus-regeln" value=${g.path} onInput=${(e) => setG({ ...g, path: e.target.value })}/></label>
        <label class="field"><span class="fl">Beschreibung</span><input value=${g.description} onInput=${(e) => setG({ ...g, description: e.target.value })}/></label></div>
      <div class="row" style="margin-top:10px"><button class="btn pri" disabled=${busy || !g.name || !g.repo} onClick=${addGit}><${Icon} name="save"/> Eintragen</button></div>`}
  </div></div>`;
}
