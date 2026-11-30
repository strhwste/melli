"""Probe a decision model the way Melli's `auto` uses it: enforced JSON choice from a list. Prints answer + latency per sample."""
import json, sys, time, urllib.request
BASE, MODEL = sys.argv[1], sys.argv[2]
NAMES = ["qwen3.8-27b-uncensored-hauhaucs-aggressive-mtp", "gemma-4-e4b-uncensored-hauhaucs-aggressive", "qwen3.8-flash-next"]
DESC = {NAMES[0]: "gross, stark bei Code und schwierigen Aufgaben, langsam", NAMES[1]: "klein, schnell, gut fuer kurze einfache Fragen", NAMES[2]: "mittel, schnell, gut fuer Zusammenfassungen"}
SAMPLES = [("Wie spaet ist es in Tokio wenn es hier 12 Uhr ist?", dict(tokens=30, code=False)),
           ("Refactore diese Python-Klasse, sie hat 3 Bugs und keine Tests:\n```python\nclass A:\n  def f(self,x): return x/0\n```", dict(tokens=400, code=True)),
           ("Fasse diesen Artikel in drei Saetzen zusammen: Die Stadt hat gestern ein neues Radwegenetz eroeffnet ...", dict(tokens=900, code=False)),
           ("hi", dict(tokens=5, code=False))]
def ask(text, f, max_tokens=60):
    listing = "\n".join(f"- {n}: {DESC[n]}" for n in NAMES)
    body = {"model": MODEL, "max_tokens": max_tokens, "temperature": 0,
            "messages": [{"role": "system", "content": "Waehle das beste Modell fuer die Anfrage. Verfuegbar:\n" + listing},
                         {"role": "user", "content": f"Eckdaten: Tokens={f['tokens']}, Code={f['code']}\nAnfrage: {text[:2000]}"}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "pick", "strict": True, "schema": {"type": "object", "properties": {"model": {"type": "string", "enum": NAMES}}, "required": ["model"]}}}}
    t = time.time()
    r = urllib.request.urlopen(urllib.request.Request(BASE.rstrip("/") + "/chat/completions", json.dumps(body).encode(), {"content-type": "application/json"}), timeout=120)
    d = json.load(r); ms = int((time.time() - t) * 1000)
    return d["choices"][0]["message"].get("content", ""), ms
for rnd in ("cold/warm-up round", "warm round"):
    print("==", rnd)
    for text, f in SAMPLES:
        try:
            out, ms = ask(text, f)
            try: pick = json.loads(out)["model"]
            except Exception: pick = f"(not valid JSON) {out[:80]!r}"
            print(f"  {ms:>6} ms  -> {pick:55}  | {text[:45]!r}")
        except Exception as ex:
            print(f"  ERROR {type(ex).__name__}: {ex}")
