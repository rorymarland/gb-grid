"""The weather behind the grid, from Open-Meteo (no key; CC BY 4.0; free for non-commercial use,
10,000 calls a day, one call per location per request here).

Three British averages, hour by hour, from two days back to a week ahead (and 92 days back on
the first run):

  wind   wind speed 100 m up, about the height of a wind turbine's hub (m/s), at a dozen points
         among the wind farms, each weighted by the capacity of the farms nearest it
  temp   air temperature (°C) in each of Britain's nations and English regions, weighted by
         population (ONS mid-2022 estimates)
  sun    sunshine on the ground (global horizontal irradiance, W/m², the mean over the hour before
         the time given) in each of NESO's 14 regions, weighted by its share of solar output

Then the page sets them against what the grid did: wind farms' output against wind speed (a
power curve), demand against temperature, and solar output against sunshine, over the last 90
days.

The wind comes from Open-Meteo's default blend (best_match), not the Met Office's 2 km UKV model.
Checked in December 2026: each model's British wind at 100 m against Elexon's metered wind output
(FUELHH), a power curve fitted on 1 September to 16 October and scored on 17 October to 2
December. For hours already past UKV missed by 1,267 MW against the blend's 1,312 (3% better),
but for the forecast made the day before it missed by 1,485 MW against 1,361 (9% worse), and it
only reaches two days ahead. Open-Meteo has gusts only at 10 m, where across the wind points they
run at about 1.08 times the mean 100 m up (0.97 to 1.14 for most hours), so they say little
more about turbines cutting out than the hub-height wind already does."""

import json
import math
import time
import urllib.parse
from datetime import date, timedelta

from . import fetch
from .config import OPEN_METEO, log
from .fetch import FetchError, as_float
from .reference import PES_REGIONS, REGION_NAMES
from .timeutil import uk_clock, uk_day, uk_midnight_utc
from .units import map_point

FIRST_DAYS = 92             # history on the first run (Open-Meteo's most)
PAST_DAYS = 2
AHEAD_DAYS = 8              # today and a week ahead
KEEP = 100 * 86400
# Turbines stop to protect themselves when the wind averages over about 25 m/s for ten minutes
# (Ørsted; the exact cut-out speed and how quickly each model stops depend on the make)
CUT_OUT = 25.0
NEAR_CUT_OUT = 22.0         # an hourly forecast this close can still mean gusty ten-minute spells over 25

VARIABLES = {'wind': 'wind_speed_100m', 'temp': 'temperature_2m', 'sun': 'shortwave_radiation'}
# Asked for alongside wind speed, in the same request: where the wind blows from, in degrees
DIRECTION = 'wind_direction_100m'

# A wind drought: this many UK days running with wind farms averaging under this share of their
# capacity. From April 2018 to December 2026 that happened 7.5 times a year, and only 1.5 of those
# between October and March, when it matters most (NESO's outturns, checked December 2026).
DROUGHT_DAYS = 3
DROUGHT_SHARE = 15.0
COLD = 4.0                  # °C, a drought's average across Britain: about a cold winter's day

