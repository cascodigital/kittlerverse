#!/usr/bin/env python3
"""galaxy-feeds: side channels for the KITTLERVERSE. Stdlib only.

Writes next to telemetry.json (www/):
  events.json   n8n executions of the last 15 min -> comets (every 15 s)
  hass.json     HASS devices per integration, down = every entity unavailable (every 60 s)
  history.json  compact 7-day timeline sampled every 15 min -> timelapse
  drift.json    containers without lore + lore entries without container (every 60 s)
Each write is atomic (tmp + rename). A failing source keeps its last good file and
records the error in it; nothing here can break telemetry.json.
"""
import json, os, re, time, urllib.request, datetime as dt

OUT = os.environ.get('OUT', '/out')
N8N = os.environ.get('N8N_URL', 'http://localhost:5678')
N8N_KEY = os.environ.get('N8N_API_KEY', '')
HASS = os.environ.get('HASS_URL', '')
HASS_TOKEN = os.environ.get('HASS_TOKEN', '')
HIST_STEP = 900          # seconds between timelapse frames
HIST_KEEP = 7 * 86400
INTEGS = ['mqtt', 'tuya_local', 'esphome', 'wyoming', 'cast', 'matter', 'onvif', 'tapo_control', 'zha']

def now(): return time.time()
def iso(t=None): return dt.datetime.fromtimestamp(t or now(), dt.timezone.utc).isoformat(timespec='seconds')

def write(name, obj):
    p = os.path.join(OUT, name); tmp = p + '.tmp'
    with open(tmp, 'w') as f: json.dump(obj, f, separators=(',', ':'), ensure_ascii=False)
    os.chmod(tmp, 0o644); os.replace(tmp, p)

def read(name, default=None):
    try:
        with open(os.path.join(OUT, name)) as f: return json.load(f)
    except Exception: return default

def http(url, headers=None, data=None, timeout=10):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r: return json.load(r)

def ts_of(s):
    return dt.datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp() if s else 0

# ---------- n8n -> comets ----------
WF = {'at': 0, 'map': {}}   # workflowId -> {name, targets:[container names]}

def refresh_workflows(names):
    """Which containers does each workflow touch? Container names mentioned in its nodes.
    Longest names first so 'home-live' wins over a shorter accidental substring."""
    data, cursor = [], None
    while True:
        u = N8N + '/api/v1/workflows?limit=250&active=true' + (f'&cursor={cursor}' if cursor else '')
        r = http(u, {'X-N8N-API-KEY': N8N_KEY}); data += r.get('data', [])
        cursor = r.get('nextCursor')
        if not cursor: break
    cands = sorted({n for n in names if len(n) >= 4 and n not in ('n8n',)}, key=len, reverse=True)
    m = {}
    for w in data:
        blob = json.dumps(w.get('nodes', []), ensure_ascii=False)
        hits = []
        for n in cands:
            if re.search(r'(?<![\w-])' + re.escape(n) + r'(?![\w-])', blob):
                if not any(n in h for h in hits): hits.append(n)
        m[w['id']] = {'name': w.get('name', '?'), 'targets': hits[:3]}
    WF['map'], WF['at'] = m, now()

def feed_events(names):
    if not N8N_KEY: return
    if now() - WF['at'] > 600: refresh_workflows(names)
    r = http(N8N + '/api/v1/executions?limit=100', {'X-N8N-API-KEY': N8N_KEY})
    cut = now() - 900
    out = []
    for e in r.get('data', []):
        t = ts_of(e.get('startedAt'))
        if t < cut: continue
        w = WF['map'].get(e.get('workflowId'), {'name': '?', 'targets': []})
        out.append({'id': e['id'], 'wf': w['name'], 'status': e.get('status'),
                    't': int(t), 'mode': e.get('mode'), 'targets': w['targets']})
    write('events.json', {'ts': iso(), 'comets': out})

