"""/api/ha and /api/ha/charge: a small, flat set of readings for Home Assistant (or anything else that
wants a number rather than a page). The pages' own payloads change as the pages do; these keys don't:
add to them, but don't rename or remove any without a new major version.

Everything comes from data the dashboard already holds, so polling these sends no requests upstream."""

import re
from datetime import date, datetime, timedelta, timezone

from .config import REGION_ID
from .reference import REGION_NAMES
from .timeutil import floor_to, local_epoch, uk_clock, uk_midnight_utc
from .weather import droughts

FRESH = 30 * 60             # generation older than this isn't "now", so those readings go blank
WINDOW_HOURS = 3
FLAT = 2                    # g/kWh: with less than this between the best and worst window, timing doesn't matter
LONGEST = 7 * 86400         # the longest charge that can be looked up


def iso_time(t):
    return None if t is None else datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')


def when(t, now):
    """'20:00 today', '02:30 tomorrow'."""
    (day, clock), today = uk_clock(t), uk_clock(now)[0]
    ahead = (day - today).days
    return clock + (' today' if ahead == 0 else ' tomorrow' if ahead == 1 else ' on ' + day.strftime('%A'))


# ---- the cleanest time ----------------------------------------------------------

def best_window(points, hours):
    """The cleanest run of `hours` in [(t, g/kWh)] half hours, as the Now page works it out: the earliest
    of equals, only where no half hour is missing. None when nothing is long enough."""
    length, best, worst = int(hours * 2), None, None
    for i in range(len(points) - length + 1):
        run = points[i:i + length]
        if run[-1][0] - run[0][0] != (length - 1) * 1800:
            continue
        average = sum(v for _, v in run) / length
        worst = average if worst is None else max(worst, average)
        if best is None or average < best['average'] - 0.01:
            best = {'start': run[0][0], 'end': run[0][0] + length * 1800, 'average': average}
    if best:
        best['flat'] = worst - best['average'] < FLAT
    return best


# ---- the readings -----------------------------------------------------------------

def readings(grid, now, hours=WINDOW_HOURS):
    slot = floor_to(now, 1800)
    live = grid.live()
    fresh = bool(live.get('time') and now - live['time'] < FRESH and live.get('sources'))
    share = {s['key']: s['pct'] for s in live['sources']} if fresh else {}
    power = {s['key']: s['gw'] for s in live['sources']} if fresh else {}

    def intensity(region):
        table = grid.carbon_table(region, slot, slot + 86400 - 1800)
        return [(t, v[0]) for t, v in sorted(table.items()) if v[0] is not None], table.get(slot)

    points, current = intensity(0)
    national = round(current[0]) if current and current[0] is not None else None
    index = current[1] if national is not None else None
    if national is None and fresh:
        national = (live.get('carbon') or {}).get('value')
    place, regional, regional_index = 'Great Britain', None, None
    if REGION_ID:
        region_points, region_now = intensity(REGION_ID)
        if region_now and region_now[0] is not None:
            regional, regional_index = round(region_now[0]), region_now[1]
    window = best_window(points, hours)
    if REGION_ID:
        # The electricity you use is your region's, so time things by that. But some regions (Scotland's,
        # most days) are near zero throughout while the rest of Britain burns gas: then go by Britain's,
        # as using less there at the dirty times leaves more to send south
        near = best_window(region_points, hours)
        if near and not (near['flat'] and window and not window['flat']):
            window, place = near, REGION_NAMES[REGION_ID]

    alerts = grid.alerts()
    margin, notices = alerts.get('margin') or {}, alerts.get('active') or []
    frequency = live.get('frequency') or {}
    recent = frequency.get('t') and now - frequency['t'] < FRESH
    price = live.get('price') or {}
    body = {
        'updated': iso_time(live.get('time')),
        'fresh': fresh,
        'carbon': national,
        'carbon_index': index,
        'region': REGION_NAMES.get(REGION_ID) if REGION_ID else None,
        'region_carbon': regional,
        'region_carbon_index': regional_index,
        'greenest_place': place,
        'greenest_hours': hours,
        'greenest_start': iso_time(window['start']) if window else None,
        'greenest_end': iso_time(window['end']) if window else None,
        'greenest_carbon': round(window['average']) if window else None,
        'greenest_now': None if not window else bool(window['flat'] or window['start'] <= slot),
        'greenest_flat': window['flat'] if window else None,
        'demand_gw': live.get('demand_gw') if fresh else None,
        'wind_gw': power.get('wind'),
        'low_carbon_percent': live['groups']['low_carbon'] if fresh else None,
        'fossil_percent': live['groups']['fossil'] if fresh else None,
    }
    for key in ('wind', 'solar', 'hydro', 'nuclear', 'biomass', 'gas', 'imports'):
        body[key + '_percent'] = share.get(key)
    body.update({
        'price': price.get('value'),
        'frequency': frequency.get('hz') if recent else None,
        'spare_mw': margin.get('min'),
        'spare_at': iso_time(margin.get('min_t')),
        'spare_level': margin.get('label'),
        'alert': bool(notices),
        'alert_title': notices[0]['title'] if notices else None,
    })
    spell = droughts(grid.store, now)['spell']
    body.update({'wind_drought': bool(spell), 'wind_drought_start': spell and spell['start'], 'wind_drought_end': spell and spell['end'],
                 'wind_drought_cold': bool(spell and spell['cold'])})
    body['briefing'] = briefing(grid, body, window, now)
    return body


