"""Melli looks at herself: the weekly report on the overview. Findings come from fixed rules over the call statistics (numbers that
are right, no language model). Each finding says when it last happened and which Melli versions came after that, so a problem
that a newer version fixed is shown as "seitdem nicht mehr". Issue drafts never contain request content, and machine names are
replaced by "Rechner A (hardware)", because the repository is public. Nothing is sent anywhere: the user opens the draft on GitHub."""
import re, time, urllib.parse
from . import version

REPO = version.REPO
# Only these say Melli itself should work differently (an issue on GitHub). Everything else is a hint for the household:
# delete a model, check a machine's power settings, name a sender. Those never go to GitHub.
ISSUE_KINDS = {"kontext", "namen"}
QUIET_S = 86400          # a finding counts as "maybe fixed" after a day without it ...
QUIET_CALLS = 20         # ... in which at least this many requests ran


def note_version(engine) -> None:
    """At start: remember when a new build went live (history kind "version"), so findings can be set against versions."""
    i = version.info()
    if not i["commit"]:
        return
    last = engine.db.one("SELECT detail FROM history WHERE kind='version' ORDER BY ts DESC LIMIT 1")
    if not last or not (last["detail"] or "").startswith(i["commit"]):
        engine.db.log(None, "version", f"{i['commit']} {i['subject']}")


def versions(engine, since: float) -> list[dict]:
    """New versions since `since`: when each went live here (history), else its commit time from the build (live within ~10 min of it)."""
    seen = {}
    for v in version.recent():
        if v["ts"] >= since:
            seen[v["commit"]] = v
    for r in engine.db.q("SELECT ts, detail FROM history WHERE kind='version' AND ts>=? ORDER BY ts", (since,)):
        c = (r["detail"] or "")[:7]
        seen[c] = {"ts": r["ts"], "commit": c, "subject": (r["detail"] or "")[8:]}
    return sorted(seen.values(), key=lambda v: v["ts"])


def _after(vs: list[dict], ts: float) -> list[dict]:
    return [v for v in vs if v["ts"] > ts]


class Anon:
    """Machine names -> "Rechner A (RTX 3090)" for anything that may leave the house."""
    def __init__(self, engine):
        self.hw = {r["display_name"]: (r["hardware"] or "") for r in engine.db.q("SELECT display_name, hardware FROM devices")}
        self.names: dict[str, str] = {}

    def __call__(self, dn: str) -> str:
        if not dn:
            return "unbekannter Rechner"
        if dn not in self.names:
            self.names[dn] = "Rechner " + chr(ord("A") + len(self.names))
        hw = self.hw.get(dn)
        return self.names[dn] + (f" ({hw})" if hw else "")


def _short(m: str) -> str:
    return (m or "").split("/")[-1]


