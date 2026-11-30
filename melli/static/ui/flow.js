import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import { html, Icon, shortModel, clientLabel, deviceKind, deviceState } from './core.js';

/* The flow: clients (left) -> Melli (middle) -> machines (right). Every request is a light dot that flies there and back.
   Dots are animated with the Web Animations API on a layer Preact never re-renders, using transform + opacity only. */

const mobile = () => matchMedia('(max-width:900px)').matches;
const calm = () => matchMedia('(prefers-reduced-motion:reduce)').matches;

export function Flow({ flow, devices, onOpen }) {
  const wrap = useRef(), layer = useRef();
  const prev = useRef(null);
  const [geo, setGeo] = useState({ w: 0, h: 0, pos: {} });
  const reqs = flow.requests || [];
  const pool = devices.filter((d) => d.state === 'active' || d.state === 'paused');
  const clients = [...new Set(reqs.map((r) => r.client))];
  const running = reqs.filter((r) => r.state === 'running' || r.state === 'waiting').length;
  const routing = reqs.filter((r) => r.state === 'routing').length;
  const last = [...reqs].reverse().find((r) => r.device);

  // measure node centres relative to the flow box (for lines and dots)
  const measure = () => {
    const el = wrap.current; if (!el) return;
    const box = el.getBoundingClientRect(), pos = {};
    el.querySelectorAll('[data-node]').forEach((n) => {
      const r = n.getBoundingClientRect();
      pos[n.dataset.node] = { x: r.left - box.left + r.width / 2, y: r.top - box.top + r.height / 2, l: r.left - box.left, r: r.right - box.left };
    });
    setGeo({ w: box.width, h: box.height, pos });
  };
  useLayoutEffect(measure, [pool.length, clients.join('|'), reqs.length]);
  useEffect(() => { const ro = new ResizeObserver(measure); if (wrap.current) ro.observe(wrap.current); return () => ro.disconnect(); }, []);

  const fly = (a, b, cls = '', ms = 650, delay = 0) => {
    if (mobile() || calm() || !layer.current) return;
    const A = geo.pos[a], B = geo.pos[b]; if (!A || !B) return;
    const d = document.createElement('div'); d.className = 'fdot ' + cls; layer.current.append(d);
    const pa = { x: a.startsWith('c:') ? A.r : a === 'hub' ? A.x : A.l, y: A.y }, pb = { x: b.startsWith('d:') ? B.l : b === 'hub' ? B.x : B.r, y: B.y };
    const an = d.animate([{ transform: `translate(${pa.x}px,${pa.y}px)`, opacity: 0 }, { opacity: 1, offset: .15 }, { opacity: 1, offset: .85 }, { transform: `translate(${pb.x}px,${pb.y}px)`, opacity: 0 }], { duration: ms, delay, easing: 'cubic-bezier(.4,0,.2,1)', fill: 'both' });
    an.onfinish = () => d.remove();
  };

  // react to lifecycle changes: start -> client to Melli, dispatch -> Melli to machine, end -> back again
  useEffect(() => {
    const now = Object.fromEntries(reqs.map((r) => [r.id, r.state]));
    if (prev.current) {
      for (const r of reqs) {
        const p = prev.current[r.id], c = 'c:' + r.client, dv = 'd:' + r.device;
        if (!p) fly(c, 'hub', r.external ? 'ext' : '');
        const active = (s) => s === 'running' || s === 'waiting';
        if (active(r.state) && (!p || p === 'routing')) fly('hub', dv, r.external ? 'ext' : '', 650, p ? 0 : 450);
        if ((r.state === 'done' || r.state === 'failed') && p && p !== 'done' && p !== 'failed') { fly(dv, 'hub', 'ret', 600); fly('hub', c, 'ret', 600, 620); }
      }
    }
    prev.current = now;
  }, [reqs.map((r) => r.id + r.state).join('|')]);

  const lines = [];
  const hub = geo.pos.hub;
  if (hub) {
    for (const c of clients) { const p = geo.pos['c:' + c]; if (p) lines.push({ k: 'c' + c, x1: p.r, y1: p.y, x2: hub.x, y2: hub.y, on: reqs.some((r) => r.client === c && r.state !== 'done' && r.state !== 'failed') }); }
    for (const d of pool) { const p = geo.pos['d:' + d.display_name]; if (p) lines.push({ k: 'd' + d.id, x1: hub.x, y1: hub.y, x2: p.l, y2: p.y, off: d.status !== 'online', w: 1 + Math.min(3, (flow.inflight || {})[d.display_name] || 0), on: ((flow.inflight || {})[d.display_name] || 0) > 0 }); }
  }
  const curve = (l) => { const mx = (l.x1 + l.x2) / 2; return `M${l.x1} ${l.y1} C${mx} ${l.y1} ${mx} ${l.y2} ${l.x2} ${l.y2}`; };

  return html`<div class="flow" ref=${wrap} role="group" aria-label="Live-Fluss der Anfragen">
    <svg class="lines" aria-hidden="true">${lines.map((l) => html`<path key=${l.k} d=${curve(l)} fill="none" stroke=${l.off ? 'var(--bad)' : l.on ? 'var(--accent)' : 'var(--line2)'} stroke-width=${l.w || 1.2} stroke-dasharray=${l.off ? '4 5' : ''} opacity=${l.off ? .5 : l.on ? .9 : 1} style="transition:stroke .3s"/>`)}</svg>
    <div class="dots" ref=${layer} aria-hidden="true"></div>

    <div class="col col-cli"><h3>Wer fragt</h3>
      ${clients.length ? clients.map((c) => {
        const mine = reqs.filter((r) => r.client === c), act = mine.filter((r) => r.state !== 'done' && r.state !== 'failed').length;
        return html`<div class=${'node ' + (act ? 'work' : '')} key=${c} data-node=${'c:' + c}>
          <div class="t"><${Icon} name="terminal"/><span class="nm">${clientLabel(c)}</span></div>
          <div class="sub">${act ? `${act} Anfrage${act > 1 ? 'n' : ''} aktiv` : 'fertig'} · ${shortModel(mine[mine.length - 1].model)}</div></div>`;
      }) : html`<div class="empty" data-node="c:leer">Gerade fragt niemand an.<br/>Sobald ein Tool Melli nutzt, erscheint es hier.</div>`}
    </div>

    <div class=${'col hub ' + (routing || running ? 'active' : '')}>
      <div class="core" data-node="hub"><${Icon} name="route" size=${38}/></div>
      <div class="lbl">MELLI</div>
      <div class="why">${last ? html`→ ${last.device}<br/>${last.reason || ''}` : routing ? 'wählt gerade …' : 'wartet auf Anfragen'}</div>
    </div>

    <div class="col col-dev"><h3>Wer antwortet</h3>
      ${pool.length ? pool.map((d) => {
        const st = deviceState(d), n = (flow.inflight || {})[d.display_name] || 0, slots = flow.slots || 1;
        const loaded = (d.endpoints || []).flatMap((e) => (e.models || []).filter((m) => m.loaded)), broken = (d.endpoints || []).flatMap((e) => (e.models || []).filter((m) => m.broken));
        const g = d.gpu_stats && d.gpu_stats.mem_total ? d.gpu_stats : null;
        return html`<button class=${'node ' + st.k + (n ? ' work' : '')} key=${d.id} data-node=${'d:' + d.display_name} onClick=${() => onOpen(d.id)} style="text-align:left;color:inherit;width:100%">
          <div class="t"><${Icon} name=${deviceKind(d)}/><span class="nm">${d.display_name}</span><span class="sp"></span>${st.icon ? html`<${Icon} name=${st.icon} cls="dim"/>` : ''}<span class=${'dot ' + st.tone}></span></div>
          <div class="sub">${st.k === 'on' || st.k === 'work' ? (n ? `${Math.min(n, slots)} arbeitet${n > slots ? ` · ${n - slots} wartet` : ''}` : 'bereit') : st.label}${loaded[0] ? ' · ' + shortModel(loaded[0].model_id) : ''}</div>
          ${st.k === 'on' ? html`<div class="slots">${Array.from({ length: Math.max(slots, n) }, (_, i) => html`<span key=${i} class=${'slot ' + (i < Math.min(n, slots) ? 'run' : i < n ? 'wait' : '')}></span>`)}</div>` : ''}
          ${g ? html`<div class="bar" style="margin-top:8px" title=${`${Math.round(g.mem_used / 1024)} von ${Math.round(g.mem_total / 1024)} GB Grafikspeicher`}><i style=${'width:' + Math.round(100 * g.mem_used / g.mem_total) + '%'}></i></div>` : ''}
          ${broken.length ? html`<div class="sub" style="color:var(--bad)" title=${broken[0].broken}><${Icon} name="triangle-alert" size=${12}/> ${shortModel(broken[0].model_id)} antwortet nicht</div>` : ''}
        </button>`;
      }) : html`<div class="empty">Noch keine Maschine im Pool.</div>`}
    </div>
  </div>`;
}
