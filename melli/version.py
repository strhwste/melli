"""Which Melli is running: the release number plus the exact git commit it was built from.
deploy/update.sh and the image workflow write melli/_build.json before building; without it (local run) git is asked directly.
The release number comes from the newest git tag (v0.1.1 -> 0.1.1): releasing a version means setting a tag, nothing to edit.
Changes after the newest tag are counted ("ahead"). melli/__init__.py is only the fallback when no tag is known."""
import json, pathlib, re, subprocess
from . import __version__

HERE = pathlib.Path(__file__).parent
REPO = "https://github.com/strhwste/melli"
_cache: dict | None = None


def _git() -> dict:
    def g(*a):
        return subprocess.run(["git", *a], cwd=HERE, capture_output=True, text=True, timeout=3).stdout.strip()
    try:
        commit = g("rev-parse", "HEAD")
        recent = [l.split("\x1f", 2) for l in g("log", "-60", "--format=%H%x1f%cI%x1f%s").splitlines()]
        return {"commit": commit, "date": g("log", "-1", "--format=%cI"), "subject": g("log", "-1", "--format=%s"), "recent": recent,
                "describe": g("describe", "--tags", "--match", "v[0-9]*")} if commit else {}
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
        ver, ahead = from_describe(b.get("describe") or "")
        _cache = {"version": ver or __version__, "ahead": ahead, "commit": c[:7], "date": b.get("date") or "", "subject": (b.get("subject") or "")[:120],
                  "url": f"{REPO}/commit/{c}" if c else REPO}
        _recent[:] = [r for r in (b.get("recent") or []) if isinstance(r, list) and len(r) == 3]
    return _cache


_recent: list = []


def from_describe(d: str) -> tuple[str, int]:
    """git describe --tags: "v0.1.1" -> ("0.1.1", 0); "v0.1.1-3-gabc1234" -> ("0.1.1", 3); anything else -> ("", 0)."""
    m = re.fullmatch(r"v?(\d+\.\d+\.\d+(?:[-.][0-9A-Za-z.]+?)?)(?:-(\d+)-g[0-9a-f]+)?", (d or "").strip())
    return (m.group(1), int(m.group(2) or 0)) if m else ("", 0)


def recent() -> list[dict]:
    """The last changes before this build: [{commit, ts, subject}], oldest first (empty without a build file)."""
    from datetime import datetime
    info()
    out = []
    for c, d, s in _recent:
        try:
            out.append({"commit": c[:7], "ts": datetime.fromisoformat(d).timestamp(), "subject": s[:120]})
        except ValueError:
            continue
    return sorted(out, key=lambda x: x["ts"])
