"""Skills for everybody's agents (#5): LiteLLM keeps a catalog that Claude Code (and with newer versions Codex and others) installs from.
Melli only shows it and adds to it, so the household or team shares one set of "Haus-Skills".

Two generations of LiteLLM, Melli speaks both and says which one it found:
- "hub" (newer LiteLLM, /skill-hub/…): upload a ZIP with a SKILL.md, LiteLLM stores it.
- "marketplace" (v1.83 stable, /claude-code/plugins): register a plugin that lives in a git repository; Claude Code clones it.
Either way Claude Code finds it at /claude-code/marketplace.json.
"""
import base64, re
from fastapi import Depends, HTTPException, Request

NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_ZIP = 10 * 1024 * 1024


def git_source(repo: str, path: str = "") -> dict:
    """"org/repo" or a git URL (optionally a folder in it) -> LiteLLM's plugin source"""
    repo = repo.strip()
    if re.match(r"^[\w.-]+/[\w.-]+$", repo) and not path:
        return {"source": "github", "repo": repo}
    url = repo if repo.startswith(("https://", "http://", "git@")) else f"https://github.com/{repo}.git"
    return {"source": "git-subdir", "url": url, "path": path.strip("/")} if path else {"source": "url", "url": url}


def mount(app, db, sync, cfg, authed):
    async def ll(method: str, path: str, **kw):
        try:
            return await sync.http.request(method, f"{cfg['litellm_url']}{path}", headers={k: v for k, v in sync.headers().items() if not (kw.get("files") and k.lower() == "content-type")}, timeout=60.0, **kw)
        except Exception as ex:
            raise HTTPException(502, f"LiteLLM ist nicht erreichbar ({type(ex).__name__}).")

    async def mode() -> str:
        """Which catalog this LiteLLM has. A 404 means the route does not exist; anything else (even an error) means it does."""
        if (await ll("GET", "/skill-hub/skills", params={"limit": 1})).status_code != 404:
            return "hub"
        if (await ll("GET", "/claude-code/plugins")).status_code != 404:
            return "marketplace"
        return ""

    def check(r, what: str):
        if r.status_code >= 300:
            try:
                d = r.json().get("detail")
                msg = d.get("error") if isinstance(d, dict) else d
            except Exception:
                msg = r.text
            raise HTTPException(502, f"LiteLLM ({what}): {str(msg)[:200]}")
        return r.json() if r.content else {}

    @app.get("/api/skills", dependencies=[Depends(authed)])
    async def list_skills(request: Request):
        m = await mode()
        host = (request.headers.get("host") or "").rsplit(":", 1)[0] or "localhost"
        base = (cfg.get("endpoint_url") or f"http://{host}:4000").rstrip("/")
        out = {"mode": m, "marketplace": f"{base}/claude-code/marketplace.json", "skills": []}
        if m == "hub":
            d = check(await ll("GET", "/skill-hub/skills", params={"limit": 100}), "Skills lesen")             # the hub allows at most 100
            out["skills"] = [{"name": s.get("name"), "description": s.get("description") or "", "version": s.get("version") or "", "public": s.get("visibility") != "private",
                              "downloads": s.get("download_count") or 0} for s in d.get("skills", [])]
        elif m == "marketplace":
            d = check(await ll("GET", "/claude-code/plugins"), "Plugins lesen")
            out["skills"] = [{"name": p.get("name"), "description": p.get("description") or "", "version": p.get("version") or "", "public": bool(p.get("enabled")),
                              "source": p.get("source") or {}} for p in d.get("plugins", [])]
        return out

    @app.post("/api/skills/upload", dependencies=[Depends(authed)])
    async def upload(body: dict):
        """A ZIP with SKILL.md (newer LiteLLM only). The browser sends it base64-encoded, so Melli needs no multipart parser."""
        if await mode() != "hub":
            raise HTTPException(501, "Hochladen braucht eine neuere LiteLLM-Version (Skills Hub). Mit dieser Version: Skill aus einem Git-Repository eintragen.")
        try:
            raw = base64.b64decode(str(body.get("data") or ""), validate=True)
        except Exception:
            raise HTTPException(400, "Datei nicht lesbar")
        if not raw.startswith(b"PK"):
            raise HTTPException(400, "Bitte eine ZIP-Datei mit einer SKILL.md wählen.")
        if len(raw) > MAX_ZIP:
            raise HTTPException(400, "Die ZIP-Datei ist größer als 10 MB.")
        name = re.sub(r"[^A-Za-z0-9._-]", "_", str(body.get("filename") or "skill.zip"))
        d = check(await ll("POST", "/skill-hub/skills/upload", files={"file": (name, raw, "application/zip")}), "Hochladen")
        db.log(None, "skill-added", str(d.get("name") or name))
        return {"ok": True, "name": d.get("name") or ""}

    @app.post("/api/skills/git", dependencies=[Depends(authed)])
    async def from_git(body: dict):
        """A plugin from a git repository (v1.83 marketplace; newer versions still accept it)."""
        name = str(body.get("name") or "").strip().lower()
        if not NAME.match(name):
            raise HTTPException(400, "Name nur aus Kleinbuchstaben, Ziffern und Bindestrichen, z. B. haus-regeln")
        repo = str(body.get("repo") or "").strip()
        if not repo:
            raise HTTPException(400, "Repository fehlt (z. B. org/repo oder https://…git)")
        plugin = {"name": name, "source": git_source(repo, str(body.get("path") or "")), "description": str(body.get("description") or "")[:300] or None}
        r = await ll("POST", "/claude-code/plugins", json=plugin)
        if r.status_code == 404:
            raise HTTPException(501, "Diese LiteLLM-Version hat keinen Skill-Katalog. Bitte LiteLLM aktualisieren.")
        check(r, "Eintragen")
        db.log(None, "skill-added", name)
        return {"ok": True, "name": name}

    @app.delete("/api/skills/{name}", dependencies=[Depends(authed)])
    async def remove(name: str):
        if not NAME.match(name):
            raise HTTPException(400, "ungültiger Name")
        path = "/skill-hub/skills/" if await mode() == "hub" else "/claude-code/plugins/"
        check(await ll("DELETE", path + name), "Entfernen")
        db.log(None, "skill-removed", name)
        return {"ok": True}
