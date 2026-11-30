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
- Von Hand: Dateien per `scp` nach `~/melli`, dann `docker compose -p melli --env-file .env up -d --build control`.
- Aus GitHub: `deploy/update.sh` auf HOAS (zieht `origin/main`, baut `control`, prüft Health). Einrichtung unten.
- **`litellm/custom_callbacks.py` wirkt erst nach `docker compose … restart litellm`.** Das bricht laufende Anfragen ab (~45 s Ausfall). Vorher mit `scripts/flow_ids.py` prüfen, dass nichts läuft, oder den Nutzer fragen.
- Port-Falle: `tailscale serve` hält 8770 auf der Tailscale-Adresse; `melli/main.py` bindet deshalb alle lokalen Adressen einzeln.

### GitHub → HOAS einrichten (einmalig, Nutzer muss einen Schritt tun)
Das Repo ist privat, HOAS braucht einen Lese-Schlüssel: auf HOAS `ssh-keygen -t ed25519 -f ~/.ssh/melli_deploy -N ""`, den öffentlichen Teil in GitHub unter Settings → Deploy keys eintragen (nur lesen), dann in `~/melli`: `git init -b main && git remote add origin git@github.com:strhwste/melli.git && GIT_SSH_COMMAND="ssh -i ~/.ssh/melli_deploy" git fetch && git reset --hard origin/main` (`.env`/`data/` sind ignoriert und bleiben). Danach `git config core.sshCommand "ssh -i ~/.ssh/melli_deploy"`. Automatisch alle 10 min: `deploy/melli-update.{service,timer}` nach `/etc/systemd/system/` (braucht sudo).

## Regeln, die sich bewährt haben
- Statusmeldungen ehrlich: LIVE nur, wenn gegen echte Geräte gemessen. Fehler zugeben und in `ABNAHME.md` korrigieren (z. B. 172.31.0.1 war nicht HOAS selbst, sondern der Tailscale-Weg).
- Mehrere Sessions können gleichzeitig im Ordner arbeiten: vor dem Commit `git status` lesen, fremde Änderungen nicht verwerfen (kein `git checkout .`/`reset`).
- Der Nutzer ist kein Techniker: Oberfläche auf Deutsch, kurz, Einstellungen in der App statt in Dateien, erklären statt Fachwort.
- Kein Passwort/Token in Formulare tippen. Zugangsdaten braucht der Nutzer selbst einzugeben.
- Offene Punkte, die den Nutzer oder echte Geräte brauchen, stehen in `ABNAHME.md` mit **USER** markiert.
