#!/usr/bin/env python3
"""Tries home-assistant/*.yaml in Home Assistant itself, against a running dashboard.

    python3 test/run_home_assistant.py http://127.0.0.1:8080 -- hass
    python3 test/run_home_assistant.py http://127.0.0.1:8080 -- docker run --rm --network host \\
        -v CONFIG:/config ghcr.io/home-assistant/home-assistant:stable

The command after -- starts Home Assistant; CONFIG in it becomes the folder made here (added as
`--config CONFIG` when it isn't there). Standard library only."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HA = 'http://127.0.0.1:8123'
dashboard, command = sys.argv[1].rstrip('/'), sys.argv[sys.argv.index('--') + 1:]
config = tempfile.mkdtemp(prefix='ha-')
os.makedirs(os.path.join(config, 'packages'))
for name in ('gb_grid.yaml', 'gb_grid_events.yaml'):
    text = open(os.path.join(HERE, '..', 'home-assistant', name)).read()
    with open(os.path.join(config, 'packages', name), 'w') as f:
        f.write(text.replace('http://gb-grid.local:8080', dashboard))
with open(os.path.join(config, 'configuration.yaml'), 'w') as f:
    f.write('homeassistant:\n  time_zone: Europe/London\n  packages: !include_dir_named packages\n'
            'http:\napi:\nwebhook:\npersistent_notification:\n')


def call(path, body=None, token=None, form=False, timeout=20):
    data = None if body is None else (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
    headers = {'Content-Type': 'application/x-www-form-urlencoded' if form else 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    with urllib.request.urlopen(urllib.request.Request(HA + path, data, headers), timeout=timeout) as r:
        raw = r.read().decode()
    return json.loads(raw) if raw[:1] in '[{' and raw else raw


problems = []


def check(name, ok, detail=''):
    print('ok  ' if ok else 'FAIL', name, detail)
    if not ok:
        problems.append(name)


log = open(os.path.join(config, 'run.log'), 'w')
command = [c.replace('CONFIG', config) for c in command]
if not any(config in c for c in command):
    command += ['--config', config]
process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
try:
    for _ in range(180):
        try:
            call('/api/onboarding')
            break
        except (urllib.error.URLError, OSError):
            if process.poll() is not None:
                break
            time.sleep(2)
    code = call('/api/onboarding/users', {'client_id': HA + '/', 'name': 'Test', 'username': 'test', 'password': 'test-only', 'language': 'en'})['auth_code']
    token = call('/auth/token', {'grant_type': 'authorization_code', 'code': code, 'client_id': HA + '/'}, form=True)['access_token']
    states = {}
    for _ in range(60):
        states = {s['entity_id']: s for s in call('/api/states', token=token)}
        if len([e for e in states if 'gb_grid' in e]) >= 18 and call('/api/config', token=token).get('state') == 'RUNNING':
            break
        time.sleep(2)
    print('Home Assistant', call('/api/config', token=token)['version'])
    live = json.loads(urllib.request.urlopen(dashboard + '/api/ha', timeout=20).read())
    ours = {e: s for e, s in states.items() if 'gb_grid' in e}
    for e, s in sorted(ours.items()):
        print('    %-46s %s %s' % (e, s['state'], s['attributes'].get('unit_of_measurement', '')))
    package = open(os.path.join(HERE, '..', 'home-assistant', 'gb_grid.yaml')).read()
    check('every sensor is there', len([e for e in ours if e.startswith(('sensor.', 'binary_sensor.'))]) == package.count('unique_id:'), len(ours))
    check('none unavailable or unknown', all(s['state'] not in ('unknown', 'unavailable') for e, s in ours.items() if e.startswith(('sensor.', 'binary_sensor.'))))
    check('carbon matches the dashboard', ours['sensor.gb_grid_carbon_intensity']['state'] == str(live['carbon']))
    check('the window is a time', ours['sensor.gb_grid_cleanest_window_start']['state'] == live['greenest_start'])
    check('the briefing', len(ours['sensor.gb_grid_briefing']['attributes'].get('briefing') or '') > 40)

    # The charge lookup, with the times as a template's now() writes them, plus sign and all
    now = time.time()
    stamp = lambda t: time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(t))  # noqa: E731
    got = call('/api/services/rest_command/gb_grid_charge?return_response', {'start': stamp(now - 7200), 'end': stamp(now - 60), 'kwh': 31.4}, token)
    reply = got['service_response']
    check('charge lookup', reply['status'] == 200 and reply['content']['covered'] == 1 and reply['content']['kg'] >= 0, reply)

    # An event as notify.py sends it
    call('/api/webhook/gb-grid-events', {'id': 'x', 'kind': 'outage', 'level': 'major', 'title': 'Test station went offline', 'message': 'Losing 1,200 MW', 'data': {'lost': 1200}})
    time.sleep(2)
    states = {s['entity_id']: s for s in call('/api/states', token=token)}
    check('an event ran the automation', states['automation.gb_grid_event']['attributes'].get('last_triggered') is not None)
finally:
    process.terminate()
    try:
        process.wait(30)
    except subprocess.TimeoutExpired:
        process.kill()
    log.close()
    lines = [x.rstrip() for x in open(os.path.join(config, 'run.log')) if 'ERROR' in x or 'WARNING' in x or 'gb_grid' in x]
    print('\n'.join(['Home Assistant’s log:'] + lines[-25:]) if lines else 'Nothing in Home Assistant’s log')
    if any('ERROR' in x and ('rest' in x or 'gb_grid' in x or 'template' in x) for x in lines):
        problems.append('errors in the log')
    shutil.rmtree(config, ignore_errors=True)
print('%d failed' % len(problems) if problems else 'all passed')
sys.exit(1 if problems else 0)
