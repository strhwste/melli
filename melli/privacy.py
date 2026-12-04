"""Datenschutz for `auto`: may this request leave the house (an external provider such as OpenRouter), or must it stay local?

Two steps, both over the WHOLE request (system text and every message, not only the last one):
1. rules: clear patterns (IBAN, card number, e-mail, phone, passwords and keys) and the user's own words. A hit = private, no model needed.
2. the decision model (LM Studio /v1/systemone) judges by the user's categories. It is asked together with the size question, so it costs no extra call
   in the "klug" mode.
Fail-closed: if the model is missing, too slow, unsure or says "privat", the request stays local. Privacy only ever tightens: a key that is local
already (children, partners, forwarded requests) is never checked and never opened up. Results name the category, never the matched text."""
import hashlib, json, re, time

KEY = "privacy"
CATEGORIES = {
    "zugang":     ("Zugangsdaten", "Passwörter, PINs, API-Schlüssel, Tokens, private Schlüssel"),
    "finanzen":   ("Finanzen", "Kontonummern, Kreditkarten, Gehalt, Schulden, Steuern, Verträge mit Beträgen"),
    "kontakt":    ("Kontaktdaten", "Namen realer Personen mit Adresse, Telefonnummer oder E-Mail"),
    "gesundheit": ("Gesundheit", "Krankheiten, Diagnosen, Medikamente, Arztbriefe, psychische Gesundheit"),
    "familie":    ("Familie und Kinder", "Namen, Schule, Alltag oder Fotos der eigenen Kinder und Familie"),
    "arbeit":     ("Arbeit", "interne Firmendaten, Kundendaten, vertrauliche Dokumente"),
}
DEFAULT = {"enabled": True, "categories": list(CATEGORIES), "words": [], "min_conf": 0.8}
PATTERNS = {
    "zugang": [r"(?i)\b(passwor[dt]|kennwort|passcode|pin|api[-_ ]?key|secret|token|zugangsdaten)\b\s*(ist|lautet|=|:)\s*\S+",
               r"\bsk-[A-Za-z0-9_-]{16,}", r"\bgh[pousr]_[A-Za-z0-9]{20,}", r"\bAKIA[0-9A-Z]{16}\b", r"\bxox[abp]-[A-Za-z0-9-]{10,}",
               r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"],
    "finanzen": [r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b"],
    "kontakt": [r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b", r"(?<![\w+])(?:\+|00)\d{2}[ /-]?\d{2,5}[ /-]?\d{3,}[\d /-]{0,8}\d\b", r"\b0\d{2,5}[ /-]\d{3,}[\d /-]{0,8}\d\b"],
}
CARD = r"\b(?:\d{4}[ -]?){3}\d{4}\b"
STATE_CHARS = 6000                 # what the decision model reads: the end of the conversation (the rules read everything)


def settings(engine) -> dict:
    s = engine.s(KEY) or {}
    out = {**DEFAULT, **{k: v for k, v in s.items() if k in DEFAULT}}
    out["categories"] = [c for c in out["categories"] if c in CATEGORIES]
    out["words"] = [w.strip() for w in out["words"] if isinstance(w, str) and w.strip()]
    return out


def _flat(c) -> list[str]:
    out = []
    if isinstance(c, str):
        if c.strip():
            out.append(c)
    elif isinstance(c, list):
        for p in c:
            out += _flat(p.get("text") or p.get("content")) if isinstance(p, dict) else _flat(p)
    elif isinstance(c, dict):
        out.append(json.dumps(c, ensure_ascii=False))
    return out


def sections(req: dict) -> list[list[str]]:
    """The request in sections that stay the same from turn to turn: [system prompt + tool definitions], then one section per message
    (its text, the arguments of tool calls it made, a tool result). Nothing is left out."""
    head = _flat(req.get("system"))
    for t in req.get("tools") or []:
        fn = (t or {}).get("function") or t or {}
        head += _flat(" ".join(str(fn.get(k) or "") for k in ("name", "description")))
    out = [head] if head else []
    for m in req.get("messages") or []:
        sec = _flat(m.get("content"))
        for tc in m.get("tool_calls") or []:
            fn = (tc or {}).get("function") or {}
            sec.append(f"{fn.get('name', '')}: {fn.get('arguments', '')}")
        if sec:
            out.append(sec)
    return out


def pieces(req: dict) -> list[str]:
    return [p for sec in sections(req) for p in sec]


def text_of(req: dict) -> str:
    return "\n".join(pieces(req))


def chunks(req: dict, size: int = 6000) -> list[str]:
    """Parts the decision model reads one at a time. Sections are never mixed (a new message never changes an earlier part), so a part
    judged once is known in the next turn too. Small pieces of one section are packed together, long ones split."""
    out = []
    for sec in sections(req):
        cur = ""
        for p in sec:
            while len(p) > size:
                if cur:
                    out.append(cur); cur = ""
                out.append(p[:size]); p = p[size:]
            if cur and len(cur) + len(p) + 1 > size:
                out.append(cur); cur = ""
            cur = (cur + "\n" + p) if cur else p
        if cur:
            out.append(cur)
    return out


_SEEN: dict[str, tuple[float, bool]] = {}          # sha1 of a part -> (when, private). Only verdicts of the decision model, kept a day
SEEN_S, SEEN_MAX = 24 * 3600, 5000


def _key(cfg: dict, text: str) -> str:
    return hashlib.sha1((json.dumps([cfg["categories"], cfg["min_conf"]]) + "\0" + text).encode()).hexdigest()


def remember(cfg: dict, text: str, private: bool):
    if len(_SEEN) > SEEN_MAX:
        for k in sorted(_SEEN, key=lambda k: _SEEN[k][0])[:SEEN_MAX // 5]:
            _SEEN.pop(k, None)
    _SEEN[_key(cfg, text)] = (time.time(), private)


def recall(cfg: dict, text: str) -> bool | None:
    hit = _SEEN.get(_key(cfg, text))
    return hit[1] if hit and time.time() - hit[0] < SEEN_S else None


SMALL = 1400                         # characters per part when the decision model was loaded with LM Studio's default batch (512 tokens)
_BG: set = set()


async def _ask_part(ask, cfg: dict, t: str):
    """-> answer for one part. A model loaded with the small default batch refuses long input: then the part is read in smaller pieces,
    and the most private answer counts."""
    try:
        return await ask(t)
    except Exception as ex:
        if "too large" not in str(getattr(getattr(ex, "response", None), "text", "") or ex):
            raise
    worst = None
    for i in range(0, len(t), SMALL):
        a = await ask(t[i:i + SMALL])
        if verdict(a, cfg)[0]:
            return a
        worst = a
    return worst


async def _finish(ask, cfg: dict, todo: list[str]):
    """After the deadline: read the remaining parts in the background, so the next turn of this conversation knows them."""
    for t in todo:
        if recall(cfg, t) is not None:
            continue
        try:
            a = await _ask_part(ask, cfg, t)
        except Exception:
            return
        private, _ = verdict(a, cfg)
        if private and (a or {}).get("choice") != "privat":
            continue
        remember(cfg, t, private)
        if private:
            return


async def model_check(ask, req: dict, cfg: dict, deadline: float) -> tuple[bool, str]:
    """Let the decision model read the WHOLE request, part by part. ask(text) -> answer of the „datenschutz“ question.
    Parts it already judged (same system prompt, earlier turns) are not asked again. One private part = private.
    Time is up before every part is read = private (fail-closed); the rest is read in the background for the next turn. -> (private, reason)"""
    import asyncio
    parts = chunks(req)
    if any(recall(cfg, t) for t in parts):
        return True, "Datenschutz: privat (früher erkannt), bleibt lokal"
    todo = [t for t in reversed(parts) if recall(cfg, t) is None]          # newest first: that is where new private data comes in
    end = time.time() + deadline
    worst = None
    for i, t in enumerate(todo):
        left = end - time.time()
        if left <= 0.2:
            task = asyncio.get_running_loop().create_task(_finish(ask, cfg, todo[i:]))
            _BG.add(task); task.add_done_callback(_BG.discard)
            return True, f"Datenschutz: {i} von {len(todo)} neuen Teilen in der Zeit geprüft, bleibt lokal (der Rest wird für die nächste Nachricht geprüft)"
        try:
            a = await asyncio.wait_for(_ask_part(ask, cfg, t), timeout=left)
        except asyncio.TimeoutError:
            task = asyncio.get_running_loop().create_task(_finish(ask, cfg, todo[i:]))
            _BG.add(task); task.add_done_callback(_BG.discard)
            return True, f"Datenschutz: {i} von {len(todo)} neuen Teilen in der Zeit geprüft, bleibt lokal (der Rest wird für die nächste Nachricht geprüft)"
        except Exception as ex:
            return True, f"Datenschutz nicht prüfbar ({type(ex).__name__}), bleibt lokal"
        private, why = verdict(a, cfg)
        if private:
            if (a or {}).get("choice") == "privat":
                remember(cfg, t, True)                          # a clear „privat“ is remembered; unsure or no answer is asked again next time
            return True, why
        remember(cfg, t, False)
        worst = why
    n = len(parts)
    return False, (worst or "Datenschutz: unbedenklich") + (f", {n} Teile geprüft" if n > 1 else "")


def rule_hit(cfg: dict, text: str) -> str | None:
    """-> label of the first category whose pattern matches, or of the user's word list. None = nothing clear."""
    for w in cfg["words"]:
        if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.I):
            return "eigene Wortliste"
    for cat in cfg["categories"]:
        if any(re.search(p, text) for p in PATTERNS.get(cat, [])):
            return CATEGORIES[cat][0]
        if cat == "finanzen" and any(luhn(m.group(0)) for m in re.finditer(CARD, text)):
            return CATEGORIES[cat][0]
    return None


def luhn(s: str) -> bool:
    """Card numbers pass the Luhn check; most other 16-digit runs (order numbers, times) do not."""
    d = [int(c) for c in s if c.isdigit()][::-1]
    return len(d) >= 13 and sum(x if i % 2 == 0 else (2 * x if x < 5 else 2 * x - 9) for i, x in enumerate(d)) % 10 == 0


def question(cfg: dict) -> dict:
    """The /v1/systemone question, built from the categories the user ticked."""
    cats = "; ".join(f"{CATEGORIES[c][0]}: {CATEGORIES[c][1]}" for c in cfg["categories"])
    return {"type": "choice",
            "instructions": "Enthält diese Unterhaltung persönliche oder vertrauliche Daten, die das Haus nicht verlassen dürfen (Cloud-Anbieter)? "
                            "Als privat gilt: " + (cats or "persönliche Daten realer Personen") + ". Allgemeine Fragen, Wissen, Programmieren ohne echte Daten sind unbedenklich.",
            "criteria": {"privat": "enthält Daten aus einer der genannten Arten, oder es ist unklar",
                         "unbedenklich": "keine persönlichen oder vertraulichen Daten, darf an einen Cloud-Anbieter"}}


def state(req: dict) -> str:
    """One-part requests only (the combined question in „klug“); longer ones go through model_check."""
    t = text_of(req)
    return t[-STATE_CHARS:]


def verdict(answer, cfg: dict) -> tuple[bool, str]:
    """The model's answer for the „datenschutz“ question -> (private, reason). Unclear or unsure counts as private."""
    if not isinstance(answer, dict):
        return True, "Prüfung ohne klare Antwort, bleibt lokal"
    probs = answer.get("probabilities") or {}
    ok = probs.get("unbedenklich")
    if ok is None:
        ok = answer.get("confidence") if answer.get("choice") == "unbedenklich" else 0.0
    ok = float(ok or 0.0)
    if answer.get("choice") == "unbedenklich" and ok >= cfg["min_conf"]:
        return False, f"Datenschutz: unbedenklich ({round(ok * 100)} %)"
    if answer.get("choice") == "unbedenklich":
        return True, f"Datenschutz: zu unsicher ({round(ok * 100)} % unbedenklich), bleibt lokal"
    return True, f"Datenschutz: privat ({round((1 - ok) * 100)} %), bleibt lokal"


async def check(engine, req: dict) -> dict:
    """The whole check on its own (settings page „Ausprobieren“): rules, then a loaded decision model over the whole request. -> {private, reason, by, ms}"""
    from . import auto
    t0 = time.time()
    cfg = settings(engine)
    hit = rule_hit(cfg, text_of(req))
    if hit:
        return {"private": True, "reason": f"{hit} erkannt (feste Regel)", "by": "regel", "ms": int((time.time() - t0) * 1000)}
    target = auto.decision_target(engine, engine.s("decision_model"))
    if not target or len(target) < 3 or target[2] != "decision":
        return {"private": True, "reason": "Kein Decision-Modell geladen. Ohne Prüfung bleibt alles lokal.", "by": "", "ms": int((time.time() - t0) * 1000)}
    async def ask(text):
        return (await auto.systemone_ask(target, text, {"datenschutz": question(cfg)}, timeout=60)).get("datenschutz")
    private, why = await model_check(ask, req, cfg, auto.SMART_DEADLINE)
    return {"private": private, "reason": why + f" ({target[0]})", "by": "modell", "ms": int((time.time() - t0) * 1000)}
