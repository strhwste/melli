import { useEffect, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy, shortModel, fmtTime } from './core.js';
import { nf, Field, Section, errMsg, useLoad, isLocked, LOCK_NOTE } from './set-common.js';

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
export function ModelChoice({ models, openExplain, demo, setDemo }) {
  const [aliases, loadA] = useLoad(() => api('/api/aliases'));
  const [s, loadS] = useLoad(() => api('/api/settings'));
  const [rows, setRows] = useState(null), [open, setOpen] = useState(null);
  useEffect(() => { if (aliases) setRows(aliases.map((a) => ({ ...a, models: a.models.join(', ') }))); }, [aliases]);
  if (!rows || !s) return html`<div class="dim">Lade …</div>`;
  const saveAliases = async () => { try { await api('/api/aliases', { method: 'PUT', body: rows.filter((r) => r.name.trim()).map((r) => ({ name: r.name.trim(), models: r.models.split(',').map((x) => x.trim()).filter(Boolean), strategy: r.strategy || 'schnell' })) }); toast('Aliase gespeichert'); loadA(); } catch (e) { errMsg(e); } };
  const names = (models || []).map((m) => m.model);
  return html`<div class="stack"><datalist id="modelnames">${names.map((n) => html`<option value=${n} key=${n}/>`)}</datalist>
    <${Section} title="Standard-Strategie" sub="Wie Melli unter mehreren passenden Maschinen wählt. Je Alias lässt sich das überschreiben." actions=${html`<button class="btn ghost" onClick=${openExplain}><${Icon} name="circle-help"/> Wie entscheidet Melli?</button>`}>
      <div class="row"><select disabled=${isLocked(s, 'strategy_default')} value=${s.strategy_default || 'schnell'} onChange=${async (e) => { try { await api('/api/settings', { method: 'PUT', body: { strategy_default: e.target.value } }); toast('Gespeichert'); loadS(); } catch (x) { errMsg(x); } }}>${STRATS.map(([k, l]) => html`<option value=${k} key=${k}>${l}</option>`)}</select>${isLocked(s, 'strategy_default') ? html`<span class="dim"><${Icon} name="lock" size=${12}/> ${LOCK_NOTE}</span>` : ''}</div><${StrategyPanel} strategy=${s.strategy_default || 'schnell'} models=""/>
      <label class="row dim" style="gap:8px;margin-top:6px;flex-wrap:nowrap;align-items:flex-start"><input type="checkbox" checked=${demo} onChange=${(e) => setDemo(e.target.checked)}/><span>Demo-Anfragen auf der Übersicht zeigen (nur zur Ansicht, belastet keine Maschine)</span></label><//>
    <${Section} title="Aliase" sub="Ein Name wie „coder“ verweist auf eine geordnete Liste echter Modelle auf verschiedenen Maschinen." actions=${html`<button class="btn" onClick=${() => setRows([...rows, { name: '', models: '', strategy: 'schnell' }])}><${Icon} name="plus"/> Alias</button>`}>
      ${rows.map((r, i) => html`<div class="row" style="margin-bottom:8px" key=${i}><input placeholder="Name" value=${r.name} style="width:140px" readOnly=${r.always_local} title=${r.always_local ? 'Der Name ist von der Vorlage festgelegt' : ''} onInput=${(e) => { const n = [...rows]; n[i] = { ...r, name: e.target.value }; setRows(n); }}/>
        <input placeholder="Modell 1, Modell 2, …" value=${r.models} class="sp" style="min-width:200px" list="modelnames" onInput=${(e) => { const n = [...rows]; n[i] = { ...r, models: e.target.value }; setRows(n); }}/>
        <select value=${r.strategy || 'schnell'} onChange=${(e) => { const n = [...rows]; n[i] = { ...r, strategy: e.target.value }; setRows(n); }}>${STRATS.map(([k, l]) => html`<option value=${k} key=${k}>${l}</option>`)}</select>
        <button class="btn sm" onClick=${() => setOpen(open === i ? null : i)} aria-expanded=${open === i}>${open === i ? 'Erklärung zu' : 'Erklärung'}</button>
        ${r.always_local ? html`<span class="pill ok" title="Anfragen an diesen Alias verlassen nie das eigene Netz. Nur die Vorlage kann das ändern."><${Icon} name="lock" size=${12}/> immer lokal (von der Vorlage festgelegt)</span>`
          : html`<button class="btn sm danger" onClick=${() => setRows(rows.filter((_, j) => j !== i))} aria-label="Alias entfernen"><${Icon} name="trash-2" size=${13}/></button>`}</div>${open === i ? html`<${StrategyPanel} strategy=${r.strategy || 'schnell'} models=${r.models.split(',').map((x) => x.trim()).filter(Boolean).join(',')}/>` : ''}`)}
      ${rows.length ? '' : html`<div class="dim">Noch kein Alias.</div>`}<div class="row" style="margin-top:10px"><button class="btn pri" onClick=${saveAliases}><${Icon} name="save"/> Aliase speichern</button></div><//>
    <${AutoSection} s=${s} reload=${loadS} names=${names}/></div>`;
}