def briefing(grid, body, window, now):
    """The next day in two or three sentences, for a morning message."""
    out = []
    if body['carbon'] is not None:
        out.append('Britain’s electricity is at %d g/kWh%s%s.' % (
            body['carbon'], ', which is ' + body['carbon_index'] if body['carbon_index'] else '',
            ', and %s’s at %d' % (body['region'], body['region_carbon']) if body['region_carbon'] is not None else ''))
    where = '' if body['greenest_place'] == 'Great Britain' and not body['region'] else ' in ' + body['greenest_place']
    if window and window['flat']:
        out.append('It stays near %d g/kWh%s for the next day, so there’s no better time to wait for.' % (round(window['average']), where))
    elif window:
        one = body['greenest_hours'] == 1
        same_day = uk_clock(window['start'])[0] == uk_clock(window['end'])[0]
        out.append('The cleanest %s%s in the next day %s %s to %s, at about %d g/kWh.'
                   % ('hour' if one else '%d hours' % body['greenest_hours'], where, 'is' if one else 'are',
                      uk_clock(window['start'])[1] if same_day else when(window['start'], now), when(window['end'], now),
                      round(window['average'])))
    # Wind for the rest of today, or tomorrow once most of today has gone
    today = uk_clock(now)[0]
    start, end = now, uk_midnight_utc(today + timedelta(days=1))
    word = 'today' if uk_clock(now)[1] < '09:00' else 'for the rest of today'
    if end - now < 6 * 3600:
        word, start, end = 'tomorrow', end, uk_midnight_utc(today + timedelta(days=2))
    wind = [(t, v) for t, v in (grid.outlook.wind if grid.outlook else []) if start <= t < end and v is not None]
    if len(wind) >= 4:
        peak = max(wind, key=lambda p: p[1])
        out.append('Britain’s wind farms are forecast to average %.0f GW %s, peaking at %.0f GW around %s.'
                   % (sum(v for _, v in wind) / len(wind) / 1000, word, peak[1] / 1000, uk_clock(peak[0])[1]))
    if body['wind_drought']:
        last = date.fromisoformat(body['wind_drought_end'])
        out.append('%s wind drought is %s until %s.' % ('A cold' if body['wind_drought_cold'] else 'A',
                   'here' if body['wind_drought_start'] <= today.isoformat() else 'forecast from %s' % date.fromisoformat(body['wind_drought_start']).strftime('%A'), last.strftime('%A')))
    if body['alert']:
        out.append('NESO has a notice in force: %s.' % body['alert_title'])
    elif body['spare_level'] and body['spare_level'].lower() in ('tight', 'very tight'):
        out.append('Spare capacity looks %s, lowest at %s.' % (body['spare_level'].lower(), when(grid.margin_summary()['min_t'], now)))
    return ' '.join(out)


# ---- the carbon of a charge --------------------------------------------------------

