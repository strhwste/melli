# Melli – Übergabe für neue Sessions

Melli bündelt LM Studio / Ollama / Whisper-Rechner im Heimnetz zu einem Pool mit einer URL (LiteLLM als Datenebene, Melli als Steuerebene).
Spezifikation: das Lastenheft in diesem Ordner. **Ehrlicher Stand pro Test: `ABNAHME.md`** (LIVE / TEST / SIM / USER / OFFEN). Bei jeder Runde dort nachtragen, nichts als fertig melden, was nicht gemessen wurde.

## Aufbau
| Pfad | Was |
| --- | --- |
| `melli/` | Steuerebene (FastAPI, SQLite): `engine.py` Pool/Health, `auto.py` Modellwahl, `litellm_sync.py` Modellliste → LiteLLM, `calllog.py` Statistik, `modelctl.py` Laden/Entladen, `plugins.py` Server-Erkennung (LM Studio, Ollama, Whisper, TTS, ComfyUI), `api.py` alle Routen |
| `melli/static/ui/` | Oberfläche (Preact + htm, kein Build). Deutsch, einfach, handytauglich |
| `litellm/custom_callbacks.py` | Hook **im LiteLLM-Container**: eigene Routing-Wahl (`pick`), Absender-IP, Lebenszyklus-Events |
| `agent/go/` | Melli-Agent (Go), `playbooks/` Ansible, `scripts/` Hilfsskripte gegen den Live-Pool |

## Der Live-Host
- HOAS, Ubuntu, `192.168.178.55` (SSH-Alias `hoas-lan`), Docker-Compose-Projekt `melli` in `~/melli` (Kopie des Repos, `.env` und `data/` nur dort).
- Oberfläche `:8770`, LiteLLM/Schnittstelle `:4000` (MCP unter `/mcp`). Tailscale-https liegt per `tailscale serve` davor.
- Auf HOAS laufen weitere Dinge des Nutzers (Home Assistant, EMQX, Open WebUI …): nichts davon anfassen. Zum Testen darf Whisper (`melli-whisper`, Port 8001) bleiben.
- Passwörter stehen nur in `~/melli/.env`. Nie ins Formular tippen, nie in Chat/Commit schreiben.

## Tests
`pytest` gibt es lokal nicht. Auf HOAS im Container (alle Dateien vorher hinkopieren):
```bash
scp -r melli tests litellm hoas-lan:melli/ && ssh hoas-lan 'docker run --rm -v ~/melli:/app -w /app melli-control:0.1.0 sh -c "pip -q install pytest >/dev/null 2>&1; python -m pytest tests -q"'
```
GitHub führt dieselben Tests bei jedem Push aus (`.github/workflows/tests.yml`).

## Ausrollen
- Normalfall: committen, pushen, auf HOAS `deploy/update.sh` (oder Cron). **Nicht per `scp` in `~/melli` kopieren**: das ist ein Git-Checkout, lokale Änderungen lassen `update.sh` abbrechen (dann `git reset --hard origin/main`, nachdem du geprüft hast, dass sie dem Push entsprechen).
- Nur zum schnellen Ausprobieren: Dateien per `scp`, dann `docker compose -p melli --env-file .env up -d --build control`.
- Aus GitHub: `deploy/update.sh` auf HOAS (zieht `origin/main`, baut `control`, prüft Health). Einrichtung unten.
- **`litellm/custom_callbacks.py` wirkt erst nach `docker compose … restart litellm`.** Das bricht laufende Anfragen ab (~45 s Ausfall). Vorher mit `scripts/flow_ids.py` prüfen, dass nichts läuft, oder den Nutzer fragen.
- Port-Falle: `tailscale serve` hält 8770 auf der Tailscale-Adresse; `melli/main.py` bindet deshalb alle lokalen Adressen einzeln.

### GitHub → HOAS (eingerichtet)
Das Repo ist **öffentlich** (`github.com/strhwste/melli`), HOAS zieht ohne Schlüssel: `~/melli` ist ein Git-Checkout (`.env`, `data/` sind ignoriert), ein Cron-Eintrag des Nutzers `severin` führt alle 10 Minuten `deploy/update.sh` aus (Log: `~/melli/data/update.log`). Ein Push auf `main` ist also nach spätestens 10 Minuten live (nur `control`; Hook-Änderungen brauchen den LiteLLM-Neustart, siehe oben). Deshalb: **nichts Privates committen** (Passwörter, Tokens, Tailnet-Namen), `main` nur mit grünen Tests pushen. Der alte Stand vor der Umstellung liegt in `~/melli-pre-git-backup.tgz`.

## Regeln, die sich bewährt haben
- Statusmeldungen ehrlich: LIVE nur, wenn gegen echte Geräte gemessen. Fehler zugeben und in `ABNAHME.md` korrigieren (z. B. 172.31.0.1 war nicht HOAS selbst, sondern der Tailscale-Weg).
- Mehrere Sessions können gleichzeitig im Ordner arbeiten: vor dem Commit `git status` lesen, fremde Änderungen nicht verwerfen (kein `git checkout .`/`reset`).
- Der Nutzer ist kein Techniker: Oberfläche auf Deutsch, kurz, Einstellungen in der App statt in Dateien, erklären statt Fachwort.
- Kein Passwort/Token in Formulare tippen. Zugangsdaten braucht der Nutzer selbst einzugeben.
- Offene Punkte, die den Nutzer oder echte Geräte brauchen, stehen in `ABNAHME.md` mit **USER** markiert.