# Wind: points among Britain's wind farms. Each farm in the station list counts towards the
# nearest point, by capacity.
WIND_POINTS = [
    ('Moray Firth', 58.2, -3.0), ('the Highlands', 57.5, -4.6), ('off Aberdeen and Angus', 56.8, -1.9),
    ('the Central Belt and Southern Uplands', 55.6, -3.9), ('Dogger Bank', 54.8, 1.9), ('Hornsea', 53.9, 1.8),
    ('off Lincolnshire', 53.3, 0.8), ('East Anglia', 52.4, 2.2), ('the Thames estuary', 51.6, 1.4),
    ('the Irish Sea', 54.0, -3.6), ('Wales', 52.3, -3.6), ('off Sussex', 50.7, -0.3),
]
# Temperature: Britain's nations and English regions, by population (ONS mid-2022, millions)
TEMP_POINTS = [
    ('London', 51.51, -0.13, 8.87), ('South East', 51.25, -0.6, 9.38), ('East of England', 52.2, 0.4, 6.40),
    ('South West', 51.0, -3.0, 5.76), ('West Midlands', 52.48, -1.9, 6.02), ('East Midlands', 52.95, -1.15, 4.93),
    ('North West', 53.48, -2.24, 7.52), ('Yorkshire', 53.8, -1.55, 5.54), ('North East', 54.97, -1.6, 2.68),
    ('Wales', 51.6, -3.4, 3.13), ('Scotland', 55.9, -3.9, 5.45),
]
# Sunshine: a point in each of NESO's regions, by the PES ID Sheffield Solar uses for it
SUN_POINTS = {
    10: (52.4, 0.8), 11: (52.9, -1.2), 12: (51.51, -0.12), 13: (53.2, -3.2), 14: (52.45, -2.2), 15: (54.8, -1.6),
    16: (53.9, -2.6), 17: (57.3, -4.0), 18: (55.7, -3.6), 19: (51.2, 0.6), 20: (51.0, -1.5), 21: (51.75, -3.6),
    22: (50.7, -3.8), 23: (53.8, -1.2),
}


def nearest(points, lat, lon):
    """Index of the nearest (name, lat, lon, ...) point, on a flat projection (fine at these distances)."""
    scale = math.cos(math.radians(lat))
    return min(range(len(points)), key=lambda i: (points[i][1] - lat) ** 2 + ((points[i][2] - lon) * scale) ** 2)


def wind_weights(stations):
    """[(name, lat, lon, MW)] for the wind points, from the wind farms in the station list."""
    totals = [0.0] * len(WIND_POINTS)
    for st in stations:
        if st.get('fuel') == 'WIND' and st.get('capacity') and st.get('lat') is not None:
            totals[nearest(WIND_POINTS, st['lat'], st['lon'])] += st['capacity']
    if not any(totals):
        totals = [1.0] * len(WIND_POINTS)
    return [(p[0], p[1], p[2], w) for p, w in zip(WIND_POINTS, totals) if w > 0]


def sun_weights(store, now):
    """[(name, lat, lon, weight)] for each region, by its solar output (MWh) over the last week."""
    totals = dict(store.query("SELECT CAST(SUBSTR(k, 4) AS INTEGER), SUM(v) FROM hh WHERE k LIKE 'rpv%' AND t >= ? GROUP BY k",
                              (now - 7 * 86400,)))
    out = [(REGION_NAMES.get(PES_REGIONS.get(pes), str(pes)), lat, lon, totals.get(pes) or 0.0) for pes, (lat, lon) in SUN_POINTS.items()]
    if not any(w for *_, w in out):
        out = [(n, lat, lon, 1.0) for n, lat, lon, _ in out]
    return [p for p in out if p[3] > 0]


def weighted(series, weights):
    """{t: weighted mean} across locations. series: one {t: value} per location. Hours missing at
    some locations use the weights of those that have them."""
    sums, wsum = {}, {}
    for values, w in zip(series, weights):
        for t, v in values.items():
            if v is None:
                continue
            sums[t] = sums.get(t, 0.0) + v * w
            wsum[t] = wsum.get(t, 0.0) + w
    total = sum(weights)
    # Only hours where at least half the weight reported
    return {t: sums[t] / wsum[t] for t in sums if wsum[t] >= total / 2}


