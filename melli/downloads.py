"""Model downloads started from the Models page (Issue #6). Multi-GB pulls outlive any HTTP request, so they run in the background
and the page asks for the state. Kept in memory: after a restart LM Studio/Ollama still finish them, Melli just stops showing progress."""
import asyncio, time
import httpx
from . import modelctl

JOBS: dict[str, dict] = {}
RESUME_MAX = 5


def view() -> list[dict]:
    return sorted(({k: v for k, v in j.items() if not k.startswith("_")} for j in JOBS.values()), key=lambda j: -j["started"])


def running_on(device_id: int, repo: str) -> dict | None:
    return next((j for j in JOBS.values() if j["device_id"] == device_id and j["repo"] == repo and j["status"] == "downloading"), None)


async def start(engine, dev: dict, ep: dict, repo: str, quant: str, size_gb: float | None) -> dict:
    ref = {} if ep["server_type"] == "whisper" else modelctl.download_ref(ep["server_type"], repo, quant)
    jid = f"{dev['id']}-{int(time.time() * 1000)}"
    job = {"id": jid, "device_id": dev["id"], "device": dev["display_name"], "server": ep["server_type"], "repo": repo, "quant": quant,
           "status": "downloading", "total": int(size_gb * 1e9) if size_gb else None, "done": 0, "error": "", "started": time.time(), "ended": None}
    if ep["server_type"] == "lmstudio":
        async with httpx.AsyncClient() as c:
            r = await modelctl.lms_download(c, ep["base_url"], ref)
        job.update(status="completed" if r["status"] == "already_downloaded" else r["status"], total=r["total"] or job["total"], _job=r["job_id"], _base=ep["base_url"],
                   _ref=ref, resumed=0)
        if r["status"] in ("already_downloaded", "completed"):
            job["ended"] = time.time()
    JOBS[jid] = job
    engine.db.log(dev["id"], "model_download", f"{repo} {quant}")
    if ep["server_type"] == "ollama":
        job["_task"] = asyncio.create_task(_ollama(engine, job, ep, ref))
    elif ep["server_type"] == "whisper":
        job["_task"] = asyncio.create_task(_whisper(engine, job, ep, repo))
    return {k: v for k, v in job.items() if not k.startswith("_")}


async def _ollama(engine, job, ep, ref):
    def prog(p):
        job["status"] = p["status"]
        if p.get("total"):
            job["total"], job["done"] = p["total"], p["done"]
    try:
        async with httpx.AsyncClient() as c:
            await modelctl.ollama_pull(c, ep["base_url"], ref, prog)
        job["status"] = "completed"
    except Exception as ex:
        job.update(status="failed", error=str(ex)[:300] or type(ex).__name__)
    job["ended"] = time.time()
    _done(engine, job)


async def _whisper(engine, job, ep, repo):
    try:
        async with httpx.AsyncClient() as c:
            await modelctl.whisper_download(c, ep["base_url"], repo)
        job.update(status="completed", done=job["total"] or 0)
    except Exception as ex:
        job.update(status="failed", error=str(ex)[:300] or type(ex).__name__)
    job["ended"] = time.time()
    _done(engine, job)


async def refresh(engine) -> list[dict]:
    """Ask LM Studio for the state of its jobs (Ollama reports by itself while streaming)."""
    for job in list(JOBS.values()):
        if job["server"] != "lmstudio" or job["status"] not in ("downloading", "paused") or not job.get("_job"):
            continue
        try:
            async with httpx.AsyncClient() as c:
                s = await modelctl.lms_status(c, job["_base"], job["_job"])
            job.update(status=s["status"], total=s["total"] or job["total"], done=s["done"], speed=s.get("speed"))
            if s["status"] == "failed" and job.get("resumed", 0) < RESUME_MAX and job.get("_ref"):
                # LM Studio drops long downloads now and then (seen live twice, after 250 MB and 1.3 GB); a new request continues where it stopped
                async with httpx.AsyncClient() as c:
                    r = await modelctl.lms_download(c, job["_base"], job["_ref"])
                job.update(_job=r["job_id"], status="completed" if r["status"] == "already_downloaded" else r["status"], resumed=job.get("resumed", 0) + 1,
                           error=f"abgebrochen, {job.get('resumed', 0) + 1}× fortgesetzt")
                continue
            if s["status"] in ("completed", "failed"):
                job["ended"] = time.time()
                _done(engine, job)
        except Exception as ex:
            job["error"] = f"Stand nicht abrufbar: {str(ex)[:120]}"
    return view()


def _done(engine, job):
    engine.db.log(job["device_id"], "model_download_" + job["status"], job["repo"] + (f": {job['error']}" if job.get("error") else ""))
    try:
        engine.bus.publish("devices")
    except Exception:
        pass
