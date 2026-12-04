"""Datenschutz for `auto`: may this request leave the house (an external provider such as OpenRouter), or must it stay local?

Two steps, both over the WHOLE request (system text and every message, not only the last one):
1. rules: clear patterns (IBAN, card number, e-mail, phone, passwords and keys) and the user's own words. A hit = private, no model needed.
2. the decision model (LM Studio /v1/systemone) judges by the user's categories. It is asked together with the size question, so it costs no extra call
   in the "klug" mode.
Fail-closed: if the model is missing, too slow, unsure or says "privat", the request stays local. Privacy only ever tightens: a key that is local
already (children, partners, forwarded requests) is never checked and never opened up. Results name the category, never the matched text."""
import re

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


def text_of(req: dict) -> str:
    """All text of a request: system prompt, every message (user, assistant, tool results)."""
    parts = []
    def add(c):
        if isinstance(c, str):
            parts.append(c)
        elif isinstance(c, list):
            for p in c:
                if isinstance(p, dict):
                    add(p.get("text") or p.get("content"))
                elif isinstance(p, str):
                    parts.append(p)
    add(req.get("system"))
    for m in req.get("messages") or []:
        add(m.get("content"))
    return "\n".join(parts)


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
    """The whole check on its own (settings page „Ausprobieren“): rules, then a loaded decision model. -> {private, reason, by, ms}"""
    import asyncio, time
    from . import auto
    t0 = time.time()
    cfg = settings(engine)
    hit = rule_hit(cfg, text_of(req))
    if hit:
        return {"private": True, "reason": f"{hit} erkannt (feste Regel)", "by": "regel", "ms": int((time.time() - t0) * 1000)}
    target = auto.decision_target(engine, engine.s("decision_model"))
    if not target or len(target) < 3 or target[2] != "decision":
        return {"private": True, "reason": "Kein Decision-Modell geladen. Ohne Prüfung bleibt alles lokal.", "by": "", "ms": int((time.time() - t0) * 1000)}
    try:
        a = await asyncio.wait_for(auto.systemone_ask(target, state(req), {"datenschutz": question(cfg)}), timeout=auto.SMART_DEADLINE)
        private, why = verdict(a.get("datenschutz"), cfg)
        return {"private": private, "reason": why + f" ({target[0]})", "by": "modell", "ms": int((time.time() - t0) * 1000)}
    except Exception as ex:
        return {"private": True, "reason": f"Prüfung nicht möglich ({type(ex).__name__}), bleibt lokal", "by": "", "ms": int((time.time() - t0) * 1000)}
