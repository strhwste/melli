"""Install, update and remove the Melli agent over SSH (Linux, macOS, Windows).

The agent is one program file per system, built into the control image (agent/bin). Melli copies it over SFTP into the
SSH user's home, writes melli-agent.conf next to it (Melli address + agent token, readable only by that user) and sets
it to start at sign-in:
  Linux   ~/.local/share/melli-agent/        systemd user service "melli-agent"
  macOS   ~/Library/Application Support/Melli/ LaunchAgent "de.melli.agent"
  Windows %LOCALAPPDATA%\\Melli\\             "Run" entry in the user's registry (no admin rights needed)
Windows commands go through PowerShell -EncodedCommand, so they work whether the SSH shell is cmd or PowerShell and
need no quoting. The token travels only inside the SFTP-written file, never on a command line.
Afterwards the agent sends one report (--once): that proves the whole way, program -> network -> token -> machine found."""
import base64, os, posixpath, socket
from . import ssh

UNIT = """[Unit]
Description=Melli-Agent (meldet belegt/Akku/GPU an Melli)
After=network-online.target

[Service]
ExecStart=%h/.local/share/melli-agent/melli-agent
Restart=always
RestartSec=15

[Install]
WantedBy=default.target
"""

PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>de.melli.agent</string>
  <key>ProgramArguments</key><array><string>{exe}</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict></plist>
"""


def bin_dir() -> str:
    for p in (os.environ.get("MELLI_AGENT_BIN", ""), "/app/agent/bin", os.path.join(os.path.dirname(__file__), "..", "agent", "bin")):
        if p and os.path.isdir(p):
            return p
    return ""


def binary_for(os_: str, arch: str) -> str:
    name = f"melli-agent-{os_}-{arch}" + (".exe" if os_ == "windows" else "")
    d = bin_dir()
    path = os.path.join(d, name) if d else ""
    if not path or not os.path.isfile(path):
        raise RuntimeError(f"Die Agent-Datei {name} fehlt in Melli (wird beim Bauen des Containers erzeugt)")
    return path


def parse_uname(exit_code, out: str):
    """-> (os, arch) or (None, None) when this is not a Unix shell. Git-for-Windows' uname counts as Windows."""
    if exit_code != 0 or not out.strip():
        return None, None
    parts = out.split()
    sysname, machine = parts[0], (parts[1] if len(parts) > 1 else "")
    if sysname.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
        return None, None
    os_ = {"Linux": "linux", "Darwin": "darwin"}.get(sysname)
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    return os_, arch


def ps(script: str) -> str:
    """A PowerShell command line that runs the script unchanged from cmd or PowerShell."""
    return "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + base64.b64encode(script.encode("utf-16-le")).decode()


def melli_url(engine) -> str:
    """The address the agent reports to: the setting agent_url, else this host's LAN address and Melli's port."""
    u = (engine.s("agent_url") or "").strip().rstrip("/")
    if u:
        return u
    ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("192.0.2.1", 9)); ip = s.getsockname()[0]; s.close()
    except Exception:
        pass
    return f"http://{ip}:{engine.cfg.get('port', 8770)}"


def conf_text(url: str, token: str) -> str:
    return f"# Von Melli geschrieben. Enthält den Agent-Schlüssel: nicht weitergeben.\nMELLI_URL={url}\nMELLI_AGENT_TOKEN={token}\n"


async def _detect(conn):
    r = await conn.run("uname -sm", check=False)
    os_, arch = parse_uname(r.exit_status, r.stdout or "")
    if os_:
        if not arch:
            raise RuntimeError(f"Prozessor {(r.stdout or '').split()[-1]} wird nicht unterstützt")
        return os_, arch
    r = await conn.run(ps("$env:PROCESSOR_ARCHITECTURE"), check=False)
    a = (r.stdout or "").strip().upper()
    if r.exit_status == 0 and a == "AMD64":
        return "windows", "amd64"
    if r.exit_status == 0 and a:
        raise RuntimeError(f"Windows auf {a} wird noch nicht unterstützt (nur 64-Bit-Intel/AMD)")
    raise RuntimeError("Betriebssystem nicht erkannt")


async def _mkdirs(sftp, path):
    cur = ""
    for part in path.split("/"):
        cur = posixpath.join(cur, part) if cur else part
        if not await sftp.exists(cur):
            await sftp.mkdir(cur)


def _report_ok(exit_code, out: str) -> tuple[bool, str]:
    out = (out or "").strip()
    if exit_code == 0 and out.startswith("2"):
        return True, ""
    if exit_code == 0 and not out:
        return True, ""                       # Windows build has no console: exit code 0 = Melli answered 2xx
    if "404" in out[:4]:
        return False, "Der Agent erreicht Melli, aber Melli findet den Rechner nicht (MAC-Adresse und Name passen nicht)."
    if "401" in out[:4]:
        return False, "Melli lehnt den Agent-Schlüssel ab."
    if "report failed" in out or exit_code == 1:
        return False, "Der Agent erreicht Melli nicht. Ist die Adresse vom Rechner aus erreichbar (Firewall)?"
    return False, f"Probe-Meldung fehlgeschlagen ({exit_code}): {out[:160]}"


