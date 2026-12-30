#!/usr/bin/env python3
"""Tests for the Home Assistant readings and charge lookup (run: python3 test/test_ha.py).
test/run_home_assistant.py tries home-assistant/*.yaml in Home Assistant itself."""
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'app'))

import server  # noqa: E402
from gridlive import ha  # noqa: E402

failures = 0


def check(name, condition, detail=''):
    global failures
    if not condition:
        failures += 1
        print('FAIL', name, detail)


H = 1_797_957_000 - 1_797_957_000 % 1800
now = H + 700.0

# ---- the cleanest window -------------------------------------------------------------
pts = [(H + i * 1800, v) for i, v in enumerate([100, 90, 50, 40, 60, 100, 40, 50])]
w = ha.best_window(pts, 1)
check('window: the earliest of equals', w['start'] == H + 2 * 1800 and w['end'] == H + 4 * 1800 and w['average'] == 45 and not w['flat'], w)
check('window: never across a gap', ha.best_window([pts[0], pts[1], pts[3]], 1)['start'] == H)
check('window: none if too short', ha.best_window(pts[:3], 2) is None and ha.best_window([], 3) is None)
check('window: flat', ha.best_window([(H + i * 1800, 1) for i in range(10)], 3)['flat'])

# ---- times, as Home Assistant and others write them -------------------------------------
Z = 1_798_000_200       # 2026-12-23T04:30:00Z
for text in ('1798000200', '2026-12-23T04:30:00Z', '2026-12-23T04:30:00+00:00', '2026-12-23T04:30:00 00:00', '2026-12-23 04:30:00',
             '2026-12-23T04:30', '2026-12-23T04:30:00.123456+00:00', '2026-12-23T05:30:00+01:00', '2026-12-23T05:30:00 01:00', '2026-12-22T23:30:00-05:00'):
    check('time: ' + text, ha.read_time(text) == Z, ha.read_time(text))
check('time: UK summer time without an offset', ha.read_time('2026-07-01 12:00:00') == ha.read_time('2026-07-01T11:00:00Z'))
for text in ('', None, 'unknown', '2026-13-01T00:00', '2026-12-23', '5', "1' OR 1"):
    check('time: not one: %r' % text, ha.read_time(text) is None)

# ---- a charge, worked by hand ------------------------------------------------------------
store = server.Store(tempfile.mkdtemp())
store.write(server.UPSERT_CI, [(0, H - i * 1800, 200, None if i == 1 else 210, 'high') for i in range(1, 9)], history=False)
store.write(server.UPSERT_REG, [(H - i * 1800, 2, 10.0 * i, 'low', '{}') for i in range(1, 5)], history=False)
ha.REGION_ID = 0
start, end = H - 2 * 1800 - 600, H - 900            # ten minutes of half hour 3, all of 2, fifteen minutes of 1
code, c = ha.charge(store, now, str(start), str(end), '10')
check('charge: GB, the outturn before the forecast', code == 200 and c['carbon'] == round((600 * 210 + 1800 * 210 + 900 * 200) / 3300, 1) and c['place'] == 'Great Britain', c)
code, c = ha.charge(store, now, str(start), str(end), '10', '2')
expect = (600 * 30 + 1800 * 20 + 900 * 10) / 3300
check('charge: weighted by the time in each half hour', code == 200 and c['carbon'] == round(expect, 1) and c['kg'] == round(expect / 100, 3) and c['covered'] == 1, c)
check('charge: Britain’s alongside', c['gb_carbon'] == round((2400 * 210 + 900 * 200) / 3300, 1) and c['gb_kg'] == round((2400 * 210 + 900 * 200) / 3300 / 100, 3), c)
code, c = ha.charge(store, now, str(H - 6 * 1800), str(H), None, '2')
check('charge: one source throughout, Britain’s where the region’s is incomplete', c['place'] == 'Great Britain' and c['covered'] == 1 and c['kg'] is None, c)
code, c = ha.charge(store, now, str(H - 10 * 1800), str(H))
check('charge: says how much it covers', c['covered'] == 0.8, c)
old = H - 300 * 86400
store.write('INSERT INTO lh (t, ci) VALUES (?, ?)', [(old, 0), (old + 1800, 120)], history=False)
code, c = ha.charge(store, now, str(old), str(old + 3600), '5')
check('charge: older ones from NESO’s history, where a zero is a gap', c['carbon'] == 120 and c['covered'] == 0.5, c)
store.write('INSERT INTO fci (t, fc, act) VALUES (?, ?, ?)', [(old, 99, 90), (old + 1800, 99, 100)], history=False)
check('charge: NESO’s forecast record before the historic mix', ha.charge(store, now, str(old), str(old + 3600), '5')[1]['carbon'] == 95)
check('charge: nothing kept', ha.charge(store, now, str(old - 86400), str(old - 80000))[0] == 404)
for args in ((str(H), str(H)), (str(H), str(H - 60)), (str(H - 8 * 86400), str(H)), ('x', str(H)), (str(H), str(H + 7200)),
             (str(H - 60), str(H), 'lots'), (str(H - 60), str(H), 'nan'), (str(H - 60), str(H), '-1'), (str(H - 60), str(H), '1', '19'), (str(H - 60), str(H), '1', '-2')):
    check('charge: refused: %r' % (args,), ha.charge(store, now, *args)[0] == 400)
