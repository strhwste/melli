import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import { html, Icon, shortModel, clientLabel, deviceKind, deviceState } from './core.js';

/* The flow: clients (left) -> Melli (middle) -> machines (right). Every request is a light dot that flies there and back.
   Dots are animated with the Web Animations API on a layer Preact never re-renders, using transform + opacity only. */

const mobile = () => matchMedia('(max-width:900px)').matches;
const calm = () => matchMedia('(prefers-reduced-motion:reduce)').matches;

export function Flow({ flow, devices, onOpen }) {
  const wrap = useRef(), layer = useRef(), core = useRef();
  const prev = useRef(null);
  const [geo, setGeo] = useState({ w: 0, h: 0, pos: {} });
  const reqs = flow.requests || [];
  const pool = devices.filter((d) => d.state === 'active' || d.state === 'paused');
  const clients = [...new Set(reqs.map((r) => r.client))];
  const running = reqs.filter((r) => r.state === 'running' || r.state === 'waiting').length;
  const routing = reqs.filter((r) => r.state === 'routing').length;
  const queued = reqs.filter((r) => r.state === 'queued');          // in Melli's waiting room: NOT sent yet, not at any machine
  const last = [...reqs].reverse().find((r) => r.device);

  const curve = (l) => { const mx = (l.x1 + l.x2) / 2; return `M${l.x1} ${l.y1} C${mx} ${l.y1} ${mx} ${l.y2} ${l.x2} ${l.y2}`; };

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

  const fly = (a, b, cls = '', ms = 750, delay = 0) => {
    if (mobile() || calm() || !layer.current) return;
    const A = geo.pos[a], B = geo.pos[b]; if (!A || !B) return;
    const pa = { x: a.startsWith('c:') ? A.r : a === 'hub' ? A.x : A.l, y: A.y }, pb = { x: b.startsWith('d:') ? B.l : b === 'hub' ? B.x : B.r, y: B.y };
    const d = document.createElement('div'); d.className = 'fdot ' + cls;
    d.style.offsetPath = `path("${curve({ x1: pa.x, y1: pa.y, x2: pb.x, y2: pb.y })}")`; d.style.offsetRotate = '0deg';
    layer.current.append(d);
    const an = d.animate([{ offsetDistance: '0%', opacity: 0 }, { opacity: 1, offset: .12 }, { opacity: 1, offset: .88 }, { offsetDistance: '100%', opacity: 0 }], { duration: ms, delay, easing: 'cubic-bezier(.45,0,.2,1)', fill: 'both' });
    an.onfinish = () => {
      d.remove();
      if (b === 'hub' && core.current) core.current.animate([{ transform: 'scale(1)' }, { transform: 'scale(1.06)' }, { transform: 'scale(1)' }], { duration: 360, easing: 'ease-out' });
    };
  };

  // react to lifecycle changes: start -> client to Melli, dispatch -> Melli to machine, end -> back again
  useEffect(() => {
    const now = Object.fromEntries(reqs.map((r) => [r.id, r.state]));
    if (prev.current) {
      for (const r of reqs) {
        const p = prev.current[r.id], c = 'c:' + r.client, dv = 'd:' + r.device;
        if (!p) fly(c, 'hub', r.external ? 'ext' : '');
        const active = (s) => s === 'running' || s === 'waiting';
        if (active(r.state) && (!p || p === 'routing' || p === 'queued')) fly('hub', dv, r.external ? 'ext' : '', 650, p ? 0 : 450);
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

  return html`<div class="flow" ref=${wrap} role="group" aria-label="Live-Fluss der Anfragen">
    <svg class="lines" aria-hidden="true">${lines.map((l) => html`<path key=${l.k} d=${curve(l)} fill="none" class=${l.on ? 'on' : ''} stroke=${l.off ? 'var(--bad)' : l.on ? 'var(--accent)' : 'var(--line2)'} stroke-width=${l.on ? Math.max(2.2, l.w || 0) : 1.4} stroke-dasharray=${l.off ? '4 5' : ''} opacity=${l.off ? .5 : l.on ? .9 : 1} style="transition:stroke .3s"/>`)}</svg>
    <div class="dots" ref=${layer} aria-hidden="true"></div>

    <div class="col col-cli"><h3>Wer fragt</h3>
      ${clients.length ? clients.map((c) => {
        const mine = reqs.filter((r) => r.client === c), act = mine.filter((r) => r.state !== 'done' && r.state !== 'failed').length;
        return html`<div class=${'node cli ' + (act ? 'work' : '')} key=${c} data-node=${'c:' + c}>
          <div class="t"><${Icon} name="terminal"/><span class="nm">${clientLabel(c)}</span></div>
          <div class="sub">${act ? `${act} Anfrage${act > 1 ? 'n' : ''} aktiv` : 'fertig'} · ${shortModel(mine[mine.length - 1].model)}</div></div>`;
      }) : html`<div class="empty" data-node="c:leer">Gerade fragt niemand an.<br/>Sobald ein Tool Melli nutzt, erscheint es hier.</div>`}
    </div>

    <div class=${'col hub ' + (routing || running || queued.length ? 'active' : '')}>
      <div class="core" data-node="hub" ref=${core}><span class="halo"></span><span class="rg"></span><span class="rg r2"></span><span class="orbit"></span><${Plane}/></div>
      <div class="lbl">MELLI</div>
      <div class="why" key=${last ? last.id + last.state : routing}>${last ? html`<b>→ ${last.device}</b><br/>${last.reason || ''}` : routing ? 'wählt gerade …' : 'wartet auf Anfragen'}</div>
      ${queued.length ? html`<div class="wroom" role="status"><b><${Icon} name="pause" size=${12}/> Wartezimmer: ${queued.length}</b>
        ${queued.slice(0, 4).map((r) => html`<div key=${r.id} class="dim">${clientLabel(r.client)} → ${r.target || '?'} · Platz ${r.pos || '?'} · ${Math.round(r.age)} s<br/><span style="font-size:11px">noch nicht gesendet, ${shortModel(r.model)}</span></div>`)}</div>` : ''}
    </div>

    <div class="col col-dev"><h3>Wer antwortet</h3>
      ${pool.length ? pool.map((d) => {
        const st = deviceState(d), n = (flow.inflight || {})[d.display_name] || 0, slots = flow.slots || 1, nq = queued.filter((r) => r.target === d.display_name).length;
        const loaded = (d.endpoints || []).flatMap((e) => (e.models || []).filter((m) => m.loaded)), broken = (d.endpoints || []).flatMap((e) => (e.models || []).filter((m) => m.broken));
        const g = d.gpu_stats && d.gpu_stats.mem_total ? d.gpu_stats : null;
        return html`<button class=${'node ' + st.k + (n ? ' work' : '')} key=${d.id} data-node=${'d:' + d.display_name} onClick=${() => onOpen(d.id)} style="text-align:left;color:inherit;width:100%">
          <div class="t"><${Icon} name=${deviceKind(d)}/><span class="nm">${d.display_name}</span><span class="sp"></span>${st.icon ? html`<${Icon} name=${st.icon} cls="dim"/>` : ''}<span class=${'dot ' + st.tone}></span></div>${st.k === 'off' ? html`<span class="zz" aria-hidden="true">z</span>` : ''}
          <div class="sub">${st.k === 'on' || st.k === 'work' ? (n ? `${Math.min(n, slots)} arbeitet${n > slots ? ` · ${n - slots} wartet` : ''}` : 'bereit') : st.label}${loaded[0] ? ' · ' + shortModel(loaded[0].model_id) : ''}${nq ? ` · ${nq} im Wartezimmer` : ''}</div>
          ${st.k === 'on' ? html`<div class="slots">${Array.from({ length: Math.max(slots, n) }, (_, i) => html`<span key=${i} class=${'slot ' + (i < Math.min(n, slots) ? 'run' : i < n ? 'wait' : '')}></span>`)}</div>` : ''}
          ${g ? html`<div class="bar" style="margin-top:8px" title=${`${Math.round(g.mem_used / 1024)} von ${Math.round(g.mem_total / 1024)} GB Grafikspeicher`}><i style=${'width:' + Math.round(100 * g.mem_used / g.mem_total) + '%'}></i></div>` : ''}
          ${broken.length ? html`<div class="sub" style="color:var(--bad)" title=${broken[0].broken}><${Icon} name="triangle-alert" size=${12}/> ${shortModel(broken[0].model_id)} antwortet nicht</div>` : ''}
        </button>`;
      }) : html`<div class="empty">Noch keine Maschine im Pool.</div>`}
    </div>
  </div>`;
}

/* Melli's aircraft (Rumpler Taube from above), the same drawing as the logo */
function Plane() {
  return html`<svg class="plane" viewBox="40 120 432 300" aria-hidden="true">
    <defs><linearGradient id="fp-w" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#C3CCFF"/><stop offset="1" stop-color="#7E8FFB"/></linearGradient>
      <linearGradient id="fp-b" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#E4E8FF"/><stop offset="1" stop-color="#8B9DFF"/></linearGradient></defs>
    <path fill="url(#fp-w)" d="M248 196 C200 186 140 196 92 232 C70 249 56 272 52 296 C51 304 58 307 64 302 C76 291 90 287 104 288 C116 280 130 280 142 284 C154 276 170 276 182 281 C200 272 222 270 248 274 Z"/>
    <path fill="url(#fp-w)" d="M264 196 C312 186 372 196 420 232 C442 249 456 272 460 296 C461 304 454 307 448 302 C436 291 422 287 408 288 C396 280 382 280 370 284 C358 276 342 276 330 281 C312 272 290 270 264 274 Z"/>
    <path fill="url(#fp-w)" d="M256 350 C236 352 214 364 202 384 C198 392 204 398 212 396 C226 392 238 396 246 404 C250 408 262 408 266 404 C274 396 286 392 300 396 C308 398 314 392 310 384 C298 364 276 352 256 350 Z"/>
    <path fill="url(#fp-b)" d="M256 138 C267 138 271 156 271 176 L271 360 C271 374 266 384 256 384 C246 384 241 374 241 360 L241 176 C241 156 245 138 256 138 Z"/>
    <rect class="prop" x="228" y="131" width="60" height="7" rx="3.5" fill="#E4E8FF"/>
  </svg>`;
}
