#!/usr/bin/env python3
"""Tests for the dashboard's own figures being kept and scored against the real ones later
(run: python3 test/test_accuracy.py)."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, '..', 'app')
sys.path.insert(0, APP)
sys.path.insert(0, HERE)

import server  # noqa: E402
from gridlive import accuracy as ac  # noqa: E402

failures = 0


def check(name, condition, detail=''):
    global failures
    if not condition:
        failures += 1
        print('FAIL', name, detail)


def close(a, b, tol=1e-6):
    return a is not None and b is not None and abs(a - b) <= tol


H = 1_794_600_000 - 1_794_600_000 % 1800      # a half hour

# ---- the pieces, by hand ---------------------------------------------------------------
# Imports at the neighbours' live figures: 10 GW of gas at 394, 2 GW from France at 30 rather than its typical 53
m = server.Grid.mix({'CCGT': 10000, 'INTFR': 2000}, 0, 0, {'France': 30})
check('mix: imports at the live figure', close(m['carbon_estimate'], (10000 * 394 + 2000 * 30) / 12000), m['carbon_estimate'])
m = server.Grid.mix({'CCGT': 10000, 'INTFR': 2000}, 0, 0)
check('mix: typical without one', close(m['carbon_estimate'], (10000 * 394 + 2000 * 53) / 12000), m['carbon_estimate'])

# ---- the figures kept, through a store -----------------------------------
store = server.Store(tempfile.mkdtemp())
grid = server.Grid(store, server.Status())
job = ac.Accuracy(store, grid)
now = H + 600                                  # ten minutes into half hour H
gen = []
for t in range(H - 4 * 1800, H + 600, 300):
    gen += [(t, 'WIND', 6000.0), (t, 'CCGT', 10000.0), (t, 'NUCLEAR', 4000.0), (t, 'INTFR', 2000.0)] + [(t, 'X%d' % i, 0.0) for i in range(5)]
store.write(server.UPSERT_GEN, gen, history=False)
store.write(server.UPSERT_HH, [('fc_wind', t, 2000.0) for t in range(H - 6 * 1800, H + 3600, 1800)], history=False)

# Kept: each finished half hour once, never the one under way
store.write(server.UPSERT_CI, [(0, t, 150, 140, 'moderate') for t in range(H - 6 * 1800, H + 1800, 1800)], history=False)
store.write('INSERT INTO ext_ci (zone, t, v) VALUES (?, ?, ?)', [('FR', t, 30.0) for t in range(H - 4 * 1800, H + 1800, 900)], history=False)
job.keep(now)
kept = {(k, t): (fc, act) for k, t, fc, act in store.query('SELECT kind, t, fc, act FROM fsnap')}
check('kept: only finished half hours', ('ci_live', H) not in kept and ('ci_own', H) not in kept)
check('kept: NESO’s live carbon intensity', kept.get(('ci_live', H - 1800)) == (140.0, None))
# Own carbon: 6 GW wind, 10 GW gas, 4 GW nuclear and 2 GW from France at RTE's 30 (embedded wind 2,000 MW, by NESO's forecast)
own = round((10000 * 394 + 2000 * 30) / (6000 + 2000 + 10000 + 4000 + 2000), 1)
check('kept: the dashboard’s own carbon intensity, imports at the live figure', kept.get(('ci_own', H - 1800)) == (own, None), (kept.get(('ci_own', H - 1800)), own))
before = store.scalar('SELECT COUNT(*) FROM fsnap')
store.write(server.UPSERT_CI, [(0, H - 1800, 150, 999, 'moderate')], history=False)
job.keep(now)
check('kept: once, as it stood', store.scalar('SELECT COUNT(*) FROM fsnap') == before and store.scalar("SELECT fc FROM fsnap WHERE kind = 'ci_live' AND t = ?", (H - 1800,)) == 140)

# Outcomes: the historic mix's carbon intensity, once it has it
store.write('INSERT INTO lh (t, ci) VALUES (?, ?)', [(H - 1800, 160), (H - 3600, 0)], history=False)
job.keep(now)
acts = {(k, t): act for k, t, act in store.query('SELECT kind, t, act FROM fsnap')}
check('outcome: carbon from the historic mix', acts[('ci_live', H - 1800)] == 160 and acts[('ci_own', H - 1800)] == 160)
check('outcome: a zero in the historic mix isn’t one', acts[('ci_live', H - 3600)] is None)
check('outcome: none yet further back', acts[('ci_live', H - 3 * 1800)] is None)

# ---- the page section ---------------------------------------------------------------------
s = server.Store(tempfile.mkdtemp())
start = 1_795_000_000 - 1_795_000_000 % 86400
rows = []
for k in range(48):
    t = start + k * 1800
    rows += [('ci_live', t, 160.0, t, 150.0), ('ci_own', t, 145.0, t, 150.0)]
rows += [('ci_live', start + 48 * 1800, 200.0, start, None)]      # kept, no outcome yet: not scored
s.write('INSERT INTO fsnap (kind, t, fc, made, act) VALUES (?, ?, ?, ?, ?)', rows, history=False)
s.set_meta('fsnap_since_ci_live', str(start))
view = {e['key']: e for e in ac.estimates_view(s, start + 2 * 86400)}
e = view['ci']
check('page: scored over the same half hours', e['n'] == 48 and e['kept'] == 49 and e['since'] == start)
check('page: NESO’s live figure 10 too high', e['figures'][0]['score'] == {'mae': 10.0, 'bias': 10.0, 'mean': 150.0}, e['figures'][0])
check('page: the dashboard’s own 5 too low', e['figures'][1]['score'] == {'mae': 5.0, 'bias': -5.0, 'mean': 150.0}, e['figures'][1])
check('page: a day to draw', e.get('day') and len(e['day']['series']) >= 40 and e['day']['series'][0][1:] == [160.0, 145.0, 150.0])
check('page: only carbon, no small wind farms', list(view) == ['ci'])

# ---- the Map against Elexon's meters ---------------------------------------------------
from datetime import timedelta  # noqa: E402
from gridlive.timeutil import settlement_start, uk_day  # noqa: E402


class FakeFleet:
    stations = {1: {'name': 'Drax', 'cat': 'biomass'}, 2: {'name': 'Windy Hill', 'cat': 'wind'}, 3: {'name': 'Elsewhere', 'cat': 'gas'}}

    def resolve(self, unit, elexon, ref):
        return {'DRAXX-1': 1, 'DRAXX-2': 1, 'WINDW-1': 2, 'ELSE-1': 3}.get(unit)


class FakeUnits:
    reference = {}


class FakeGrid:
    fleet, units = FakeFleet(), FakeUnits()


s = server.Store(tempfile.mkdtemp())
job = ac.Accuracy(s, FakeGrid())
now = 1_796_000_000
day = uk_day(now) - timedelta(days=10)
t6, t12 = settlement_start(day, 6), settlement_start(day, 12)
# The Map's five-minute estimates for half hour 6: Drax 600 then 660 (mean 630), the wind farm 100
s.write(server.UPSERT_ST, [(t6 + k * 300, 1, 600.0 if k < 3 else 660.0) for k in range(6)] + [(t6 + k * 300, 2, 100.0) for k in range(6)]
        + [(t6 + k * 300, 3, 50.0) for k in range(3)], history=False)
job.keep_stations(t6 + 1800 + 60)
check('stations: half-hour means', dict(((i, mw) for _, i, mw in s.query('SELECT t, id, mw FROM st_hh'))) == {1: 630.0, 2: 100.0}, s.query('SELECT * FROM st_hh'))
s.write('INSERT INTO st_hh (t, id, mw) VALUES (?, ?, ?)', [(t12, 1, 700.0), (t12, 2, 200.0), (settlement_start(day, 18), 1, 650.0)], history=False)
asked = []
pages = {6: [{'bmUnit': 'T_DRAXX-1', 'nationalGridBmUnitId': 'DRAXX-1', 'quantity': 150.0}, {'bmUnit': 'T_DRAXX-2', 'nationalGridBmUnitId': None, 'quantity': 160.0},
             {'bmUnit': 'T_WINDW-1', 'nationalGridBmUnitId': 'WINDW-1', 'quantity': 40.0}, {'bmUnit': 'T_ELSE-1', 'quantity': 25.0},
             {'bmUnit': '2__AALAB000', 'nationalGridBmUnitId': None, 'quantity': -0.1}, {'bmUnit': 'T_WINDW-1', 'quantity': 'x'}],
         12: [{'bmUnit': 'T_DRAXX-1', 'nationalGridBmUnitId': 'DRAXX-1', 'quantity': 350.0}, {'bmUnit': 'T_WINDW-1', 'quantity': 100.0}],
         18: []}
original = ac.fetch.get_json


def fake(url, timeout=30):
    period = int(url.split('settlementPeriod=')[1].split('&')[0])
    asked.append((url.split('settlementDate=')[1][:10], period))
    return {'data': pages.get(period, [])}


ac.fetch.get_json = fake
try:
    first = job.compare_metered(now)
    second = job.compare_metered(now)
finally:
    ac.fetch.get_json = original
check('metered: two half hours a poll, from the first day kept', first == 2 and asked[:2] == [(day.isoformat(), 6), (day.isoformat(), 12)], (first, asked))
met = {(t, i): mw for t, i, mw in s.query('SELECT t, id, mw FROM st_met')}
# Drax: 150 + 160 MWh in the half hour is 620 MW; the wind farm 40 MWh is 80 MW; the gas station had no estimate
check('metered: MWh to MW, by station', met == {(t6, 1): 620.0, (t6, 2): 80.0, (t12, 1): 700.0, (t12, 2): 200.0}, met)
check('metered: not yet published, so the pointer waits', second == 0 and asked[-1] == (day.isoformat(), 18) and s.get_meta('b1610_next') == '%s/18' % day.isoformat(), (asked, s.get_meta('b1610_next')))
s.set_meta('b1610_next', '%s/48' % (uk_day(now) - timedelta(days=ac.METERED_LAG - 1)).isoformat())
check('metered: nothing asked for too recent a day', job.next_period(now) is None)
s.set_meta('b1610_next', '%s/48' % day.isoformat())
job.advance(day, 48)
check('metered: on to the next day', s.get_meta('b1610_next') == '%s/6' % (day + timedelta(days=1)).isoformat())

v = ac.map_view(s, FakeFleet(), t12 + 86400)
# Misses: Drax |630 - 620| = 10 and |700 - 700| = 0; the wind farm |100 - 80| = 20 and |200 - 200| = 0. Of 1,600 MW metered.
# Half hours with no estimate are skipped without asking Elexon
s2 = server.Store(tempfile.mkdtemp())
s2.write('INSERT INTO st_hh (t, id, mw) VALUES (?, ?, ?)', [(settlement_start(day, 30), 1, 650.0)], history=False)
asked.clear()
ac.fetch.get_json = fake
try:
    ac.Accuracy(s2, FakeGrid()).compare_metered(now)
finally:
    ac.fetch.get_json = original
check('metered: half hours without an estimate skipped', asked == [(day.isoformat(), 30)], asked)
check('map: overall share', v['n'] == 2 and close(v['all']['share'], round(30 / 1600, 4)) and v['all']['stations'] == 2, v.get('all'))
kinds = {k['cat']: k for k in v['kinds']}
check('map: by kind', close(kinds['wind']['share'], 0.0714) and kinds['wind']['bias'] == 10.0 and close(kinds['biomass']['share'], round(10 / 1320, 4)), kinds)
check('map: furthest out first', v['worst'][0] == {'id': 2, 'name': 'Windy Hill', 'est': 150, 'met': 140, 'miss': 10}, v['worst'])
check('map: nothing yet', ac.map_view(server.Store(tempfile.mkdtemp()), FakeFleet(), now)['n'] == 0)

print('accuracy tests:', 'all passed' if not failures else '%d failed' % failures)
sys.exit(1 if failures else 0)