store.write(server.UPSERT_CI, [(2, int(server.time.time()) - 399 * 86400, 5, None, 'low'), (2, int(server.time.time()) - 401 * 86400, 5, None, 'low')], history=False)
store.prune(9)
check('kept: carbon intensity for 400 days', store.scalar('SELECT COUNT(*) FROM ci WHERE region = 2') == 1)

# ---- the readings, with nothing yet and then with stale generation -----------------------------
blank = server.Store(tempfile.mkdtemp())
body = ha.readings(server.Grid(blank, server.Status()), now)
check('readings: an empty dashboard is blank, not an error', body['fresh'] is False and body['carbon'] is None and body['wind_percent'] is None
      and body['greenest_start'] is None and body['alert'] is False and body['briefing'] == '', body)

# A region that's flat near zero: the window goes by Great Britain's, unless that's flat too
two = server.Store(tempfile.mkdtemp())
two.write(server.UPSERT_CI, [(2, H + i * 1800, 0, None, 'very low') for i in range(48)] + [(0, H + i * 1800, 200 if i < 20 else 100, None, 'high') for i in range(48)], history=False)
ha.REGION_ID = 2
g = server.Grid(two, server.Status())
r = ha.readings(g, now)
check('region flat: Britain’s window', r['greenest_place'] == 'Great Britain' and r['greenest_start'] == ha.iso_time(H + 20 * 1800) and r['greenest_now'] is False
      and r['region_carbon'] == 0 and r['carbon'] == 200, r)
check('region flat: the briefing says both', 'at 200 g/kWh, which is high, and South Scotland’s at 0.' in r['briefing'] and 'cleanest 3 hours in Great Britain' in r['briefing'], r['briefing'])
two.write(server.UPSERT_CI, [(0, H + i * 1800, 50, None, 'low') for i in range(48)], history=False)
r = ha.readings(g, now)
check('both flat: the region’s, and any time will do', r['greenest_place'] == 'South Scotland' and r['greenest_flat'] and r['greenest_now'] is True, r)
two.write(server.UPSERT_CI, [(2, H + i * 1800, 80 if i < 30 else 10, None, 'low') for i in range(48)], history=False)
check('region varies: its own window', ha.readings(g, now)['greenest_start'] == ha.iso_time(H + 30 * 1800))
ha.REGION_ID = 0

# ---- the package's templates only use keys that are there -------------------------------------
package = open(os.path.join(HERE, '..', 'home-assistant', 'gb_grid.yaml')).read()
used = set(re.findall(r'value_json\.(\w+)', package))
for group in re.findall(r'json_attributes: \[([^\]]*)\]', package):
    used |= {k.strip() for k in group.split(',')}
check('package: every key exists', used and used <= set(body), used - set(body))
check('package: no attributes on binary sensors, which Home Assistant refuses', 'json_attributes' not in package.split('    binary_sensor:')[1].split('\nrest_command:')[0].split('\n# The carbon')[0])
KEYS = {'updated', 'fresh', 'carbon', 'carbon_index', 'region', 'region_carbon', 'region_carbon_index', 'greenest_place', 'greenest_hours', 'greenest_start',
        'greenest_end', 'greenest_carbon', 'greenest_now', 'greenest_flat', 'demand_gw', 'wind_gw', 'low_carbon_percent', 'fossil_percent', 'wind_percent',
        'solar_percent', 'hydro_percent', 'nuclear_percent', 'biomass_percent', 'gas_percent', 'imports_percent', 'price', 'frequency', 'spare_mw', 'spare_at',
        'spare_level', 'alert', 'alert_title', 'briefing', 'wind_drought', 'wind_drought_start', 'wind_drought_end', 'wind_drought_cold'}
check('readings: no key removed since 1.21.0', KEYS <= set(body), KEYS - set(body))

print('home assistant tests: %s' % ('%d failed' % failures if failures else 'all passed'))
sys.exit(1 if failures else 0)
