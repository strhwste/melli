import { useEffect, useRef, useState } from 'preact/hooks';
import { html, Icon, api, toast, copy } from './core.js';

const Section = ({ title, sub, children, actions }) => html`<div class="card sec"><div class="row" style="align-items:flex-start"><div class="sp"><h3>${title}</h3>${sub ? html`<p class="dim" style="margin:2px 0 0">${sub}</p>` : ''}</div>${actions || ''}</div><div class="secb">${children}</div></div>`;

function loadScript(src) { return new Promise((res, rej) => { if (document.querySelector(`script[src="${src}"]`)) return res(); const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = rej; document.head.append(s); }); }

/* QR code drawn locally (no service involved): dark on light with a quiet zone, as scanners need. */
export function Qr({ text, label }) {
  const ref = useRef();
  useEffect(() => {
    let dead = false;
    loadScript('/static/vendor/qrcode.js').then(() => {
      if (dead || !ref.current) return;
      const q = window.qrcode(0, 'M'); q.addData(text); q.make();
      ref.current.innerHTML = q.createSvgTag({ cellSize: 6, margin: 2, scalable: true });
    }).catch(() => { if (ref.current) ref.current.textContent = 'QR-Code konnte nicht erzeugt werden.'; });
    return () => { dead = true; };
  }, [text]);
  return html`<div class="qr" ref=${ref} role="img" aria-label=${label || 'QR-Code'}></div>`;
}

const Addr = ({ label, value, note, onQr }) => html`<div class="kv"><span class="dim">${label}${note ? html`<div style="font-size:12px">${note}</div>` : ''}</span><code class="mono">${value}</code>
  <button class="btn sm" onClick=${() => copy(value, 'Adresse kopiert')} aria-label="Kopieren"><${Icon} name="copy" size=${13}/></button>${onQr ? html`<button class="btn sm" onClick=${onQr} aria-label="Als QR-Code zeigen">QR</button>` : html`<span></span>`}</div>`;

/* All the addresses Melli can be reached under: https via Tailscale (needed for installing as an app), Tailscale, and the home network. */
export function Addresses({ net, client }) {
  const [qr, setQr] = useState(null);
  if (!net) return html`<div class="dim">Lade …</div>`;
  const uiHttps = net.https.find((h) => h.kind === 'ui'), apiHttps = net.https.find((h) => h.kind === 'api');
  return html`<div>
    <h4 style="margin:0 0 4px">Melli öffnen (Oberfläche)</h4>
    ${uiHttps ? html`<${Addr} label="Über Tailscale, https" note="empfohlen, auch zum Installieren als App" value=${uiHttps.url} onQr=${() => setQr(uiHttps.url)}/>` : ''}
    ${net.tailscale ? html`<${Addr} label="Über Tailscale" note="von überall, wenn Tailscale auf dem Gerät läuft" value=${net.tailscale.ui} onQr=${() => setQr(net.tailscale.ui)}/>` : ''}
    <${Addr} label="Im Heimnetz" value=${net.lan.ui} onQr=${() => setQr(net.lan.ui)}/>
    <h4 style="margin:18px 0 4px">Tools verbinden (API)</h4>
    ${apiHttps ? html`<${Addr} label="Über Tailscale, https" value=${apiHttps.url + '/v1'}/>` : ''}
    ${net.tailscale ? html`<${Addr} label="Über Tailscale" value=${net.tailscale.api + '/v1'}/>` : ''}
    <${Addr} label="Im Heimnetz" value=${net.lan.api + '/v1'}/>
    <div class="dim" style="font-size:12px;margin-top:6px">Für Claude Code zusätzlich <span class="mono">ANTHROPIC_BASE_URL</span> auf dieselbe Adresse ohne <span class="mono">/v1</span> setzen.</div>
    ${net.hints.map((h) => html`<div class="attn busy" style="margin:12px 0 0" key=${h}><${Icon} name="lock" size=${18}/><div class="sp dim">${h}</div></div>`)}
    ${qr ? html`<div class="veil" onClick=${() => setQr(null)}><div class="sheet" style="text-align:center" onClick=${(e) => e.stopPropagation()}><p class="dim" style="margin-top:0">Mit der Handy-Kamera scannen</p><${Qr} text=${qr}/><div class="mono" style="word-break:break-all;margin:12px 0">${qr}</div><button class="btn" onClick=${() => setQr(null)}>Schließen</button></div></div>` : ''}</div>`;
}

