"""SSH helpers (F7, N3, N6): key-only login, trust-on-first-use host keys, fixed quick-action commands."""
import asyncio, os, re
import asyncssh

SAFE_ARG = re.compile(r"^[A-Za-z0-9_./:@+=-]{1,200}$")  # N6: no shell metacharacters from discovery data

DEFAULT_ACTIONS = {
    "OpenCode starten": "tmux new-session -d -s opencode 'OPENAI_BASE_URL={endpoint} opencode' && echo started",
    "LM Studio Server starten": "lms server start",
    "LM Studio Modell laden": "lms load {model}",
    "Ollama starten": "sudo -n systemctl start ollama",
    "tmux-Sitzungen": "tmux ls",
}


OFF_NOTE = "SSH ist in dieser Installation abgeschaltet."
_setting = None          # engine.s, bound by bind(): the setting `ssh` in the database wins over MELLI_SSH (F22.7)


class SshDisabled(PermissionError):
    """Raised by every function here that would reach another machine while SSH is switched off (F22.7)."""
    def __init__(self, msg=OFF_NOTE):
        super().__init__(msg)


def bind(getter):
    """getter(key) -> value, normally engine.s. Called once by the API so background jobs see the same switch."""
    global _setting
    _setting = getter


def ssh_enabled(cfg=None) -> bool:
    """F22.7: False when MELLI_SSH=off or the setting `ssh` is "off". Anything that is not clearly off counts as on."""
    v = _setting("ssh") if _setting else None
    if v is None:
        v = (cfg or {}).get("ssh", os.environ.get("MELLI_SSH", "on"))
    return str(v).strip().lower() not in ("off", "aus", "false", "0", "no", "nein")


def require(cfg=None):
    if not ssh_enabled(cfg):
        raise SshDisabled()


def key_path(cfg):
    return os.path.join(cfg["data_dir"], "ssh", "id_ed25519")


def render(template: str, **kw) -> str:
    for k, v in kw.items():
        if not SAFE_ARG.match(str(v)):
            raise ValueError(f"unsafe value for {k}")
    out = template
    for k, v in kw.items():
        out = out.replace("{" + k + "}", str(v))
    if re.search(r"\{\w+\}", out):
        raise ValueError("missing parameter")
    return out


async def host_fingerprint(host, port):
    require()
    key = await asyncssh.get_server_host_key(host, port, server_host_key_algs=["ssh-ed25519"])
    return key, key.get_fingerprint()


async def connect(cfg, dev):
    """Connect pinned to the confirmed host key. Raises PermissionError('unconfirmed:<fp>') on first contact, SshDisabled when off."""
    require(cfg)
    host, port = dev["last_ip"], int(dev["ssh_port"] or 22)
    key, fp = await host_fingerprint(host, port)
    if not dev["ssh_host_key"]:
        raise PermissionError("unconfirmed:" + fp)
    if dev["ssh_host_key"] != fp:
        raise PermissionError("changed:" + fp)
    return await asyncssh.connect(host, port, username=dev["ssh_user"], client_keys=[key_path(cfg)],
                                  passphrase=cfg.get("ssh_passphrase") or None, known_hosts=([key], [], []),
                                  password=None, preferred_auth="publickey", connect_timeout=8,
                                  server_host_key_algs=["ssh-ed25519"])


async def run(cfg, dev, command, timeout=30, input=None):
    """input goes to the command's stdin: the way to hand over secrets without putting them on a command line."""
    require(cfg)
    async with await connect(cfg, dev) as conn:
        r = await asyncio.wait_for(conn.run(command, check=False, input=input), timeout)
        return {"exit": r.exit_status, "stdout": (r.stdout or "")[-8000:], "stderr": (r.stderr or "")[-4000:]}
