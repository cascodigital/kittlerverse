#!/bin/sh
# Vigia de drift do kittlerverse (n8n). Marcadores: GALAXY_DRIFT_OK | GALAXY_DRIFT | GALAXY_FEEDS_STALE
python3 - <<'PY'
import json, time, os
p = os.path.join(os.environ.get("GALAXY_WWW", "./www"), "drift.json")
try:
    d = json.load(open(p)); age = time.time() - os.path.getmtime(p)
except Exception as e:
    print('GALAXY_FEEDS_STALE: drift.json ilegivel', repr(e)[:120]); raise SystemExit
if age > 600:
    print(f'GALAXY_FEEDS_STALE: drift.json parado ha {int(age/60)} min (galaxy-feeds caiu?)')
elif d.get('clean'):
    print('GALAXY_DRIFT_OK: mapa bate com a realidade')
else:
    print('GALAXY_DRIFT: sem lore=' + ','.join(d.get('uncharted', [])) + ' | fosseis=' + ','.join(d.get('fossils', []))
          + ' | sistema invalido=' + ','.join(d.get('bad_sys', [])) + ' -> edit www/lore.json')
PY
