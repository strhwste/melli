"""Hermes Agent as a pool service: one container on the pool machine, its model is the Melli pool, its tools are Melli's MCP gateway.

Melli writes Hermes' config.yaml only on the first start: what the user changes in Hermes afterwards stays.
Secrets travel over SSH stdin into an env file outside the Hermes data folder, never on a command line.
"""
import re

IMAGE = "nousresearch/hermes-agent:stable"        # upstream base
DESKTOP_IMAGE = "melli-hermes:desktop"            # derived image: base + DESKTOP_PKGS, so recreating the container keeps the desktop stack
CONTAINER = "melli-hermes"
API_PORT, DASH_PORT = 8642, 9119
MEMORY = "1400m"                    # 1g: its own tool processes got OOM-killed; 2g: more than HOAS has free, the whole host swapped to a halt
DATA = "$HOME/melli-hermes"         # Hermes' own folder (memory, skills, config) -> /opt/data in the container
ENVFILE = "$HOME/melli-hermes.env"  # secrets, readable only by the SSH user, not visible inside /opt/data

# VNC + XFCE desktop Hermes can drive. Baked into DESKTOP_IMAGE, not installed into the running container:
# Melli recreates the container on every start/update, and only the image survives that.
DESKTOP_PKGS = ("tigervnc-standalone-server xfce4-panel xfwm4 xfdesktop4 xfce4-settings "
                "xfce4-terminal dbus-x11 x11-xserver-utils x11-utils x11-xkb-utils xauth fonts-dejavu-core")

USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


def config_yaml(pool: str, model: str = "auto") -> str:
    """pool: base address of LiteLLM as seen from the container, e.g. http://192.168.178.55:4000"""
    return f"""# Von Melli beim ersten Start angelegt. Danach gehört diese Datei Hermes: Melli überschreibt sie nicht.
model:
  default: {model}
  provider: custom
  base_url: {pool}/v1
  key_env: MELLI_API_KEY
mcp_servers:
  melli:
    url: {pool}/mcp
    headers:
      Authorization: "Bearer ${{MELLI_API_KEY}}"
"""


def env_text(values: dict) -> str:
    lines = []
    for k, v in values.items():
        v = str(v)
        if not re.match(r"^[A-Z][A-Z0-9_]*$", k) or any(c in v for c in "\n\r\0"):
            raise ValueError(f"bad env value for {k}")
        lines.append(f"{k}={v}")
    return "\n".join(lines) + "\n"


def _heredoc(path: str, body: str) -> str:
    if "\nMELLI_EOF\n" in "\n" + body:
        raise ValueError("bad content")
    return f"cat > \"{path}\" <<'MELLI_EOF'\n{body}MELLI_EOF\n"


def _desktop_image_cmd() -> str:
    """Build DESKTOP_IMAGE from the freshly pulled base. Docker's build cache makes this a no-op when base and package list are unchanged."""
    dockerfile = (f"FROM {IMAGE}\n"
                  f"RUN apt-get update "
                  f"&& apt-get install -y --no-install-recommends {DESKTOP_PKGS} "
                  f"&& rm -rf /var/lib/apt/lists/*\n")
    return (f"mkdir -p /tmp/melli-hermes-build\n"
            + _heredoc("/tmp/melli-hermes-build/Dockerfile", dockerfile)
            + f"docker build -q -t {DESKTOP_IMAGE} /tmp/melli-hermes-build >/dev/null\n")


def _run_cmd() -> str:
    return (f"docker rm -f {CONTAINER} >/dev/null 2>&1 || true\n"
            f"docker run -d --name {CONTAINER} --restart unless-stopped --memory {MEMORY} --memory-swap {MEMORY} "
            f"-p {API_PORT}:{API_PORT} -p {DASH_PORT}:{DASH_PORT} --env-file \"{ENVFILE}\" "
            f"-e HERMES_UID=\"$(id -u)\" -e HERMES_GID=\"$(id -g)\" -v \"{DATA}:/opt/data\" {DESKTOP_IMAGE} gateway run\n")


def start_script(pool: str, env: dict) -> str:
    """Shell script for `sh -s` on the pool machine (sent over stdin)."""
    return ("set -e\n"
            f"mkdir -p \"{DATA}\"\n"
            f"if [ ! -f \"{DATA}/config.yaml\" ]; then\n{_heredoc(DATA + '/config.yaml', config_yaml(pool))}fi\n"
            f"umask 077\n{_heredoc(ENVFILE, env_text(env))}"
            f"docker pull -q {IMAGE} >/dev/null\n"
            + _desktop_image_cmd()
            + _run_cmd())


def update_script() -> str:
    """New upstream base, same settings: the env file from the first start is reused, so no password is needed.
    The desktop image is rebuilt on top of the new base, so the desktop stack survives the update."""
    return (f"set -e\n[ -f \"{ENVFILE}\" ] || {{ echo 'Hermes ist hier nicht eingerichtet' >&2; exit 3; }}\n"
            f"docker pull -q {IMAGE} >/dev/null\n"
            + _desktop_image_cmd()
            + _run_cmd())


def stop_cmd() -> str:
    return f"docker stop {CONTAINER}"


def resume_cmd() -> str:
    return f"docker start {CONTAINER}"


def remove_cmd() -> str:
    """Container and secrets go, Hermes' own folder (memory, skills) stays."""
    return f"docker rm -f {CONTAINER} >/dev/null 2>&1; rm -f \"{ENVFILE}\"; echo ok"


def status_cmd() -> str:
    return (f"docker inspect -f '{{{{.State.Status}}}}' {CONTAINER} 2>/dev/null || echo missing; "
            f"docker stats --no-stream --format '{{{{.MemUsage}}}}' {CONTAINER} 2>/dev/null || true")


def parse_status(out: str) -> dict:
    lines = [x.strip() for x in (out or "").splitlines() if x.strip()]
    state = lines[0] if lines else "missing"
    mem = lines[1].split("/")[0].strip() if len(lines) > 1 else ""
    return {"state": state, "memory": mem}