/* Sign a phone in by scanning a one-time QR code: no password to type on a small screen. */
export function PhoneSignIn({ net }) {
  const [base, setBase] = useState(''), [link, setLink] = useState(null), [left, setLeft] = useState(0);
  const options = net ? [...net.https.filter((h) => h.kind === 'ui').map((h) => ['https · Tailscale', h.url]), ...(net.tailscale ? [['Tailscale', net.tailscale.ui]] : []), ['Heimnetz (nur im WLAN)', net.lan.ui]] : [];
  useEffect(() => { if (options.length && !base) setBase(options[0][1]); }, [net]);
  useEffect(() => { if (left <= 0) return; const t = setTimeout(() => { setLeft(left - 1); if (left === 1) setLink(null); }, 1000); return () => clearTimeout(t); }, [left]);
  const make = async () => { try { const r = await api('/api/login-link', { method: 'POST' }); setLink(base.replace(/\/$/, '') + r.path); setLeft(r.expires_in); } catch (e) { toast(e.message); } };
  return html`<div>
    <p class="dim" style="margin-top:0">Scanne den Code mit der Handy-Kamera, dann bist du dort angemeldet, ohne ein Passwort einzutippen. Der Code gilt 5 Minuten und nur einmal.</p>
    <div class="row"><select value=${base} onChange=${(e) => { setBase(e.target.value); setLink(null); }} aria-label="Adresse für das Handy">${options.map(([l, v]) => html`<option value=${v} key=${v}>${l}: ${v.replace(/^https?:\/\//, '')}</option>`)}</select>
      <button class="btn pri" onClick=${make}><${Icon} name="smartphone" size=${15}/> Anmelde-Code erzeugen</button></div>
    ${link ? html`<div class="row" style="margin-top:14px;align-items:flex-start;gap:20px"><${Qr} text=${link} label="Anmelde-QR-Code"/><div class="sp"><div class="pill busy">gilt noch ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}</div><p class="dim" style="font-size:12px;word-break:break-all;margin-top:10px">Oder den Link auf das Handy schicken:<br/><span class="mono">${link}</span></p><button class="btn sm" onClick=${() => copy(link, 'Link kopiert')}><${Icon} name="copy" size=${13}/> Link kopieren</button></div></div>` : ''}</div>`;
}

export function PasswordForm() {
  const [f, setF] = useState({ current: '', n1: '', n2: '' }), [busy, setBusy] = useState(false);
  const save = async () => {
    if (f.n1 !== f.n2) return toast('Die beiden neuen Passwörter sind nicht gleich.');
    setBusy(true);
    try { await api('/api/password', { method: 'POST', body: { current: f.current, new: f.n1 } }); toast('Passwort geändert'); setF({ current: '', n1: '', n2: '' }); } catch (e) { toast(e.message); }
    setBusy(false);
  };
  const Fld = ({ k, label, auto }) => html`<label class="field"><span class="fl">${label}</span><input type="password" autocomplete=${auto} value=${f[k]} onInput=${(e) => setF({ ...f, [k]: e.target.value })}/></label>`;
  return html`<div><div class="fgrid"><${Fld} k="current" label="Aktuelles Passwort" auto="current-password"/><${Fld} k="n1" label="Neues Passwort (mindestens 6 Zeichen)" auto="new-password"/><${Fld} k="n2" label="Neues Passwort wiederholen" auto="new-password"/></div>
    <p class="dim" style="font-size:12px;margin:8px 0">Das ursprüngliche Passwort ist lang und zufällig. Ein einfacheres ist bequemer, aber nur so sicher, wie dein Netz privat ist. Melli sollte nie ohne VPN aus dem Internet erreichbar sein.</p>
    <button class="btn pri" disabled=${busy || !f.current || !f.n1} onClick=${save}><${Icon} name="save"/> Passwort ändern</button></div>`;
}

/* ---------------------------------------------------------------- SSH setup guide */
const OS = [['mac', 'macOS'], ['win', 'Windows'], ['linux', 'Linux']];
function Cmd({ text, label }) {
  return html`<div class="cmd"><div class="row" style="gap:8px"><span class="dim" style="font-size:12px">${label}</span><span class="sp"></span><button class="btn sm" onClick=${() => copy(text, 'Befehl kopiert')}><${Icon} name="copy" size=${13}/> Kopieren</button></div><pre class="mono">${text}</pre></div>`;
}

export function SshGuide({ device }) {
  const [os, setOs] = useState(/Win/i.test(navigator.platform) ? 'win' : /Mac/i.test(navigator.platform) ? 'mac' : 'linux'), [key, setKey] = useState(null), [admin, setAdmin] = useState(false);
  useEffect(() => { api('/api/ssh/public-key').then(setKey).catch((e) => toast(e.message)); }, []);
  const pub = key ? key.public_key : '<Melli-Schlüssel wird geladen …>';
  const unix = `mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo "${pub}" >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys`;
  const winUser = `New-Item -ItemType Directory -Force "$env:USERPROFILE\\.ssh" | Out-Null\nAdd-Content -Force "$env:USERPROFILE\\.ssh\\authorized_keys" "${pub}"`;
  const winAdmin = `Add-Content -Force C:\\ProgramData\\ssh\\administrators_authorized_keys "${pub}"\nicacls.exe C:\\ProgramData\\ssh\\administrators_authorized_keys /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F"`;
  const Step = ({ n, children }) => html`<div class="row" style="align-items:flex-start;gap:12px;margin:14px 0"><span class="step">${n}</span><div class="sp">${children}</div></div>`;
  return html`<div>
    <p class="dim" style="margin-top:0">Mit SSH kann Melli ein Terminal auf der Maschine öffnen, Programme starten und sie einrichten. Dafür braucht die Maschine einen SSH-Server und Melli darf sich mit seinem Schlüssel anmelden. Es werden nie Passwörter gespeichert.</p>
    <div class="seg" role="tablist">${OS.map(([k, l]) => html`<button role="tab" aria-selected=${os === k} key=${k} onClick=${() => setOs(k)}>${l}</button>`)}</div>
    ${os === 'mac' ? html`<${Step} n="1"><b>SSH-Zugang einschalten.</b> Systemeinstellungen → Allgemein → Teilen → <b>„Entfernte Anmeldung“</b> einschalten. Bei „Zugriff erlauben für“ deinen Benutzer wählen.<//>
      <${Step} n="2"><b>Melli-Schlüssel hinterlegen.</b> Im Programm „Terminal“ auf dem Mac einfügen und Enter drücken:<${Cmd} label="Terminal (macOS)" text=${unix}/><//>
      <${Step} n="3"><b>Benutzername herausfinden:</b> im Terminal <span class="mono">whoami</span> eingeben. Das Ergebnis trägst du unter Geräte → Details → „SSH-Nutzer“ ein.<//>` : ''}
    ${os === 'win' ? html`<${Step} n="1"><b>SSH-Server installieren.</b> PowerShell <b>als Administrator</b> öffnen (Startmenü → „PowerShell“ → Rechtsklick → Als Administrator) und einfügen:<${Cmd} label="PowerShell (Administrator)" text=${'Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0\nStart-Service sshd\nSet-Service -Name sshd -StartupType Automatic'}/>
        <details style="margin-top:10px"><summary class="dim" style="cursor:pointer">Klappt nicht oder lieber per Mausklick? So geht es über die Einstellungen</summary>
          <ol class="dim" style="margin:8px 0 0;padding-left:20px;line-height:1.7"><li><b>Windows 11:</b> Einstellungen → System → Optionale Features → „Feature hinzufügen“. <b>Windows 10:</b> Einstellungen → Apps → Optionale Features → „Feature hinzufügen“.</li><li>„OpenSSH-Server“ suchen, ankreuzen, installieren (dauert einen Moment).</li><li>Windows-Taste + R, <span class="mono">services.msc</span> eingeben, den Dienst <b>„OpenSSH SSH Server“</b> doppelt anklicken → Starttyp „Automatisch“ → „Starten“ → OK.</li></ol></details><//>
      <${Step} n="2"><b>Melli-Schlüssel hinterlegen.</b> Gehört dein Windows-Konto zu den Administratoren (meistens ja), nimm die erste Variante:
        <div class="row" style="margin:8px 0"><label class="row" style="gap:6px"><input type="radio" name="wa" checked=${admin} onChange=${() => setAdmin(true)}/> Administrator-Konto</label><label class="row" style="gap:6px"><input type="radio" name="wa" checked=${!admin} onChange=${() => setAdmin(false)}/> normales Konto</label></div>
        <${Cmd} label=${admin ? 'PowerShell (Administrator)' : 'PowerShell'} text=${admin ? winAdmin : winUser}/><//>
      <${Step} n="3"><b>Benutzername:</b> in PowerShell <span class="mono">whoami</span>, den Teil nach dem Backslash unter Geräte → Details → „SSH-Nutzer“ eintragen. Fehlt die Verbindung, prüfe, ob die Windows-Firewall Port 22 erlaubt (der Installer legt die Regel normalerweise an).<//>
      <div class="dim" style="font-size:12px">Hinweis: Terminal, Prüfen und Aufwecken funktionieren. Die Schnellaktionen (tmux, LM Studio per Kommandozeile) sind für macOS und Linux geschrieben.</div>` : ''}
    ${os === 'linux' ? html`<${Step} n="1"><b>SSH-Server installieren:</b><${Cmd} label="Terminal (Ubuntu/Debian)" text=${'sudo apt install -y openssh-server'}/><//>
      <${Step} n="2"><b>Melli-Schlüssel hinterlegen:</b><${Cmd} label="Terminal (Linux)" text=${unix}/><//>
      <${Step} n="3"><b>Benutzername:</b> <span class="mono">whoami</span>, unter Geräte → Details → „SSH-Nutzer“ eintragen.<//>` : ''}
    <${Step} n=${os === 'win' ? '4' : '4'}><b>In Melli bestätigen.</b> Geräte → ${device ? device.display_name : 'Gerät'} → Details → „Terminal öffnen“. Beim ersten Mal zeigt Melli den Fingerabdruck der Maschine, den du einmal bestätigst. Danach prüft Melli ihn bei jeder Verbindung.<//>
    <details style="margin-top:8px"><summary class="dim" style="cursor:pointer">Der Melli-Schlüssel (öffentlich, darf weitergegeben werden)</summary><div class="mono" style="word-break:break-all;margin-top:8px;font-size:12px">${pub}</div><div class="dim mono" style="font-size:12px;margin-top:4px">${key ? key.fingerprint : ''}</div></details></div>`;
}

const SERVERS = [['lmstudio', 'LM Studio'], ['ollama', 'Ollama']];
export function ShareGuide({ os: preset } = {}) {
  const [app, setApp] = useState('lmstudio'), [os, setOs] = useState(preset || (/Win/i.test(navigator.platform) ? 'win' : /Mac/i.test(navigator.platform) ? 'mac' : 'linux'));
  const Step = ({ n, children }) => html`<div class="row" style="align-items:flex-start;gap:12px;margin:14px 0"><span class="step">${n}</span><div class="sp">${children}</div></div>`;
  return html`<div>
    <p class="dim" style="margin-top:0">Standardmäßig hört ein Modell-Server nur auf seinem eigenen Rechner (<span class="mono">127.0.0.1</span>). Damit Melli ihn findet und nutzen kann, muss er im Heimnetz erreichbar sein. <b>Nur im Heimnetz oder über ein VPN, nie direkt ins Internet.</b></p>
    <div class="row"><div class="seg" role="tablist">${SERVERS.map(([k, l]) => html`<button role="tab" aria-selected=${app === k} key=${k} onClick=${() => setApp(k)}>${l}</button>`)}</div>
      <div class="seg" role="tablist">${OS.map(([k, l]) => html`<button role="tab" aria-selected=${os === k} key=${k} onClick=${() => setOs(k)}>${l}</button>`)}</div></div>
    ${app === 'lmstudio' ? html`<${Step} n="1"><b>Im Netzwerk bereitstellen.</b> In LM Studio den Reiter <b>„Developer“</b> öffnen → Server-Einstellungen → <b>„Serve on Local Network“</b> einschalten und den Server starten. Der Port ist <span class="mono">1234</span>.<//>
      <${Step} n="2"><b>Ein Modell laden.</b> Melli zeigt, ob ein Modell geladen ist („bereit“) oder nur verfügbar.<//>` : html`<${Step} n="1"><b>Ollama auf alle Adressen hören lassen</b> (Umgebungsvariable <span class="mono">OLLAMA_HOST=0.0.0.0</span>), danach Ollama neu starten. Port <span class="mono">11434</span>.
        ${os === 'linux' ? html`<${Cmd} label="Terminal (Linux, systemd)" text=${'sudo systemctl edit ollama.service\n# im Editor einfügen und speichern:\n[Service]\nEnvironment="OLLAMA_HOST=0.0.0.0"\n\nsudo systemctl daemon-reload && sudo systemctl restart ollama'}/><div class="dim" style="font-size:12px;margin-top:6px">Das erledigt auch der Baustein „Ollama“ unter Geräte → Details → Einrichtung.</div>` : ''}
        ${os === 'mac' ? html`<${Cmd} label="Terminal (macOS)" text=${'launchctl setenv OLLAMA_HOST "0.0.0.0"'}/><div class="dim" style="font-size:12px;margin-top:6px">Danach Ollama über die Menüleiste beenden und neu öffnen.</div>` : ''}
        ${os === 'win' ? html`<${Cmd} label="PowerShell" text=${'setx OLLAMA_HOST "0.0.0.0"'}/><div class="dim" style="font-size:12px;margin-top:6px">Danach Ollama im Infobereich der Taskleiste beenden und neu starten. Alternativ: Windows-Suche „Umgebungsvariablen für dieses Konto bearbeiten“ → neue Variable <span class="mono">OLLAMA_HOST</span> = <span class="mono">0.0.0.0</span>.</div>` : ''}<//>`}
    ${os === 'win' ? html`<${Step} n=${app === 'lmstudio' ? '3' : '2'}><b>Firewall.</b> Beim ersten Start fragt Windows, ob das Programm im privaten Netzwerk erlaubt sein soll: „Zulassen“. Oder in PowerShell (Administrator):<${Cmd} label="PowerShell (Administrator)" text=${'New-NetFirewallRule -DisplayName "Modell-Server (LM Studio / Ollama)" -Direction Inbound -Protocol TCP -LocalPort 1234,11434 -Action Allow -Profile Private'}/><//>` : ''}
    ${os === 'linux' ? html`<${Step} n=${app === 'lmstudio' ? '3' : '2'}><b>Firewall (falls aktiv, zum Beispiel ufw):</b><${Cmd} label="Terminal" text=${'sudo ufw allow from 192.168.0.0/16 to any port 1234,11434 proto tcp'}/><//>` : ''}
    ${os === 'mac' ? html`<${Step} n=${app === 'lmstudio' ? '3' : '2'}><b>Firewall:</b> macOS fragt beim ersten eingehenden Zugriff, ob die App Verbindungen annehmen darf: „Erlauben“.<//>` : ''}
    <${Step} n=${os === 'mac' ? (app === 'lmstudio' ? '4' : '3') : '4'}><b>Prüfen.</b> In Melli: Geräte → „Netz jetzt prüfen“. Die Maschine erscheint als Vorschlag, sobald Melli den Server findet. Von einem anderen Rechner geht es auch direkt: <span class="mono">${app === 'lmstudio' ? 'curl http://<IP-des-Rechners>:1234/v1/models' : 'curl http://<IP-des-Rechners>:11434/api/tags'}</span><//></div>`;
}

export { Section };
