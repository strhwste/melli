# Melli – Lastenheft: Inferenz-Pool mit Auto-Discovery, Routing und Web-Konsole

Nov 30, 2026 · @Severin

## Ziel und Rahmen

Melli macht aus wechselnd eingeschalteten Rechnern im Heimnetz einen Inferenz-Pool mit **einem** Endpunkt. Rechner, die aus sind, werden erkannt und beim Routing übersprungen.

Es übernimmt vier Aufgaben:

1. **Finden:** Es durchsucht das Subnetz jede Minute nach Inferenz-Servern (LM Studio, Ollama, llama.cpp, vLLM) und schlägt neue Funde zur Aufnahme in den Pool vor.
2. **Überwachen:** Es zeigt, welcher Rechner online ist und welche Modelle er gerade bereitstellt.
3. **Routen:** Anfragen an ein Modell gehen an einen Rechner, der es gerade anbietet. Ist keiner online, kommt eine klare Fehlermeldung, optional mit Wake-on-LAN.
4. **Bedienen:** Über eine Web-Oberfläche öffnet man ein SSH-Terminal zu jedem Rechner und startet Programme wie OpenCode.

**Rahmen:**

- **Einsatzort:** Heimnetz mit einem Subnetz, z. B. 192.168.1.0/24, mit 2–10 Rechnern.
- **Nutzer:** eine Person als Administrator, keine Mandanten. Andere Personen im Haushalt oder kleinen Team bekommen eigene API-Schlüssel mit Zugangsprofil (F18), aber keinen Zugang zur Oberfläche.
- **Geräte:** gemischt, z. B. ein PC mit RTX 3090, ein Mac und Laptops. Die Rechner sind oft aus und werden bei Bedarf eingeschaltet.
- **Betrieb:** Das Tool läuft dauerhaft auf einem sparsamen Gerät, einem Mini-PC.
- **Grundsatz:** Die API-Kompatibilität (OpenAI, Anthropic) wird **nicht selbst gebaut**, sondern von LiteLLM als Abhängigkeit übernommen. Eigener Code nur für Discovery, Pool-Logik und Oberfläche.

## Name: Melli und Stinson

- **Melli** ist der Name des ganzen Tools: Steuerebene, Scheduler, Web-UI und Agent. Er ist benannt nach Melli Beese (1886–1925), der ersten Frau in Deutschland mit Flugzeugführerschein (1911), die später eine eigene Flugschule gründete. Wie eine Pilotin bzw. Lotsin bringt Melli jede Anfrage sicher ans Ziel. Als Abkürzung: **M**ulti-**E**ndpoint **L**LM **L**oad **I**nterface.
- **Stinson** ist der Name der Verbund-Funktion (F16), die Anfragen wie Post zwischen Melli-Instanzen hin und her fliegt. Benannt ist sie nach Katherine Stinson (1891–1977), der ersten Frau, die US-Post flog (1913), und der ersten Pilotin, die in Kanada Post transportierte (1918). Die frühen Postflieger orientierten sich an Landmarken am Boden. So orientiert sich auch Melli: an der ARP-Tabelle statt am Voll-Scan (F1a).
- **Untertitel (englisch):** *Melli – Multi-Endpoint LLM Load Interface. Routes your LLM requests to whichever machine is awake.*

**Bezeichner im Code:**

| Was | Name |
| --- | --- |
| Repo, Python-Paket, CLI | `melli` (z. B. `melli scan`, `melli wake pc-3090`) |
| Docker-Images | `melli-control`, `melli-agent` |
| Agent auf den Rechnern | Melli-Agent |
| Tailscale-Tag | `tag:melli` |
| Verbund-Endpunkte | `/api/stinson/…` |
| HTTP-Header im Verbund | `X-Melli-Origin`, `X-Melli-Hops` |

Am 30.11.2026 war `melli` auf PyPI und npm frei. Vor der ersten Veröffentlichung Repo, PyPI-Paket und Domain sichern.

## Architektur

&#91;embedded content: Architektur · LiteLLM als Datenebene, eigene Steuerebene\]

Clients kennen nur LiteLLM. Die Steuerebene findet und prüft die Rechner im Heimnetz und trägt deren Modelle in LiteLLM ein oder aus. Ausgeschaltete Rechner verschwinden so aus dem Routing.

## Funktionale Anforderungen

Muss = MVP, Soll = zweite Ausbaustufe, Kann = später.

### F1 Discovery (Muss)

- **F1.1** Jede 60 s (einstellbar) ein Scan-Durchlauf über das konfigurierte Subnetz. Aktiv geprüft werden darin nur die Hosts, die laut F1a gerade fällig sind. Geprüft wird per TCP-Connect auf bekannte Ports:
  - LM Studio 1234
  - Ollama 11434
  - llama.cpp 8080
  - vLLM 8000
  - weitere Ports per Konfiguration
- **F1.2** Scan-Parameter: Timeout pro Verbindung 300 ms, bis zu 64 parallele Verbindungen. Ein /24-Scan muss unter 10 s fertig sein.
- **F1.3** Bei offenem Port HTTP-Fingerprint, um den Servertyp zu bestimmen (Tabelle im Abschnitt API-Schicht), und Modellliste abrufen.
- **F1.4** Geräte über die MAC-Adresse aus der ARP-Tabelle wiedererkennen, nicht über die IP, weil DHCP die IP ändern kann. Hostname per Reverse-DNS oder mDNS ergänzen.
- **F1.5** Bereits bekannte Pool-Geräte zusätzlich alle 10 s per Health-Check prüfen, damit ein ausgeschalteter Rechner schnell als offline gilt.

### F1a Smartes Scannen (Muss)

Das Tool soll nicht jede Minute jede Glühbirne, jeden Fernseher und jede Steckdose auf vLLM prüfen. Es prüft gezielt dort, wo sich etwas geändert hat, und selten dort, wo nie ein Server war.

- **F1.6 Passiv zuerst:** Welche Hosts gerade im Netz sind, liest das Tool aus der ARP- bzw. Neighbor-Tabelle des Pool-Hosts. Das erzeugt keinen Netzverkehr. Nur wenn die Tabelle lückenhaft ist, gibt es eine schlanke ARP-Abfrage je Adresse, keinen Port-Scan.
- **F1.7 Ereignis löst Prüfung aus:** Taucht ein Host neu auf oder kommt er nach Abwesenheit zurück, etwa weil der 3090-PC eingeschaltet wurde, wird er sofort auf alle Inferenz-Ports geprüft. Das ist der Hauptweg, auf dem neue Server gefunden werden.
- **F1.8 Geräteklasse über die MAC:** Der Hersteller wird über den MAC-Präfix (OUI) aus einer lokal gespeicherten IEEE-Liste bestimmt. Daraus folgt eine Klasse:
  - **Rechner:** z. B. Intel, Realtek, Apple, ASUS, MSI, Gigabyte, Raspberry Pi
  - **IoT:** z. B. Espressif, Tuya, Shelly, Signify (Hue), Sonos, AVM, Drucker, Fernseher
  - **Mobil/zufällig:** lokal verwaltete, zufällige MAC-Adressen von Handys
  - **Unbekannt**
- **F1.9 Prüfintervalle je Klasse**, für Hosts, die online sind, aber noch nie einen Inferenz-Port offen hatten:

| Klasse | Erste Prüfung | Danach (Backoff) | Höchstens alle |
| --- | --- | --- | --- |
| Rechner | sofort beim Auftauchen | 1 → 2 → 5 min | 5 min |
| Unbekannt | sofort beim Auftauchen | 5 → 15 → 60 min | 60 min |
| IoT | einmal beim ersten Auftauchen | danach nur bei Wiederauftauchen | 24 h |
| Mobil/zufällig | beim Auftauchen, nur Ollama-Port und konfigurierte Ports | nur bei Wiederauftauchen | – |

- **F1.10 Bekannte Inferenz-Hosts:** Hatte ein Host schon einmal einen Inferenz-Server, gilt:
  - **online:** Health-Check alle 10 s (F1.5)
  - **offline:** nur ARP-Präsenz beobachten, keine Port-Prüfungen
  - **wieder da:** sofort Prüfung nach F1.7
- **F1.11 Manuelle Steuerung:** Je Host einstellbar: „immer prüfen“, „nie prüfen“ oder Klasse überschreiben. Dazu kommt ein Knopf „Jetzt prüfen“ je Host und für das ganze Netz. Schnellaktionen, die einen Server starten (F7.2), lösen danach automatisch eine Prüfung dieses Hosts aus.
- **F1.12 Begrenzung:** Höchstens 20 Port-Prüfungen pro Durchlauf. Rechner haben dabei Vorrang. Was nicht drankommt, wird im nächsten Durchlauf geprüft.

* **F1.13 Handys als Inferenz-Geräte:** Auch Handys können kleine Modelle bereitstellen, etwa Ollama in Termux unter Android oder Apps mit OpenAI-kompatiblem Server. Damit das Netz und der Akku geschont werden, gilt:
  - Geprüft wird nur beim Auftauchen und nur auf den Ollama-Port sowie selbst konfigurierte Ports.
  - Aufgenommene Handys bekommen einen Health-Check alle 60 s statt alle 10 s.
  - Sie haben standardmäßig die niedrigste Routing-Priorität und werden nie per Wake-on-LAN geweckt.
  - Zufällige MAC-Adressen ändern sich. Wiedererkannt wird das Handy deshalb über Hostname oder Tailscale-Namen. Tipp in der UI: für das Heim-WLAN die feste Geräte-MAC einstellen.
  - Hinweis in der UI, falls Ollama nur auf `127.0.0.1` lauscht: Unter Termux muss `OLLAMA_HOST=0.0.0.0` gesetzt sein, sonst ist der Server von außen nicht erreichbar.
  - Die automatische Einrichtung (F14) gilt nicht für Handys. Stattdessen zeigt die UI eine kurze Anleitung.

Ergebnis: Im Normalbetrieb wird alle 60 s nur die ARP-Tabelle gelesen. Die smarte Glühbirne wird einmal geprüft und danach höchstens noch, wenn sie neu startet.

### F2 Pool-Verwaltung mit Vorschlägen (Muss)