def findings(engine, days: int = 7, now: float | None = None) -> dict:
    now = now or time.time()
    since = now - days * 86400
    vs = versions(engine, since - 30 * 86400)
    anon = Anon(engine)
    q = engine.db.q
    out: list[dict] = []

    def add(key, kind, title, text, last_ts, issue_title, issue_body, severity="mittel"):
        action = "issue" if kind in ISSUE_KINDS else "hinweis"
        later = _after(vs, last_ts) if last_ts else []
        # "maybe fixed" only when it went quiet: a newer version, a day without it, and enough requests since (with ~60 changes a week
        # there is almost always a newer version; that alone says nothing)
        quiet = bool(later) and last_ts and now - last_ts >= QUIET_S and \
            engine.db.one("SELECT COUNT(*) n FROM calls WHERE ts>?", (last_ts,))["n"] >= QUIET_CALLS
        out.append({"key": key, "kind": kind, "action": action, "title": title, "text": text, "severity": severity, "last": last_ts,
                    "fixed_maybe": bool(quiet), "quiet_days": round((now - last_ts) / 86400, 1) if last_ts else None,
                    "since_versions": [v["commit"] for v in later],
                    "issue": {"title": issue_title, "body": issue_body + _footer(later if quiet else [])}})

    total = engine.db.one("SELECT COUNT(*) n, SUM(1-ok) bad FROM calls WHERE ts>?", (since,)) or {"n": 0, "bad": 0}

    # 1. models that never load on a machine
    for r in q("""SELECT model_served m, device d, COUNT(*) n, MAX(ts) last FROM calls WHERE ts>? AND ok=0 AND LOWER(error) LIKE '%failed to load%'
                  GROUP BY 1,2 HAVING n>=2 ORDER BY n DESC""", (since,)):
        good = engine.db.one("SELECT COUNT(*) n FROM calls WHERE ts>? AND ok=1 AND model_served=? AND device=?", (since, r["m"], r["d"]))["n"]
        if good:
            continue
        add(f"loadfail:{r['d']}:{r['m']}", "laden", f"{_short(r['m'])} lädt auf {r['d']} nie",
            f"{r['n']}× „Failed to load“, keine einzige Antwort. Vorschlag: das Modell dort löschen oder ausblenden; Melli sperrt es nach dem ersten Fehler eine Stunde.",
            r["last"], f"Modell lädt nie: {_short(r['m'])} auf {anon(r['d'])}",
            f"In {days} Tagen {r['n']}× „Failed to load model“ für `{_short(r['m'])}` auf {anon(r['d'])}, keine erfolgreiche Antwort.\n\n"
            "Erwartet: Melli schlägt das Modell gar nicht erst vor, wenn es auf dem Rechner nie lädt (z. B. nach dem zweiten Fehler dauerhaft ausblenden, bis es einmal geklappt hat).")

    # 2. request bigger than the loaded context (Melli should have skipped that machine)
    for r in q("""SELECT model_served m, device d, COUNT(*) n, MAX(ts) last, MAX(ctx_loaded) ctx FROM calls WHERE ts>? AND ok=0 AND error LIKE '%exceeds the available context size%'
                  GROUP BY 1,2 ORDER BY n DESC""", (since,)):
        add(f"ctxsmall:{r['d']}:{r['m']}", "kontext", f"Anfragen zu groß für {_short(r['m'])} auf {r['d']}",
            f"{r['n']}× war die Anfrage größer als der geladene Kontext ({r['ctx']} Token). Melli hätte einen Rechner mit genug Kontext nehmen sollen.",
            r["last"], f"Rechner mit zu kleinem geladenem Kontext gewählt: {_short(r['m'])}",
            f"{r['n']}× „request exceeds the available context size“ für `{_short(r['m'])}` auf {anon(r['d'])} (geladen: {r['ctx']} Token).\n\n"
            "Erwartet: Rechner, deren geladener Kontext kleiner ist als die Anfrage, werden übersprungen oder das Modell wird mit größerem Kontext geladen.", "hoch")

    # 3. question fit, question + answer did not
    for r in q("""SELECT model_served m, device d, COUNT(*) n, MAX(ts) last, MAX(ctx_loaded) ctx FROM calls WHERE ts>? AND ok=0 AND error LIKE '%Context size has been exceeded%'
                  GROUP BY 1,2 ORDER BY n DESC""", (since,)):
        add(f"ctxrun:{r['d']}:{r['m']}", "kontext", f"Antwort passte nicht mehr in den Kontext ({_short(r['m'])})",
            f"{r['n']}× passte die Frage, aber Frage und Antwort zusammen nicht in {r['ctx']} Token. LM Studio kürzt über die Schnittstelle nicht, es bricht ab.",
            r["last"], f"Kontext läuft während der Antwort über: {_short(r['m'])}",
            f"{r['n']}× „Context size has been exceeded“ für `{_short(r['m'])}` auf {anon(r['d'])} (geladen: {r['ctx']} Token).\n\n"
            "Idee: beim Prüfen auf Kontext auch die erwartete Antwortlänge einrechnen (max_tokens oder ein Mindestpuffer), sonst auf einen Rechner mit mehr Kontext ausweichen.")

    # 4. slow: a machine that keeps people waiting
    for r in q("""SELECT device d, model_served m, COUNT(*) n, SUM(CASE WHEN duration_ms>60000 THEN 1 ELSE 0 END) slow, AVG(ttft_ms) ttft, AVG(prompt_tokens) pt, MAX(ts) last
                  FROM calls WHERE ts>? AND ok=1 GROUP BY 1,2 HAVING n>=50 ORDER BY slow DESC""", (since,)):
        share = r["slow"] / r["n"]
        if share < 0.15:
            continue
        peak = engine.db.one("""SELECT CAST(strftime('%H', ts, 'unixepoch', 'localtime') AS INT) h, AVG(duration_ms) a FROM calls WHERE ts>? AND device=? AND model_served=?
                                GROUP BY 1 HAVING COUNT(*)>=10 ORDER BY a DESC LIMIT 1""", (since, r["d"], r["m"]))
        pk = f" Am längsten um {peak['h']} Uhr (Schnitt {round(peak['a'] / 1000)} s)." if peak else ""
        add(f"slow:{r['d']}:{r['m']}", "tempo", f"{r['d']} lässt warten",
            f"{r['slow']} von {r['n']} Anfragen an {_short(r['m'])} dauerten über eine Minute; aufs erste Wort im Schnitt {round((r['ttft'] or 0) / 1000)} s bei {round(r['pt'] or 0):,} Token Eingabe.{pk}".replace(",", "."),
            r["last"], f"Lange Wartezeiten auf {anon(r['d'])}",
            f"{r['slow']} von {r['n']} Anfragen an `{_short(r['m'])}` dauerten über 60 s, Zeit bis zum ersten Token im Schnitt {round((r['ttft'] or 0) / 1000)} s, Eingabe im Schnitt {round(r['pt'] or 0)} Token.{pk}\n\n"
            "Ideen: große Anfragen auf einen zweiten Rechner verteilen, Prompt-Cache des Servers besser nutzen (gleiche Unterhaltung auf denselben Rechner), Stau-Schutz früher greifen lassen.")

    # 5. machines in the pool that keep dropping off
    for r in q("""SELECT d.display_name dn, COUNT(*) n, MAX(h.ts) last FROM history h JOIN devices d ON d.id=h.device_id
                  WHERE h.ts>? AND h.kind='offline' AND d.state IN ('active','paused') GROUP BY 1 HAVING n>=?""", (since, days * 5)):
        add(f"flap:{r['dn']}", "rechner", f"{r['dn']} ist ständig weg",
            f"{r['n']}× offline in {days} Tagen (etwa {round(r['n'] / days)}× am Tag). Meist Ruhezustand oder WLAN-Energiesparen.",
            r["last"], f"Rechner im Pool wechselt sehr oft zwischen online und offline",
            f"{anon(r['dn'])} war in {days} Tagen {r['n']}× offline.\n\nIdee: Melli zeigt dazu Hinweise (Energiesparplan, WLAN-Energiesparen, Wake-on-LAN) und zählt solche Wechsel im Gerätebild.", "niedrig")

    # 6. senders Melli does not recognise
    unk = q("SELECT ua, COUNT(*) n, MAX(ts) last FROM calls WHERE ts>? AND (client_app='Unbekannt' OR client_app='' OR client_app IS NULL) GROUP BY 1 ORDER BY n DESC LIMIT 4", (since,))
    n_unk = sum(x["n"] for x in unk)
    if n_unk >= 20:
        uas = ", ".join(f"„{(x['ua'] or 'ohne Kennung')[:30]}“ ({x['n']})" for x in unk)
        add("clients:unknown", "absender", f"{n_unk} Anfragen von unbekannten Programmen",
            f"Kennungen: {uas}. In der Statistik kann man ihnen einen Namen geben, oder das Programm schickt den Kopf X-Melli-Client.",
            max(x["last"] for x in unk), "Mehr Programme am User-Agent erkennen",
            f"{n_unk} Anfragen in {days} Tagen ohne erkanntes Programm. Häufigste Kennungen: {uas}.", "niedrig")

    # 7. model names that do not exist (common OpenAI names, wrong case)
    for r in q("""SELECT model_req m, COUNT(*) n, MAX(ts) last FROM calls WHERE ts>? AND ok=0 AND error LIKE '%Invalid model name%' GROUP BY 1 ORDER BY n DESC""", (since,)):
        add(f"name:{r['m']}", "namen", f"Modellname „{r['m']}“ abgelehnt",
            f"{r['n']}× fragte ein Programm nach „{r['m']}“, das es im Pool nicht gibt.",
            r["last"], f"Feature: Alias für den Modellnamen „{r['m']}“",
            f"{r['n']} Anfragen in {days} Tagen nach `{r['m']}` wurden abgelehnt (Invalid model name). Vorschlag: übliche Namen (z. B. `whisper-1`, `Auto`) auf ein passendes Modell zeigen lassen.", "niedrig")

    order = {"hoch": 0, "mittel": 1, "niedrig": 2}
    ignored = set(engine.s("review_ignored", []) or [])
    for f in out:
        f["ignored"] = f["key"] in ignored
        f["issue"]["url"] = f"{REPO}/issues/new?" + urllib.parse.urlencode({"title": f["issue"]["title"], "body": f["issue"]["body"]})
    for f in out:
        if f["action"] != "issue":
            f.pop("issue", None)                                        # a hint stays at home: no draft, no link
    out.sort(key=lambda f: (f["ignored"], f["fixed_maybe"], f["action"] != "issue", order[f["severity"]], -(f["last"] or 0)))
    return {"days": days, "since": since, "calls": total["n"] or 0, "failed": total["bad"] or 0, "versions": versions(engine, since), "findings": out}


def _footer(later: list[dict]) -> str:
    v = version.info()
    s = f"\n\n---\nAus Mellis Wochenbericht, Version {v['version']} ({v['commit'] or 'unbekannt'}). Enthält nur Zahlen, keine Inhalte von Anfragen."
    if later:
        s += f"\nSeit dem letzten Auftreten kamen {len(later)} neue Versionen ({', '.join(x['commit'] for x in later[-3:])}) und es trat nicht mehr auf; vielleicht schon behoben."
    return s
