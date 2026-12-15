import { h } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import htm from 'htm';
import { ICONS } from './icons.js';

export const html = htm.bind(h);

export function Icon({ name, size = 16, cls = '' }) {
  return html`<svg class=${'ic ' + cls} width=${size} height=${size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" dangerouslySetInnerHTML=${{ __html: ICONS[name] || '' }}></svg>`;
}

export class AuthError extends Error {}

export async function api(path, opt = {}) {
  const r = await fetch(path, { credentials: 'same-origin', headers: { 'content-type': 'application/json' }, ...opt, body: opt.body !== undefined ? JSON.stringify(opt.body) : undefined });
  if (r.status === 401) { window.dispatchEvent(new Event('melli:login')); throw new AuthError('login'); }
  const t = await r.text();
  let j; try { j = JSON.parse(t); } catch { j = t; }
  if (!r.ok) throw new Error((j && j.detail) || (typeof j === 'string' ? j : r.statusText));
  return j;
}

/* F22.7: is SSH switched on? Asked once from /api/about; everything that reaches other machines over SSH hides when off. */
export const SSH_OFF_NOTE = 'SSH ist abgeschaltet (Einstellung bzw. MELLI_SSH=off). Terminal, Schnellaktionen, Einrichtung und Agent-Installation sind deshalb ausgeblendet.';
let sshState = null, sshReq = null;
const sshSubs = new Set();
export function loadSsh(force = false) {
  if (!sshReq || force) sshReq = api('/api/about').then((a) => { sshState = a.ssh !== false; sshSubs.forEach((f) => f(sshState)); return sshState; }).catch(() => { sshReq = null; return sshState !== false; });
  return sshReq;
}
export function useSsh() {
  const [on, setOn] = useState(sshState !== false);
  useEffect(() => { sshSubs.add(setOn); loadSsh(); return () => { sshSubs.delete(setOn); }; }, []);
  return on;
}

export const toast = (msg) => window.dispatchEvent(new CustomEvent('melli:toast', { detail: msg }));
export const copy = async (text, what = 'Kopiert') => { try { await navigator.clipboard.writeText(text); toast(what); } catch { toast('Kopieren nicht möglich'); } };

// ---------- small helpers that turn technical data into plain words ----------
export const shortModel = (m = '') => m.split('/').pop().replace(/-?(uncensored|hauhaucs|aggressive|mtp|gguf|instruct|it)\b/gi, '').replace(/[-_]+/g, ' ').trim().replace(/\s+/g, ' ');
export const clientLabel = (c = '') => ({ 'melli-default-client': 'Standard-Schlüssel', client: 'Client', unbekannt: 'Unbekannt' }[c] || c);
export const deviceKind = (d) => d.device_class === 'mobil' ? 'smartphone' : /book|laptop|surface|mac/i.test(d.display_name || '') ? 'laptop' : 'server';
export function deviceState(d) {
  const u = d.usage_state;
  if (d.status === 'offline') return { k: 'off', label: 'aus', tone: 'bad' };
  if (d.status === 'degraded') return { k: 'bad', label: 'gestört', tone: 'bad' };
  if (u === 'akku') return { k: 'busy', label: 'Akku', tone: 'busy', icon: 'battery-low' };
  if (u === 'belegt') return { k: 'busy', label: d.usage_reason?.replace('belegt: ', '') ? 'belegt · ' + d.usage_reason.replace('belegt: ', '') : 'belegt', tone: 'busy', icon: 'gamepad-2' };
  if (u === 'nicht stören') return { k: 'busy', label: 'nicht stören', tone: 'busy', icon: 'moon' };
  if (d.state === 'paused') return { k: 'busy', label: 'pausiert', tone: 'busy', icon: 'pause' };
  return { k: 'on', label: 'bereit', tone: 'ok' };
}
export const ago = (s) => s < 2 ? 'gerade eben' : s < 60 ? `vor ${Math.round(s)} s` : `vor ${Math.round(s / 60)} min`;
export const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