- **F2.1** Neu gefundene Server erscheinen als Vorschlag: „LM Studio auf pc-3090 (192.168.1.42) gefunden, 3 Modelle. In den Pool aufnehmen?“
- **F2.2** Aktionen am Vorschlag: Aufnehmen, Diesmal ignorieren, Immer ignorieren.
- **F2.3** Pro Gerät einstellbar:
  - Anzeigename
  - Priorität (z. B. 3090 vor Laptop)
  - aktiv oder pausiert
  - MAC für Wake-on-LAN
  - SSH-Zugang
- **F2.4** Optionaler Modus „Auto-Aufnahme“ für vertrauenswürdige Netze, standardmäßig aus.

### F3 Status und Modellübersicht (Muss)

- **F3.1** Status je Gerät: online, offline, gestört (Port offen, aber Fehler), mit Zeitpunkt des letzten Kontakts.
- **F3.2** Modelle je Gerät unterscheiden: geladen bzw. sofort bereit, oder verfügbar, aber nicht geladen. LM Studio und Ollama laden Modelle bei Bedarf nach.
- **F3.3** Gesamtliste aller Modelle im Pool mit Angabe, auf welchen Geräten sie gerade verfügbar sind.

### F4 Routing (Muss)

- **F4.1** Eine Anfrage an Modell X geht an ein Online-Gerät mit X. Reihenfolge der Auswahl:
  1. bereits geladen vor nur verfügbar
  2. höhere Priorität zuerst
  3. bei Gleichstand das Gerät mit weniger laufenden Anfragen
- **F4.2** Aliase: Ein Name wie `coder` verweist auf eine geordnete Liste echter Modelle auf verschiedenen Geräten. Beispiel: Qwen 27B auf der 3090, sonst ein kleineres Modell auf dem Mac.
- **F4.3** Bricht ein Gerät während einer Anfrage weg, wird einmal auf dem nächsten Kandidaten wiederholt. Ausnahme: bereits gestreamte Antworten werden nicht wiederholt.
- **F4.4** Ist kein Kandidat online, kommt HTTP 503 mit verständlicher Meldung: „Modell X liegt nur auf pc-3090, und der ist aus.“
- **F4.5** Ändert sich der Pool, wird der Routing-Proxy innerhalb von 15 s angepasst, ohne Neustart.

### F4a Routing-Entscheidung im Detail (Muss für Stufe 1–3, Soll für den Rest)

Die Entscheidung trifft ein **Scheduler** in der Steuerebene. LiteLLM fragt ihn über eine eigene Routing-Strategie (Plugin) je Anfrage, welches Deployment es nehmen soll. Ist der Scheduler nicht erreichbar, fällt LiteLLM auf seine eigene Lastverteilung zurück. F4.1 ist die einfache Standardstrategie „Schnell“.

**Ablauf je Anfrage:**

1. **Bedarf bestimmen:** Prompt-Token zählen (Tokenizer über LiteLLM) plus `max_tokens` ergibt den benötigten Kontext. Ob Bilder oder Tools im Spiel sind, wird erkannt.
2. **Filtern (harte Regeln):** Ein Gerät fällt raus, wenn
   - es offline, belegt, im Akku-Zustand oder auf „Nicht stören“ ist (F15),
   - das Modell dort weder geladen noch ladbar ist,
   - der freie Speicher für Laden oder Kontext nicht reicht (F11),
   - der Client-Schlüssel „nur lokal“ verlangt und das Ziel extern wäre (F9).
3. **Bewerten (weiche Regeln):** Jeder verbleibende Kandidat bekommt eine geschätzte **Zeit bis zur fertigen Antwort**: Wartezeit in der Warteschlange + Ladezeit (falls nötig) + Aufweckzeit (falls nötig) + Antwortlänge ÷ gemessene Token pro Sekunde. Dazu kommen Strafpunkte für Energie, Tailscale-Weg und externe Kosten, je nach Strategie gewichtet.
4. **Ausführen:** Den besten Kandidaten nehmen und, falls nötig, vorher laden, Kontext vergrößern oder wecken.
5. **Fallback:** Scheitert das, den nächstbesten Kandidaten nehmen. Am Ende greift die Regel für externe Anbieter (F9) oder es kommt 503.

Jede Entscheidung wird mit Begründung protokolliert und in der UI angezeigt, z. B. „pc-3090: Modell geladen, 0 s Wartezeit, geschätzt 8 s“.

**Strategien**, wählbar global oder je Modell bzw. Alias:

| Strategie | Wählt bevorzugt | Typischer Einsatz |
| --- | --- | --- |
| Schnell (Standard) | kürzeste geschätzte Zeit bis zur Antwort, geladene Modelle | Chat, Coding mit OpenCode |
| Sparsam | bereits laufende Geräte, kleinste passende Modelle, internes Modell auf dem Pool-Host, nie wecken | Hintergrundjobs, nachts |
| Qualität | das größte verfügbare Modell der Alias-Liste, auch wenn dafür geladen oder geweckt werden muss | schwierige Aufgaben |
| Feste Reihenfolge | strikt die Reihenfolge der Alias-Liste | reproduzierbare Tests |
| Lastverteilung | gleichmäßig über gleichwertige Geräte | viele parallele Agenten |

**Geladen oder erst laden (Soll):**

- Die Ladezeit je Gerät und Modell wird beim ersten Laden gemessen und gespeichert. Vorher wird sie aus Modellgröße und Lesegeschwindigkeit der SSD geschätzt.
- Ein geladenes Modell mit Warteschlange schlägt ein Gerät, das erst laden muss, solange die Wartezeit kürzer ist als die Ladezeit.
- **Vorladen:** Wird ein Gerät frei oder online, lädt es die meistgenutzten Modelle der letzten 7 Tage, soweit der Speicher reicht.
- **Entladen:** Wird Speicher gebraucht, fliegt das am längsten ungenutzte Modell zuerst raus. Nach X Minuten ohne Anfrage werden Modelle optional entladen.

**Automatische Kontextvergrößerung (Soll):** Modelle laufen mit einer beim Laden festgelegten Kontextlänge. Passt eine Anfrage nicht hinein, gilt diese Reihenfolge:

1. Eine andere Instanz desselben Modells mit genügend Kontext nehmen.
2. Das Modell auf einem Gerät mit genug freiem Speicher mit größerem Kontext neu laden. Ollama: `num_ctx` setzen. LM Studio: Laden mit `--context-length`. Der Scheduler rechnet den zusätzlichen Speicher für den KV-Cache vorher aus.
3. Optional mit quantisiertem KV-Cache laden, falls der Speicher sonst nicht reicht.
4. Externer Anbieter, falls erlaubt (F9), sonst eine klare Fehlermeldung mit benötigtem und verfügbarem Kontext.

Nach X Minuten ohne große Anfragen wird wieder mit dem Standard-Kontext geladen, um Speicher freizugeben.

**Entscheidungsmodell für den Alias `auto` (Kann):** Ein sehr kleines Modell, z. B. 0,8 Mrd. Parameter, entscheidet nur, welches Modell eine Anfrage bekommt. Es ist ein ganz normales Modell im Pool. Es kann in LM Studio oder Ollama auf jedem Gerät laufen, also auch auf dem Mini-PC selbst. In den Einstellungen wird es als „Entscheidungsmodell“ markiert.

- **Eingabe kurz halten:** Das Modell bekommt nicht die ganze Anfrage, sondern die ersten ca. 500 Token der letzten Nutzernachricht. Dazu kommen Eckdaten (Länge, Code, Tools, Bilder) und die Liste der gerade verfügbaren Modelle, je mit einer Zeile Beschreibung aus den Einstellungen.
- **Antwort erzwingen:** Strukturierte Ausgabe per JSON-Schema (`response_format`) mit einem Feld `model` als Auswahlliste der verfügbaren Modelle. Ein kleines Modell kann so keine Modellnamen erfinden. Ziel: unter 300 ms auf einer GPU.
- **Einfache Regeln zuerst:** Eindeutige Fälle wie „Bild dabei“ oder „über 30.000 Token“ entscheiden Regeln ohne Modell.
- **Gerät aus:** Ist das Gerät mit dem Entscheidungsmodell aus oder belegt, gelten nur die Regeln plus die Strategie des Alias. Deshalb wird der Mini-PC oder ein anderes Dauerläufer-Gerät als Standort empfohlen.
- **Gleiche Unterhaltung, gleiches Modell:** Die Entscheidung gilt für die ganze Unterhaltung (Sitzung bzw. Hash des Gesprächsanfangs). Ein Modellwechsel mitten im Gespräch verliert den Prompt-Cache und wirkt sprunghaft. Ein Wechsel erfolgt nur, wenn das gewählte Modell nicht mehr erreichbar ist.
- **Ersatz bei Ausfall:** Sind alle großen Rechner aus, kann das Entscheidungsmodell bzw. ein kleines Modell auf dem Mini-PC kurze, einfache Anfragen selbst beantworten (Strategie „Sparsam“).
- **Prüfen, ob es gut entscheidet:** Ein Testsatz von 50–100 Beispielanfragen mit gewünschtem Modell liegt im Repo. Die UI zeigt die Trefferquote. Liegt sie unter 80 %, gibt es zwei Alternativen: ein Embedding-Modell mit einem einfachen Klassifikator (schneller und stabiler) oder ein kleines Feintuning auf eigenen Beispielen.
- **Lernen aus der Nutzung (später):** Wird eine Antwort abgebrochen und mit einem größeren Modell wiederholt, landet die Anfrage als Beispiel im Testsatz.
- **`auto` darf Modelle laden (Einstellung, Standard an):** Sind alle geladenen Modelle für eine eingestufte Aufgabe zu klein, darf `auto` ein installiertes, aber nicht geladenes Modell wählen. Bedingungen: Die Aufgabe wurde eingestuft (Klassifikator oder Entscheidungsmodell, nie bei „unbekannt“), der Rechner ist „frei“ oder im Pool-Modus, auf ihm läuft gerade keine Anfrage, und der freie Speicher reicht (F11.3). Laden kostet im Vergleich mehr als ein Modell eine Größenklasse zu groß und weniger als eins eine Klasse zu klein. Ein geladenes Modell, das passt oder etwas größer ist, gewinnt also immer. Die Begründung sagt „wird geladen auf …“, und die eingestellte maximale Wartezeit verlängert sich für diese Anfrage um 180 s.

