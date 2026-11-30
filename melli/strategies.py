"""Plain-language explanation and live preview of the routing strategies (F4a)."""
from .litellm_sync import order_for

EXPLAIN = {
    "schnell": {"name": "Schnell", "short": "Die Maschine, die am schnellsten antworten kann.",
                "how": ["Modelle, die schon geladen sind, vor solchen, die erst geladen werden müssen", "dann deine Priorität (höhere Zahl gewinnt)", "bei Gleichstand: wer gerade am wenigsten zu tun hat"],
                "when": "Chat und Programmieren mit OpenCode: du willst keine Wartezeit."},
    "sparsam": {"name": "Sparsam", "short": "Das kleinste passende Modell, bevorzugt auf Maschinen, die ohnehin laufen.",
                "how": ["bereits geladene Modelle zuerst", "unter diesen das kleinste", "ein Modell, das erst geladen werden müsste, ist die letzte Wahl"],
                "when": "Hintergrundjobs und nachts: wenig Strom, keine großen Modelle ohne Not."},
    "qualitaet": {"name": "Qualität", "short": "Das größte Modell der Liste, auch wenn es erst geladen werden muss.",
                  "how": ["das größte Modell (nach Parameterzahl) gewinnt", "geladen oder nicht ist nur der Gleichstand-Entscheider"],
                  "when": "Schwierige Aufgaben, bei denen die Antwortqualität zählt und Wartezeit egal ist."},
    "fest": {"name": "Feste Reihenfolge", "short": "Genau die Reihenfolge deiner Alias-Liste.",
             "how": ["das erste Modell der Liste, solange es erreichbar ist", "fällt es aus, das zweite, und so weiter", "geladen oder Priorität spielen nur bei gleichem Modell auf mehreren Maschinen eine Rolle"],
             "when": "Reproduzierbare Tests und wenn du genau kontrollieren willst, was antwortet."},
    "last": {"name": "Lastverteilung", "short": "Gleichmäßig über gleichwertige Maschinen.",
             "how": ["Maschinen mit demselben Modell werden abwechselnd benutzt", "wer gerade weniger Anfragen bearbeitet, bekommt die nächste"],
             "when": "Viele parallele Agenten, die dieselbe Modellgruppe belasten."},
    "auto": {"name": "Automatisch (nach Anfrage)", "short": "Melli liest die Anfrage und wählt das passende Modell: kleine Fragen ans kleine, schwere Aufgaben ans große.",
             "how": ["ein kleines Embedding-Modell ordnet die Anfrage ein: klein, mittel oder schwer (rund 100 ms)", "aus der Alias-Liste nimmt Melli das Modell mit passender Größe, nur unter bereits geladenen", "sehr lange Anfragen gehen an das Modell mit dem größten Kontext", "dieselbe Unterhaltung bleibt beim selben Modell"],
             "when": "Wenn du dich nicht um die Modellwahl kümmern willst. Braucht ein Embedding-Modell (Einstellungen → Modelle & Routing)."},
}


def preview(engine, strategy: str, models: list[str]) -> dict:
    db = engine.db
    info = EXPLAIN.get(strategy, EXPLAIN["schnell"])
    rows = db.q("""SELECT o.model_id m, o.loaded, o.size_bytes size, d.display_name dn, d.priority, d.hardware, d.usage_state
                   FROM offers o JOIN endpoints e ON e.id=o.endpoint_id JOIN devices d ON d.id=e.device_id
                   WHERE d.state='active' AND e.status='online'""")
    rows = [r for r in rows if r["usage_state"] in ("frei", "pool-modus") and not engine.is_bad(r["dn"], r["m"]) and (not models or r["m"] in models)]
    inflight = engine.flow.inflight()
    from .auto import param_b, NOT_CHAT
    shared_only = not models and strategy != "auto"
    if shared_only:        # without an alias the strategy only decides where ONE model runs on several machines
        count = {}
        for r in rows:
            count[r["m"]] = count.get(r["m"], 0) + 1
        rows = [r for r in rows if count[r["m"]] > 1]
    out = []
    for r in rows:
        if NOT_CHAT.search(r["m"]):
            continue
        idx = models.index(r["m"]) if r["m"] in models else 0
        size = r["size"] or ((param_b(r["m"]) or 0) * 0.6e9) or None
        o = order_for("schnell" if strategy == "auto" else strategy, idx, bool(r["loaded"]), r["priority"], size)
        n = inflight.get(r["dn"], 0)
        why = [("geladen" if r["loaded"] else "muss erst geladen werden"), f"Priorität {r['priority']}", f"{n} läuft gerade" if n else "frei"]
        if param_b(r["m"]):
            why.append(f"{param_b(r['m']):g} Mrd. Parameter")
        out.append({"model": r["m"], "device": r["dn"], "hardware": r["hardware"], "loaded": bool(r["loaded"]), "priority": r["priority"], "inflight": n, "order": o, "why": ", ".join(why)})
    out.sort(key=lambda x: (x["order"], x["inflight"]))
    for i, x in enumerate(out):
        x["rank"] = i + 1
    tiers = None
    if strategy == "auto":
        from . import auto as A
        ready = [{"m": x["model"], "loaded": x["loaded"], "priority": x["priority"], "size": param_b(x["model"]) or None} for x in out if x["loaded"]] or \
                [{"m": x["model"], "loaded": x["loaded"], "priority": x["priority"], "size": param_b(x["model"]) or None} for x in out]
        tiers = {k: A.tier_model(ready, k, engine.s("auto_tiers")) for k in ("klein", "mittel", "gross")}
    ties = len({x["order"] for x in out[:1]}) and sum(1 for x in out if x["order"] == out[0]["order"]) > 1 if out else False
    note = "Bei gleichem Rang wird abwechselnd gewählt, wer weniger zu tun hat zuerst." if ties else ""
    if shared_only:
        note = "Gezeigt sind nur Modelle, die auf mehreren Maschinen laufen, nur dort entscheidet die Strategie." if out else "Gerade läuft kein Modell auf mehreren Maschinen, deshalb gibt es nichts zu entscheiden."
    return {"strategy": strategy, "info": info, "rows": out, "winner": out[0] if out else None, "tie": ties, "tiers": tiers, "note": note}
