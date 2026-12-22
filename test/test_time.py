import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
import server as s

london = ZoneInfo('Europe/London')
bad = 0
d = date(2019, 1, 1)
while d <= date(2032, 12, 31):
    expected = int(datetime(d.year, d.month, d.day, tzinfo=london).timestamp())
    got = s.uk_midnight_utc(d)
    if got != expected:
        bad += 1
        if bad < 5: print('MISMATCH', d, got, expected)
    # settlement periods: count per day and contiguity
    nxt = s.uk_midnight_utc(d + timedelta(days=1))
    periods = (nxt - got) // 1800
    if periods not in (46, 48, 50): print('bad period count', d, periods); bad += 1
    d += timedelta(days=1)
print('uk_midnight_utc mismatches:', bad)
# spot checks
for text in ['2026-10-25', '25-OCT-2026', '2026-10-25T00:00:00Z', '25/10/2026']:
    print(text, s.parse_settlement_date(text))
print('2026-10-25 P1 ->', s.iso(s.settlement_start(date(2026,10,25), 1)), ' P50 ->', s.iso(s.settlement_start(date(2026,10,25), 50)))
print('2026-03-29 P1 ->', s.iso(s.settlement_start(date(2026,3,29), 1)), ' P46 ->', s.iso(s.settlement_start(date(2026,3,29), 46)))
print('2026-07-01 P1 ->', s.iso(s.settlement_start(date(2026,7,1), 1)))
print(s.parse_time('2018-01-20T12:00Z'), s.parse_time('2026-11-04T14:05:00.000Z'), s.parse_time('2026-11-04 14:05:00'))

# uk_offset, uk_day and uk_day_start (a binary search over BST changes) against the tz database,
# every half hour and some instants between, from 1996 (the current rule) to 2099, plus each change exactly
from datetime import timezone as _utc_tz
t = int(datetime(1996, 1, 1, tzinfo=_utc_tz.utc).timestamp())
stop = int(datetime(2100, 1, 1, tzinfo=_utc_tz.utc).timestamp())
step = 0
fast_bad = 0
while t < stop:
    local = datetime.fromtimestamp(t, london)
    if (s.uk_offset(t) != int(local.utcoffset().total_seconds()) or s.uk_day(t) != local.date()
            or s.uk_day_start(t) != int(datetime(local.year, local.month, local.day, tzinfo=london).timestamp())):
        fast_bad += 1
        if fast_bad < 5: print('MISMATCH uk_offset/uk_day', t, local)
    step += 1
    t += 1800 if step % 5 else 1793
for year in (1996, 2026, 2099):
    for change in s._bst_bounds(year):
        for x in (change - 1, change):
            if s.uk_offset(x) != int(datetime.fromtimestamp(x, london).utcoffset().total_seconds()):
                fast_bad += 1; print('MISMATCH at a BST change', year, x)
print('uk_offset/uk_day/uk_day_start mismatches:', fast_bad)
bad += fast_bad

# The store's table of UK days groups half hours exactly as ukday() does, across both clock changes,
# including with a range limit (written +t, as the store's note asks)
import sqlite3
import tempfile
store = s.Store(tempfile.mkdtemp())
start = s.uk_midnight_utc(date(2025, 3, 25))
rows = [(start + i * 1800, (i * 37) % 101) for i in range(48 * 230)]  # March to November 2025
store.db.execute('CREATE TEMP TABLE lhx (t INTEGER PRIMARY KEY, ci INTEGER)')
store.db.executemany('INSERT INTO lhx VALUES (?, ?)', rows)
a = store.query('SELECT ukday(t) d, COUNT(*), SUM(ci) FROM lhx GROUP BY d ORDER BY d')
b = store.query('SELECT u.d, COUNT(*), SUM(ci) FROM %s GROUP BY u.d ORDER BY u.d' % s.uk_days('lhx'))
lo, hi = s.uk_midnight_utc(date(2025, 6, 1)), s.uk_midnight_utc(date(2025, 11, 1))
c = store.query('SELECT ukday(t) d, COUNT(*) FROM lhx WHERE t >= %d AND t < %d GROUP BY d ORDER BY d' % (lo, hi))
d2 = store.query('SELECT u.d, COUNT(*) FROM %s WHERE u.d >= %d AND u.d < %d AND +t >= %d AND +t < %d GROUP BY u.d ORDER BY u.d'
                 % (s.uk_days('lhx'), lo, hi, lo, hi))
counts = {n for _, n, _ in b}
days_ok = a == b and c == d2 and counts == {46, 48, 50}
print('uk days table groups as ukday:', days_ok, '(%d days, period counts %s)' % (len(b), sorted(counts)))
plan = ' '.join(str(r[-1]) for r in store.query('EXPLAIN QUERY PLAN SELECT u.d, COUNT(*) FROM %s WHERE u.d >= %d AND u.d < %d AND +t >= %d '
                                                 'GROUP BY u.d' % (s.uk_days('lhx'), lo, hi, lo)))
plan_ok = plan.startswith('SEARCH u') and 'SEARCH lhx' in plan
print('uk days plan searches days then half hours:', plan_ok, plan)
bad += (not days_ok) + (not plan_ok)
sys.exit(1 if bad else 0)