### F5 Wake-on-LAN (Soll)

- **F5.1** Button „Aufwecken“ je Gerät.
- **F5.2** Optional pro Gerät „Auto-Wake“: Bei einer Anfrage für ein Modell, das nur auf einem schlafenden Gerät liegt, wird es geweckt. Bis zu 120 s wird auf den Server gewartet, dann weitergeleitet, sonst kommt 503.
- **F5.3** Auto-Schlaf nur für ausgewählte Geräte, je Gerät einschaltbar (Standard aus): Ruhezustand oder Ausschalten per SSH-Befehl nach X Minuten ohne Anfrage. Offene SSH- oder tmux-Sitzungen verhindern den Schlaf.

### F6 Web-Oberfläche (Muss)

- **F6.1** Dashboard mit Gerätekarten: Status, Servertyp, Modelle, Anfragen pro Minute, Buttons.
- **F6.2** Seite „Vorschläge“ (F2), Seite „Modelle“ (F3.3), Seite „Einstellungen“ (Subnetz, Ports, Intervalle, Aliase).
- **F6.3** Live-Aktualisierung ohne Neuladen (WebSocket oder Server-Sent Events).
- **F6.4** Anzeige der Endpunkt-URL und eines API-Schlüssels zum Kopieren für OpenCode und andere Clients.

### F7 SSH und Fernstart (Soll)

- **F7.1** Web-Terminal je Gerät mit xterm.js über WebSocket zum SSH-Server des Geräts. Nur Schlüssel-Login, keine Passwörter speichern.
- **F7.2** Schnellaktionen je Gerät als konfigurierbare Befehle, zum Beispiel:
  - **OpenCode starten:** OpenCode in einer tmux-Sitzung, mit dem Pool-Endpunkt als Ziel. Die Sitzung läuft weiter, wenn der Browser zugeht.
  - **LM Studio:** Server starten (`lms server start`) oder Modell laden (`lms load <modell>`).
  - **Ollama:** Dienst starten.
- **F7.3** Laufende tmux-Sitzungen je Gerät auflisten und wieder anhängen.

### F8 Protokoll und Statistik (Kann)

- **F8.1** Anfragen je Gerät und Modell, Latenz, Token. Diese Daten liefert LiteLLM.
- **F8.2** Verlauf von online und offline je Gerät der letzten 7 Tage.

### F9 Weiterleitung an externe Anbieter (Soll)

- **F9.1** Externe Anbieter werden in LiteLLM als zusätzliche Deployments eingetragen, z. B. OpenAI, Anthropic, Mistral, OpenRouter oder jeder OpenAI-kompatible Dienst. Ihre API-Schlüssel liegen nur in LiteLLM bzw. als Secret und erscheinen nie im Klartext in der UI.
- **F9.2** Je Modell oder Alias gilt eine von drei Regeln:
  - **Nur lokal** (Standard)
  - **Lokal, sonst extern:** wenn kein lokales Gerät online ist, bei Zeitüberschreitung oder Überlast
  - **Immer extern**
- **F9.3** Reihenfolge bei „Lokal, sonst extern“: erst lokale Geräte, dann optional Wake-on-LAN mit einstellbarer Wartezeit (z. B. 60 s), erst danach der externe Anbieter.
- **F9.4** Monatsbudget je Anbieter, abgebildet über LiteLLM-Budgets. Ist es erreicht, wird nur noch lokal geroutet.
- **F9.5** Jede Antwort ist als lokal oder extern gekennzeichnet, im Protokoll der UI und per Antwort-Header. Die UI zeigt die externen Kosten pro Monat.
- **F9.7** `auto` darf auf einen externen Anbieter ausweichen (Einstellung, Standard aus): nur wenn im Pool gar kein Modell verfügbar ist, und als letzter Ersatz in der Fallback-Liste. Nie für Schlüssel „nur lokal“, Kinder-Zugänge (F18), Stinson-Partner oder weitergeleitete Anfragen; der Hook sagt Melli das bei jeder Entscheidung. Kostenlose Modelle von OpenRouter (`:free`) lassen sich wie jeder andere Anbieter eintragen. Melli tut das bewusst nicht automatisch, weil solche Anbieter Anfragen oft speichern oder zum Training nutzen.
- **F9.6** API-Schlüssel für Clients lassen sich als „nur lokal“ markieren. Anfragen mit so einem Schlüssel verlassen nie das Heimnetz, egal welche Regel für das Modell gilt. Gedacht ist das für sensible Daten.

Umsetzung über LiteLLM-Bordmittel: Fallback-Ketten je Modellgruppe, Budgets und Schlüssel-Berechtigungen. Die genauen Konfigurationsfelder vor der Umsetzung in der LiteLLM-Doku prüfen.

### F10 Tailscale-Erkennung (Soll)

- **F10.1** Ist Tailscale auf dem Pool-Host installiert, liest die Steuerebene alle 60 s `tailscale status --json`. Das ist eine lokale Abfrage, kein Scan. Ergebnis je Gerät: Hostname, MagicDNS-Name, 100.x-Adresse, Betriebssystem und Online-Status.
- **F10.2** Online-Geräte im Tailnet werden wie neu aufgetauchte Hosts (F1.7) über ihre Tailscale-Adresse auf Inferenz-Ports geprüft, Offline-Geräte nicht.
- **F10.3** Ist ein Gerät über LAN und Tailscale erreichbar, wird es zu einem Eintrag zusammengeführt (über Hostname, wo möglich MAC). Das Routing bevorzugt das LAN, Tailscale ist der zweite Weg.
- **F10.4** Handys und Tablets (iOS, Android laut Tailscale) werden wie die Klasse Mobil behandelt (F1.13): beim Online-Gehen einmal geprüft, danach nur bei Wiederauftauchen. Optional lassen sich nur Geräte mit einem bestimmten Tailscale-Tag prüfen, z. B. `tag:inference`.
- **F10.5** Für Geräte außer Haus gelten längere Timeouts. Die UI kennzeichnet sie mit „über Tailscale“.

### F11 GPU-Auslastung und Routing nach freiem Speicher (Soll)

- **F11.1** Alle 15 s GPU-Daten je Online-Gerät abfragen, per SSH oder optional über einen kleinen Agenten auf dem Gerät:
  - **NVIDIA:** `nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu --format=csv`
  - **AMD:** `rocm-smi`
  - **macOS:** Speicherbelegung des Unified Memory
- **F11.2** Die Gerätekarte zeigt Speicher belegt/gesamt, GPU-Last und Temperatur.
- **F11.3** Muss ein Modell erst geladen werden, kommen nur Geräte mit genug freiem Speicher infrage: Modellgröße plus Puffer für den Kontext. Bei Gleichstand gewinnt das Gerät mit mehr freiem Speicher und weniger Last.
- **F11.4** Sehr lange Anfragen gehen an das Gerät mit dem größten konfigurierten Kontext für dieses Modell. Die Schwelle (geschätzte Tokens) ist einstellbar.
- **F11.5** Auto-Benchmark: Beim Aufnehmen eines Modells wird einmal mit einem festen Prompt die Geschwindigkeit in Token pro Sekunde gemessen. Das Ergebnis dient als Routing-Gewicht, neu messen per Knopf.

Umsetzung als eigene Routing-Strategie in LiteLLM, die die aktuellen Werte von der Steuerebene liest. Die Schnittstelle dafür in der LiteLLM-Doku prüfen.

### F12 Home Assistant und Strom (Soll)

- **F12.1** Anbindung per MQTT mit Home-Assistant-Discovery, die Entitäten erscheinen also automatisch. Je Gerät:
  - **Sensoren:** Status, geladene Modelle, Speicherbelegung, Anfragen pro Minute
  - **Schalter:** Aufwecken, Schlafen
- **F12.2** Je Gerät optional eine smarte Steckdose zuordnen. Leistung (W) und Energie (kWh) erscheinen im Dashboard, dazu grob die Energie pro 1.000 Token.
- **F12.3** Einschalten über die Steckdose als Alternative zu Wake-on-LAN. Das geht nur bei Geräten, die nach Stromzufuhr selbst starten (BIOS-Einstellung „Power on after AC loss“). Ausschalten nie hart: erst per SSH sauber herunterfahren, auf Stromaufnahme unter Schwelle warten, dann Steckdose aus.
- **F12.4** Zugriff auf Home Assistant per Long-Lived Access Token, gespeichert wie die anderen Secrets.

### F13 Benachrichtigungen (Soll)