/* Everything about the model name `auto` in one place: how it reads a request (fast = embedding ~0.1 s, smart = a small
   language model judges it ~1-3 s, once per conversation), which embedding model it uses, optional fixed tiers, and a try-out. */
function AutoSection({ s, reload, names }) {
  const [mode, setMode] = useState(s.auto_mode === 'klug' ? 'klug' : 'schnell'), [dm, setDm] = useState(s.decision_model?.model || ''), [keep, setKeep] = useState(s.decision_keep !== false);
  const [emb, setEmb] = useState(s.decision_embedding || { model: '', base_url: '' }), [tiers, setTiers] = useState(s.auto_tiers || { klein: [], mittel: [], gross: [] }), [ev, setEv] = useState(null);
  const [decider, setDecider] = useState(undefined), [txt, setTxt] = useState(''), [res, setRes] = useState(null), [busy, setBusy] = useState(false);
  const loadDecider = () => api('/api/auto/decider').then((r) => setDecider(r.model)).catch(() => setDecider(null));
  useEffect(() => { loadDecider(); }, [s]);
  const chat = names.filter((n) => !/embed|rerank|whisper|tts|comfy/i.test(n));
  const save = async () => {
    try { await api('/api/settings', { method: 'PUT', body: { auto_mode: mode, decision_model: dm ? { model: dm } : null, decision_keep: keep, decision_embedding: emb.model && emb.base_url ? emb : null, auto_tiers: tiers } }); toast('Gespeichert'); reload(); } catch (e) { errMsg(e); }
  };
  const evaluate = async () => { setEv('…'); try { setEv(await api('/api/auto/evaluate', { method: 'POST' })); } catch (e) { setEv(null); errMsg(e); } };
  const tryIt = async () => { setBusy(true); setRes(null); try { setRes(await api('/api/auto/try', { method: 'POST', body: { text: txt } })); } catch (e) { errMsg(e); } setBusy(false); };
  const opt = (k, title, sub) => html`<label class="row" style="gap:8px;margin:8px 0;align-items:flex-start"><input type="radio" name="automode" checked=${mode === k} onChange=${() => setMode(k)}/><span><b>${title}</b><div class="dim">${sub}</div></span></label>`;
  const tier = (k, lbl) => html`<${Field} label=${lbl}><input value=${(tiers[k] || []).join(', ')} onInput=${(e) => setTiers({ ...tiers, [k]: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} placeholder="leer = Melli wählt nach Modellgröße" list="modelnames"/><//>`;
  return html`<${Section} title="Automatische Modellwahl (auto)" sub="Der Name „auto“ lässt Melli das Modell aus der Anfrage wählen: kleine Fragen ans kleine Modell, Code ans große. Gilt auch für Aliase mit der Strategie „Automatisch“. Melli merkt sich die Wahl für die ganze Unterhaltung, entschieden wird nur bei der ersten Nachricht.">
    <h4 style="margin:4px 0 2px">Wie gründlich soll „auto“ entscheiden?</h4>
    ${opt('schnell', 'Schnell (empfohlen)', 'Melli vergleicht die Anfrage mit Beispielen. Dafür braucht es ein kleines Embedding-Modell (siehe unten). Rund 0,1 Sekunden.')}
    ${opt('klug', 'Klug', 'Ein kleines Sprachmodell liest die Anfrage und schätzt ein, wie schwer sie ist, mit kurzer Begründung. Dauert 1 bis 3 Sekunden. Braucht es länger als 3 Sekunden, entscheidet Melli wie bei „Schnell“.')}
    ${mode === 'klug' ? html`<div class="fgrid" style="margin-top:6px"><label class="field"><span class="fl">Welches Modell entscheidet?</span>
      <select value=${dm} onChange=${(e) => setDm(e.target.value)}><option value="">Automatisch: ein kleines, gerade geladenes Modell auf einer freien Maschine</option>${chat.map((n) => html`<option value=${n} key=${n}>${shortModel(n)}</option>`)}</select>
      <span class="dim fh">${decider === undefined ? 'Prüfe …' : decider ? html`Gerade würde <b>${shortModel(decider)}</b> entscheiden.` : 'Gerade ist kein passendes Modell geladen. Dann entscheidet Melli wie bei „Schnell“.'} Ein Chat-Modell lädt Melli dafür nie.</span></label></div>` : ''}
    <label class="row" style="gap:8px;margin:10px 0 0;align-items:flex-start"><input type="checkbox" checked=${keep} onChange=${(e) => setKeep(e.target.checked)}/><span class="sp" style="min-width:0"><b>Decision-Modell geladen halten</b><div class="dim">Ist ein Decision-Modell installiert (Seite Modelle → Empfehlungen), lädt Melli es selbst, sobald ein Rechner frei ist und es neben den anderen Modellen in den Speicher passt. Sonst würde LM Studio es beim nächsten Chat-Modell wieder hinauswerfen. Melli entlädt dafür nichts.</div></span></label>
    <h4 style="margin:16px 0 6px">Embedding-Modell</h4>
    <div class="dim" style="margin-bottom:8px">Ein kleines Modell auf irgendeiner Maschine (z. B. nomic-embed). „Schnell“ braucht es, ebenso „Werkzeuge vorfiltern“ und die Datenschutzprüfung.</div>
    <div class="fgrid"><${Field} label="Embedding-Modell"><input value=${emb.model} onInput=${(e) => setEmb({ ...emb, model: e.target.value })} placeholder="text-embedding-nomic-embed-text-v1.5" list="modelnames"/><//>
      <${Field} label="Adresse des Servers"><input value=${emb.base_url} onInput=${(e) => setEmb({ ...emb, base_url: e.target.value })} placeholder="http://192.168.178.175:1234/v1"/><//></div>
    <details style="margin-top:14px"><summary class="dim" style="cursor:pointer">Feste Zuordnung (optional)</summary><div class="fgrid" style="margin-top:10px">${tier('klein', 'Kleine Aufgaben')}${tier('mittel', 'Mittlere Aufgaben')}${tier('gross', 'Schwere Aufgaben')}</div></details>
    <div class="row" style="margin-top:14px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button><button class="btn" disabled=${!emb.model} onClick=${evaluate}><${Icon} name="check"/> Trefferquote prüfen</button></div>
    ${ev === '…' ? html`<div class="dim" style="margin-top:8px">Prüfe …</div>` : ev ? html`<div class="attn ${ev.accuracy >= .8 ? '' : 'busy'}" style="margin:12px 0 0"><${Icon} name=${ev.accuracy >= .8 ? 'circle-check' : 'triangle-alert'} size=${20}/><div class="sp"><b>${Math.round(ev.accuracy * 100)} % richtig</b> bei ${ev.n} Testsätzen, Median ${ev.median_ms} ms<div class="dim">Ziel: mindestens 80 %. ${ev.rows.filter((r) => r.expected !== r.got).map((r) => `„${r.text.slice(0, 40)}“ → ${r.got} statt ${r.expected}`).join(' · ')}</div></div></div>` : ''}
    <h4 style="margin:16px 0 6px">Ausprobieren</h4>
    <div class="dim" style="margin-bottom:6px">Schreib eine Beispiel-Anfrage. Melli zeigt, welches Modell gewählt würde und warum. Es wird nichts gesendet und nichts gemerkt. (Erst speichern, wenn du die neue Einstellung testen willst.)</div>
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

/* ---------------------------------------------------------------- Externe Anbieter */
function Providers() {
  const [list, load] = useLoad(() => api('/api/externals'));
  const [f, setF] = useState({ name: '', litellm_model: '', api_base: '', api_key: '', rule: 'lokal-sonst-extern' });
  const save = async () => { if (!f.name || !f.litellm_model) return toast('Name und Modell eintragen'); try { await api('/api/externals/' + encodeURIComponent(f.name), { method: 'PUT', body: { litellm_model: f.litellm_model, api_base: f.api_base, api_key: f.api_key || undefined, rule: f.rule } }); toast('Gespeichert'); setF({ ...f, name: '', litellm_model: '', api_key: '' }); load(); } catch (e) { errMsg(e); } };
  return html`<${Section} title="Externe Anbieter" sub="Standardmäßig aus. Nur Modelle, bei denen du hier etwas einträgst, können Daten nach außen geben. API-Schlüssel werden gespeichert, aber nie wieder angezeigt.">
    ${(list || []).map((x) => html`<div class="crow" key=${x.name}><${Icon} name="cloud" cls="ext"/><div class="sp"><b>${x.name}</b> <span class="dim mono">→ ${x.litellm_model}</span><div class="dim" style="font-size:12px">${{ 'lokal-sonst-extern': 'Erst lokal, bei Ausfall extern', extern: 'Immer extern', lokal: 'Nur lokal (aus)' }[x.rule]}</div></div>
      <button class="btn sm danger" onClick=${async () => { if (confirm(`Anbieter für ${x.name} entfernen?`)) { await api('/api/externals/' + encodeURIComponent(x.name), { method: 'DELETE' }); load(); } }} aria-label="Entfernen"><${Icon} name="trash-2" size=${13}/></button></div>`)}
    ${list && !list.length ? html`<div class="dim">Keine externen Anbieter. Alles bleibt in deinem Netz.</div>` : ''}
    <h4 style="margin:16px 0 8px">Anbieter hinzufügen</h4>
    <div class="fgrid"><${Field} label="Für dieses Modell/Alias"><input value=${f.name} onInput=${(e) => setF({ ...f, name: e.target.value })} placeholder="coder"/><//><${Field} label="Anbieter-Modell" hint="Format von LiteLLM, z. B. openai/gpt-4o oder anthropic/…"><input value=${f.litellm_model} onInput=${(e) => setF({ ...f, litellm_model: e.target.value })}/><//>
      <${Field} label="Adresse (optional)"><input value=${f.api_base} onInput=${(e) => setF({ ...f, api_base: e.target.value })} placeholder="nur für eigene OpenAI-kompatible Dienste"/><//><${Field} label="API-Schlüssel"><input type="password" autocomplete="off" value=${f.api_key} onInput=${(e) => setF({ ...f, api_key: e.target.value })}/><//>
      <${Field} label="Regel"><select value=${f.rule} onChange=${(e) => setF({ ...f, rule: e.target.value })}><option value="lokal-sonst-extern">Erst lokal, sonst extern</option><option value="extern">Immer extern</option><option value="lokal">Nur lokal</option></select><//></div>
    <div class="row" style="margin-top:10px"><button class="btn pri" onClick=${save}><${Icon} name="save"/> Speichern</button></div><//>`;
}