def read_time(text):
    """A Unix time, or an ISO date and time. Without an offset it's UK time. An unescaped '+01:00' arrives
    from a URL as ' 01:00', so a space there counts as the plus it was. None if it isn't a time."""
    text = (text or '').strip()
    if re.fullmatch(r'\d{9,11}(\.\d+)?', text):
        return float(text)
    m = re.fullmatch(r'(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d(?::\d\d)?)(?:\.\d+)?(Z|[ +-]\d\d:?\d\d)?', text)
    if not m:
        return None
    try:
        parsed = datetime.fromisoformat(m.group(1) + 'T' + m.group(2))
        if not m.group(3):
            return local_epoch(parsed.date(), parsed.hour, parsed.minute) + parsed.second
        offset = 0
        if m.group(3) != 'Z':
            digits = m.group(3)[1:].replace(':', '')
            offset = (int(digits[:2]) * 3600 + int(digits[2:]) * 60) * (-1 if m.group(3)[0] == '-' else 1)
        return parsed.replace(tzinfo=timezone.utc).timestamp() - offset
    except ValueError:
        return None


def charge(store, now, start_text, end_text, kwh_text=None, region_text=None):
    """(status, body): the average carbon intensity between two times, weighted by how much of each half
    hour the charge covered, and with kwh the CO2 it comes to. One source is used for the whole charge,
    the first that has all of it: the region's figures, then Great Britain's."""
    start, end = read_time(start_text), read_time(end_text)
    if start is None or end is None:
        return 400, {'error': 'start and end should be Unix times or ISO dates and times, such as 2026-12-22T18:30:00Z'}
    if end <= start or end - start > LONGEST:
        return 400, {'error': 'end should be after start, by no more than seven days'}
    if end > now + 60:
        return 400, {'error': 'end is in the future'}
    kwh = None
    if kwh_text:
        try:
            kwh = float(kwh_text)
        except ValueError:
            kwh = -1
        if not 0 <= kwh < 1e6:
            return 400, {'error': 'kwh should be a number of kilowatt hours'}
    region = REGION_ID
    if region_text:
        if not region_text.isdigit() or int(region_text) > 18:
            return 400, {'error': 'region should be 1 to 17, or 0 for Great Britain'}
        region = int(region_text) % 18
    first, last = floor_to(start, 1800), end
    weights = {t: min(end, t + 1800) - max(start, t) for t in range(first, int(last) + 1, 1800) if t < end}
    sources = []
    if region:
        name = REGION_NAMES[region]
        sources += [(name, 'SELECT t, COALESCE(actual, forecast) FROM ci WHERE region = %d AND t >= ? AND t < ?' % region),
                    (name, 'SELECT t, v FROM reg WHERE region = %d AND t >= ? AND t < ?' % region)]
    sources += [('Great Britain', 'SELECT t, COALESCE(actual, forecast) FROM ci WHERE region = 0 AND t >= ? AND t < ?'),
                # NESO's forecast record, whose outturns match the Carbon Intensity API; the historic mix's own
                # column is only for before 2018, as it ran 12 to 24% above the API from March 2026 (checked December 2026)
                ('Great Britain', 'SELECT t, act FROM fci WHERE t >= ? AND t < ?'),
                ('Great Britain', 'SELECT t, ci FROM lh WHERE ci > 0 AND t >= ? AND t < ?')]
    if region:              # a region can be near zero while Britain isn't, so give both
        national = charge(store, now, start_text, end_text, kwh_text, '0')[1]
    best = None
    for name, sql in sources:
        found = {t: v for t, v in store.query(sql, (first, end)) if v is not None and t in weights}
        covered = sum(weights[t] for t in found) / (end - start)
        if found and (best is None or covered > best[0] + 1e-9):
            best = (covered, name, sum(weights[t] * v for t, v in found.items()) / sum(weights[t] for t in found))
        if covered > 0.999:
            break
    if not best:
        return 404, {'error': 'no carbon intensity is kept for then'}
    covered, name, average = best
    body = {'start': iso_time(start), 'end': iso_time(end), 'carbon': round(average, 1), 'place': name,
            'covered': round(covered, 3), 'kwh': kwh, 'kg': None if kwh is None else round(kwh * average / 1000, 3)}
    body.update({'gb_carbon': national.get('carbon'), 'gb_kg': national.get('kg')} if region
                else {'gb_carbon': body['carbon'], 'gb_kg': body['kg']})
    return 200, body
