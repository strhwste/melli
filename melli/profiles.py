"""Access profiles (#5): API keys with their own rights, for a family or a small team. The console keeps one admin; a profile only
shapes what a key may do. Melli assembles LiteLLM's own features, nothing is rebuilt:

- MCP: every server Melli registers sits in the access group "melli-alle" instead of `allow_all_keys`. LiteLLM adds allow_all servers to
  EVERY key, even one with an explicit server list, so a child's key could never be narrowed. Normal keys get the group; a child's key
  gets only the servers and tools picked for it (`object_permission.mcp_servers` / `mcp_tool_permissions`, both free in LiteLLM).
- Guardrails: LiteLLM binds a guardrail to a key only with an Enterprise licence, but a guardrail named in the request runs for free.
  So the key keeps its list in its metadata (`melli_guardrails`) and Melli's hook puts it into every request of that key.
- A short system note for children (`melli_hint`), also added by the hook.
- Child keys are always "nur lokal".
"""
import re
from fastapi import Depends, HTTPException

GROUP = "melli-alle"                          # MCP access group of every server Melli registers
SERVER_OPEN = {"allow_all_keys": False, "mcp_access_groups": [GROUP]}
FULL = {"mcp_access_groups": [GROUP]}         # object_permission of a normal key
KID_GUARD = "melli-kinderschutz"
MIGRATED = "mcp_access_groups_v1"             # db flag: servers and keys moved from allow_all_keys to the group

KID_HINT = ("Du sprichst mit einem Kind. Antworte freundlich, einfach und altersgerecht. Keine Gewalt, keine sexuellen Inhalte, "
            "keine gefährlichen Anleitungen. Geht es um Selbstverletzung, große Angst oder Probleme zu Hause, ermutige das Kind, mit "
            "seinen Eltern oder einer Vertrauensperson zu sprechen (in Deutschland: Nummer gegen Kummer, 116 111).")

# LiteLLM's built-in content filter: keyword lists, runs inside LiteLLM, no outside service. The lists are mostly English;
# harm_toxic_abuse_de is the German one. during_call checks the question in parallel to the answer (no ordering question with other
# hooks), post_call checks the answer, also when it streams.
KID_GUARD_CATEGORIES = ["harmful_child_safety", "harmful_self_harm", "harmful_violence", "harmful_illegal_weapons", "harm_toxic_abuse_de"]

READ_NAME = re.compile(r"^(get|list|search|read|fetch|find|query|lookup|show|describe|current|web_search|searxng_web_search|web_url_read)", re.I)


def kid_guard_spec() -> dict:
    return {"guardrail": {"guardrail_name": KID_GUARD,
                          "litellm_params": {"guardrail": "litellm_content_filter", "mode": ["during_call", "post_call"], "default_on": False,
                                             "categories": [{"category": c, "enabled": True, "action": "BLOCK", "severity_threshold": "medium"} for c in KID_GUARD_CATEGORIES]},
                          "guardrail_info": {"description": "Melli: Wortfilter für Kinder-Zugänge (Gewalt, Selbstverletzung, Waffen, Kinderschutz, deutsche Schimpfwörter)"}}}


def read_only(tool: dict, short: str) -> bool:
    """Pre-selection for a child: the server's own MCP annotation wins; without one, a name that reads (get_…, list_…, search …)."""
    a = tool.get("annotations") or {}
    if a.get("destructiveHint") is True and a.get("readOnlyHint") is not True:
        return False
    if a.get("readOnlyHint") is not None:
        return bool(a["readOnlyHint"])
    return bool(READ_NAME.match(short))


def tools_by_server(tools: list[dict], servers: list[str]) -> dict[str, list[dict]]:
    """LiteLLM lists tools as "<server>-<tool>". Longest server name first, so "home" does not swallow "homeassistant-…"."""
    out = {s: [] for s in servers}
    for t in tools:
        name = t.get("name") or ""
        srv = next((s for s in sorted(servers, key=len, reverse=True) if name.startswith(s + "-")), None)
        if not srv:
            continue
        short = name[len(srv) + 1:]
        out[srv].append({"name": short, "description": (t.get("description") or "")[:160], "read_only": read_only(t, short)})
    return out


def kid_permission(tools: dict) -> dict:
    """object_permission for a child's key: only the servers that keep at least one tool, and on them only those tools."""
    clean = {str(s): sorted({str(x) for x in (ts or [])}) for s, ts in (tools or {}).items()}
    servers = sorted(s for s, ts in clean.items() if ts)
    return {"mcp_servers": servers, "mcp_access_groups": [], "mcp_tool_permissions": {s: clean[s] for s in servers}}


def key_body(body: dict) -> dict:
    """Request body for LiteLLM's /key/generate from the console's form."""
    alias = str(body.get("alias") or "client")[:60]
    if body.get("profile") == "kind":
        guards = [str(g) for g in (body.get("guardrails") or [])]
        md = {"local_only": True, "profile": "kind", "melli_toolfilter": bool(body.get("toolfilter")), "melli_guardrails": guards, "melli_hint": KID_HINT if body.get("hint", True) else "",
              "melli_tools": kid_permission(body.get("tools") or {})["mcp_tool_permissions"]}
        return {"key_alias": alias, "metadata": md, "object_permission": kid_permission(body.get("tools") or {})}
    md = {"local_only": bool(body.get("local_only")), "melli_toolfilter": bool(body.get("toolfilter"))}
    if body.get("status"):
        md["melli_status"] = True          # may read the pool numbers (costs, tokens) in GET /api/status (#21)
    return {"key_alias": alias, "metadata": md, "object_permission": dict(FULL)}


