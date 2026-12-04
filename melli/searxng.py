"""SearXNG with one button (#5): your own search engine on a machine with Docker, as an MCP tool for every client and as
LiteLLM's search endpoint (/v1/search/searxng). Nothing leaves the house except the searches SearXNG itself sends to the engines.

Three pieces, all on the chosen machine:
- the SearXNG container (port 9210) with a settings.yml that switches on the JSON format (without it the API answers 403),
  sets its own secret and turns the bot limiter off (it would block the pool's own requests),
- an MCP wrapper (npm package mcp-searxng behind supergateway, port 9211): tools searxng_web_search and web_url_read,
- a LiteLLM search tool "searxng" pointing at the container.
"""
import secrets, shlex

IMAGE = "searxng/searxng"
PORT = 9210
MCP_PORT = 9211
CONTAINER = "melli-searxng"
MCP_CONTAINER = "melli-mcp-searxng"
MCP_PACKAGE = "mcp-searxng"
SEARCH_TOOL = "searxng"
CONF_DIR = "$HOME/.melli/searxng"


def settings_yml(secret: str | None = None) -> str:
    return ("use_default_settings: true\n"
            "server:\n"
            f"  secret_key: \"{secret or secrets.token_hex(24)}\"\n"
            "  limiter: false\n"
            "  image_proxy: false\n"
            "search:\n"
            "  formats:\n"
            "    - html\n"
            "    - json\n")


def start_cmd(secret: str | None = None) -> str:
    """One shell line for SSH: write the settings (only if there are none yet, so a restart keeps them) and (re)start the container."""
    conf = settings_yml(secret)
    return (f"mkdir -p {CONF_DIR} && ( [ -s {CONF_DIR}/settings.yml ] || printf %s {shlex.quote(conf)} > {CONF_DIR}/settings.yml ) && "
            f"docker rm -f {CONTAINER} >/dev/null 2>&1; docker run -d --name {CONTAINER} --restart unless-stopped -p {PORT}:8080 --memory 512m "
            f"-v \"{CONF_DIR}:/etc/searxng\" {IMAGE}")


def base_url(host: str) -> str:
    return f"http://{host}:{PORT}"


def search_tool_spec(host: str) -> dict:
    return {"search_tool": {"search_tool_name": SEARCH_TOOL, "litellm_params": {"search_provider": "searxng", "api_base": base_url(host)},
                            "search_tool_info": {"description": "Melli: eigene Suchmaschine (SearXNG) im Heimnetz"}}}


async def ready(http, host: str, tries: int = 30, wait_s: float = 3.0) -> tuple[bool, str]:
    """Wait until the JSON API answers a search. -> (ok, problem in German)"""
    import asyncio
    last = "startet noch"
    for _ in range(tries):
        try:
            r = await http.get(base_url(host) + "/search", params={"q": "melli", "format": "json"}, timeout=10.0)
            if r.status_code == 200 and "results" in r.json():
                return True, ""
            last = "JSON-Format ist abgeschaltet (settings.yml)" if r.status_code == 403 else "Zu viele Anfragen (Limiter an?)" if r.status_code == 429 else f"Antwort {r.status_code}"
        except Exception as ex:
            last = f"nicht erreichbar ({type(ex).__name__})"
        await asyncio.sleep(wait_s)
    return False, last