class Weather:
    def __init__(self, store, fleet=None):
        self.store = store
        self.fleet = fleet

    def points(self, kind, now):
        if kind == 'wind':
            return wind_weights(list(self.fleet.stations.values()) if self.fleet and self.fleet.stations else [])
        if kind == 'temp':
            return list(TEMP_POINTS)
        return sun_weights(self.store, now)

    def fetch(self, kind, points, past_days):
        """One request for every point; stores the weighted British value for each hour."""
        query = {'latitude': ','.join('%.3f' % p[1] for p in points), 'longitude': ','.join('%.3f' % p[2] for p in points),
                 'hourly': VARIABLES[kind] + (',' + DIRECTION if kind == 'wind' else ''), 'timeformat': 'unixtime', 'timezone': 'GMT',
                 'past_days': past_days, 'forecast_days': AHEAD_DAYS}
        if kind == 'wind':
            query['wind_speed_unit'] = 'ms'
        payload = fetch.get_json(OPEN_METEO + '/forecast?' + urllib.parse.urlencode(query), timeout=120)
        places = payload if isinstance(payload, list) else [payload]
        if len(places) != len(points) or not all(isinstance(p, dict) and isinstance(p.get('hourly'), dict) for p in places):
            raise FetchError('Unexpected response shape from Open-Meteo')
        series, each = [], []
        if kind == 'wind' and sum(p[3] for p in points) > len(points):
            # Each point's capacity, for the storm warnings (not the stand-in weights without a station list)
            self.store.set_meta('wind_point_mw', json.dumps({p[0]: round(p[3]) for p in points}))
        for point, place in zip(points, places):
            hourly = place['hourly']
            times, values = hourly.get('time') or [], hourly.get(VARIABLES[kind]) or []
            series.append({int(t): as_float(v) for t, v in zip(times, values)})
            if kind == 'wind':
                # Each point's own speed and direction, for the arrows on the map
                for t, v, d in zip(times, values, hourly.get(DIRECTION) or [None] * len(times)):
                    v, d = as_float(v), as_float(d)
                    if v is not None and d is not None:
                        each.append((point[0], int(t), round(v, 2), round(d % 360)))
        if each:
            self.store.write('INSERT OR REPLACE INTO wxp (p, t, v, d) VALUES (?, ?, ?, ?)', each, history=False)
        merged = weighted(series, [p[3] for p in points])
        digits = 1 if kind == 'sun' else 2
        rows = [(kind, t, round(v, digits)) for t, v in merged.items()]
        if rows:
            self.store.write('INSERT OR REPLACE INTO wx (k, t, v) VALUES (?, ?, ?)', rows, history=False)
        return len(rows)

    def poll(self):
        now = time.time()
        errors = []
        for kind in VARIABLES:
            first = self.store.scalar('SELECT MIN(t) FROM wx WHERE k = ?', (kind,))
            past = FIRST_DAYS if first is None or first > now - (FIRST_DAYS - 3) * 86400 else PAST_DAYS
            try:
                self.fetch(kind, self.points(kind, now), past)
            except FetchError as error:
                errors.append('%s: %s' % (kind, error))
        self.store.write('DELETE FROM wx WHERE t < ?', [(now - KEEP,)], history=False)
        self.store.write('DELETE FROM wxp WHERE t < ?', [(now - KEEP,)], history=False)
        if len(errors) == len(VARIABLES):
            raise FetchError('; '.join(errors))
        if errors:
            log.warning('[weather] %s', '; '.join(errors))


def wind_points(store, now):
    """The wind 100 m up at each of the wind points for the hour now, for the map's arrows:
    [{n, x, y, v (m/s), d (degrees it blows from), t}]. Nothing if the hour isn't in yet."""
    hour = int(now - now % 3600)
    where = {p[0]: map_point(p[1], p[2]) for p in WIND_POINTS}
    return [{'n': name, 'x': where[name][0], 'y': where[name][1], 'v': v, 'd': d, 't': hour}
            for name, v, d in store.query('SELECT p, v, d FROM wxp WHERE t = ? ORDER BY p', (hour,)) if name in where]


def point_capacity(store):
    """{wind point: MW of wind farms nearest it}, as of the last weather poll."""
    try:
        value = json.loads(store.get_meta('wind_point_mw') or '{}')
    except ValueError:
        return {}
    return {k: float(v) for k, v in value.items() if isinstance(v, (int, float))} if isinstance(value, dict) else {}