- **F13.1** Kanäle als Module: Die Zustellung übernimmt die Bibliothek Apprise als Abhängigkeit. Sie spricht über 100 Dienste mit einer einheitlichen URL-Schreibweise an, darunter ntfy, Telegram, Gotify, Pushover, Discord, Slack, Matrix, Signal (über signal-cli), E-Mail und Home-Assistant-Benachrichtigungen. In der UI wird ein Kanal als Modul hinzugefügt: Dienst wählen, Zugangsdaten eintragen, „Testnachricht senden“. Je Ereignis lässt sich festlegen, welche Kanäle es bekommen. Eigene Kanäle kommen als Plugin mit einer Methode \`send(event)\` dazu, z. B. ein Webhook an ein eigenes System.
- **F13.2** Ereignisse, einzeln an- und abschaltbar:
  - neuer Vorschlag
  - Gerät unerwartet offline, vor allem während laufender Anfragen
  - Server gestört
  - externes Budget zu 80 % bzw. 100 % verbraucht
  - GPU-Temperatur über Schwelle
  - Gerät automatisch schlafen gelegt
- **F13.3** Gleiche Meldung höchstens alle 15 min. Ruhezeiten sind einstellbar.
- **F13.4** Meldungen enthalten nie Inhalte von Anfragen oder Antworten.

### F14 Automatische Einrichtung per SSH (Soll)

Ist ein SSH-Zugang hinterlegt, richtet das Tool den Rechner auf Knopfdruck so ein, dass er sofort im Pool mitarbeitet. Gebaut wird das mit **Ansible** als Abhängigkeit, nicht mit eigenen Shell-Skripten. Ansible erkennt Betriebssystem und Hardware, führt jeden Schritt nur aus, wenn er noch fehlt (idempotent), und unterstützt Linux, macOS und Windows.

- **F14.1 Inventur zuerst:** Bevor etwas installiert wird, liest das Tool Betriebssystem, CPU, GPU, Treiberstand, freien Speicherplatz und bereits installierte Software aus und zeigt das in der UI.
- **F14.2 Profil wählen:** Je Gerät ein Einrichtungsprofil mit ankreuzbaren Bausteinen:
  - Inferenz-Server: Ollama oder LM Studio (headless mit `lms`), so eingestellt, dass er im LAN lauscht
  - tmux und OpenCode, vorkonfiguriert auf den Pool-Endpunkt
  - Tailscale mit einem einmaligen Auth-Key und Tag `tag:inference`
  - Wake-on-LAN aktivieren: Linux per `ethtool` plus systemd-Dienst, macOS per `pmset womp 1`, Windows über die Netzwerkkarten-Einstellung
  - Firewall: Inferenz-Port nur für den Pool-Host freigeben
  - Rechte für Auto-Schlaf: ein eng begrenzter sudo-Eintrag nur für den Schlaf-Befehl
  - optional: GPU-Agent für F11, Prometheus-Node-Exporter
- **F14.3 Vorschau vor Änderung:** Erst ein Probelauf (`--check --diff`). Die UI zeigt, was sich ändern würde, erst nach Bestätigung wird es ausgeführt.
- **F14.4 Fortschritt live:** Die Ausgabe läuft live in der UI mit. Am Ende folgt eine Zusammenfassung mit OK, geändert oder fehlgeschlagen je Schritt und automatisch eine Prüfung nach F1.7.
- **F14.5 Rechte:** Braucht ein Schritt Administratorrechte, wird das sudo-Passwort einmalig im Browser abgefragt und nie gespeichert.
- **F14.6 Wieder entfernen:** Ein zweites Playbook nimmt alle Änderungen zurück. Davon ausgenommen sind heruntergeladene Modelle, die nur auf Nachfrage gelöscht werden.
- **F14.7 Nicht automatisch:** GPU-Treiber, CUDA und Betriebssystem-Updates werden nur geprüft und gemeldet, nicht installiert. Ein fehlgeschlagenes Treiber-Update kann den Rechner unbrauchbar machen.
- **F14.8 Modelle vorladen:** Optional eine Modellliste je Profil, die nach der Einrichtung heruntergeladen wird (`ollama pull`, `lms get`).

### F15 Erkennen, ob jemand den Rechner gerade nutzt (Soll)

Wird ein Rechner gerade benutzt, gilt er als **belegt**. Das ist der Fall beim Zocken, Film schauen, Musik hören oder Arbeiten in Ableton, Blender oder Cinema 4D. Ein belegter Rechner bekommt keine neuen Inferenz-Anfragen, wird nicht schlafen gelegt und nicht ausgeschaltet. Erkannt wird das von einem kleinen Agenten in der Benutzersitzung. Über SSH allein sieht man unter Windows nicht, was auf dem Bildschirm läuft.

- **F15.1 Signale**, jedes einzeln abschaltbar:
  - **Programme:** Abgleich mit einer Liste laufender Prozesse. Voreingestellt sind Steam- und Epic-Spiele, Ableton Live, Blender, Cinema 4D, DaVinci Resolve, VLC und Spotify, erweiterbar in der UI.
  - **Vollbild:** Ein Spiel oder Video läuft im Vollbild (Windows meldet das z. B. über den Benachrichtigungsstatus „D3D-Vollbild“).
  - **Medienwiedergabe:** Programme, die den Ruhezustand verhindern, weil Video oder Audio läuft. Windows: `powercfg /requests`, macOS: `pmset -g assertions`, Linux: aktive Audio-Streams. Damit wird auch ein Film im Browser erkannt.
  - **Fremde GPU-Nutzung:** Ein Prozess, der nicht der Inferenz-Server ist, nutzt die GPU über einer Schwelle (`nvidia-smi` Prozessliste).
  - **Aktivität:** letzte Maus- oder Tastatureingabe vor weniger als X Minuten. Standard 10 min, einstellbar.
- **F15.2 Folgen von „belegt“:**
  - Keine neuen Anfragen. Das Gerät wird innerhalb von 5 s aus dem Routing genommen, wie bei offline.
  - Laufende Anfragen werden zu Ende geführt. Einstellbar ist alternativ: sofort abbrechen und auf ein anderes Gerät umleiten.
  - Kein Auto-Schlaf und kein Ausschalten, auch nicht über Home Assistant.
  - Optional pro Gerät: Modelle entladen, sobald ein Spiel oder ein 3D-Programm startet (`lms unload`, `ollama stop`). Dann haben Spiel und Rendering den vollen Grafikspeicher.
- **F15.3 Ausnahmen pro Gerät:** z. B. „bei Musik trotzdem Inferenz erlauben“ oder „nur Spiele und 3D zählen“.
- **F15.4 Wieder frei** erst nach 5 min ohne Signal (einstellbar), damit eine kurze Pause im Spiel nicht sofort Last auf die GPU bringt.
- **F15.5 Manuell:** Ein Tray-Icon des Agenten mit „Nicht stören“ (Rechner gesperrt für den Pool) und „Pool-Modus“ (Rechner ausdrücklich freigegeben). Beides lässt sich auch in der Web-UI setzen.
- **F15.6 Datenschutz:** Der Agent meldet nur den Zustand und die auslösende Regel, z. B. „belegt: Spiel“. Keine Fenstertitel, keine Prozesslisten, keine Verläufe über 24 h hinaus.
- **F15.7 Ohne Agent:** Ist kein Agent installiert, gibt es nur die Signale per SSH (Prozesse, GPU-Nutzung). Die UI weist darauf hin, dass Vollbild und Medienwiedergabe dann fehlen.

* **F15.8 Akku bei Laptops und Handys:** Akkustand und Netzteil-Status kommen vom Agenten bzw. bei Android aus Termux (`termux-battery-status`). Daraus ergibt sich ein eigener Zustand **Akku**, der wie „belegt“ wirkt, also keine neuen Anfragen und kein Wecken. Voreinstellung je Gerät, änderbar:
  - **Am Strom:** normal im Pool.
  - **Akkubetrieb ab 50 %:** im Pool, aber mit niedrigster Priorität. Alternativ einstellbar: im Akkubetrieb nie.
  - **Akkubetrieb unter 50 %:** raus aus dem Pool.
  - **Unter 15 %:** auch laufende Anfragen werden abgebrochen und auf ein anderes Gerät umgeleitet.
  - **Energiesparmodus aktiv:** raus aus dem Pool, auch über 50 %.
  - **Wieder frei:** erst ab 10 Prozentpunkte über der Schwelle oder sobald das Netzteil steckt, damit das Gerät nicht hin- und herspringt.
* **F15.9 Temperatur:** Meldet ein Laptop oder Handy thermische Drosselung, wird es ebenfalls vorübergehend aus dem Pool genommen.

Der Agent ist derselbe wie für die GPU-Werte (F11). Er wird bei der Einrichtung (F14) mitinstalliert und meldet Zustandsänderungen sofort an die Steuerebene, statt abgefragt zu werden.

### F16 Stinson: Verbund mehrerer Melli-Instanzen über Tailscale (Kann)

Mehrere Instanzen des Tools, etwa zu Hause, im Büro oder bei Freunden, können sich über Tailscale zu einem Verbund zusammenschließen. Jede Instanz bleibt eigenständig und entscheidet selbst, was sie teilt.

- **F16.1 Finden:** Instanzen im selben Tailnet erkennen sich über den Tailscale-Tag `tag:melli` und einen festen Endpunkt `/api/stinson/hello` (F10). Gescannt wird nichts.
- **F16.2 Koppeln:** Zwei Instanzen werden nur nach Bestätigung auf beiden Seiten gekoppelt. Beide UIs zeigen denselben 6-stelligen Code, danach tauschen sie Schlüssel aus. Die Kopplung lässt sich jederzeit lösen.
- **F16.3 Freigaben je Partner:**
  - welche Modelle geteilt werden
  - Kontingente (Anfragen pro Minute, Token pro Tag)
  - Zeitfenster, z. B. nur nachts
  - eigene Anfragen haben immer Vorrang: Partner-Anfragen kommen in eine niedrigere Warteschlange und werden bei Bedarf zurückgestellt
- **F16.4 Im Routing:** Eine gekoppelte Instanz erscheint lokal wie ein weiteres Gerät, nämlich ihr LiteLLM-Endpunkt mit den freigegebenen Modellen. Sie meldet nur ihre freie Kapazität je Modell, keine Gerätedetails. Der Scheduler (F4a) rechnet die Netzlatenz als Aufschlag ein und nutzt Partner standardmäßig erst nach den eigenen Geräten.
- **F16.5 Datenschutz:**
  - Anfragen mit einem „nur lokal“-Schlüssel (F9.6) gehen nie an Partner.
  - Je Partner einstellbar: „eigene Instanz“ (voll vertraut) oder „fremd“ (nur Modelle, die für fremde Daten freigegeben sind).
  - Partner protokollieren nur Metadaten, nie Inhalte.
- **F16.6 Keine Schleifen:** Jede weitergeleitete Anfrage trägt die Header X-Melli-Origin und X-Melli-Hops mit Ursprung und Sprungzähler. Eine Anfrage wird höchstens einmal an einen Partner weitergegeben, nie weiter.
- **F16.7 Anzeige:** Partner erscheinen in der Live-Karte als eigene „Inseln“ am Rand. Ihre Anfragen fliegen als Lichtpunkt hinüber.
- **F16.8 Zweckgebundene Hardware:** Instanzen auf geförderter, zweckgebundener Hardware, etwa einem Projekt-Server, dürfen nicht mit privaten Instanzen gekoppelt werden. Dafür gibt es den Schalter „Verbund gesperrt“ in den Einstellungen.

### F17 Weitere Dienste im Pool (Kann)

Auf denselben Rechnern laufen oft mehr als Sprachmodelle. Das Tool findet und routet auch diese Dienste, über dieselben Mechanismen: Discovery, Belegt-Erkennung, Wecken, Routing.

| Dienst | Beispiel-Software | Standard-Port | Erkennung | API für Clients |
| --- | --- | --- | --- | --- |
| Embeddings, Reranker | Ollama, LM Studio, Infinity | 11434 / 1234 / 7997 | Modellliste | `/v1/embeddings` über LiteLLM |
| Spracherkennung | faster-whisper-Server (Speaches) | 8000 | `/v1/audio/transcriptions` vorhanden | OpenAI-kompatibel über LiteLLM |
| Sprachausgabe | Kokoro-FastAPI, Piper | 8880 | `/v1/audio/speech` vorhanden | OpenAI-kompatibel über LiteLLM |
| Bildgenerierung | ComfyUI | 8188 | `GET /system_stats` | eigener Job-Endpunkt des Tools mit Warteschlange |
| Batch-Jobs | beliebig | – | – | Job-Warteschlange: große Mengen Anfragen, die nachts oder auf freien Geräten abgearbeitet werden |

Die Ports sind Standardwerte und in der Konfiguration erweiterbar. Batch-Jobs nutzen die Strategie „Sparsam“ und laufen nur auf Geräten, die frei und am Strom sind. Fortschritt und Abbruch sind in der UI sichtbar. Ein Beispiel ist die Auswertung mehrerer Tausend Datensätze über Nacht.

### F19 Websuche mit einem Knopf (Soll)

Unter „Fertige Werkzeuge zum Starten“ startet Melli auf einer Maschine mit Docker und SSH die eigene Suchmaschine SearXNG (Port 9210) mit einer settings.yml, die das JSON-Format einschaltet, einen eigenen Schlüssel setzt und den Bot-Limiter abschaltet. Erst wenn eine echte Suche mit `format=json` antwortet, startet Melli den MCP-Wrapper (`mcp-searxng`, Port 9211, Werkzeuge `searxng_web_search` und `web_url_read`), trägt ihn in der Zugriffsgruppe „melli-alle“ ein und legt in LiteLLM das Suchwerkzeug „searxng“ für `/v1/search` an. Kennt LiteLLM `/search_tools` noch nicht, gibt es nur das MCP-Werkzeug und einen Hinweis. Entfernen löscht beide Container und das Suchwerkzeug. Für Kinder-Zugänge sind beide Werkzeuge vorausgewählt, weil sie nur lesen.

### F18 Zugangsprofile für Familie und kleines Team (Soll)

Nicht jeder Schlüssel darf alles. Melli setzt dafür LiteLLM-Bordmittel zusammen, die ohne Enterprise-Lizenz gehen, und zeigt sie in einem Formular statt in LiteLLMs eigener Oberfläche.

- **F18.1 MCP-Rechte über eine Zugriffsgruppe:** Jeder MCP-Server, den Melli einträgt, hängt in der Zugriffsgruppe „melli-alle“ statt an `allow_all_keys` (solche Server sieht in LiteLLM jeder Schlüssel, auch einer mit eigener Serverliste). Normale Schlüssel bekommen die Gruppe. Bestehende Server und Schlüssel stellt Melli einmal um, erst die Schlüssel, dann die Server. Schlüssel von Stinson-Partnern bekommen keine Werkzeuge. Schlüssel, die jemand direkt in LiteLLM anlegt, sehen erst Werkzeuge, wenn sie die Gruppe bekommen.
- **F18.2 Kinder-Zugang:** eigener Schlüssel mit ausgewählten Servern und Werkzeugen (`object_permission.mcp_servers`, `mcp_tool_permissions`). Vorausgewählt sind Werkzeuge, die nur lesen: nach der MCP-Angabe `readOnlyHint`, sonst nach dem Namen (get, list, search …). Später hinzugefügte Server sieht der Zugang nicht. Ein Kinder-Zugang ist immer „nur lokal“ (F9.6).
- **F18.3 Schutzfilter:** LiteLLM bindet Guardrails an Schlüssel nur mit Lizenz, führt aber in der Anfrage genannte Guardrails frei aus. Der Schlüssel trägt seine Liste in den Metadaten, der Melli-Hook schreibt sie in jede Anfrage. Melli legt auf Knopfdruck „melli-kinderschutz“ an: LiteLLMs eingebauten Wortfilter mit den Kategorien Kinderschutz, Selbstverletzung, Gewalt, Waffen und der deutschen Schimpfwortliste, für die Frage parallel zur Antwort und für die Antwort selbst. Ein Wortfilter versteht keinen Zusammenhang, die meisten Listen sind englisch. Das sagt die UI auch so.
- **F18.4 Kindgerechter Hinweis:** Der Hook stellt eine kurze System-Nachricht vor das Gespräch (altersgerecht antworten, bei Problemen an Eltern oder die Nummer gegen Kummer verweisen). Abschaltbar je Zugang.
- **F18.6 Werkzeuge vorfiltern (je Schlüssel):** Schickt ein Programm sehr viele Werkzeuge mit (Home Assistant rund 70), gehen nur die zur Frage passenden ans Modell, höchstens eine einstellbare Zahl (Standard 12). Melli vergleicht die Frage per Embedding-Modell (dasselbe wie für `auto`) mit Name und Beschreibung jedes Werkzeugs. Werkzeuge, die im Gespräch schon aufgerufen wurden, bleiben immer. Fehlt das Embedding-Modell oder antwortet es nicht, gehen alle Werkzeuge durch. LiteLLMs eigener „MCP semantic tool filter“ wird bewusst nicht benutzt: Er gilt global und filtert alle Werkzeuge einer Anfrage, in v1.83 fallen dabei sogar die eigenen Werkzeuge von OpenCode weg.
- **F18.5 Ändern:** Werkzeuge, Filter und Hinweis eines Kinder-Zugangs lassen sich jederzeit ändern. Budgets gibt es bewusst nicht, alles läuft lokal.

### F20 Skills für alle Agenten (Kann)

Anleitungen und Arbeitsweisen (Ordner mit einer SKILL.md), die alle Agenten im Haushalt oder Team nutzen. LiteLLM führt den Katalog, Melli zeigt ihn unter „Werkzeuge“ und füllt ihn. Claude Code holt ihn über `claude plugin marketplace add <LiteLLM>/claude-code/marketplace.json`. Melli erkennt die LiteLLM-Version: Mit dem neueren Skills Hub (`/skill-hub/skills`) lädt man eine ZIP-Datei hoch (bis 10 MB). Mit v1.83 (`/claude-code/plugins`) trägt man ein Claude-Code-Plugin aus einem Git-Repository ein (org/repo, Git-URL, optional Unterordner). Kennt LiteLLM keins von beiden, sagt Melli das. Melli prüft den Inhalt eines Skills nicht.

### F21 Kontextgröße ehrlich prüfen (Muss)

Gemessen am 11.12.2026: OpenCode schickt `max_tokens` 30 000–32 000. Melli zählte das voll zur Anfrage und lehnte mit 413 ab, obwohl nur ~100 Token fehlten und der Prompt selbst gut passte. Außerdem gingen Hermes-Anfragen mit 12–18 k Token an ein Handy mit 8 000 Token Kontext, weil „Kontext unbekannt“ als „passt“ galt.

- **F21.1** Prompt und Antwortlänge werden getrennt geschätzt. Die Schätzung zählt Nachrichten, System-Text, Werkzeug-Beschreibungen (`tools`) und Werkzeug-Aufrufe (`tool_calls`), plus wenige Token je Nachricht.
- **F21.2** Passt der Prompt, aber nicht Prompt + Antwortlänge, kürzt Melli die Antwortlänge (`max_tokens`, `max_completion_tokens`, `max_output_tokens`) auf den Rest minus Reserve (max(256, 2 %)). Bleibt dabei weniger als eine Mindestlänge (Standard 1 024) übrig, gilt die Anfrage als zu groß.
- **F21.3** Ist die Anfrage zu groß, antwortet Melli im OpenAI-Format mit HTTP 400 und einer Meldung, die „maximum context length“ enthält (`context_length_exceeded`), damit Programme wie OpenCode das Gespräch selbst zusammenfassen.
- **F21.4** Ein Deployment ohne bekannten Kontext gilt nicht als „passt“. Handys (OlliteRT) und andere Server ohne Angabe bekommen einen vorsichtigen Standardwert (8 000), bis der echte Wert bekannt ist. `auto` nutzt dieselbe Rechnung wie der Hook.

### F22 Betrieb in Organisationen (Soll)

Aus Issue #19 (Digiwohl-Gateway). Alles ist allgemein gehalten: eine Organisation liefert nur eine Vorlage-Datei, kein eigener Code in Melli. Englische Schlüsselnamen in Vorlagen und API, damit es zu #4 (Englisch) passt.

- **F22.1 Vorlage beim ersten Start:** Eine Datei (`MELLI_PRESET`, Standard `data/preset.yaml`) legt Aliase, Schlüssel und Einstellungen an. Sie wirkt nur, solange es den Eintrag noch nicht gibt; spätere Änderungen in der Oberfläche bleiben erhalten. Ausnahme: Felder, die die Vorlage als gesperrt markiert (`locked`), stellt Melli bei jedem Start wieder her.
- **F22.2 Alias „immer lokal“:** Ein Alias kann `always_local` tragen. Anfragen an ihn verlassen nie das eigene Netz, egal welcher Schlüssel, Regel, `auto`-Wahl, Fallback oder Stinson-Partner. Die Oberfläche zeigt das Schloss und kann es nicht lösen; nur die Vorlage kann es.
- **F22.3 Aliase für alle Arten:** Embeddings, Spracherkennung (STT) und Sprachausgabe (TTS) lassen sich wie Chat hinter einen Alias legen. Für sie gelten dieselben Regeln (nur lokal, immer lokal).
- **F22.4 Schlüssel aus der Vorlage:** Die Vorlage legt Schlüssel mit Namen und Eigenschaften an (z. B. `lokal` mit `local_only`, `standard`). Der Schlüsselwert kommt aus einer Umgebungsvariable, die die Vorlage nennt, nie aus der Datei selbst. Fehlt die Variable, legt Melli den Schlüssel nicht an und zeigt einen Hinweis in der Oberfläche.
- **F22.5 „Nur lokal“ ohne Lücken (verschärft F9.6):** Gilt für Schlüssel „nur lokal“, Kinder-Zugänge, Partner und Aliase „immer lokal“, nach jedem Zweig im Hook: das gewählte Modell und alle Fallbacks laufen nur über lokale Deployments (`local/…`). Auch STT, TTS und Embeddings. Ist kein lokales Gerät da, kommt ein Fehler, nie ein stiller Wechsel nach draußen.
- **F22.6 Steuerung nicht erreichbar = gesperrt:** Erreicht der Hook die Steuerebene nicht (nach kurzem Wiederholen, ca. 3 s), lehnt er jede Anfrage mit 503 ab, statt LiteLLM frei entscheiden zu lassen. Folge: Während eines Updates von `control` gibt es kurze Ausfälle. Fehler im Hook selbst werden laut protokolliert.
- **F22.7 SSH abschaltbar:** `MELLI_SSH=off` (oder Einstellung, in der Vorlage sperrbar) schaltet alles ab, was per SSH oder Ansible auf andere Rechner geht: Web-Terminal, Schnellaktionen, Einrichtung (F14), Agent-Installation, Modell-Inventar, Ausschalten per SSH, Dienste auf anderen Rechnern starten. Die Routen antworten 403, die Oberfläche blendet die Knöpfe aus (`/api/about` meldet `ssh: false`). Das gilt auch für künftige Einrichtungsknöpfe aus #9, #10 und #15.
- **F22.8 Status für andere Programme:** `GET /api/status`, erreichbar mit einem normalen API-Schlüssel (oder der Anmeldung). Liefert je Alias: verfügbar ja/nein, bediente Modelle, Zahl der Geräte, p50-Latenz und Fehlerquote der letzten Stunde; dazu Geräte online und Melli-Version. Keine Inhalte, keine Adressen. Geräte zählen nach aktuellen Angeboten, nicht nach MAC-Adresse (#16: wechselnde MAC-Adressen bei Handys).
- **F22.9 Was gespeichert wird:** Die Doku sagt klar, was Melli über Anfragen speichert (Metadaten in `calls`, keine Prompts; Prompts nur bei Batch-Jobs in `job_items`) und wo.

**Bezug zu anderen offenen Issues** (gilt als Anforderung für deren spätere Umsetzung):
- **#7/#8 verteilte Inferenz, Stinson:** Aliase „immer lokal“ und Schlüssel „nur lokal“ werden nie Partnern oder einem öffentlichen Schwarm angeboten.
- **#9, #10, #15 Einrichtung per Knopf, Modellspeicher, Windows:** alles, was Befehle auf anderen Rechnern ausführt, prüft F22.7.
- **#11 Gedächtnis-MCP:** nutzt den Embedding-Alias und bleibt lokal; die Schlüssel-Metadaten lassen Platz für Rollen.
- **#14/#16 Handys:** Kontext nach F21.4; Aliase „immer lokal“ dürfen Handys nutzen, aber `auto` hält große Anfragen fern.
- **#4 Englisch:** neue Fehlermeldungen, die Programme lesen, im OpenAI-Format; Text für Menschen bleibt deutsch, bis #4 kommt.

## Gestaltung der Oberfläche

Die Oberfläche ist dunkel, ruhig und technisch, im Stil von OpenCode: fast schwarzer Grund, feine Linien, Monospace für alles Technische und eine einzige Akzentfarbe. Animationen zeigen, was gerade im Pool passiert, nicht nur Dekoration.

### Farben und Schrift

| Rolle | Wert | Verwendung |
| --- | --- | --- |
| Hintergrund | #0B0B0C | Seite |
| Fläche | #121214 / #18181B | Karten, Panels, Hover |
| Linie | #232327 | Rahmen, Trenner, Verbindungslinien der Live-Karte |
| Text | #EDEDEF / #8B8B93 | Inhalt / Nebeninfo |
| Akzent | #8B9DFF | Auswahl, aktive Anfrage, Fokus |
| Status online | #3DDC97 | Gerät bereit |
| Status belegt, Akku | #F5B946 | F15 |
| Status Fehler, offline | #F2555A / Linie gestrichelt | gestört / aus |
| Extern | #B48CFF | Anfragen an externe Anbieter (F9) |

- **Schrift:** Geist oder Inter für Text. Geist Mono oder JetBrains Mono für Modellnamen, IPs, Token-Zahlen, Logs und das Terminal.
- **Maße:** Raster in 4er-Schritten, Ecken 8 px, Rahmen 1 px, keine Schatten und keine Verläufe.
- **Farben:** als CSS-Variablen definiert, damit ein heller Modus später nur ein zweiter Variablensatz ist (Kann).

### Piktogramme

Durchgehend Linien-Piktogramme aus [Lucide](https://lucide.dev) mit 1,5 px Strich. Eigene Symbole, etwa für LM Studio, Ollama oder vLLM, werden im selben Stil gezeichnet. Feste Zuordnung:

- **Geräte:** Server, Laptop, Smartphone
- **Discovery und Routing:** Radar (Discovery), Route (Routing), Cloud (extern), Shield (nur lokal)
- **Belegt-Gründe (F15):** Gamepad2 (Spiel), Film, Music, Box (3D), BatteryLow (Akku)
- **Aktionen:** Moon (Schlaf), Zap (Wake-on-LAN), Terminal, Bell (Meldungen)

### Ansichten

- **Live-Karte (Startseite):** LiteLLM in der Mitte, die Geräte drumherum, verbunden durch dünne Linien.
  - Jede Anfrage ist ein Lichtpunkt, der zum Gerät läuft und als Antwort zurückkommt. Die Farbe zeigt lokal oder extern.
  - Die Linienstärke zeigt die aktuelle Last.
  - Ausgeschaltete Geräte sind grau und gestrichelt. Ein Gerät, das gerade geweckt wird, hat einen pulsierenden Ring.
  - Belegte Geräte zeigen das Piktogramm ihres Grundes.
- **Gerätekarten** unter der Karte mit Status-Punkt, Modellen, Mini-Verlaufskurven für GPU-Last und Speicher, Token pro Sekunde als laufendem Zähler und Schnellaktionen.
- **Gerät im Detail:** Reiter Übersicht, Modelle (laden, entladen, Kontext), Terminal, Einrichtung (F14), Verlauf.
- **Routing-Protokoll:** Live-Liste jeder Entscheidung mit Begründung, filterbar (F4a).
- **Vorschläge, Modelle, Einstellungen** (Netz, Strategien, Aliase, Module, Benachrichtigungen).
- **Terminal:** Vollbild-xterm.js im selben Farbschema. Tabs pro Gerät und tmux-Sitzung.
- **Befehlspalette (Strg/Cmd + K):** jede Aktion per Tastatur, z. B. „pc-3090 wecken“, „OpenCode auf mac starten“, „Modell qwen laden“. Wie bei OpenCode ist alles ohne Maus bedienbar.
- **Mobil:** Die Live-Karte wird zur Liste, das Terminal ist nutzbar, die Palette per Knopf erreichbar.

### Animationen

| Ereignis | Animation | Dauer |
| --- | --- | --- |
| Anfrage läuft | Lichtpunkt entlang der Linie, Antwort-Tokens als kurzes Flimmern am Gerät | solange sie läuft |
| Gerät kommt online | Karte blendet ein, Status-Punkt pulsiert einmal grün | 250 ms |
| Modell wird geladen | Fortschrittsring am Modell-Chip | Ladezeit |
| Wecken | pulsierender Ring, bis das Gerät antwortet | bis zu 120 s |
| Neuer Vorschlag | Radar-Welle vom Pool-Host, Karte gleitet in die Vorschlagsliste | 400 ms |
| Zahlen (Tok/s, Watt) | weiches Hochzählen statt Springen | 300 ms |
| Ansichtswechsel | kurzes Ein- und Ausblenden mit leichtem Versatz | 150–200 ms |

Animiert werden nur `transform` und `opacity`, mit 60 fps. Bei der Systemeinstellung „Bewegung reduzieren“ (`prefers-reduced-motion`) gibt es nur Farbwechsel ohne Bewegung. Live-Daten kommen gebündelt höchstens 4× pro Sekunde, damit die UI auch bei vielen Anfragen ruhig bleibt.

### Bedienbarkeit

- Kontrast mindestens WCAG AA. Status nie nur über Farbe, sondern immer mit Piktogramm oder Wort.
- Vollständig per Tastatur bedienbar, sichtbarer Fokus in Akzentfarbe.
- Gefährliche Aktionen wie Ausschalten, Einrichtung oder Entfernen brauchen eine Bestätigung mit dem Gerätenamen.

## API-Schicht: kompatibel ohne eigene Wartung

Die Client-APIs liefert [LiteLLM](https://docs.litellm.ai/docs/anthropic_unified/) als Abhängigkeit. Unser Code übersetzt keine Formate, sondern meldet LiteLLM nur, welche Server gerade verfügbar sind. Updates von OpenAI- oder Anthropic-Format kommen dann mit einem LiteLLM-Update (`docker pull`).

**Aufteilung:**

- **LiteLLM-Proxy (Datenebene):** nimmt alle Client-Anfragen an. Er bietet eine OpenAI-kompatible API (`/v1/chat/completions`, `/v1/models`, `/v1/embeddings`) und eine Anthropic-kompatible API (`/v1/messages`). LiteLLM ruft damit [alle angebundenen Modelle im Anthropic-Format](https://docs.litellm.ai/docs/anthropic_unified/) auf. Fallbacks, Wiederholungen, temporäres Sperren fehlerhafter Server, Lastverteilung, API-Schlüssel und Nutzungsstatistik bringt LiteLLM ebenfalls mit.
- **Steuerebene (eigener Code):** Discovery, Pool, Status, Wake-on-LAN, Web-UI, SSH. Sie pflegt die Modellliste in LiteLLM über dessen Verwaltungs-API und trägt Server ein und aus, wenn sie online oder offline gehen. Konfiguriert wird das mit `STORE_MODEL_IN_DB=True` und den Endpunkten `/model/new`, `/model/update`, `/model/delete`. Die genauen Endpunkte und Felder vor der Umsetzung in der aktuellen LiteLLM-Doku prüfen.
- **Abbildung:** Ein Modell auf einem Gerät ist ein „Deployment“ in LiteLLM, z. B. `model_name: qwen3.8-27b`, `api_base: http://192.168.1.42:1234/v1`. Mehrere Geräte mit demselben Modell ergeben eine Gruppe, über die LiteLLM verteilt. Prioritäten (F4.1) werden über LiteLLMs Reihenfolge bzw. Gewichtung abgebildet, Aliase (F4.2) über Fallback-Ketten.
- **Auto-Wake (F5.2):** über einen LiteLLM-Hook vor dem Aufruf (Custom Callback). Er fragt die Steuerebene, ob ein Gerät geweckt werden muss, und wartet darauf.