/* ---------------------------------------------------------------- Stau-Schutz */
export function Jam() {
  const [s, loadS] = useLoad(() => api('/api/settings'));
  if (!s) return html`<div class="dim">Lade …</div>`;
  return html`<div class="stack"><${AutoTuning} s=${s} reload=${loadS}/></div>`;
}

/* ---------------------------------------------------------------- Cloud & Datenschutz: everything about data leaving the house */
function CloudFallback({ s, reload }) {
  const on = !!(s.auto_opts || {}).allow_external;
  const set = async (v) => { try { await api('/api/settings', { method: 'PUT', body: { auto_opts: { ...(s.auto_opts || {}), allow_external: v } } }); toast(v ? 'Eingeschaltet' : 'Ausgeschaltet'); reload(); } catch (e) { errMsg(e); } };
  return html`<${Section} title="Wenn im Haus nichts frei ist" sub="Darf „auto“ dann einen externen Anbieter nehmen?">
    <label class="row" style="gap:8px;align-items:flex-start"><input type="checkbox" checked=${on} onChange=${(e) => set(e.target.checked)}/> <span>„auto“ darf auf einen <b>externen Anbieter ausweichen</b>, wenn im Pool gar kein Modell verfügbar ist <span class="dim">(nur Anbieter von oben, der erste alphabetisch. Dann verlassen Daten das Haus. Schlüssel „nur lokal“ und Kinder-Zugänge bleiben immer im Heimnetz. <b>Nur mit geladenem Decision-Modell:</b> es muss jede Anfrage als unbedenklich freigeben, sonst bleibt sie im Haus, siehe unten. Standard: aus.)</span></span></label><//>`;
}
export function Cloud() {
  const [s, loadS] = useLoad(() => api('/api/settings'));
  if (!s) return html`<div class="dim">Lade …</div>`;
  return html`<div class="stack"><${Providers}/><${CloudFallback} s=${s} reload=${loadS}/><${Privacy} reload=${loadS}/></div>`;
}