def storms(store, now, capacity=None):
    """Spells of wind near or over the speed at which turbines stop, at each wind point, from the
    hour now to a week ahead. Each spell is a run of hours at or over NEAR_CUT_OUT:
      {n, mw, start, end, peak, peak_t, hours_over, hours: [[t, m/s]], level: 'likely' if it reaches CUT_OUT else 'close'}
    (end is the end of the last hour). Also, for each hour with any, the wind farm capacity (MW)
    where the wind is over CUT_OUT and where it is close to it."""
    hour = int(now - now % 3600)
    capacity = point_capacity(store) if capacity is None else capacity
    known = {p[0] for p in WIND_POINTS}
    spells, current = [], None
    # From a day back, so a spell under way now keeps its start
    for name, t, v in store.query('SELECT p, t, v FROM wxp WHERE t >= ? AND t <= ? AND v >= ? ORDER BY p, t',
                                  (hour - 86400, hour + 7 * 86400, NEAR_CUT_OUT)):
        if name not in known:
            continue
        if current and current['n'] == name and t == current['end']:
            current['end'] = t + 3600
        else:
            current = {'n': name, 'start': t, 'end': t + 3600, 'peak': v, 'peak_t': t, 'hours_over': 0, 'hours': []}
            spells.append(current)
        current['hours'].append([t, round(v, 1)])
        if v > current['peak']:
            current['peak'], current['peak_t'] = v, t
        if v >= CUT_OUT:
            current['hours_over'] += 1
    spells = [sp for sp in spells if sp['end'] > hour]
    hours = {}
    for name, t, v in store.query('SELECT p, t, v FROM wxp WHERE t >= ? AND t <= ? AND v >= ?', (hour, hour + 7 * 86400, NEAR_CUT_OUT)):
        if name in known:
            entry = hours.setdefault(t, [0.0, 0.0])
            entry[0 if v >= CUT_OUT else 1] += capacity.get(name, 0.0)
    for sp in spells:
        sp['mw'] = round(capacity.get(sp['n'], 0.0))
        sp['peak'] = round(sp['peak'], 1)
        sp['level'] = 'likely' if sp['peak'] >= CUT_OUT else 'close'
    spells.sort(key=lambda sp: (sp['start'], -sp['peak']))
    # The hour with the most capacity over the cut-out speed (the first, if several tie)
    worst = max(sorted(hours.items()), key=lambda kv: (kv[1][0], kv[1][1], -kv[0]), default=None)
    return {'cut_out': CUT_OUT, 'near': NEAR_CUT_OUT, 'hour': hour, 'spells': spells,
            'hours': [[t, round(a), round(c)] for t, (a, c) in sorted(hours.items())],
            'worst': {'t': worst[0], 'over_mw': round(worst[1][0]), 'close_mw': round(worst[1][1])} if worst and worst[1][0] > 0 else None,
            'capacity_mw': round(sum(capacity.values()))}


def expected_share(curve, speed):
    """Wind farms' likely output (% of capacity) at a British wind speed, from the last 90 days' power
    curve (relations()['wind']['curve']): straight lines between the bins, level beyond the ends."""
    if speed <= curve[0][0]:
        return curve[0][1]
    for a, b in zip(curve, curve[1:]):
        if speed <= b[0]:
            return a[1] + (b[1] - a[1]) * (speed - a[0]) / (b[0] - a[0])
    return curve[-1][1]


