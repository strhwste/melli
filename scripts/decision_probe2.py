"""Second attempt: (A) few-shot prompt for the chat decision model, (B) embedding nearest-centroid classifier (the spec's fallback)."""
import json, math, sys, time, urllib.request
BASE = sys.argv[1].rstrip("/")
def post(path, body, t=120):
    return json.load(urllib.request.urlopen(urllib.request.Request(BASE + path, json.dumps(body).encode(), {"content-type": "application/json"}), timeout=t))
# what a person would expect (ground truth for the accuracy number): small / code / summary
TEST = [("Wie spaet ist es in Tokio wenn es hier 12 Uhr ist?", "klein"), ("hi", "klein"), ("Was heisst 'Danke' auf Spanisch?", "klein"), ("Nenne mir die Hauptstadt von Australien.", "klein"),
        ("Refactore diese Python-Klasse, sie hat 3 Bugs und keine Tests", "gross"), ("Schreibe eine Rust-Funktion, die einen LRU-Cache mit Generics implementiert", "gross"),
        ("Warum wirft mein Docker-Compose einen Netzwerkfehler und wie debugge ich das systematisch?", "gross"), ("Analysiere dieses SQL und optimiere die Indizes", "gross"),
        ("Fasse diesen Artikel in drei Saetzen zusammen: Die Stadt hat ein neues Radwegenetz eroeffnet", "mittel"), ("Kuerze diese E-Mail auf das Wesentliche und mach sie freundlicher", "mittel"),
        ("Uebersetze diesen Absatz ins Englische und halte den Ton formell", "mittel"), ("Schreibe eine Zusammenfassung der folgenden Besprechungsnotizen", "mittel")]
MODEL = {"klein": "gemma-4-e4b-uncensored-hauhaucs-aggressive", "gross": "qwen3.8-27b-uncensored-hauhaucs-aggressive-mtp", "mittel": "qwen3.8-flash-next"}
# training examples for the centroids (disjoint from TEST)
TRAIN = {"klein": ["Wie wird das Wetter morgen?", "Was ist 15 mal 12?", "Sag Hallo", "Wer hat die Gluehbirne erfunden?", "Wie heisst die Hauptstadt von Frankreich?", "Ist ein Wal ein Fisch?"],
         "gross": ["Debugge diesen Stacktrace aus meinem Java-Server", "Implementiere einen Parser fuer arithmetische Ausdruecke in Python", "Schreibe Unit-Tests fuer diese TypeScript-Klasse", "Erklaere den Fehler in meiner Kubernetes-Konfiguration und behebe ihn", "Optimiere diese Funktion, sie ist O(n^2)", "Entwirf eine Datenbankstruktur fuer ein Buchungssystem"],
         "mittel": ["Fasse den folgenden Text kurz zusammen", "Formuliere diese Nachricht hoeflicher um", "Uebersetze den Satz ins Franzoesische", "Gib mir die Kernpunkte dieses Dokuments", "Schreibe eine kurze Produktbeschreibung", "Korrigiere die Rechtschreibung in diesem Text"]}

print("== B) embedding nearest-centroid classifier")
def emb(texts):
    r = post("/embeddings", {"model": EMB, "input": texts}); return [d["embedding"] for d in r["data"]]
EMB = sys.argv[2]
t = time.time(); emb(["warm up"]); print(f"  warm-up/cold load: {int((time.time()-t)*1000)} ms")
norm = lambda v: [x / (math.sqrt(sum(y*y for y in v)) or 1) for x in v]
cent = {}
for k, ex in TRAIN.items():
    vs = [norm(v) for v in emb(ex)]; cent[k] = norm([sum(c) / len(vs) for c in zip(*vs)])
ok = 0
for text, truth in TEST:
    t = time.time(); v = norm(emb([text])[0]); ms = int((time.time() - t) * 1000)
    sc = {k: sum(a*b for a, b in zip(v, c)) for k, c in cent.items()}; pick = max(sc, key=sc.get); ok += pick == truth
    print(f"  {ms:>4} ms  {'OK ' if pick == truth else 'MISS'} expected={truth:7} got={pick:7}  | {text[:52]!r}")
print(f"  accuracy: {ok}/{len(TEST)} = {100*ok//len(TEST)} %   (spec target: >= 80 %)")