**Externe Anbieter (F9)** sind für LiteLLM nur weitere Deployments. Die Weiterleitung nach außen ist damit ebenfalls Konfiguration, kein eigener Code.

**Clients** wie OpenCode, Claude Code, Open WebUI und eigene Skripte zeigen nur auf `http://<pool-host>:4000`.

### Erkennung der Servertypen (F1.3)

Die Pfade gelten für aktuelle Versionen. Beim Umsetzen gegen die jeweils installierte Version testen.

| Servertyp | Standard-Port | Erkennung | Modelle | Geladen oder nur verfügbar |
| --- | --- | --- | --- | --- |
| LM Studio | 1234 | `GET /v1/models` antwortet; native REST-API unter `/api/v0/models` | `/v1/models` | native REST-API liefert einen Status je Modell |
| Ollama | 11434 | `GET /api/version` liefert `{"version": …}` | `GET /api/tags` | `GET /api/ps` = gerade geladen |
| llama.cpp-Server | 8080 | `GET /health` liefert `{"status":"ok"}`, `GET /props` | `/v1/models` | ein Modell je Prozess, immer geladen |
| vLLM | 8000 | `GET /version` und `GET /health` | `/v1/models` | immer geladen |
| Unbekannt, OpenAI-kompatibel | beliebig, konfiguriert | `GET /v1/models` liefert eine OpenAI-Liste | `/v1/models` | unbekannt, wie geladen behandeln |