async def install(engine, d: dict, token: str) -> dict:
    url = melli_url(engine)
    async with await ssh.connect(engine.cfg, d) as conn:
        os_, arch = await _detect(conn)
        local = binary_for(os_, arch)
        async with conn.start_sftp_client() as sftp:
            if os_ == "windows":
                await conn.run(ps("Stop-Process -Name melli-agent -ErrorAction SilentlyContinue"), check=False)   # a running .exe cannot be replaced
                base = "AppData/Local/Melli"; exe_rel = f"{base}/melli-agent.exe"
            elif os_ == "darwin":
                await conn.run("launchctl bootout gui/$(id -u)/de.melli.agent 2>/dev/null; true", check=False)
                base = "Library/Application Support/Melli"; exe_rel = f"{base}/melli-agent"
            else:
                await conn.run("systemctl --user stop melli-agent 2>/dev/null; true", check=False)
                base = ".local/share/melli-agent"; exe_rel = f"{base}/melli-agent"
            await _mkdirs(sftp, base)
            await sftp.put(local, exe_rel)
            async with sftp.open(f"{base}/melli-agent.conf", "w") as f:
                await f.write(conf_text(url, token))
            if os_ != "windows":
                await sftp.chmod(exe_rel, 0o755); await sftp.chmod(f"{base}/melli-agent.conf", 0o600)
            if os_ == "darwin":
                home = (await conn.run("printf %s \"$HOME\"", check=False)).stdout
                await _mkdirs(sftp, "Library/LaunchAgents")
                async with sftp.open("Library/LaunchAgents/de.melli.agent.plist", "w") as f:
                    await f.write(PLIST.format(exe=f"{home}/{exe_rel}"))
            elif os_ == "linux":
                await _mkdirs(sftp, ".config/systemd/user")
                async with sftp.open(".config/systemd/user/melli-agent.service", "w") as f:
                    await f.write(UNIT)

        if os_ == "windows":
            r = await conn.run(ps(
                "$exe = Join-Path $env:LOCALAPPDATA 'Melli\\melli-agent.exe'\n"
                "Set-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name 'MelliAgent' -Value ('\"' + $exe + '\"')\n"
                "$p = Start-Process -FilePath $exe -ArgumentList '--once' -Wait -PassThru -WindowStyle Hidden\n"
                "$code = $p.ExitCode\n"
                # a program started from SSH ends with the SSH session; a one-off task with /IT runs it in the signed-in user's session now
                "schtasks /Create /TN MelliAgentStart /TR $exe /SC ONCE /ST 23:59 /IT /F | Out-Null\n"
                "schtasks /Run /TN MelliAgentStart | Out-Null; $run = $LASTEXITCODE\n"
                "schtasks /Delete /TN MelliAgentStart /F | Out-Null\n"
                "if ($run -eq 0) { Write-Output 'MELLI-STARTED' }\n"
                "exit $code"), check=False)
            ok, why = _report_ok(r.exit_status, "")
            started = "läuft wieder" if "MELLI-STARTED" in (r.stdout or "") else "startet bei der nächsten Anmeldung"
        elif os_ == "darwin":
            r = await conn.run(f"\"$HOME/{exe_rel}\" --once", check=False)
            ok, why = _report_ok(r.exit_status, r.stdout)
            s = await conn.run("launchctl bootstrap gui/$(id -u) \"$HOME/Library/LaunchAgents/de.melli.agent.plist\"", check=False)
            started = "läuft" if s.exit_status == 0 else "startet bei der nächsten Anmeldung"
        else:
            r = await conn.run(f"\"$HOME/{exe_rel}\" --once", check=False)
            ok, why = _report_ok(r.exit_status, r.stdout)
            s = await conn.run("systemctl --user daemon-reload && systemctl --user enable --now melli-agent", check=False)
            started = "läuft" if s.exit_status == 0 else "startet bei der nächsten Anmeldung"
            if s.exit_status != 0:          # no user systemd reachable over SSH: at least make it start at sign-in
                await conn.run("mkdir -p ~/.config/systemd/user/default.target.wants && ln -sf ../melli-agent.service ~/.config/systemd/user/default.target.wants/melli-agent.service", check=False)
    names = {"linux": "Linux", "darwin": "macOS", "windows": "Windows"}
    info = {"os": os_, "arch": arch, "ts": __import__("time").time(), "url": url, "started": started, "ok": ok}
    engine.db.put(f"agent_installed:{d['id']}", info)
    engine.db.log(d["id"], "agent", f"installiert ({names[os_]}), {started}" + ("" if ok else f"; Probe: {why}"))
    note = f"Agent auf {names[os_]} installiert, {started}." + (" Probe-Meldung an Melli kam an." if ok else f" Aber: {why}")
    return {"ok": ok, "os": os_, "started": started, "note": note}


async def remove(engine, d: dict) -> dict:
    async with await ssh.connect(engine.cfg, d) as conn:
        os_, _ = await _detect(conn)
        if os_ == "windows":
            await conn.run(ps("Remove-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name 'MelliAgent' -ErrorAction SilentlyContinue\n"
                              "Stop-Process -Name melli-agent -ErrorAction SilentlyContinue\nStart-Sleep -Seconds 1\n"
                              "Remove-Item -Recurse -Force (Join-Path $env:LOCALAPPDATA 'Melli') -ErrorAction SilentlyContinue"), check=False)
        elif os_ == "darwin":
            await conn.run("launchctl bootout gui/$(id -u)/de.melli.agent 2>/dev/null; rm -f ~/Library/LaunchAgents/de.melli.agent.plist; "
                           "rm -rf \"$HOME/Library/Application Support/Melli\"", check=False)
        else:
            await conn.run("systemctl --user disable --now melli-agent 2>/dev/null; rm -f ~/.config/systemd/user/melli-agent.service "
                           "~/.config/systemd/user/default.target.wants/melli-agent.service; systemctl --user daemon-reload 2>/dev/null; "
                           "rm -rf ~/.local/share/melli-agent", check=False)
    engine.db.x("DELETE FROM settings WHERE key IN (?, ?)", (f"agent_installed:{d['id']}", f"report_at:{d['id']}"))
    engine.db.log(d["id"], "agent", "entfernt")
    return {"ok": True, "note": "Agent entfernt."}
