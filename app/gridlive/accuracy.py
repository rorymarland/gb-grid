"""How accurate the dashboard's own figures are.

Most of what the dashboard shows is NESO's or Elexon's own published figures. A few it has to
work out while it waits for the real thing; this keeps, for each half hour, what it showed, so the
Forecasts page can score it once the real figure arrives:

  ci_live    carbon intensity now: NESO's Carbon Intensity API figure for the half hour, against
             the figure NESO settles on, a day or two later (see longterm.correct_carbon)
  ci_own     the dashboard's own carbon intensity from the live mix, imports at the neighbours'
             live figures, against the same

And for the Map: each station's modelled output for each half hour (st_hh, from the five-minute
st table, which is only kept for HISTORY_DAYS), against what Elexon later says its units metered,
B1610, published about a week after the day. Eight half hours a day are compared (one Elexon
request each, about a megabyte, every unit in the country), which is plenty for a score.

Wind from small farms on local networks isn't here, though it's the biggest figure the dashboard
takes on trust: NESO's "outturn" for it, in the Demand Data Update, is NESO's own estimate after
the event, within 1% of its forecast (17 MW in a month's backtest, December 2026), so there is
nothing independent to score it, or anything better, against. A nowcast that scaled NESO's
forecast by how the big wind farms ran against theirs did worse, as they run below their forecast
largely because NESO turns them down for constraints."""

import time
from datetime import date, timedelta

from . import fetch
from .config import ELEXON
from .fetch import FetchError
from .neighbours import country_carbon
from .timeutil import floor_to, settlement_periods, settlement_start, uk_day, uk_midnight_utc
from .units import short_unit_id

SCORE_DAYS = 30
BACK = 6 * 3600                  # how far back each poll looks for half hours to keep
KINDS = ('ci_live', 'ci_own')
METERED_PERIODS = (6, 12, 18, 24, 30, 36, 42, 48)   # the half hours of each day compared with Elexon's meters
METERED_LAG = 6                  # days: Elexon's B1610 for a day is out about this long after it
METERED_PER_POLL = 2             # requests to Elexon a poll at most
KEEP_STATIONS = 21               # days of the Map's half-hourly estimates kept
KEEP_METERED = 60