def describe(md: dict) -> dict:
    """What the console shows about a key's profile."""
    md = md or {}
    return {"profile": md.get("profile") or "voll", "guardrails": md.get("melli_guardrails") or [], "hint": bool(md.get("melli_hint")), "toolfilter": bool(md.get("melli_toolfilter")),
            "tools": md.get("melli_tools") or {}}


def mount(app, db, sync, cfg, authed):
    async def ll(method: str, path: str, **kw):
        try:
            r = await sync.http.request(method, f"{cfg['litellm_url']}{path}", headers=sync.headers(), timeout=30.0, **kw)
        except Exception as ex:
            raise HTTPException(502, f"LiteLLM ist nicht erreichbar ({type(ex).__name__}).")
        if r.status_code == 404:
            raise HTTPException(501, "Diese LiteLLM-Version kennt das noch nicht. Bitte LiteLLM aktualisieren (deploy/update.sh).")
        if r.status_code >= 300:
            raise HTTPException(502, f"LiteLLM: {r.text[:200]}")
        return r.json() if r.content else {}

    async def ensure_access():
        """Once: grant the group to every key that is not a child's, then take the servers off allow_all_keys.
        Keys first, so nobody loses a tool in between. Safe to call often; does nothing after the first success."""
        if db.get(MIGRATED):
            return
        keys = (await ll("GET", "/key/list", params={"return_full_object": "true", "size": 100})).get("keys", [])
        for k in keys:
            md = k.get("metadata") or {}
            if md.get("profile") == "kind" or md.get("partner"):
                continue                               # children get their own list; a Stinson partner shares models, never tools
            await ll("POST", "/key/update", json={"key": k["token"], "object_permission": dict(FULL)})
        for sv in await ll("GET", "/v1/mcp/server"):
            if sv.get("allow_all_keys") or GROUP not in (sv.get("mcp_access_groups") or []):
                groups = sorted(set(sv.get("mcp_access_groups") or []) | {GROUP})
                await ll("PUT", "/v1/mcp/server", json={"server_id": sv["server_id"], "allow_all_keys": False, "mcp_access_groups": groups})
        db.put(MIGRATED, True)
        db.log(None, "mcp-access", "Server in Zugriffsgruppe „melli-alle“ verschoben")

    app.state.ensure_access = ensure_access

    async def guardrail_names() -> list[str]:
        try:
            d = await ll("GET", "/guardrails/list")
        except HTTPException:
            return []
        return [g.get("guardrail_name") for g in d.get("guardrails", []) if g.get("guardrail_name")]

    @app.get("/api/profiles/options", dependencies=[Depends(authed)])
    async def options():
        """Everything the form for a child's key needs: servers with their tools (read-only ones pre-ticked) and the guardrails."""
        try:
            await ensure_access()
        except HTTPException:
            pass
        servers = [sv.get("alias") or sv.get("server_name") or "" for sv in await ll("GET", "/v1/mcp/server")]
        try:
            tools = (await ll("GET", "/v1/mcp/tools")).get("tools", [])
        except HTTPException:
            tools = []
        by = tools_by_server(tools, [s for s in servers if s])
        guards = await guardrail_names()
        return {"servers": [{"name": s, "tools": ts} for s, ts in sorted(by.items())], "guardrails": guards,
                "kid_guard": KID_GUARD in guards, "kid_guard_name": KID_GUARD, "hint": KID_HINT}

    @app.post("/api/guardrails/kinderschutz", dependencies=[Depends(authed)])
    async def make_kid_guard():
        if KID_GUARD in await guardrail_names():
            return {"ok": True, "name": KID_GUARD, "existed": True}
        await ll("POST", "/guardrails", json=kid_guard_spec())
        db.log(None, "guardrail", f"{KID_GUARD} angelegt")
        return {"ok": True, "name": KID_GUARD}

    @app.put("/api/keys/{token}/toolfilter", dependencies=[Depends(authed)])
    async def set_toolfilter(token: str, body: dict):
        """Switch the tool filter (toolfilter.py) on or off for one key, e.g. the one Home Assistant uses."""
        keys = {k["token"]: k for k in (await ll("GET", "/key/list", params={"return_full_object": "true", "size": 100})).get("keys", [])}
        k = keys.get(token)
        if not k:
            raise HTTPException(404, "Schlüssel nicht gefunden")
        md = {**(k.get("metadata") or {}), "melli_toolfilter": bool(body.get("on"))}
        await ll("POST", "/key/update", json={"key": token, "metadata": md})
        return {"ok": True, "toolfilter": md["melli_toolfilter"]}

    @app.put("/api/keys/{token}/rights", dependencies=[Depends(authed)])
    async def set_rights(token: str, body: dict):
        """Change what a child's key may do (tools, guardrails, note). Normal keys keep all tools."""
        keys = {k["token"]: k for k in (await ll("GET", "/key/list", params={"return_full_object": "true", "size": 100})).get("keys", [])}
        k = keys.get(token)
        if not k:
            raise HTTPException(404, "Schlüssel nicht gefunden")
        md = dict(k.get("metadata") or {})
        if md.get("profile") != "kind":
            raise HTTPException(400, "Nur Kinder-Zugänge haben eigene Rechte. Normale Schlüssel sehen alle Werkzeuge.")
        perm = kid_permission(body.get("tools") or {})
        md.update(melli_guardrails=[str(g) for g in (body.get("guardrails") or [])], melli_hint=KID_HINT if body.get("hint", True) else "",
                  melli_tools=perm["mcp_tool_permissions"], local_only=True)
        await ll("POST", "/key/update", json={"key": token, "metadata": md, "object_permission": perm})
        db.log(None, "key-rights", k.get("key_alias") or "")
        return {"ok": True, **describe(md)}