Die Erkennung ist als Plugin je Servertyp gebaut, also eine Klasse mit `probe()`, `list_models()` und `health()`. So kommt ein neuer Typ ohne Änderung am Kern dazu.

## Nicht-funktionale Anforderungen

**Sicherheit (Muss):** Die Oberfläche kann SSH-Sitzungen öffnen, also zählt sie wie ein Root-Zugang ins ganze Heimnetz.

- **N1** Web-UI und LiteLLM nur im lokalen Netz erreichbar. Von außen nur über VPN (WireGuard oder Tailscale), nie per Portweiterleitung.
- **N2** Login für die Web-UI mit Passwort-Hash (argon2) und Sitzungs-Cookie. Optional TOTP.
- **N3** SSH nur mit Schlüsseln. Der private Schlüssel liegt verschlüsselt auf dem Pool-Host und ist nie im Browser. Host-Schlüssel der Geräte beim ersten Kontakt bestätigen lassen (Trust on First Use) und danach prüfen.
- **N4** Neu gefundene Server werden nie automatisch genutzt, außer Auto-Aufnahme ist ausdrücklich an (F2.4). Ein fremdes Gerät im WLAN darf keine Anfragen abfangen.
- **N5** LiteLLM nur mit API-Schlüssel (Master-Key in der Steuerebene, je Client ein eigener Schlüssel).
- **N6** Schnellaktionen sind feste, konfigurierte Befehle. Keine Befehle aus Discovery-Daten (Modellnamen, Hostnamen) ungeprüft in Shell-Kommandos einsetzen.