# ---------- HASS -> asteroid belt ----------
TPL = ("{%- set ns = namespace(rows=[]) -%}{%- for integ in " + json.dumps(INTEGS) + " -%}"
       "{%- for d in integration_entities(integ) | map('device_id') | reject('none') | unique -%}"
       "{%- set ents = device_entities(d) -%}"
       "{%- set bad = ents | select('is_state','unavailable') | list | count -%}"
       "{%- set ns.rows = ns.rows + [[integ, device_attr(d,'name_by_user') or device_attr(d,'name'), "
       "area_name(d) or '', (bad == ents|count and ents|count > 0)]] -%}"
       "{%- endfor -%}{%- endfor -%}{{ ns.rows | tojson }}")

def feed_hass():
    if not (HASS and HASS_TOKEN): return
    req = urllib.request.Request(HASS + '/api/template', data=json.dumps({'template': TPL}).encode(),
                                 headers={'Authorization': 'Bearer ' + HASS_TOKEN, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=15) as r: rows = json.loads(r.read())
    prev = {d['name']: d for d in (read('hass.json', {}) or {}).get('devices', [])}
    devs = []
    for integ, name, area, down in rows:
        p = prev.get(name, {})
        since = p.get('since') if p.get('down') == bool(down) and p.get('since') else int(now())
        devs.append({'name': name, 'integ': integ, 'area': area, 'down': bool(down), 'since': since})
    write('hass.json', {'ts': iso(), 'ok': True, 'devices': devs})

# ---------- history -> timelapse ----------
def feed_history(tel):
    h = read('history.json') or {'step': HIST_STEP, 'names': [], 'frames': []}
    last = h['frames'][-1]['t'] if h['frames'] else 0
    if now() - last < HIST_STEP - 5: return
    idx = {n: i for i, n in enumerate(h['names'])}
    row = []
    for c in tel.get('containers', []):
        k = (c.get('host') or '46') + '|' + c['name']
        if k not in idx: idx[k] = len(h['names']); h['names'].append(k)
        row.append([idx[k], 1 if c.get('state') == 'running' else 0, round(c.get('mem') or 0), round(c.get('cpu') or 0, 1)])
    h['frames'].append({'t': int(now()), 'c': row,
                        'd': [x['id'] for x in tel.get('hosts', []) if not x.get('reachable', True)]})
    cut = now() - HIST_KEEP
    h['frames'] = [f for f in h['frames'] if f['t'] >= cut]
    write('history.json', h)

# ---------- drift ----------
def feed_drift(tel, lore):
    b, pre, moons = lore.get('bodies', {}), [p['match'] for p in lore.get('prefixes', [])], lore.get('moons', {})
    names = {c['name'] for c in tel.get('containers', [])}
    unch = sorted({(c.get('host') or '46') + ':' + c['name'] for c in tel.get('containers', [])
                   if c['name'] not in b and c['name'] not in moons and not any(c['name'].startswith(p) for p in pre)})
    fos = sorted(n for n in b if n not in names)
    sysn = {s['name'] for s in lore.get('systems', [])}
    bad = sorted(n for n, v in b.items() if v.get('sys') not in sysn)
    write('drift.json', {'ts': iso(), 'uncharted': unch, 'fossils': fos, 'bad_sys': bad,
                         'clean': not (unch or fos or bad)})

def safe(fn, *a):
    try: fn(*a)
    except Exception as e: print(iso(), fn.__name__, 'ERR', repr(e)[:300], flush=True)

def main():
    tick = 0
    while True:
        tel = read('telemetry.json', {}) or {}
        names = [c['name'] for c in tel.get('containers', [])]
        safe(feed_events, names)
        if tick % 4 == 0:
            safe(feed_hass)
            lore = read('lore.json', {}) or {}
            if tel: safe(feed_drift, tel, lore); safe(feed_history, tel)
        tick += 1
        time.sleep(15)

if __name__ == '__main__':
    main()