class Accuracy:
    def __init__(self, store, grid):
        self.store = store
        self.grid = grid

    def own_carbon(self, h):
        """The dashboard's own carbon intensity for half hour h, from the five-minute mix, with
        imports at the neighbours' live figures; None without enough of the mix."""
        generation = self.grid.load_generation(h, h + 1500)
        if len(generation) < 4:
            return None
        codes = set().union(*generation.values())
        fuels = {c: sum(g.get(c, 0.0) for g in generation.values()) / len(generation) for c in codes}
        wind, solar, _, _ = self.grid.load_embedded(h, h + 1800)
        carbon = {c: d['v'] for c, d in country_carbon(self.store, h + 900).items()}
        m = self.grid.mix(fuels, wind.get(h), solar.get(h), carbon)
        return m['carbon_estimate']

    def keep(self, now):
        """Keep each finished half hour's figures, once; fill in outcomes as they arrive."""
        done = floor_to(now, 1800)
        rows = []
        have = {(k, t) for k, t in self.store.query('SELECT kind, t FROM fsnap WHERE kind IN (%s) AND t >= ?' % ','.join('?' * len(KINDS)),
                                                     (*KINDS, done - BACK))}
        api = dict(self.store.query('SELECT t, actual FROM ci WHERE region = 0 AND t >= ? AND t < ? AND actual IS NOT NULL', (done - BACK, done)))
        for h in range(done - BACK, done, 1800):
            if ('ci_live', h) not in have and h in api:
                rows.append(('ci_live', h, round(api[h], 1), int(now)))
            if ('ci_own', h) not in have:
                v = self.own_carbon(h)
                if v is not None:
                    rows.append(('ci_own', h, round(v, 1), int(now)))
        if rows:
            self.store.write('INSERT OR IGNORE INTO fsnap (kind, t, fc, made) VALUES (?, ?, ?, ?)', rows, history=False)
            self.store.write('INSERT OR IGNORE INTO meta (k, v) VALUES (?, ?)',
                             [('fsnap_since_' + kind, str(int(now))) for kind in sorted({r[0] for r in rows})], history=False)
        # Outcomes: NESO's settled carbon intensity, followed if NESO (or a correction) changes it
        self.store.write("UPDATE fsnap SET act = (SELECT ci FROM lh WHERE lh.t = fsnap.t) WHERE kind IN ('ci_live', 'ci_own') "
                         "AND EXISTS (SELECT 1 FROM lh WHERE lh.t = fsnap.t AND lh.ci > 0 AND lh.ci IS NOT fsnap.act)", [()], history=False)
        return len(rows)

    # ---- the Map against Elexon's meters --------------------------------------------------

    def keep_stations(self, now):
        """Each station's mean modelled output for each finished half hour, from the five-minute
        estimates (four of the six at least), kept longer than they are."""
        done = floor_to(now, 1800)
        rows = []
        for h in range(done - BACK, done, 1800):
            rows += [(h, sid, round(mw, 1)) for sid, mw, n in self.store.query(
                'SELECT id, AVG(mw), COUNT(*) FROM st WHERE t >= ? AND t < ? GROUP BY id', (h, h + 1800)) if n >= 4]
        if rows:
            self.store.write('INSERT OR IGNORE INTO st_hh (t, id, mw) VALUES (?, ?, ?)', rows, history=False)
        self.store.write('DELETE FROM st_hh WHERE t < ?', [(now - KEEP_STATIONS * 86400,)], history=False)
        self.store.write('DELETE FROM st_met WHERE t < ?', [(now - KEEP_METERED * 86400,)], history=False)

    def station_of(self, item):
        """The station a B1610 row's unit belongs to, as the Map places it."""
        elexon = str(item.get('bmUnit') or '')
        unit = str(item.get('nationalGridBmUnitId') or '') or short_unit_id(elexon)
        units = getattr(self.grid, 'units', None)
        fleet = getattr(self.grid, 'fleet', None)
        if not fleet:
            return None
        ref = units.reference.get(unit) if units else None
        return fleet.resolve(unit, elexon, ref)

    def next_period(self, now):
        """(day, period) of the next half hour to compare, or None: the pointer in meta, starting at
        the first day with the Map's estimates kept."""
        try:
            day, period = (self.store.get_meta('b1610_next') or '').split('/')
            day, period = date.fromisoformat(day), int(period)
        except ValueError:
            first = self.store.scalar('SELECT MIN(t) FROM st_hh')
            if first is None:
                return None
            day, period = uk_day(first), METERED_PERIODS[0]
        if day > uk_day(now) - timedelta(days=METERED_LAG):
            return None
        return day, period

    def advance(self, day, period):
        later = [p for p in METERED_PERIODS if p > period and p <= settlement_periods(day)]
        nxt = (day, later[0]) if later else (day + timedelta(days=1), METERED_PERIODS[0])
        self.store.set_meta('b1610_next', '%s/%d' % (nxt[0].isoformat(), nxt[1]))

    def compare_metered(self, now):
        """Fetch Elexon's metered output for the next half hours due, and keep it for each station
        the Map had an estimate for then. Returns how many half hours were done."""
        done = 0
        while done < METERED_PER_POLL:
            due = self.next_period(now)
            if due is None:
                return done
            day, period = due
            t = settlement_start(day, period)
            estimated = {sid for (sid,) in self.store.query('SELECT id FROM st_hh WHERE t = ?', (t,))}
            if not estimated:
                self.advance(day, period)
                continue
            url = ELEXON + '/datasets/B1610?settlementDate=%s&settlementPeriod=%d&format=json' % (day.isoformat(), period)
            items = (fetch.get_json(url, timeout=120) or {}).get('data') or []
            if not items:
                return done          # not published yet: try again next time
            metered = {}
            for item in items:
                try:
                    mwh = float(item.get('quantity'))
                except (TypeError, ValueError):
                    continue
                sid = self.station_of(item)
                if sid in estimated:
                    metered[sid] = metered.get(sid, 0.0) + 2 * mwh      # MWh in the half hour, as MW
            if metered:
                self.store.write('INSERT OR REPLACE INTO st_met (t, id, mw) VALUES (?, ?, ?)',
                                 [(t, sid, round(mw, 1)) for sid, mw in metered.items()], history=False)
                self.store.write('INSERT OR IGNORE INTO meta (k, v) VALUES (?, ?)', [('fsnap_since_map', str(int(now)))], history=False)
            self.advance(day, period)
            done += 1
        return done

    def poll(self):
        now = time.time()
        self.keep(now)
        self.keep_stations(now)
        try:
            self.compare_metered(now)
        except FetchError as error:
            raise FetchError('Elexon’s metered output (B1610): %s' % error)


# ---- the page (a section of /api/forecasts) ---------------------------------------------------

PAIRS = [
    {'key': 'ci', 'title': 'Carbon intensity, now', 'unit': 'g/kWh',
     'kinds': [('ci_live', 'NESO’s live figure, as on the Overview'), ('ci_own', 'The dashboard’s own, from the mix')],
     'outcome': 'the carbon intensity NESO settles on, a day or two later'},
]


def pair_rows(store, pair, start, end):
    """[(t, first figure, second figure, outcome)] for the half hours both have an outcome for."""
    (a, _), (b, _) = pair['kinds']
    return store.query('SELECT x.t, x.fc, y.fc, x.act FROM fsnap x JOIN fsnap y ON y.kind = ? AND y.t = x.t AND y.act IS NOT NULL '
                       'WHERE x.kind = ? AND x.act IS NOT NULL AND x.t >= ? AND x.t < ? ORDER BY x.t', (b, a, start, end))