* **N14** Externe Weiterleitung ist standardmäßig aus und wird bewusst pro Modell oder Alias aktiviert. Die UI zeigt deutlich an, welche Modelle Daten nach außen geben können.

- **N15** Die Einrichtung per SSH ist der mächtigste Teil des Tools. Sie läuft nur für Geräte, die bereits im Pool sind, und nur nach Bestätigung je Lauf. Die Playbooks liegen versioniert im Repo, nicht editierbar über die UI. Jeder Lauf wird mit Zeit, Gerät und Änderungen protokolliert.

**Betrieb (Muss):**

- **N7** Lieferung als `docker compose` mit drei Diensten: Steuerebene, LiteLLM, Postgres oder SQLite. Der Discovery-Dienst braucht `network_mode: host` für ARP und Wake-on-LAN-Broadcasts.
- **N8** Läuft auf einem Mini-PC mit unter 500 MB RAM für die Steuerebene.
- **N9** Konfiguration in einer YAML-Datei plus Änderungen über die UI. Nach einem Neustart ist alles wiederhergestellt.
- **N10** Strukturierte Logs (JSON) und ein Healthcheck-Endpunkt für die Steuerebene selbst.

**Leistung (Soll):**

- **N11** Statuswechsel online/offline spätestens 15 s nach dem Ereignis in UI und Routing.
- **N12** Der Routing-Weg über LiteLLM fügt höchstens 20 ms Latenz pro Anfrage hinzu.
- **N13** Der Scan erzeugt kaum Netzlast: nur TCP-Connect auf wenige Ports, kein ICMP-Flood und kein Voll-Portscan.

## Datenmodell und interne REST-API

Die Steuerebene speichert fünf Objekte. Ihre REST-API bedient nur die eigene Web-UI. Clients sprechen ausschließlich mit LiteLLM.

| Objekt | Wichtigste Felder |
| --- | --- |
| Device | id, mac, hostname, display\_name, last\_ip, priority, state (proposed / active / paused / ignored), wol\_enabled, auto\_wake, ssh\_user, ssh\_port, last\_seen, device\_class (rechner / iot / mobil / unbekannt), vendor, scan\_policy (auto / immer / nie), next\_probe\_at, probe\_misses, tailscale\_name, tailscale\_ip, sleep\_after\_min (leer = nie), gpu\_stats, tokens\_per\_sec, ha\_power\_entity, usage\_state (frei / belegt / nicht stören / pool-modus / akku), battery\_percent, on\_ac\_power, usage\_reason |
| Endpoint | id, device\_id, server\_type (lmstudio / ollama / llamacpp / vllm / openai), port, base\_url, status (online / offline / degraded), last\_check, error |
| ModelOffer | endpoint\_id, model\_id, loaded (bool), context\_length (falls bekannt), litellm\_deployment\_id, loaded\_context, measured\_load\_seconds, last\_used |
| Alias | name, ordered list of model\_ids |
| QuickAction | name, command template (fest), device\_ids |

| Methode | Pfad | Zweck |
| --- | --- | --- |
| GET | `/api/devices` | Geräte mit Status und Modellen |
| PATCH | `/api/devices/{id}` | Name, Priorität, Zustand, WoL, SSH ändern |
| GET | `/api/proposals` | offene Vorschläge |
| POST | `/api/proposals/{id}/accept` · `/ignore` · `/ignore-forever` | Vorschlag bearbeiten |
| POST | `/api/devices/{id}/wake` | Wake-on-LAN senden |
| POST | `/api/devices/{id}/actions/{action}` | Schnellaktion ausführen |
| GET | `/api/models` | alle Modelle im Pool mit Geräten |
| GET/PUT | `/api/aliases` | Aliase pflegen |
| POST | `/api/scan` | sofortigen Scan auslösen |
| GET | `/api/events` | Server-Sent Events für Live-Updates |
| WS | `/ws/terminal/{device_id}` | SSH-Terminal |
| GET | `/api/health` | Zustand der Steuerebene |

Die Steuerebene liefert ihr OpenAPI-Schema automatisch aus (FastAPI). Die UI-Typen werden daraus generiert.

## Technik-Stack und Abhängigkeiten

Der Stack setzt auf verbreitete Bibliotheken, damit möglichst wenig eigener Code gewartet werden muss.

| Baustein | Wahl | Warum |
| --- | --- | --- |
| API-Gateway | LiteLLM Proxy (Docker-Image, Version pinnen) | OpenAI- und Anthropic-API, Routing, Fallbacks, Keys, Statistik |
| Steuerebene | Python 3.12, FastAPI, asyncio | gleiche Sprache wie LiteLLM, async Scans |
| Scan | `asyncio.open_connection` mit Semaphore; ARP über `/proc/net/arp` bzw. `ip neigh` | keine Abhängigkeit von nmap, läuft ohne Root |
| HTTP-Client | httpx (async) | Fingerprint und Health-Checks |
| Wake-on-LAN | `wakeonlan` (pip) oder 10 Zeilen eigener UDP-Code | Magic Packet an Broadcast |
| SSH | asyncssh | Terminal-Bridge zu WebSocket, Schnellaktionen |
| Datenbank | SQLite mit SQLModel; LiteLLM nutzt Postgres | einfach zu sichern |
| Frontend | Empfehlung: React mit Vite, Tailwind, shadcn/ui als Grundbausteine, Motion für Animationen, Lucide für Piktogramme, xterm.js für das Terminal, uPlot für Verlaufskurven. React, weil KI-Assistenten darin am zuverlässigsten Code schreiben. | Dashboard, Live-Updates, Terminal |
| Auslieferung | Docker Compose, ein Repo | ein Befehl zum Starten |

Zusätzliche Bibliotheken für F10–F13:

- **Home Assistant:** aiomqtt
- **Tailscale:** lokale Tailscale-CLI bzw. LocalAPI
- **Benachrichtigungen:** Apprise (ein Paket für alle Kanäle)

* **Einrichtung per SSH (F14):** Ansible mit ansible-runner, um Playbooks aus Python zu starten und die Ausgabe live zu streamen.

