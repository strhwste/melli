#!/usr/bin/env bash
# Pulls the newest Melli from GitHub on the pool host and restarts what changed. Run on the host: ~/melli/deploy/update.sh
# Needs: a git checkout in this folder (see README "Updates") and a read-only deploy key. Never touches .env or data/.
set -euo pipefail
cd "$(dirname "$0")/.."
before=$(git rev-parse HEAD)
git fetch -q origin main
if [ "$before" = "$(git rev-parse origin/main)" ]; then
  # up to date, unless the running build does not know its version yet (first run after this line was added)
  grep -q "$before" melli/_build.json 2>/dev/null && { echo "schon aktuell ($before)"; exit 0; }
  echo "Version fehlt, baue neu ($before)"
fi
hook_before=$(git rev-parse HEAD:litellm/custom_callbacks.py 2>/dev/null || echo none)
git merge --ff-only -q origin/main
echo "aktualisiert: $before -> $(git rev-parse HEAD)"
# what the dashboard shows as "Version": the commit this build comes from (melli/_build.json is ignored by git)
printf '{"commit":"%s","date":"%s","subject":%s}\n' "$(git rev-parse HEAD)" "$(git log -1 --format=%cI)" \
  "$(git log -1 --format=%s | python3 -c 'import json,sys;print(json.dumps(sys.stdin.read().strip()))')" > melli/_build.json
docker compose -p melli --env-file .env up -d --build control
if [ "$hook_before" != "$(git rev-parse HEAD:litellm/custom_callbacks.py)" ]; then
  # The routing hook lives inside LiteLLM; it only reloads on a restart, which aborts running requests (~45 s).
  if [ "${1:-}" = "--restart-litellm" ]; then docker compose -p melli --env-file .env restart litellm; else
    echo "HINWEIS: der Routing-Hook hat sich geändert. Er wirkt erst nach: docker compose -p melli --env-file .env restart litellm  (bricht laufende Anfragen ab; oder dieses Skript mit --restart-litellm starten)"; fi
fi
for i in $(seq 1 20); do curl -fs -m3 http://127.0.0.1:8770/api/health >/dev/null && { echo "Melli läuft"; exit 0; }; sleep 3; done
echo "FEHLER: Melli antwortet nicht. Zurück auf den alten Stand: git reset --hard $before && docker compose -p melli --env-file .env up -d --build control" >&2; exit 1