def droughts(store, now, curve=None):
    """{days: [{d, share (%), temp}], spell: {start, end, days, share, temp, cold} or None}: each UK day's
    expected wind output from two days back to a week ahead, and the first run of DROUGHT_DAYS or more
    still days that isn't over. Days need 20 of their hours, so the part days at the ends don't count."""
    curve = cached_relations(store, now)['wind']['curve'] if curve is None else curve
    if len(curve) < 6:
        return {'days': [], 'spell': None}
    start = uk_midnight_utc(uk_clock(now)[0]) - PAST_DAYS * 86400
    days = {}
    for t, wind, temp in store.query("SELECT w.t, w.v, c.v FROM wx w LEFT JOIN wx c ON c.k = 'temp' AND c.t = w.t "
                                     "WHERE w.k = 'wind' AND w.t >= ? AND w.t < ? ORDER BY w.t", (start - 7200, now + 9 * 86400)):
        entry = days.setdefault(uk_day(t), [[], []])
        entry[0].append(expected_share(curve, wind))
        if temp is not None:
            entry[1].append(temp)
    out = [{'d': d.isoformat(), 'share': round(sum(s) / len(s), 1), 'temp': round(sum(c) / len(c), 1) if c else None}
           for d, (s, c) in sorted(days.items()) if len(s) >= 20]
    today, spell, run = uk_clock(now)[0].isoformat(), None, []
    for day in out + [None]:
        if day and day['share'] < DROUGHT_SHARE and (not run or date.fromisoformat(day['d']) - date.fromisoformat(run[-1]['d']) == timedelta(days=1)):
            run.append(day)
            continue
        if len(run) >= DROUGHT_DAYS and run[-1]['d'] >= today and not spell:
            temps = [r['temp'] for r in run if r['temp'] is not None]
            temp = round(sum(temps) / len(temps), 1) if temps else None
            spell = {'start': run[0]['d'], 'end': run[-1]['d'], 'days': len(run), 'share': round(sum(r['share'] for r in run) / len(run), 1),
                     'temp': temp, 'cold': temp is not None and temp < COLD}
        run = [day] if day and day['share'] < DROUGHT_SHARE else []
    return {'days': out, 'spell': spell, 'under': DROUGHT_SHARE}


# ---- the page ---------------------------------------------------------------------

def median(values):
    values = sorted(values)
    n = len(values)
    if not n:
        return None
    return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2