- Melli-**Agent auf den Rechnern (F11, F15):** eine einzelne ausführbare Datei für Windows, macOS und Linux mit Tray-Icon, z. B. in Go oder Rust. Läuft in der Benutzersitzung und meldet sich per HTTPS mit eigenem Token bei der Steuerebene.

In den Clients nur die Basis-URL eintragen:

- **OpenCode:** Anbieter „OpenAI-kompatibel“ mit `http://<pool-host>:4000/v1`.
- **Claude Code:** `ANTHROPIC_BASE_URL=http://<pool-host>:4000`.

## Abnahmekriterien

Das MVP ist fertig, wenn diese Tests im eigenen Heimnetz bestehen.

- [ ] **T1 Fund:** LM Studio auf dem 3090-PC starten. Innerhalb von 60 s erscheint ein Vorschlag mit Hostname und Modellliste.
- [ ] **T2 Aufnahme:** Vorschlag annehmen. Danach liefert `GET http://<pool-host>:4000/v1/models` die Modelle des PCs.
- [ ] **T3 Anfrage:** Eine Chat-Anfrage im OpenAI-Format und eine im Anthropic-Format (`/v1/messages`) an dasselbe Modell laufen über den Pool und werden gestreamt.
- [ ] **T4 Ausfall:** Den PC herunterfahren. Innerhalb von 15 s steht er in der UI auf offline, und `/v1/models` listet seine Modelle nicht mehr.
- [ ] **T5 Umleitung:** Ein Modell liegt auf zwei Geräten. Eins ausschalten: Anfragen laufen ohne Fehler über das andere.
- [ ] **T6 Klare Meldung:** Ein Modell liegt nur auf einem ausgeschalteten Gerät. Die Anfrage liefert 503 mit Gerätename im Text.
- [ ] **T7 IP-Wechsel:** Das Gerät bekommt per DHCP eine neue IP. Es wird über die MAC wiedererkannt und nicht als neuer Vorschlag gezeigt.
- [ ] **T8 Ignorieren:** „Immer ignorieren“ gilt auch nach einem Neustart der Steuerebene.
- [ ] **T9 Terminal:** Ein SSH-Terminal im Browser zum PC öffnen, `nvidia-smi` ausführen. Die Schnellaktion „OpenCode starten“ öffnet OpenCode in tmux. Nach Browser-Neuladen ist die Sitzung wieder anhängbar.
- [ ] **T10 Sicherheit:** Ohne Login sind UI, Terminal und REST-API nicht erreichbar. Ohne API-Schlüssel lehnt LiteLLM Anfragen ab.
- [ ] **T11 Wake-on-LAN (Soll):** „Aufwecken“ startet den PC. Mit Auto-Wake läuft eine Anfrage an ein Modell auf dem schlafenden PC nach dem Hochfahren durch.

* [ ] **T12 Externe Weiterleitung (Soll):** Alias mit „Lokal, sonst extern“, alle lokalen Geräte aus. Die Anfrage wird vom externen Anbieter beantwortet, die UI zeigt „extern“ und die Kosten. Dieselbe Anfrage mit einem „nur lokal“-Schlüssel liefert stattdessen 503.

- [ ] **T13 Smartes Scannen:** Eine Stunde Normalbetrieb mit Mitschnitt (tcpdump) auf dem Pool-Host. Eine smarte Steckdose oder Glühbirne erhält höchstens eine Port-Prüfung. Der 3090-PC wird nach dem Einschalten innerhalb von 60 s geprüft und gefunden.

* [ ] **T14 Tailscale:** Ein Laptop außer Haus mit LM Studio ist im Tailnet. Er wird gefunden, Anfragen laufen. Ein Handy im Tailnet mit laufendem Ollama wird beim Online-Gehen geprüft und als Vorschlag gezeigt.
* [ ] **T15 Freier Speicher:** Zwei Geräte haben ein Modell verfügbar, aber nicht geladen. Eins hat zu wenig freien Grafikspeicher, also geht die Anfrage ans andere.
* [ ] **T16 Home Assistant:** Die Entitäten erscheinen automatisch. Die Leistung des 3090-PCs ist sichtbar. „Aufwecken“ in Home Assistant startet den PC.
* [ ] **T17 Benachrichtigung:** Den PC während einer laufenden Anfrage ausschalten. Innerhalb von 30 s kommt genau eine ntfy-Meldung.

- [ ] **T18 Einrichtung:** Auf einem frischen Ubuntu-Rechner mit SSH-Zugang das Profil „Ollama + OpenCode + Tailscale + WoL“ ausführen. Der Probelauf zeigt alle Änderungen. Danach erscheint der Rechner ohne weiteres Zutun im Pool, und ein zweiter Lauf meldet „nichts zu tun“. Das Entfernen-Playbook stellt den Ausgangszustand wieder her.

* [ ] **T19 Belegt-Erkennung:** Auf dem 3090-PC nacheinander ein Spiel starten, einen Film im Browser abspielen und Blender öffnen. Jedes Mal ist der PC innerhalb von 5 s „belegt“, bekommt keine neuen Anfragen und wird nicht schlafen gelegt. Mit „Modelle entladen“ ist der Grafikspeicher nach Spielstart frei. 5 min nach Schließen ist er wieder im Pool.

- [ ] **T20 Akku:** Laptop mit Modell im Pool vom Netzteil trennen und unter 50 % entladen. Er geht auf „Akku“ und bekommt keine neuen Anfragen. Netzteil wieder einstecken: Innerhalb von 15 s ist er wieder im Pool. Dasselbe mit einem Android-Handy mit Ollama in Termux.

* [ ] **T21 Geladen vs. laden:** Ein Modell ist auf dem Mac geladen und auf dem 3090-PC nur verfügbar. Eine kurze Anfrage geht an den Mac, die UI zeigt die Begründung.
* [ ] **T22 Kontext:** Eine Anfrage mit 60.000 Token an ein mit 8.192 Token geladenes Modell. Der Scheduler lädt es auf einem Gerät mit genug Speicher mit größerem Kontext neu, und die Anfrage läuft durch. Reicht kein Speicher, kommt eine Meldung mit benötigtem und verfügbarem Kontext.

- [ ] **T23 Entscheidungsmodell:** Ein 0,8B-Modell in LM Studio ist als Entscheidungsmodell markiert. Anfragen an `auto` werden verteilt, die Entscheidung dauert unter 300 ms, und der Testsatz erreicht mindestens 80 % Treffer. Wird das Gerät ausgeschaltet, laufen `auto`-Anfragen über die Regeln weiter. Eine laufende Unterhaltung bleibt beim einmal gewählten Modell.

* [ ] **T24 Oberfläche:** Eine Anfrage an den Pool erscheint innerhalb von 1 s als Lichtpunkt auf der Live-Karte. Mit „Bewegung reduzieren“ im Betriebssystem laufen keine Bewegungsanimationen. „pc-3090 wecken“ funktioniert komplett per Tastatur über die Befehlspalette.
* [ ] **T25 Benachrichtigungs-Module:** Einen ntfy- und einen Telegram-Kanal über die UI hinzufügen, je eine Testnachricht kommt an. „Gerät offline“ geht nur an ntfy, „Budget erreicht“ an beide.

- [ ] **T26 Verbund:** Zwei Instanzen im selben Tailnet finden sich und werden mit Code gekoppelt. Ein freigegebenes Modell der Partner-Instanz erscheint lokal, und Anfragen laufen nur im Zeitfenster und innerhalb des Kontingents. Eine Anfrage mit „nur lokal“-Schlüssel geht nie zum Partner. Eine weitergeleitete Anfrage wird dort nicht erneut weitergeleitet.
- [ ] **T27 Weitere Dienste:** Ein Whisper-Server auf dem 3090-PC wird gefunden. Eine Transkription über `/v1/audio/transcriptions` am Pool-Endpunkt läuft durch. Ein Batch-Job mit 1.000 Anfragen pausiert automatisch, sobald der PC „belegt“ ist, und läuft danach weiter.

## Umsetzung und Hinweise für die KI

In vier Schritten bauen, jeder Schritt einzeln lauffähig und getestet:

1. **Discovery und Status:** Scan, Fingerprint-Plugins, Geräte über MAC, CLI-Ausgabe der Funde. Tests T1, T7.
2. **Pool und LiteLLM-Sync:** Vorschläge annehmen oder ignorieren, Deployments in LiteLLM eintragen und austragen, Compose-Setup. Tests T2–T6, T8.
3. **Web-UI:** Dashboard, Vorschläge, Modelle, Einstellungen, Login, Live-Updates. Test T10.
4. **SSH, Schnellaktionen, Wake-on-LAN:** Tests T9, T11.

5) **Erweiterungen:** Tailscale, GPU-Routing, Home Assistant und Benachrichtigungen. Tests T14–T17.

6. **Einrichtung per SSH:** Inventur, Profile, Probelauf, Entfernen. Test T18.

7) **Agent und Belegt-Erkennung:** Agent für Windows, macOS und Linux, Signale, Tray-Icon. Test T19.

**Hinweise beim Übergeben an die KI:**

- Dieses Lastenheft als Ganzes mitgeben und Schritt für Schritt umsetzen lassen, jeweils mit den genannten Tests.
- Keine eigene OpenAI- oder Anthropic-Implementierung schreiben lassen. Alle Client-APIs kommen von LiteLLM (Abschnitt API-Schicht).
- Vor dem Code die aktuelle LiteLLM-Doku zur Model-Management-API und zu Custom Callbacks lesen lassen. Die LiteLLM-Version im Compose-File pinnen.
- Fingerprints (Abschnitt API-Schicht) gegen die installierten Versionen von LM Studio und Ollama prüfen lassen, mit echten Antworten als Test-Fixtures.
- Sicherheitsanforderungen N1–N6 sind nicht verhandelbar, auch nicht für einen schnellen Prototyp.

**Offene Entscheidungen:**

- [x] Pool-Host: Mini-PC
- [x] Auto-Schlaf: nur für ausgewählte Geräte (F5.3)
- [ ] Frontend: React bestätigen (Empfehlung im Technik-Stack)
- [ ] Erste Benachrichtigungs-Kanäle einrichten (beliebig über Apprise-Module)
