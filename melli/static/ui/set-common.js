import { useEffect, useState } from 'preact/hooks';
import { html, toast } from './core.js';

/* Shared building blocks of the settings pages. */
export const nf = new Intl.NumberFormat('de-DE');
export const Field = ({ label, hint, children }) => html`<label class="field"><span class="fl">${label}</span>${children}${hint ? html`<span class="dim fh">${hint}</span>` : ''}</label>`;
export const Section = ({ title, sub, children, actions }) => html`<div class="card sec"><div class="row" style="align-items:flex-start"><div class="sp"><h3>${title}</h3>${sub ? html`<p class="dim" style="margin:2px 0 0">${sub}</p>` : ''}</div>${actions || ''}</div><div class="secb">${children}</div></div>`;
export const errMsg = (e) => toast(e.message || 'Fehler');

export function useLoad(fn, deps = []) {
  const [v, setV] = useState(null);
  const load = async () => { try { setV(await fn()); } catch (e) { if (e.message !== 'login') errMsg(e); } };
  useEffect(() => { load(); }, deps);
  return [v, load, setV];
}