def binned(points, width, least=5):
    """[[middle of bin, median y, count]] for (x, y) points in bins `width` wide, where a bin has
    at least `least` points."""
    bins = {}
    for x, y in points:
        bins.setdefault(int(x // width), []).append(y)
    return [[round((b + 0.5) * width, 3), round(median(ys), 3), len(ys)] for b, ys in sorted(bins.items()) if len(ys) >= least]


def fit(points):
    """Least squares (slope, intercept) of y on x, or None with fewer than ten points."""
    n = len(points)
    if n < 10:
        return None
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    if sxx <= 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / sxx
    return slope, my - slope * mx


def thin(points, most):
    """Every nth point, so a scatter stays light."""
    if len(points) <= most:
        return points
    step = len(points) / most
    return [points[int(i * step)] for i in range(most)]


def hourly(store, sql, args):
    """{hour start: mean} of half-hourly rows (t, v) from a query."""
    sums = {}
    for t, v in store.query(sql, args):
        if v is not None:
            h = t - t % 3600
            sums.setdefault(h, []).append(v)
    return {h: sum(vs) / len(vs) for h, vs in sums.items() if len(vs) == 2}


def relations(store, now):
    """The last 90 days: wind farms against wind, demand against temperature, solar against sun."""
    start = now - 90 * 86400
    wx = {k: dict(store.query('SELECT t, v FROM wx WHERE k = ? AND t >= ? AND t <= ?', (k, start, now))) for k in VARIABLES}
    # Wind: what transmission wind farms made plus what they were turned down, as a share of their
    # capacity, over each hour, against the mean of the wind speeds at its start and its end
    avail = hourly(store, 'SELECT f.t, (l.wind + COALESCE(c.mwh, 0) * 2) * 1.0 / f.cap FROM fwind f JOIN lh l ON l.t = f.t '
                   'LEFT JOIN wcurt_hh c ON c.t = f.t WHERE f.t >= ? AND f.cap > 0 AND l.wind IS NOT NULL', (start,))
    wind_pts = []
    for h, share in sorted(avail.items()):
        a, b = wx['wind'].get(h), wx['wind'].get(h + 3600)
        if a is not None and b is not None:
            wind_pts.append((round((a + b) / 2, 2), round(share * 100, 1)))
    # Solar: output over the hour against the sunshine Open-Meteo gives for that hour (stamped at its end)
    solar = hourly(store, 'SELECT t, solar FROM lh WHERE t >= ?', (start,))
    # (daylight hours only: the dark ones would pile up at nothing)
    sun_pts = [(wx['sun'][h + 3600], round(mw / 1000, 2)) for h, mw in sorted(solar.items())
               if wx['sun'].get(h + 3600) is not None and (wx['sun'][h + 3600] >= 1 or mw >= 50)]
    # Demand: each UK day's mean national demand against its mean temperature, with weekends apart
    days = {}
    for t, act in store.query('SELECT t, act FROM fdemand WHERE t >= ? AND t < ?', (start, now)):
        days.setdefault(uk_clock(t)[0], [[], []])[0].append(act)
    for t, v in wx['temp'].items():
        d = uk_clock(t)[0]
        if d in days:
            days[d][1].append(v)
    temp_pts = []
    for d, (demand, temps) in sorted(days.items()):
        if len(demand) >= 46 and len(temps) >= 22:
            temp_pts.append([d.isoformat(), round(sum(temps) / len(temps), 1), round(sum(demand) / len(demand) / 1000, 2), d.weekday() >= 5])
    # Below 15.5 °C, heating takes over: how much each degree colder adds on a working day
    heating = fit([(p[1], p[2]) for p in temp_pts if not p[3] and p[1] < 15.5])
    return {
        'wind': {'points': thin(wind_pts, 1500), 'curve': binned(wind_pts, 1.0), 'n': len(wind_pts)},
        'sun': {'points': thin(sun_pts, 1500), 'curve': binned(sun_pts, 50.0), 'n': len(sun_pts)},
        'temp': {'points': temp_pts, 'per_degree': round(-heating[0], 2) if heating and heating[0] < 0 else None,
                 'n_fit': sum(1 for p in temp_pts if not p[3] and p[1] < 15.5)},
    }


def view(store, now, live=None):
    """What /api/weather returns. live: the /api/live payload, for the grid now."""
    hour = int(now - now % 3600)
    start, end = hour - PAST_DAYS * 86400, hour + 7 * 86400
    rows = {}
    for k, t, v in store.query('SELECT k, t, v FROM wx WHERE t >= ? AND t <= ? ORDER BY t', (start, end)):
        rows.setdefault(t, {})[k] = v
    if not rows:
        return {'ready': False}
    week = [[t, r.get('wind'), r.get('temp'), r.get('sun')] for t, r in sorted(rows.items())]

    def at(kind, t):
        return rows.get(t, {}).get(kind)
    # Sunshine is the mean over the hour before its time, so the hour now ends at the next hour
    current = {'wind': at('wind', hour), 'temp': at('temp', hour), 'sun': at('sun', hour + 3600), 'hour': hour}
    grid = None
    if live and live.get('sources'):
        src = {s['key']: s for s in live['sources']}
        grid = {'wind_gw': src.get('wind', {}).get('gw'), 'wind_tx_gw': (src.get('wind', {}).get('parts') or {}).get('transmission'),
                'solar_gw': src.get('solar', {}).get('gw'), 'demand_gw': live.get('demand_gw'), 't': live.get('time')}
    return {'ready': True, 'now': int(now), 'hour': hour, 'week': week, 'current': current, 'grid': grid,
            'storms': storms(store, now), 'droughts': droughts(store, now), 'relations': cached_relations(store, now)}


_cache = {}


def cached_relations(store, now):
    """relations(), worked out again only when its inputs change or the hour does."""
    key = (int(now // 3600), store.scalar('SELECT MAX(t) FROM wx'), store.scalar('SELECT MAX(t) FROM lh'),
           store.scalar('SELECT MAX(t) FROM fdemand'), store.scalar('SELECT COUNT(*) FROM wx'))
    hit = _cache.get(id(store))
    if hit and hit[0] == key:
        return hit[1]
    value = relations(store, now)
    _cache[id(store)] = (key, value)
    return value
