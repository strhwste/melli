import { useEffect, useState } from 'preact/hooks';
import { html, Icon } from './core.js';
import { Start } from './set-start.js';
import { Keys, SignIn } from './set-access.js';
import { ModelChoice, Jam, Cloud } from './set-models.js';
import { Network, Power, OnDemand } from './set-machines.js';
import { McpServers, Hermes, HomeAssistant, Notify, Federation, Jobs } from './set-services.js';
import { About, Review } from './about.js';

/* Settings live inside the app, grouped by what they are about. Every section saves on its own and says so.
   The pages themselves are in set-*.js; this file is only the menu and the address (#settings/<page>). */

const GROUPS = [
  ['Start', [['start', 'Zustand', 'layout-dashboard']]],
  ['Zugang', [['keys', 'Schlüssel & Personen', 'key-round'], ['signin', 'Anmelden & App', 'lock']]],
  ['Modelle', [['models', 'Modellwahl', 'route'], ['jam', 'Stau-Schutz', 'timer'], ['cloud', 'Cloud & Datenschutz', 'cloud']]],
  ['Rechner', [['network', 'Netz & Suche', 'radar'], ['power', 'Strom & Kosten', 'zap'], ['ondemand', 'Sprache (STT & TTS)', 'power']]],
  ['Dienste', [['mcp', 'Werkzeuge (MCP)', 'wrench'], ['hermes', 'Hermes', 'bot'], ['ha', 'Home Assistant', 'house'], ['notify', 'Benachrichtigungen', 'bell'], ['federation', 'Verbund', 'share-2'], ['jobs', 'Jobs', 'list-checks']]],
  ['Über Melli', [['about', 'Version & Änderungen', 'info'], ['review', 'Wochenbericht', 'activity']]],
];
const PAGES = GROUPS.flatMap(([, ps]) => ps.map(([k]) => k));
// old addresses keep working (bookmarks, links in messages)
const OLD = { general: 'start', access: 'keys', routing: 'models', providers: 'cloud', ssh: 'network', share: 'network' };
const fromHash = () => { const t = location.hash.split('/')[1] || 'start'; const k = OLD[t] || t; return PAGES.includes(k) ? k : 'start'; };

export function Settings(props) {
  const [tab, setTab] = useState(fromHash);
  useEffect(() => { const h = () => { if (location.hash.startsWith('#settings')) { setTab(fromHash()); window.scrollTo({ top: 0 }); } }; addEventListener('hashchange', h); return () => removeEventListener('hashchange', h); }, []);
  useEffect(() => { const t = location.hash.split('/')[1]; if (t && OLD[t]) history.replaceState(null, '', '#settings/' + OLD[t]); }, []);
  const go = (t) => { setTab(t); history.replaceState(null, '', '#settings/' + t); };
  useEffect(() => { const b = document.querySelector('.subnav button[aria-current=page]'); if (b && innerWidth <= 900) b.scrollIntoView({ block: 'nearest', inline: 'center' }); }, [tab]);
  const body = {
    start: () => html`<${Start} client=${props.client} reload=${props.reload} devices=${props.devices}/>`,
    keys: () => html`<${Keys}/>`, signin: () => html`<${SignIn} logout=${props.logout}/>`,
    models: () => html`<${ModelChoice} models=${props.models} openExplain=${props.openExplain} demo=${props.demo} setDemo=${props.setDemo}/>`, jam: () => html`<${Jam}/>`, cloud: () => html`<${Cloud}/>`,
    network: () => html`<${Network} reload=${props.reload}/>`, power: () => html`<${Power}/>`, ondemand: () => html`<${OnDemand}/>`,
    mcp: () => html`<${McpServers}/>`, hermes: () => html`<${Hermes}/>`, ha: () => html`<${HomeAssistant}/>`, notify: () => html`<${Notify}/>`, federation: () => html`<${Federation}/>`, jobs: () => html`<${Jobs}/>`,
    about: () => html`<${About}/>`, review: () => html`<${Review}/>`,
  }[tab] || (() => null);
  return html`<div><div class="page-h"><h1>Einstellungen</h1></div>
    <div class="settings-grid">
      <nav class="subnav" aria-label="Einstellungen">${GROUPS.map(([g, ps]) => html`<div class="subgroup" key=${g}><div class="subhead">${g}</div>
        ${ps.map(([k, l, i]) => html`<button key=${k} aria-current=${tab === k ? 'page' : undefined} onClick=${() => go(k)}><${Icon} name=${i} size=${16}/><span>${l}</span></button>`)}</div>`)}</nav>
      <div class="settings-body">${body()}</div></div></div>`;
}
