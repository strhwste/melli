"""Which Melli is running: the release number plus the exact git commit it was built from.
deploy/update.sh and the image workflow write melli/_build.json before building; without it (local run) git is asked directly."""
import json, pathlib, subprocess
from . import __version__

HERE = pathlib.Path(__file__).parent
REPO = "https://github.com/strhwste/melli"
_cache: dict | None = None


def _git() -> dict:
    def g(*a):
        return subprocess.run(["git", *a], cwd=HERE, capture_output=True, text=True, timeout=3).stdout.strip()
    try:
        commit = g("rev-parse", "HEAD")
        return {"commit": commit, "date": g("log", "-1", "--format=%cI"), "subject": g("log", "-1", "--format=%s")} if commit else {}
    except Exception:
        return {}


def info() -> dict:
    global _cache
    if _cache is None:
        b = {}
        try:
            b = json.loads((HERE / "_build.json").read_text())
        except Exception:
            b = _git()
        c = str(b.get("commit") or "")
        _cache = {"version": __version__, "commit": c[:7], "date": b.get("date") or "", "subject": (b.get("subject") or "")[:120],
                  "url": f"{REPO}/commit/{c}" if c else REPO}
    return _cache
