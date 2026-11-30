#!/usr/bin/env bash
# Live smoke test. Run ON the pool host in the project dir; secrets come from .env and are never printed.
set -u
cd "$(dirname "$0")/.." && . ./.env
CP=http://127.0.0.1:8770; LL=http://127.0.0.1:4000; J=$(mktemp)
curl -s -c "$J" -X POST $CP/api/login -H 'content-type: application/json' -d "{\"password\":\"$MELLI_ADMIN_PASSWORD\"}" >/dev/null
KEY=$(curl -s -b "$J" $CP/api/client-info | python3 -c 'import sys,json;print(json.load(sys.stdin)["api_key"])')
echo "T10 no login  /api/devices: $(curl -s -o /dev/null -w %{http_code} $CP/api/devices)  (expect 401)"
echo "T10 no key    /v1/models  : $(curl -s -o /dev/null -w %{http_code} $LL/v1/models)  (expect 401)"
echo "T10 client key /v1/models : $(curl -s -o /dev/null -w %{http_code} -H "Authorization: Bearer $KEY" $LL/v1/models)  (expect 200)"
echo "models via pool: $(curl -s -H "Authorization: Bearer $KEY" $LL/v1/models | python3 -c 'import sys,json;d=json.load(sys.stdin)["data"];print(len(d),[m["id"] for m in d][:6])')"