def pair_score(rows, i):
    if not rows:
        return None
    errors = [r[i] - r[3] for r in rows]
    return {'mae': round(sum(abs(e) for e in errors) / len(errors), 1), 'bias': round(sum(errors) / len(errors), 1),
            'mean': round(sum(r[3] for r in rows) / len(rows), 1)}


def estimates_view(store, now):
    out = []
    for pair in PAIRS:
        kinds = [k for k, _ in pair['kinds']]
        since = [store.get_meta('fsnap_since_' + k) for k in kinds]
        kept = store.scalar('SELECT COUNT(*) FROM fsnap WHERE kind = ?', (kinds[0],)) or 0
        rows = pair_rows(store, pair, now - SCORE_DAYS * 86400, now)
        item = {'key': pair['key'], 'title': pair['title'], 'unit': pair['unit'], 'outcome': pair['outcome'],
                'since': min(int(v) for v in since if v) if any(since) else None, 'kept': kept, 'n': len(rows),
                'figures': [{'kind': k, 'label': label, 'score': pair_score(rows, i + 1)} for i, (k, label) in enumerate(pair['kinds'])],
                'latest': store.scalar('SELECT MAX(t) FROM fsnap WHERE kind = ? AND act IS NOT NULL', (kinds[0],))}
        # The latest UK day with outcomes for most of its half hours, to draw
        if rows:
            day = uk_day(rows[-1][0])
            for _ in range(3):
                day_rows = pair_rows(store, pair, uk_midnight_utc(day), uk_midnight_utc(day) + 86400 + 3600)
                day_rows = [r for r in day_rows if uk_day(r[0]) == day]
                if len(day_rows) >= 40:
                    item['day'] = {'d': day.isoformat(), 'series': [list(r) for r in day_rows]}
                    break
                day = day.fromordinal(day.toordinal() - 1)
        out.append(item)
    return out


CATEGORY_NAMES = {'wind': 'Wind farms', 'gas': 'Gas', 'nuclear': 'Nuclear', 'biomass': 'Biomass', 'hydro': 'Hydro',
                  'storage': 'Batteries and pumped storage', 'solar': 'Solar farms', 'other': 'Other'}


def map_view(store, fleet, now):
    """How far the Map's station outputs were from what the stations metered, over the last
    SCORE_DAYS days: overall and by kind, as a share of what they metered, and the stations the
    Map was furthest out on."""
    stations = getattr(fleet, 'stations', {}) or {}
    rows = store.query('SELECT e.t, e.id, e.mw, m.mw FROM st_hh e JOIN st_met m ON m.id = e.id AND m.t = e.t WHERE e.t >= ?',
                       (now - SCORE_DAYS * 86400,))
    since = store.get_meta('fsnap_since_map')
    item = {'key': 'map', 'title': 'Each power station on the Map', 'since': int(since) if since else None,
            'kept': store.scalar('SELECT COUNT(DISTINCT t) FROM st_hh') or 0, 'n': len({r[0] for r in rows}),
            'outcome': 'what Elexon says each station’s units metered, about a week later, for eight half hours a day',
            'pending': store.get_meta('b1610_next')}
    if not rows:
        return item
    groups, by_station = {}, {}
    for t, sid, est, met in rows:
        cat = (stations.get(sid) or {}).get('cat', 'other')
        for key in (cat, 'all'):
            g = groups.setdefault(key, [0.0, 0.0, 0.0, 0])
            g[0] += abs(est - met)
            g[1] += abs(met)
            g[2] += est - met
            g[3] += 1
        s = by_station.setdefault(sid, [0.0, 0.0, 0.0, 0])
        s[0] += abs(est - met)
        s[1] += est
        s[2] += met
        s[3] += 1

    def share(g):
        return round(g[0] / g[1], 4) if g[1] > 0 else None
    item['all'] = {'share': share(groups['all']), 'bias': round(groups['all'][2] / groups['all'][3], 1), 'stations': len(by_station)}
    item['kinds'] = [{'cat': cat, 'name': CATEGORY_NAMES.get(cat, cat), 'share': share(g), 'bias': round(g[2] / g[3], 1),
                      'mean': round(g[1] / g[3], 1)}
                     for cat, g in sorted(groups.items(), key=lambda kv: -kv[1][1]) if cat != 'all' and g[1] > 0]
    worst = sorted(by_station.items(), key=lambda kv: -kv[1][0])[:6]
    item['worst'] = [{'id': sid, 'name': (stations.get(sid) or {}).get('name', str(sid)), 'est': round(s[1] / s[3]), 'met': round(s[2] / s[3]),
                      'miss': round(s[0] / s[3])} for sid, s in worst]
    return item
