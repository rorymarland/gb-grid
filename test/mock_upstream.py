#!/usr/bin/env python3
"""Mock of every upstream API the dashboard uses, with consistent synthetic data.

Response shapes follow the real services (as used by Kate Morley's production
code and the published API docs), so the dashboard's parsers are exercised
end to end. Values are deterministic functions of time.
"""
import csv
import hashlib
import json
import math
import os
import re
import sys
import struct
import time as _clock
import urllib.parse
import zlib
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, sys.argv[2] if len(sys.argv) > 2 else '.')
from server import settlement_start, uk_midnight_utc  # noqa: E402  (reuse the code under test only for labels)

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9100
INTER = ['INTFR', 'INTIRL', 'INTNED', 'INTEW', 'INTNEM', 'INTIFA2', 'INTNSL', 'INTELEC', 'INTVKL', 'INTGRNL']
FAIL = set()  # names of endpoints to fail, set via /control?fail=...
MODE = {'region': 'normal', 'warn': 'none'}  # /control?region=normal|zero|low|empty|allregions&warn=none|emn|cancelled|nrapm


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def iso_min(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%MZ')


def parse(value):
    d = datetime.fromisoformat(value.strip())
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


def hour_of_day(t):
    return ((t % 86400) / 3600.0)


def solar_mw(t):
    h = hour_of_day(t)
    if h < 7.3 or h > 16.2:
        return 0.0
    return 3200.0 * math.sin(math.pi * (h - 7.3) / 8.9) ** 1.6 * (0.75 + 0.25 * math.sin(t / 7000.0))


def wind_total(t):
    return 9000 + 5500 * math.sin(t / 41000.0) + 1800 * math.sin(t / 9000.0 + 1.3)


def demand_mw(t):
    h = hour_of_day(t)
    base = 27000 + 6000 * math.sin(math.pi * (h - 6) / 14) if 6 <= h <= 20 else 23500
    return base + 2500 * math.exp(-((h - 17.5) ** 2) / 2.0)



HISTORY_START = int(datetime(2009, 1, 1, tzinfo=timezone.utc).timestamp())
COAL_END = int(datetime(2024, 9, 30, tzinfo=timezone.utc).timestamp())


def history_row(t):
    """A synthetic half hour of NESO's historic generation mix since 2009."""
    year = 2009 + (t - HISTORY_START) / (365.25 * 86400)
    season = math.cos(2 * math.pi * (t % 31557600) / 31557600)  # +1 in January
    demand = (demand_mw(t) * 1.25) * (1 - 0.012 * (year - 2009)) * (1 + 0.12 * season)
    gust = 0.55 + 0.45 * math.sin(t / 41000.0) + 0.25 * math.sin(t / 9000.0 + 1.3) + 0.2 * season
    wind = max(80.0, (250 + 52 * (year - 2009) ** 2.0) * max(0.05, gust))
    wind_emb = wind * 0.16
    solar = solar_mw(t) * min(1.4, max(0.0, (year - 2011) / 9.0)) * (1.1 - 0.5 * season)
    nuclear = 7600 - 170 * (year - 2009) + 400 * math.sin(t / 900000.0)
    coal = 0.0 if t >= COAL_END else max(0.0, 15500 * min(1.0, (2017.0 - year) / 5.0) * (1 + 0.15 * season)) if year < 2017 else 400.0 * (1 + season)
    biomass = min(3300.0, max(0.0, 400 * (year - 2012)))
    hydro = 330 + 120 * math.sin(t / 15000.0)
    imports = 1500 + 300 * (year - 2009) * (0.6 + 0.4 * math.sin(t / 20000.0))
    other = 350.0
    storage = max(0.0, 600 * math.sin(math.pi * (hour_of_day(t) - 16) / 6)) if 16 <= hour_of_day(t) <= 22 else 0.0
    gas = max(1200.0, demand - wind - wind_emb - solar - nuclear - coal - biomass - hydro - imports - other - storage)
    generation = gas + coal + nuclear + wind + wind_emb + hydro + imports + biomass + other + solar + storage
    ci = (gas * 394 + coal * 937 + other * 300 + imports * 180 + biomass * 120) / generation
    return {'DATETIME': datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'),
            'GAS': round(gas), 'COAL': round(coal), 'NUCLEAR': round(nuclear), 'WIND': round(wind), 'WIND_EMB': round(wind_emb),
            'HYDRO': round(hydro), 'IMPORTS': round(imports), 'BIOMASS': round(biomass), 'OTHER': round(other),
            'SOLAR': round(solar), 'STORAGE': round(storage), 'GENERATION': round(generation), 'CARBON_INTENSITY': round(ci)}


# NESO's inertia: one resource a financial year from 2017-2018, paused this many days ago
INERTIA_PAUSED_DAYS = 112
INERTIA_ASKED = []
INERTIA_NOTES = ['This dataset contains an estimate of the outturn inertia. NOTE: Updates to the System Inertia dataset have been temporarily paused while we review and validate the most appropriate data available.']
_inertia_cache = {}


def inertia_mock(t):
    """GVA·s for a half hour: mostly the spinning plant in history_row, as NESO's figures are."""
    row = history_row(t)
    sync = (row['GAS'] + row['COAL'] + row['NUCLEAR'] + row['BIOMASS'] + row['HYDRO'] + row['STORAGE']) / 1000.0
    return round(32 + 6.2 * sync - 0.8 * row['IMPORTS'] / 1000.0 + 6 * math.sin(t / 7000.0))


def inertia_end():
    """The UK day after NESO's last figure."""
    return datetime.fromtimestamp(_clock.time() - INERTIA_PAUSED_DAYS * 86400, timezone.utc).date()


def inertia_resources():
    today = datetime.fromtimestamp(_clock.time(), timezone.utc).date()
    last_fy = today.year if today.month >= 4 else today.year - 1
    out = []
    for fy in range(2017, last_fy + 1):
        current = fy == last_fy
        out.append({'id': 'in-%d' % fy, 'name': 'GB System Inertia - %d-%d' % (fy, fy + 1), 'datastore_active': True,
                    'created': '%d-04-10T09:00:00' % fy,
                    'last_modified': (inertia_end().isoformat() + 'T14:01:47') if current or inertia_end() < date(fy + 1, 4, 1)
                    else '%d-04-11T07:51:13' % (fy + 1)})
    out.insert(3, {'id': 'in-cost', 'name': 'GB System Inertia Costs', 'datastore_active': True, 'last_modified': '2026-01-01T00:00:00'})
    return out


def inertia_records(fy):
    """A financial year of half hours, as NESO lays them out: 2017 to 2020 with midnight on the date."""
    end = min(date(fy + 1, 4, 1), inertia_end())
    key = (fy, end)
    if key not in _inertia_cache:
        records, day = [], date(fy, 4, 1)
        while day < end:
            periods = int((uk_midnight_utc(day + timedelta(days=1)) - uk_midnight_utc(day)) // 1800)
            for sp in range(1, periods + 1):
                v = inertia_mock(settlement_start(day, sp))
                records.append({'_id': len(records) + 1, 'Settlement Date': day.isoformat() + ('T00:00:00' if fy < 2021 else ''),
                                'Settlement Period': sp, 'Outturn Inertia': v, 'Market Provided Inertia': v - 9})
            day += timedelta(days=1)
        _inertia_cache[key] = records
    return _inertia_cache[key]


# NESO's TEC register: a few hundred projects, built and queuing
TEC_VERSION = ['2026-11-13T16:45:18.918641']
TEC_ASKED = []
TEC_TYPES = ['Energy Storage System', 'Energy Storage System;PV Array (Photo Voltaic/solar)', 'Wind Onshore', 'Wind Offshore',
             'Energy Storage System;Wind Onshore', 'CCGT (Combined Cycle Gas Turbine)', 'Energy Storage System;PV Array (Photo Voltaic/solar);Wind Onshore',
             'Demand;Energy Storage System', 'Hydro', 'Pump Storage', 'Reactive Compensation', 'Nuclear', 'Biomass', 'OCGT (Open Cycle Gas Turbine)']
TEC_STATUS = ['Scoping', 'Scoping', 'Scoping', 'Awaiting Consents', 'Consents Approved', 'Under Construction/Commissioning', 'Built', 'Built']


def tec_records():
    """Projects whose dates run from a year ago to 2039, sized by kind, deterministic."""
    today = datetime.fromtimestamp(_clock.time(), timezone.utc).date()
    out = []
    for i in range(400):
        kind = TEC_TYPES[(i * 3) % len(TEC_TYPES)]
        status = TEC_STATUS[(i * 5) % len(TEC_STATUS)]
        size = {'Wind Offshore': 1200, 'Nuclear': 1600, 'CCGT (Combined Cycle Gas Turbine)': 900, 'Pump Storage': 600}.get(kind, 50 + (i * 37) % 450)
        built = status == 'Built'
        eff = None if i % 23 == 0 else (today + timedelta(days=(i * 97) % 4900 - 365)).isoformat()
        out.append({'_id': i + 1, 'Project Name': 'Mock %s project %d' % (kind.split(' ')[0].split(';')[0], i),
                    'Customer Name': 'MOCK ENERGY %d LIMITED' % (i % 40), 'Connection Site': 'Mock %d 400kV Substation' % (i % 60),
                    'Stage': None, 'MW Connected': float(size if built else 0), 'MW Increase / Decrease': float(0 if built and i % 3 else (size if not built else 100)),
                    'Cumulative Total Capacity (MW)': float(size if built else size), 'MW Effective From': eff,
                    'Project Status': status, 'Agreement Type': 'Embedded' if i % 6 == 0 else 'Direct Connection',
                    'HOST TO': ['NGET', 'SPT', 'SHET', 'OFTO'][i % 4], 'Plant Type': kind, 'Project ID': 'a0l%06d' % i,
                    'Project Number': 'PRO-%06d' % i, 'Gate': None if built or i % 4 == 0 else (2 if i % 9 == 0 else 1)})
    return out


def fuels(t):
    wind_tx = wind_total(t) * 0.82
    emb_wind = wind_total(t) * 0.18
    sol = solar_mw(t)
    nuclear = 4300 + 150 * math.sin(t / 200000.0)
    biomass = 1800 + 700 * math.sin(t / 30000.0)
    hydro = 380 + 120 * math.sin(t / 15000.0)
    other = 650
    inter = {
        'INTFR': 1400 + 500 * math.sin(t / 20000.0), 'INTIFA2': 700 + 300 * math.sin(t / 25000.0),
        'INTELEC': 800 + 200 * math.sin(t / 18000.0), 'INTNED': 300 * math.sin(t / 15000.0),
        'INTNEM': 600 + 350 * math.sin(t / 22000.0), 'INTNSL': 1000 + 400 * math.sin(t / 27000.0),
        'INTVKL': 500 * math.sin(t / 12000.0), 'INTIRL': -250 + 150 * math.sin(t / 9000.0),
        'INTEW': -300 + 200 * math.sin(t / 11000.0), 'INTGRNL': -200 + 250 * math.sin(t / 13000.0),
    }
    pumped = 900 * math.sin(math.pi * (hour_of_day(t) - 4) / 12)
    bess = max(0.0, 500 * math.sin(math.pi * (hour_of_day(t) - 15) / 6))
    known = wind_tx + emb_wind + sol + nuclear + biomass + hydro + other + sum(inter.values()) + pumped + bess
    gas = max(1200.0, demand_mw(t) - known)
    ocgt = 60 if 16 <= hour_of_day(t) <= 19 else 0
    rows = {
        'CCGT': gas - ocgt, 'OCGT': ocgt, 'COAL': 0, 'NUCLEAR': nuclear, 'OIL': 0, 'WIND': wind_tx,
        'NPSHYD': hydro, 'PS': pumped, 'BIOMASS': biomass, 'BESS': bess, 'OTHER': other,
    }
    rows.update(inter)
    return {k: int(round(v)) for k, v in rows.items()}, emb_wind, sol


# ---- BM units: a synthetic fleet built from the real stations.csv ---------

SRC = sys.argv[2] if len(sys.argv) > 2 else '.'


def h01(text):
    return int(hashlib.md5(text.encode()).hexdigest()[:8], 16) / 0xffffffff


def build_fleet():
    units = []
    with open(os.path.join(SRC, 'stations.csv'), encoding='utf-8') as handle:
        stations = list(csv.DictReader(handle))
    for st in stations:
        ids = st['units'].split()
        name = ''
        if not ids and st['unit_prefixes']:
            prefix = st['unit_prefixes'].split()[0]
            ids = [prefix + str(i) for i in range(1, 4)] if prefix.endswith('-') else [prefix]
        if not ids:
            ids = [re.sub('[^A-Z]', '', st['name'].upper())[:5] + 'B-1']
            name = st['name']
        cap = float(st['capacity_mw'] or 0) or 120.0
        for unit in ids:
            units.append({'ngc': unit, 'elexon': ('E_' if st['fuel'] == 'BATTERY' else 'T_') + unit,
                          'fuel': 'BATTERY' if st['fuel'] == 'BATTERY' else st['fuel'],
                          'cap': cap / len(ids), 'name': name, 'party': (name + ' Ltd') if name else 'Generator Co',
                          'type': 'E' if st['fuel'] == 'BATTERY' else 'T'})
    extras = [('NEWWO-1', 'T_NEWWO-1', 'WIND', 'Mystery Offshore Wind Ltd', 'T', 300),
              ('BATTX-1', 'E_BATTX-1', 'OTHER', 'Anon Storage Ltd', 'E', 49),
              ('UNKN-1', 'T_UNKN-1', '', 'Unknown Generation Ltd', 'T', 20),
              ('IED-FRAN1', 'I_IED-FRAN1', 'INTFR', 'Interconnector Co', 'I', 1000),
              ('AEDF000', '2__AEDF000', '', 'Supplier Co', 'S', -500),
              ('DEMND-1', 'E_DEMND-1', '', 'Factory Ltd', 'E', -30)]
    for ngc, elexon, fuel, party, kind, level in extras:
        units.append({'ngc': ngc, 'elexon': elexon, 'fuel': fuel, 'cap': abs(level), 'name': '',
                      'party': party, 'type': kind, 'fixed': level})
    return units


FLEET = build_fleet()
FUELINST_CODE = {'BATTERY': 'BESS'}


def unit_weight(unit, t):
    r = h01(unit['ngc'])
    fuel = unit['fuel']
    if fuel == 'WIND':
        return unit['cap'] * (0.25 + 0.75 * r) * (1 + 0.35 * math.sin(t / 5000.0 + 10 * r))
    if fuel in ('CCGT', 'OCGT'):
        return 0.0 if r < 0.35 else unit['cap'] * (0.6 + 0.4 * r)
    if fuel == 'NUCLEAR':
        return 0.0 if r < 0.15 else unit['cap']
    return unit['cap'] * (0.5 + 0.5 * r)


def unit_levels(t):
    totals, _, _ = fuels(t)
    weights = {}
    for unit in FLEET:
        if 'fixed' not in unit:
            weights.setdefault(unit['fuel'], []).append((unit, unit_weight(unit, t)))
    levels = {}
    for fuel, items in weights.items():
        total = totals.get(FUELINST_CODE.get(fuel, fuel), 0) * 1.06
        weight_sum = sum(w for _, w in items) or 1.0
        for unit, w in items:
            levels[unit['ngc']] = round(total * w / weight_sum, 1)
    for unit in FLEET:
        if 'fixed' in unit:
            levels[unit['ngc']] = float(unit['fixed'])
    return levels


CURTAILED = ['SGRWO-3', 'MOWEO-1', 'VKNGW-1']


def carbon(t):
    f, emb_wind, sol = fuels(t)
    supply = sum(max(0, v) for v in f.values()) + emb_wind + sol
    emitted = f['CCGT'] * 394 + f['OCGT'] * 651 + f['BIOMASS'] * 120 + f['OTHER'] * 300
    emitted += max(0, f['INTFR'] + f['INTIFA2'] + f['INTELEC']) * 53 + max(0, f['INTNED']) * 474
    return int(round(emitted / supply))


def index(v):
    return 'very low' if v < 40 else 'low' if v < 120 else 'moderate' if v < 200 else 'high' if v < 280 else 'very high'


REGION_BASE = {1: 4, 2: 10, 3: 95, 4: 80, 5: 120, 6: 70, 7: 110, 8: 150, 9: 160, 10: 125, 11: 140, 12: 165,
               13: 175, 14: 150, 15: 145, 16: 6, 17: 95, 18: 120}
REGION_NAMES = {1: ('Scottish Hydro Electric Power Distribution', 'North Scotland'), 2: ('SP Distribution', 'South Scotland'),
                3: ('Electricity North West', 'North West England'), 4: ('NPG North East', 'North East England'),
                5: ('NPG Yorkshire', 'Yorkshire'), 6: ('SP Manweb', 'North Wales & Merseyside'), 7: ('WPD South Wales', 'South Wales'),
                8: ('WPD West Midlands', 'West Midlands'), 9: ('WPD East Midlands', 'East Midlands'), 10: ('UKPN East', 'East England'),
                11: ('WPD South West', 'South West England'), 12: ('SSE South', 'South England'), 13: ('UKPN London', 'London'),
                14: ('UKPN South East', 'South East England'), 15: ('England', 'England'), 16: ('Scotland', 'Scotland'),
                17: ('Wales', 'Wales'), 18: ('GB', 'GB')}
PES_SOLAR_SHARE = {10: .12, 11: .09, 12: .03, 13: .05, 14: .08, 15: .04, 16: .05, 17: .02, 18: .03, 19: .1, 20: .11,
                   21: .05, 22: .15, 23: .06}


def region_entry(rid, t):
    """One region's half hour: a weather front sweeps north to south over two days."""
    front = 0.5 + 0.5 * math.sin(t / 36000.0 + rid * 0.45)
    value = int(round(REGION_BASE[rid] * (0.35 + 0.9 * front)))
    if rid in (1, 16):
        value = int(round(max(0, 6 * front - 3)))
    sun = max(0.0, math.sin(math.pi * (hour_of_day(t) - 7.3) / 8.9)) if 7.3 < hour_of_day(t) < 16.2 else 0.0
    gas = min(70.0, value / 4.0)
    wind = max(0.0, 70.0 - gas - 25 * sun) * (1.2 if rid in (1, 2, 16) else 0.7)
    mix = {'biomass': 5.0, 'coal': 0.0, 'imports': 8.0 if rid >= 8 else 0.0, 'gas': gas, 'nuclear': 18.0,
           'other': 1.0, 'hydro': 6.0 if rid in (1, 2, 16) else 0.5, 'solar': 25 * sun, 'wind': wind}
    total = sum(mix.values()) or 1.0
    shortname = REGION_NAMES[rid]
    return {'regionid': rid, 'dnoregion': shortname[0], 'shortname': shortname[1],
            'intensity': {'forecast': value, 'index': index(value)},
            'generationmix': [{'fuel': fuel, 'perc': round(100.0 * mix[fuel] / total, 1)} for fuel in
                              ('biomass', 'coal', 'imports', 'gas', 'nuclear', 'other', 'hydro', 'solar', 'wind')]}


def balancing_units():
    """Scottish wind farms get paid to turn down, gas stations in England to turn up."""
    out = []
    with open(os.path.join(SRC, 'stations.csv'), encoding='utf-8') as handle:
        rows = list(csv.DictReader(handle))
    lat = {}
    for st in rows:
        for unit in st['units'].split():
            lat[unit] = (float(st['lat']), st['fuel'])
    for unit in FLEET:
        where = lat.get(unit['ngc'])
        if not where:
            continue
        if unit['fuel'] == 'WIND' and where[0] > 55.5:
            out.append((unit, 'bid'))
        elif unit['fuel'] == 'CCGT' and where[0] < 53.5:
            out.append((unit, 'offer'))
    return out


BAL_UNITS = None


def balancing_rows(kind, side, day, period):
    global BAL_UNITS
    if BAL_UNITS is None:
        BAL_UNITS = balancing_units()
    start = settlement_start(day, period)
    windy = 0.5 + 0.5 * math.sin(start / 40000.0)
    rows = []
    for unit, unit_side in BAL_UNITS:
        if unit_side != side or h01(unit['ngc'] + str(period)) > (0.25 + 0.6 * windy if side == 'bid' else 0.35):
            continue
        volume = (unit['cap'] * (0.2 + 0.5 * h01(unit['ngc'] + 'v' + str(period)))) / 2
        price = -(60 + 40 * h01(unit['ngc'])) if side == 'bid' else 120 + 80 * h01(unit['ngc'])
        signed = -volume if side == 'bid' else volume
        base = {'settlementDate': day.isoformat(), 'settlementPeriod': period, 'startTime': iso(start),
                'createdDateTime': iso(start + 2900), 'bmUnit': unit['elexon'], 'bmUnitType': 'T',
                'leadPartyName': unit['party'], 'nationalGridBmUnit': unit['ngc']}
        if kind == 'cash':
            base.update({'bidOfferPairCashflows': {'negative1' if side == 'bid' else 'positive1': signed * price}, 'totalCashflow': round(signed * price, 2)})
        else:
            base.update({'acceptanceId': int(h01(unit['ngc']) * 9999), 'acceptanceDuration': 'L', 'totalVolumeAccepted': round(signed, 3),
                         'pairVolumes': {'negative1' if side == 'bid' else 'positive1': round(signed, 3)}})
        rows.append(base)
    return rows


# ---- NESO constraint data: day-ahead flows, costs by group, wind turned down ----

FLOW_GROUPS = [('SCOTEX', 5000, 0.62), ('SSE_SP', 3600, 0.45), ('SSHARN3', 5500, 0.55), ('FLOWSTH', 9000, 0.6),
               ('SEIMP', 8000, 0.3), ('ESTEX', 4000, 0.2), ('SSE_SP2', 3400, 0.48)]
BOA_UNITS = [('SGRWO-1', 'Seagreen 1', 180), ('SGRWO-2', 'Seagreen 2', 180), ('MOWWO-1', 'Moray West 1', 220),
             ('DOREW-1', 'Dorenell 1', 88), ('CLDNW-1', 'Clyde North 1', 120), ('WTMSO-1', 'Westermost Rough', 206)]


def london(t):
    """UK clock time as NESO writes it: 2026-11-13T23:30:00."""
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(t, ZoneInfo('Europe/London')).strftime('%Y-%m-%dT%H:%M:%S')


def from_london(text):
    from zoneinfo import ZoneInfo
    return int(datetime.strptime(text[:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=ZoneInfo('Europe/London')).timestamp())


def boa_mw(unit, cap, t):
    """MW turned down: Scottish wind is turned down when the wind is strong, Westermost Rough rarely."""
    excess = wind_total(t) - 10500
    if excess <= 0:
        return 0.0
    share = 0.05 if unit.startswith('WTMSO') else 0.6
    return round(min(cap, excess / 5500 * cap * share), 3)


def fy_range(rid):
    """The April-to-March year a resource id like 'wboa-2025' covers."""
    year = int(rid.split('-')[-1])
    return datetime(year, 4, 1).date(), datetime(year + 1, 4, 1).date()


# ---- National Gas ----------------------------------------------------------------
# Entry points and their usual flows (mcm/day), as on 13 November 2026, with Barrow's terminal left out of
# the entry points (as National Gas does) so 'other' has something to find
GAS_SITES = {'EASINGTON LANGELED': 74.0, 'ST FERGUS NSMP': 41.0, 'ST FERGUS SHELL': 23.0, 'ST FERGUS MOBIL': 8.0, 'TEESSIDE CATS': 14.0,
             'TEESSIDE PX': 7.5, 'BACTON PERENCO': 7.8, 'BACTON SEAL': 4.7, 'BACTON SHELL': 3.3, 'EASINGTON DIMLINGTON': 4.2,
             'GRAIN NTS 1': 0.0, 'GRAIN NTS 2': 13.8, 'MILFORD HAVEN - DRAGON': 19.8, 'MILFORD HAVEN - SOUTH HOOK': 29.5,
             'BACTON BBL': 0.0, 'BACTON IC': 2.0, 'EASINGTON ROUGH ST': 4.3, 'HORNSEA': 2.5, 'ALDBROUGH': 0.0}
GAS_BARROW = 1.5
GAS_LIMIT = None            # set to (requests, seconds) to refuse with 429 as National Gas does
GAS_ASKED = []
GAS_PUBS = {'PUBOBJ1289': 'ndm', 'PUBOBJ1288': 'dmc', 'PUBOBJ1287': 'industrial', 'PUBOBJ1286': 'power', 'PUBOBJ521': 'storage_in',
            'PUBOBJ519': 'exports', 'PUBOBJ518': 'lng', 'PUBOBJ515': 'imports', 'PUBOBJ517': 'storage_out', 'PUBOB694': 'linepack',
            'PUBOB603': 'sap', 'PUBOB623': 'demand_fc', 'PUBOBJ510': 'temp_normal', 'PUBOB30': 'pclp'}


def gas_flows(t):
    """Every entry point's flow, the uses and linepack at time t (mcm/day; linepack mcm)."""
    swing = math.sin(t / 20000.0)
    sites = {n: round(v * (1 + 0.05 * swing), 4) for n, v in GAS_SITES.items()}
    uses = {'LDZ Offtake Flow': round(150 + 50 * math.cos(math.pi * (hour_of_day(t) - 18) / 12), 3), 'Power Station Demand Flow': round(52 + 12 * swing, 3),
            'Industrial Demand Flow': 3.7, 'Storage Demand Flow': 0.0, 'Interconnector Export Demand Flow': 34.1}
    # Storage at Stublach balances the system, so supply less demand is the rate linepack changes (mcm/day)
    rising = 8 * 86400 / 15000.0 * math.cos(t / 15000.0)
    need = sum(uses.values()) + rising - sum(sites.values()) - GAS_BARROW
    sites['STUBLACH'] = round(max(0.0, need), 4)
    uses['Storage Demand Flow'] = round(max(0.0, -need), 3)
    supply = sum(sites.values()) + GAS_BARROW
    return sites, round(supply, 3), uses, round(sum(uses.values()), 3), round(342 + 8 * math.sin(t / 15000.0), 3)


def gas_sites_payload():
    now = _clock.time()
    times = [int(now // 120 * 120) - 120 * k for k in range(5, -1, -1)]

    def site(name, values):
        return {'siteName': name, 'siteGasDetail': [{'applicableAt': iso(t), 'flowRate': v, 'qualityIndicator': ''} for t, v in values]}
    per = {t: gas_flows(t) for t in times}
    groups = [
        {'description': 'Supply from entry points', 'sites': [site(n, [(t, per[t][0][n]) for t in times]) for n in per[times[0]][0]]},
        {'description': 'Total Supply', 'sites': [site('TOTAL SUPPLY', [(t, per[t][1]) for t in times])]},
        {'description': 'Demand by category', 'sites': [site(n, [(t, per[t][2][n]) for t in times]) for n in per[times[0]][2]]},
        {'description': 'Total Demand', 'sites': [site('NTS Demand Flow', [(t, per[t][3]) for t in times])]},
        {'description': 'Actual linepack', 'sites': [site('NTS Actual Linepack', [(t, per[t][4]) for t in times])]},
    ]
    return {'publishedTime': iso(times[-1]), 'currentGasDay': iso(times[-1])[:10], 'instantaneousFlow': groups}


def gas_value(key, d):
    """A daily publication's value for gas day d: energy in kWh, linepack mcm, SAP p/kWh, temperature °C."""
    season = math.cos(2 * math.pi * (d.timetuple().tm_yday - 15) / 365.25)          # 1 in mid-January, -1 in July
    wobble = math.sin(d.toordinal() / 3.0)
    return {'ndm': 6.0e8 + 5.0e8 * season, 'dmc': 2.0e8, 'industrial': 4.0e7, 'power': 6.5e8 + 1.5e8 * wobble,
            'storage_in': 5.0e7 * (1 - season), 'exports': 3.0e8, 'lng': 5.0e8, 'imports': 3.0e6 + 1.0e8 * max(0, season),
            'storage_out': 2.0e8 * max(0, season), 'linepack': 352 + 5 * wobble, 'sap': 6.5 + 1.5 * season, 'demand_fc': 250 + 60 * season,
            'temp_normal': 10.5 - 6.0 * season, 'pclp': 347.0}[key]


def gas_publications(body):
    first, last = date.fromisoformat(body['fromDate']), date.fromisoformat(body['toDate'])
    ids = body.get('publicationIds') or []
    if len(ids) * ((last - first).days + 1) > 1000:
        return 400, {'error': {'code': '2005', 'message': 'The current request exceeds the publication data volume threshold. Reduce the date range or number of items.'}}
    today = datetime.fromtimestamp(_clock.time(), timezone.utc).date()
    out = []
    for pid in ids:
        key = GAS_PUBS.get(pid)
        if not key:
            continue
        pubs = []
        d = first
        # Allocations are two days behind; the rest run to today (forecasts and the normal to tomorrow)
        stop = today - timedelta(days=2) if key in ('ndm', 'dmc', 'industrial', 'power', 'storage_in', 'exports', 'lng', 'imports', 'storage_out') \
            else today - timedelta(days=1) if key in ('linepack', 'sap') else today + timedelta(days=1)
        while d <= min(last, stop):
            pubs.append({'applicableAt': d.isoformat() + 'T23:30:00Z', 'applicableFor': d.isoformat(), 'value': str(gas_value(key, d)),
                         'generatedTimeStamp': d.isoformat() + 'T23:30:00Z', 'qualityIndicator': '', 'substituted': 'N', 'createdDate': d.isoformat()})
            if key == 'pclp':       # an earlier, superseded prediction the same day
                pubs.insert(-1, dict(pubs[-1], applicableAt=d.isoformat() + 'T09:00:00Z', value='360.0'))
            d += timedelta(days=1)
        out.append({'publicationId': pid, 'publicationName': key, 'publications': pubs})
    return 200, out


def france_ci(t):
    """RTE's carbon intensity of French generation at t (g/kWh), a whole number as RTE gives it."""
    return int(round(45 + 20 * math.sin(t / 30000.0)))


def denmark_ci(t):
    """Energinet's carbon intensity of electricity used in western Denmark at t (g/kWh)."""
    return float(round(95 + 60 * math.sin(t / 20000.0)))


ENERGINET_GAP = None        # set to seconds to refuse requests closer together than that, as Energinet does
ENERGINET_ASKED = []


def odre_records(q):
    limit, offset = int(q.get('limit', 10)), int(q.get('offset', 0))
    if not -1 <= limit <= 100:
        return 400, {'error_code': 'InvalidRESTParameterError', 'message': 'Invalid value for limit API parameter: %d was found but -1 <= limit <= 100 is expected.' % limit}
    where = q.get('where', '')
    m = re.search(r"date_heure >= '([^']+)'", where)
    start = parse(m.group(1)) if m else _clock.time() - 3 * 86400
    now = _clock.time()
    times = []
    t = start + (-start) % 900
    while t <= now - 900:                     # published about a quarter of an hour behind
        times.append(t)
        t += 900
    if 'taux_co2 is not null' not in where:   # later quarter hours are listed, empty, to the end of tomorrow
        times += [t + 900 * k for k in range(8)]
    rows = [{'date_heure': datetime.fromtimestamp(x, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00'),
             'taux_co2': france_ci(x) if x <= now - 900 else None} for x in times]
    if q.get('order_by', '').endswith('desc'):
        rows.reverse()
    return 200, {'total_count': len(rows), 'results': rows[offset:offset + limit]}


def energinet_co2(q):
    now = _clock.time()
    if ENERGINET_GAP and ENERGINET_ASKED and now - ENERGINET_ASKED[-1] < ENERGINET_GAP:
        ENERGINET_ASKED.append(now)
        return 429, {'statusCode': 429, 'message': 'Rate limit is exceeded. Try again in 60 seconds.'}
    ENERGINET_ASKED.append(now)
    m = re.fullmatch(r'-PT(\d+)H', q.get('startOffset', ''))
    if q.get('start') != 'now' or not m:
        return 400, {'error': 'mock: expected start=now and startOffset=-PTnH'}
    start = now - int(m.group(1)) * 3600
    areas = json.loads(q.get('filter', '{}')).get('PriceArea', ['DK1', 'DK2'])
    records = []
    t = start + (-start) % 300
    while t <= now - 300:
        for area in areas:
            records.append({'Minutes5UTC': datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'), 'PriceArea': area,
                            'CO2Emission': denmark_ci(t) if area == 'DK1' else 30.0})
        t += 300
    return 200, {'total': len(records), 'dataset': 'CO2Emis', 'records': records}


def mock_national_demand(t):
    """National demand (MW): higher when it's cold (by the mock's London temperature that day) and
    lower at weekends."""
    noon = t - t % 86400 + 43200
    cold = 12 - sum(weather_value('temperature_2m', noon - 43200 + k * 3600, 51.51, -0.13) for k in range(24)) / 24
    weekend = datetime.fromtimestamp(t, timezone.utc).weekday() >= 5
    return demand_mw(t) * 1.1 * (1 + 0.025 * cold) * (0.9 if weekend else 1.0)


def storm_wind(t, lat, lon):
    """A deep low once a week, crossing Scotland and the North Sea from the west over about a day:
    up to 29 m/s in the far north, so a few points pass 25 m/s and more come close."""
    week = 7 * 86400
    centre = round((t - 3.6 * 86400) / week) * week + 3.6 * 86400 + (lon + 5) * 3600
    return 29 * math.exp(-((t - centre) / 36000.0) ** 2) * min(1.0, max(0.0, (lat - 51.5) / 6.5))


def weather_value(var, t, lat, lon):
    """Open-Meteo's value for a variable at hour t and a point: wind at 100 m follows the mock's wind
    output, sunshine its solar, and temperature runs through the day and the week."""
    season = math.cos(2 * math.pi * (t % 31557600) / 31557600)
    if var == 'wind_speed_100m':
        gust = 0.55 + 0.45 * math.sin(t / 41000.0) + 0.25 * math.sin(t / 9000.0 + 1.3) + 0.2 * season
        return round(max(0.5, 3 + 9 * gust + 0.3 * (lat - 54), storm_wind(t, lat, lon)), 2)
    if var == 'wind_direction_100m':      # where it blows from: veering slowly round the south-west
        return round((235 + 55 * math.sin(t / 52000.0) + 8 * (lat - 54)) % 360)
    if var == 'temperature_2m':
        return round(10 - 4 * season + 4 * math.sin(math.pi * (hour_of_day(t) - 9) / 12) + 3 * math.sin(t / 300000.0) - 0.6 * (lat - 52), 1)
    if var == 'shortwave_radiation':     # the mean over the hour before t
        return round(sum(solar_mw(t - 3600 + k * 600) for k in range(6)) / 6 / 3200 * 520 * (1.2 - 0.04 * (lat - 51)), 1)
    return None


WEATHER_ASKED = []


def open_meteo(q):
    WEATHER_ASKED.append(q)
    lats, lons = [float(x) for x in q['latitude'].split(',')], [float(x) for x in q['longitude'].split(',')]
    names = (q.get('hourly') or '').split(',')
    units = {'wind_speed_100m': 'm/s', 'wind_direction_100m': '°', 'temperature_2m': '°C', 'shortwave_radiation': 'W/m²'}
    if len(lats) != len(lons) or not names or any(n not in units for n in names):
        return 400, {'error': True, 'reason': 'mock: bad request'}
    if 'wind_speed_100m' in names and q.get('wind_speed_unit') != 'ms':
        return 400, {'error': True, 'reason': 'mock: wind would be in km/h'}
    if q.get('timeformat') != 'unixtime' or q.get('timezone') != 'GMT':
        return 400, {'error': True, 'reason': 'mock: expected unixtime and GMT'}
    today = int(_clock.time() // 86400 * 86400)
    times = list(range(today - int(q.get('past_days', 0)) * 86400, today + int(q.get('forecast_days', 7)) * 86400, 3600))
    out = []
    for i, (lat, lon) in enumerate(zip(lats, lons)):
        hourly = {'time': times}
        hourly.update({n: [weather_value(n, x, lat, lon) for x in times] for n in names})
        place = {'latitude': lat, 'longitude': lon, 'timezone': 'GMT', 'hourly_units': dict({'time': 'unixtime'}, **{n: units[n] for n in names}),
                 'hourly': hourly}
        if i:
            place['location_id'] = i
        out.append(place)
    return 200, out if len(out) > 1 else out[0]


ENTSOE_TOKEN = 'mock-entsoe-token'
ENTSOE_ASKED = []
# EIC -> (resolution in seconds, a type sent compressed as curve type A03)
ENTSOE_ZONES = {'10YFR-RTE------C': (3600, None), '10YNL----------L': (900, 'B14'), '10YBE----------2': (900, None),
                '10YNO-2--------T': (3600, 'B12'), '10YDK-1--------W': (3600, None), '10Y1001A1001A59C': (1800, None)}
ENTSOE_LAG = 3600           # figures arrive about an hour behind


def entsoe_mix(eic, t):
    """A bidding zone's generation by production type (MW) at t."""
    swing = math.sin(t / 30000.0)
    sun = max(0.0, math.sin(math.pi * (hour_of_day(t) - 7) / 9)) if 7 <= hour_of_day(t) <= 16 else 0.0
    return {
        '10YFR-RTE------C': {'B14': 40000.0, 'B04': round(3000 + 1500 * swing), 'B12': 6000.0, 'B19': round(5000 + 3000 * swing), 'B16': round(8000 * sun)},
        '10YNL----------L': {'B04': round(6000 + 1500 * swing), 'B05': 1500.0, 'B19': round(3000 - 1000 * swing), 'B18': 2000.0, 'B16': round(6000 * sun), 'B14': 450.0, 'B20': 800.0},
        '10YBE----------2': {'B14': 4000.0, 'B04': round(2500 + 800 * swing), 'B19': 1500.0, 'B18': round(1500 - 700 * swing)},
        '10YNO-2--------T': {'B12': 7000.0, 'B11': round(1500 + 300 * swing), 'B19': 300.0, 'B04': 50.0},
        '10YDK-1--------W': {'B19': round(2500 + 1500 * swing), 'B18': 1000.0, 'B01': 300.0, 'B05': 200.0, 'B04': 150.0},
        '10Y1001A1001A59C': {'B04': round(2500 + 600 * swing), 'B19': round(1800 - 800 * swing), 'B05': 100.0, 'B06': 50.0, 'B20': 200.0},
    }[eic]


def entsoe_xml(q):
    """ENTSO-E's A75 document, or its acknowledgement when there's nothing."""
    ENTSOE_ASKED.append(q)
    if q.get('securityToken') != ENTSOE_TOKEN:
        return 401, '<html><body><h1>401 Unauthorized</h1></body></html>'
    eic = q.get('in_Domain')
    if q.get('documentType') != 'A75' or q.get('processType') != 'A16' or eic not in ENTSOE_ZONES:
        return 400, '<?xml version="1.0" encoding="UTF-8"?><Acknowledgement_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-1:acknowledgementdocument:7:0"><Reason><code>999</code><text>mock: bad request</text></Reason></Acknowledgement_MarketDocument>'
    def at(text):
        return int(datetime.strptime(text, '%Y%m%d%H%M').replace(tzinfo=timezone.utc).timestamp())
    step, compressed = ENTSOE_ZONES[eic]
    start, end = at(q['periodStart']), min(at(q['periodEnd']), int(_clock.time()) - ENTSOE_LAG)
    start += (-start) % step
    end -= end % step
    if end <= start:
        return 200, ('<?xml version="1.0" encoding="UTF-8"?><Acknowledgement_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-1:acknowledgementdocument:7:0">'
                     '<Reason><code>999</code><text>No matching data found for Data item ACTUAL_GENERATION_PER_PRODUCTION_TYPE [16.1.B&amp;C]</text></Reason></Acknowledgement_MarketDocument>')
    times = list(range(start, end, step))
    kinds = list(entsoe_mix(eic, start))
    resolution = {900: 'PT15M', 1800: 'PT30M', 3600: 'PT60M'}[step]
    def iso_min(x):
        return datetime.fromtimestamp(x, timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<GL_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-6:generationloaddocument:3:0">',
           '<mRID>mock</mRID><type>A75</type><process.processType>A16</process.processType>']
    for kind in kinds:
        # The latest period has only the first two types in so far
        rows = [(i + 1, entsoe_mix(eic, x)[kind]) for i, x in enumerate(times) if x != times[-1] or kinds.index(kind) < 2]
        if kind == compressed:      # A03: a repeated value is sent once
            rows = [r for j, r in enumerate(rows) if j == 0 or r[1] != rows[j - 1][1]]
        out.append('<TimeSeries><mRID>%s</mRID><businessType>A01</businessType><objectAggregation>A08</objectAggregation>'
                   '<inBiddingZone_Domain.mRID codingScheme="A01">%s</inBiddingZone_Domain.mRID><quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name>'
                   '<curveType>%s</curveType><MktPSRType><psrType>%s</psrType></MktPSRType><Period><timeInterval><start>%s</start><end>%s</end></timeInterval>'
                   '<resolution>%s</resolution>%s</Period></TimeSeries>' % (
                       kind, eic, 'A03' if kind == compressed else 'A01', kind, iso_min(times[0]), iso_min(times[-1] + step), resolution,
                       ''.join('<Point><position>%d</position><quantity>%d</quantity></Point>' % (p, v) for p, v in rows)))
    # Pumping at pumped storage: consumption, which carries an out bidding zone and must be left out
    out.append('<TimeSeries><mRID>pump</mRID><businessType>A01</businessType><outBiddingZone_Domain.mRID codingScheme="A01">%s</outBiddingZone_Domain.mRID>'
               '<curveType>A01</curveType><MktPSRType><psrType>B10</psrType></MktPSRType><Period><timeInterval><start>%s</start><end>%s</end></timeInterval>'
               '<resolution>%s</resolution>%s</Period></TimeSeries>' % (eic, iso_min(times[0]), iso_min(times[-1] + step), resolution,
                                                                       ''.join('<Point><position>%d</position><quantity>99999</quantity></Point>' % (i + 1) for i in range(len(times)))))
    out.append('</GL_MarketDocument>')
    return 200, ''.join(out)


def gas_limited():
    """True when the mock should refuse a request as National Gas does with too many."""
    now = _clock.time()
    GAS_ASKED.append(now)
    if not GAS_LIMIT:
        return False
    count, seconds = GAS_LIMIT
    return sum(1 for t in GAS_ASKED if t > now - seconds) > count


FC_WIND, FC_DEMAND, FC_CARBON = '7524ec65-f782-4258-aaf8-5b926c17b966', '08e41551-80f8-4e28-a416-ea473a695db9', '0e5fde43-2de7-4fb4-833d-c7bca3b658b0'


def forecast_records(rid, sql):
    """NESO's forecast records: day-ahead wind (since April 2018) and demand (since April 2021),
    and the carbon intensity forecast with its actual (since 2018). Each forecast misses by a
    known, smooth amount, so the scorecard's figures can be checked."""
    limit = int(re.search(r'LIMIT (\d+)', sql).group(1))
    now = _clock.time()
    out = []
    if rid == FC_CARBON:
        after = re.search(r'"datetime" > \'([0-9T:-]+)\'', sql).group(1)
        t = max(parse(after) + 1800, int(datetime(2018, 1, 1, tzinfo=timezone.utc).timestamp()))
        t -= t % 1800
        while t < now - 1800 and len(out) < limit:
            act = carbon(t)
            out.append({'datetime': datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'),
                        'forecast': round(act * (1 + 0.06 * math.sin(t / 7000.0))), 'actual': round(act)})
            t += 1800
        return out
    first = date(2018, 4, 17) if rid == FC_WIND else date(2021, 4, 1)
    day = max(first, date.fromisoformat(re.search(r'"Date" >= \'([0-9-]+)\'', sql).group(1)))
    last = datetime.fromtimestamp(now, timezone.utc).date() + timedelta(days=1 if rid == FC_WIND else 0)
    while day <= last and len(out) < limit:
        for sp in range(1, settlement_periods_mock(day) + 1):
            t = settlement_start(day, sp)
            if rid == FC_DEMAND and t > now - 3600:
                break
            if rid == FC_WIND:
                act = history_row(t)['WIND']
                out.append({'Date': day.isoformat(), 'Settlement_period': sp, 'Capacity': round(11000 + 1700 * (day.year - 2018)),
                            'Incentive_forecast': round(act * (1 + 0.2 * math.sin(t / 30000.0)))})
            else:
                act = mock_national_demand(t)
                out.append({'Date': day.isoformat(), 'Settlement_Period': sp, 'Demand_Forecast': round(act * (1 + 0.03 * math.sin(t / 20000.0))),
                            'Demand_Outturn': round(act)})
        day += timedelta(days=1)
    return out[:limit]


def mid_price(t):
    """The market index price, as the mock's market-index endpoint gives it."""
    return round(70 + 35 * math.sin(math.pi * (hour_of_day(t) - 7) / 13) + 8 * math.sin(t / 50000.0), 2)


def imbalance(t):
    """(imbalance price, net imbalance MWh): short (above zero) settles above the market price, long below."""
    niv = round(300 * math.sin(t / 9000.0) + 80 * math.sin(t / 2100.0), 1)
    return round(mid_price(t) + niv * 0.12, 2), niv


def disbsad(t):
    """NESO's trades for the half hour starting at t: an interconnector sale every half hour, a purchase
    when the system is short, and an empty placeholder row as Elexon publishes them."""
    day, sp = settlement_day_period(t)
    base = {'dataset': 'DISBSAD', 'settlementDate': day.isoformat(), 'settlementPeriod': sp, 'soFlag': True, 'storFlag': False}
    rows = [dict(base, id=1, cost=-1500.0, volume=-30.0, partyId='EDF Trading', assetId='IFG-EDFT1', isTendered=True, service='System')]
    if imbalance(t)[1] > 0:
        rows.append(dict(base, id=2, cost=16800.0, volume=120.0, partyId='Shell Energy Europe Limited', assetId='SEAB-1', isTendered=True, service='System'))
    rows.append(dict(base, id=3, cost=0.0, volume=0.0, partyId=None, assetId=None, isTendered=None, service=None))
    return rows


def settlement_day_period(t):
    """The UK settlement date and period a half hour starting at t falls in."""
    from zoneinfo import ZoneInfo
    day = datetime.fromtimestamp(t, ZoneInfo('Europe/London')).date()
    return day, (t - settlement_start(day, 1)) // 1800 + 1


TEMP_START = date(2024, 1, 1)     # the mock's temperature record starts here, so the backfill has an end to find


def temperature(d):
    """A day's temperature: a seasonal normal, with the day a little either side of it."""
    normal = 10.5 - 6.0 * math.cos(2 * math.pi * (d.timetuple().tm_yday - 20) / 365.25)
    temp = normal + 3.0 * math.sin(d.toordinal() / 5.0)
    return {'measurementDate': d.isoformat(), 'publishTime': d.isoformat() + 'T16:45:00Z', 'temperature': round(temp, 1),
            'temperatureReferenceAverage': round(normal, 1), 'temperatureReferenceHigh': round(normal + 2.4, 1),
            'temperatureReferenceLow': round(normal - 2.6, 1)}


def settlement_periods_mock(day):
    return (settlement_start(day + timedelta(days=1), 1) - settlement_start(day, 1)) // 1800


def neso_sql(sql):
    table = re.search(r'FROM "([\w-]+)"', sql)
    if not table:
        return None
    rid = table.group(1)
    if 'NOT NULL' in sql.upper():
        return 'firewall'        # NESO's firewall refuses these with an HTML page
    if rid in (FC_WIND, FC_DEMAND, FC_CARBON):
        return forecast_records(rid, sql)
    dates = re.findall(r'(>=|<) \'([0-9T:-]+)\'', sql)
    lower = next((v for op, v in dates if op == '>='), None)
    upper = next((v for op, v in dates if op == '<'), None)
    if any(w in sql.upper() for w in ('GREATEST', 'CAST(', 'LEFT(', '::')):
        return 'forbidden'
    if rid.startswith('in-'):
        INERTIA_ASKED.append(rid + ' sql')
        return [r for r in inertia_records(int(rid[3:])) if r['Settlement Date'][:10] >= lower][:int(re.search(r'LIMIT (\d+)', sql).group(1))]
    if rid == 'dacfl':
        start = from_london(lower if 'T' in lower else lower + 'T00:00:00')
        today = datetime.fromtimestamp(_clock.time(), timezone.utc).date()
        end = uk_midnight_utc(today + timedelta(days=2))
        if upper:
            end = min(end, from_london(upper if 'T' in upper else upper + 'T00:00:00'))
        start = max(start, int(_clock.time()) - 420 * 86400)
        rows = []
        for t in range(start - start % 1800, end, 1800):
            for g, lim, share in FLOW_GROUPS:
                flow = round(wind_total(t) * share * (1.4 if g == 'SCOTEX' else 1.0) - lim * 0.35)
                rows.append({'g': g, 't': london(t), 'f': flow, 'l': lim + (300 if t % 86400 < 43200 else 0)})
        limit = int(re.search(r'LIMIT (\d+)', sql).group(1))
        offset = int((re.search(r'OFFSET (\d+)', sql) or [0, 0])[1]) if 'OFFSET' in sql else 0
        return rows[offset:offset + limit]
    if rid.startswith('tcc-'):
        first, last = fy_range(rid)
        d = max(first, datetime.strptime(lower, '%Y-%m-%d').date())
        stop = min(last, datetime.fromtimestamp(_clock.time(), timezone.utc).date() - timedelta(days=4))
        rows = []
        while d < stop:
            r = h01(d.isoformat())
            for g, scale in (('SCOTEX', 2.4e6), ('SSE-SP', 6e5), ('SSHARN', 9e5), ('SEIMP', 1e5), ('SWALEX', 0)):
                rows.append({'d': d.isoformat(), 'g': g, 'c': round(scale * r * r)})
            d += timedelta(days=1)
        return rows
    if rid.startswith('cb-'):
        records = constraint_records()
        records = records[:120] if rid == 'cb-2026' else records[120:]
        return [r for r in records if r['Date'] >= lower]
    if rid.startswith('wboa-'):
        first, last = fy_range(rid)
        d = max(first, datetime.strptime(lower, '%Y-%m-%d').date())
        stop = min(last, datetime.strptime(upper, '%Y-%m-%d').date() if upper else last,
                   datetime.fromtimestamp(_clock.time(), timezone.utc).date() + timedelta(days=1))
        per_unit, per_hh = {}, {}
        # BOA_Volume is MW in each half hour: the dashboard's SQL halves it to get MWh
        scale = 0.5 if '/ 2' in sql else 1.0
        while d < stop:
            for sp in range(1, 49):
                t = settlement_start(d, sp)
                if t > _clock.time():
                    break
                for unit, name, cap in BOA_UNITS:
                    mw = boa_mw(unit, cap, t)
                    if mw:
                        key = (d.isoformat(), unit)
                        per_unit.setdefault(key, [name, 0.0])[1] += mw * scale
                        per_hh[(d.isoformat(), sp)] = per_hh.get((d.isoformat(), sp), 0.0) + mw * scale
            d += timedelta(days=1)
        if '"Generator_Name" u' in sql:
            return [{'d': k[0], 'u': k[1], 'n': v[0], 'down': round(v[1], 3), 'up': 0} for k, v in per_unit.items()]
        return [{'d': k[0], 'sp': k[1], 'down': round(v, 3)} for k, v in per_hh.items()]
    return None


def constraint_records():
    out = []
    day = datetime.fromtimestamp(_clock.time(), timezone.utc).date() - timedelta(days=8)
    for back in range(150):
        d = day - timedelta(days=back)
        r = h01(d.isoformat())
        out.append({'_id': 1000 - back, 'Date': d.isoformat(), 'Reducing largest loss cost': 0,
                    'Increasing system inertia cost': round(200000 * r) if r > 0.8 else 0,
                    'Voltage constraints cost': round(150000 + 300000 * r),
                    'Thermal constraints cost': round(2e6 + 3.2e7 * r * r), 'Reducing largest loss volume': 0,
                    'Increasing system inertia volume': 0, 'Voltage constraints volume': round(5000 * r),
                    'Thermal constraints volume': -round(10000 + 90000 * r * r)})
    return out


TRIP_PERIOD, TRIP_OFFSET = 37800, 9000   # a mock trip every 10.5 hours
B1610_LAG_DAYS = 7
B1610_ASKED = []
TRIP_UNITS = [('T_HEYM12', 'HEYM12', 'Nuclear', 610), ('T_WBURB-2', 'WBURB-2', 'Fossil Gas', 440),
              ('T_SCCL-3', 'SCCL-3', 'Fossil Gas', 380)]


def trip_offset(t):
    """Frequency change (Hz) from the most recent mock trip: every fourth one
    is an exporting cable tripping, which pushes frequency up instead."""
    k = int((t - TRIP_OFFSET) // TRIP_PERIOD)
    dt = t - (k * TRIP_PERIOD + TRIP_OFFSET)
    if dt < 0 or dt > 900:
        return 0.0
    depth = 0.24 + 0.05 * (k % 3)
    shape = min(1.0, dt / 8.0) * math.exp(-max(0.0, dt - 8) / 55.0)
    return (0.6 if k % 4 == 3 else -1.0) * depth * shape


PHOTOS = {}


def mock_photo(title, width=960, height=600):
    """A stand-in station photo: sky, hills and a chimney, tinted per file."""
    if title in PHOTOS:
        return PHOTOS[title]
    seed = int(hashlib.sha1(title.encode()).hexdigest()[:6], 16)
    hill = 0.62 + (seed % 7) / 60
    stack_x = 0.3 + (seed % 11) / 30
    rows = []
    for y in range(height):
        v = y / height
        row = bytearray(b'\x00')
        for x in range(width):
            u = x / width
            ground = v > hill + 0.05 * math.sin(u * 6 + seed % 5)
            if abs(u - stack_x) < 0.012 and v > 0.25 and not ground:
                px = (120, 118, 112)
            elif abs(u - stack_x - 0.06) < 0.07 and v > 0.5 and not ground:
                px = (170, 168, 160)
            elif ground:
                px = (70 + int(40 * v), 110 + int(30 * v), 60)
            else:
                px = (150 + int(80 * v), 190 + int(40 * v), 235)
            row += bytes(px)
        rows.append(bytes(row))
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + \
        chunk(b'IDAT', zlib.compress(b''.join(rows), 6)) + chunk(b'IEND', b'')
    PHOTOS[title] = png
    return png


def mock_trips(now):
    out = []
    k = int((now - TRIP_OFFSET) // TRIP_PERIOD)
    for j in range(k - 9, k + 1):
        t = j * TRIP_PERIOD + TRIP_OFFSET
        if j % 4 == 3 or t > now:
            continue
        asset, unit, fuel, lost = TRIP_UNITS[j % 3]
        out.append((asset, unit, fuel, 'Unplanned', lost, lost, t + 60, t + 8 * 3600, 'Trip'))
    return out


def mock_remit():
    now = _clock.time()
    day = 86400
    rows = [('T_HEYM28', 'HEYM28', 'Nuclear', 'Planned', 660, 660, now - 60 * day, now + 17 * day, 'OPR'),
            ('T_TORN-1', 'TORN-1', 'Nuclear', 'Unplanned', 300, 640, now - 2 * day, now + 4 * day, 'Reactor trip'),
            ('I_IEG-FRAN1', 'IEG-FRAN1', None, 'Unplanned', 1500, 2000, now - 12 * day, now + 6 * day, 'Under Investigation'),
            ('I_IED-FRAN1', 'IED-FRAN1', None, 'Unplanned', 1500, 2000, now - 12 * day, now + 6 * day, 'Under Investigation'),
            ('T_DIDCB5', 'DIDCB5', 'Fossil Gas', 'Planned', 780, 780, now - 5 * day, now + 20 * day, 'Major overhaul'),
            ('T_PEMB-21', 'PEMB-21', 'Fossil Gas', 'Unplanned', 460, 460, now - now % day - 3600, now + 2 * day, 'Boiler tube leak'),
            ('T_DRAXX-4', 'DRAXX-4', 'Biomass', 'Planned', 645, 645, now + 3 * day, now + 30 * day, 'Statutory outage'),
            ('T_SIZB-1', 'SIZB-1', 'Nuclear', 'Planned', 600, 600, now + 9 * day, now + 40 * day, 'Refuelling')]
    rows += mock_trips(now)
    out = []
    for asset, unit, fuel, kind, lost, normal, start, end, cause in rows:
        out.append({'messageType': 'UnavailabilitiesOfElectricityFacilities', 'eventStatus': 'Active', 'assetId': asset,
                    'affectedUnit': unit, 'fuelType': fuel, 'unavailabilityType': kind, 'unavailableCapacity': float(lost),
                    'normalCapacity': float(normal), 'availableCapacity': float(normal - lost), 'cause': cause,
                    'eventStartTime': iso(start), 'eventEndTime': iso(end), 'publishTime': iso(now - 5 * day)})
    return out


def mock_warnings(start, end):
    """System warnings in Elexon's shape: a daily SO-SO trade notice, plus an
    Electricity Margin Notice (or its cancellation) when MODE['warn'] asks."""
    now = _clock.time()
    out = []
    day = int(now // 86400) * 86400
    for back in range(0, 40):
        t = day - back * 86400 + 13 * 3600
        if start <= t <= end and t <= now:
            out.append({'publishTime': iso(t), 'warningType': 'SO-SO TRADES', 'warningText':
                        'NATIONAL ENERGY SYSTEM OPERATOR NOTIFICATION of excess energy prices used for settlement '
                        'outside of BALIT for SO to SO Transactions\r\\nover the National Grid/RTE  Interconnector.'})
    local = datetime.fromtimestamp(now, timezone.utc) + timedelta(hours=0)
    stamp = local.strftime('%d/%m/%Y')
    if MODE['warn'] in ('emn', 'cancelled'):
        published = now - 3600
        out.append({'publishTime': iso(published), 'warningType': 'ELECTRICITY MARGIN NOTICE', 'warningText':
                    'From : Power System Manager – NESO Electricity Control Centre\r\\n\r\\nELECTRICITY MARGIN NOTICE \r\\n\r\\n'
                    'An ELECTRICITY MARGIN NOTICE has been issued by the National Energy System Operator to encourage '
                    'market actions to increase System Margins.\r\\n \r\\nFor the period:\r\\nfrom 16:00 hrs to 23:00 hrs on '
                    'Saturday   %s  \r\\n\r\\nThere is a reduced system margin. System margin shortfall 412 MW\r\\n' % stamp})
        if MODE['warn'] == 'cancelled':
            out.append({'publishTime': iso(now - 600), 'warningType': 'ELECTRICITY MARGIN NOTICE', 'warningText':
                        'From : Power System Manager\r\\n\r\\nNOTIFICATION CANCELLATION of GB TRANSMISSION SYSTEM WARNING '
                        '\r\\n\r\\nThe GB Transmission System Warning\r\\n\r\\nELECTRICITY MARGIN NOTICE\r\\n\r\\nissued for the period '
                        'from  16:00 hrs to 23:00 hrs on\r\\nSaturday   %s has been cancelled \r\\n' % stamp})
    if MODE['warn'] == 'nrapm':
        out.append({'publishTime': iso(now - 1800), 'warningType': 'NEGATIVE RESERVE ACTIVE POWER MARGIN', 'warningText':
                    'NATIONAL ELECTRICITY TRANSMISSION SYSTEM WARNING:\r\\n\r\\nInadequate Localised Negative Reserve Active '
                    'Power Margin.\r\\n\r\\nnotification of Inadequate Localised Negative Reserve Active Power Margin (NRAPM) in '
                    'the following regions:\r\\n\r\\nBEAULY to DOUNREAY region (Scotland) from 23:00 hrs to 05:00 hrs on '
                    'Saturday %s\r\\n' % stamp})
    return [w for w in out if start <= parse(w['publishTime']) <= end]


# ---- Octopus Energy: one home, with a Home Mini, on fixed tariffs ----------

OCTOPUS_KEY = 'sk_live_mockkey0123456789'
OCTOPUS_ACCOUNT = 'A-1234ABCD'
OCTOPUS_DEVICE = '00-11-22-33-44-55-66-77'
MPAN, ELEC_SERIAL, MPRN, GAS_SERIAL = '1200012345678', '21L1234567', '1234567890', 'G4A00123456789'
DAY = 86400


def octopus_tariffs():
    """Two fixed tariffs: one until three weeks ago, the current one since."""
    switch = int(_clock.time()) // DAY * DAY - 21 * DAY
    return [(0, switch, 'OE-FIX-12M-25-08-01', 26.95, 51.20, 6.41, 30.10), (switch, None, 'OE-FIX-12M-26-10-20', 24.86, 49.08, 5.93, 31.58)]


def home_w(t):
    """A flat's electricity demand in watts: a base load, a fridge, mornings, evenings and the kettle."""
    hour = ((t + 0) % DAY) / 3600
    w = 140 + (60 if (t // 900) % 3 else 0)
    if 6.75 <= hour < 8.5:
        w += 380
    if 17.5 <= hour < 22.5:
        w += 420 + 180 * math.sin((hour - 17.5) / 5 * math.pi)
    if (t // 60) % 97 < 3 and 7 <= hour < 23:
        w += 2600   # the kettle
    return w


def home_gas_kwh(t):
    hour = (t % DAY) / 3600
    if 6 <= hour < 8.5 or 17 <= hour < 22:
        return 1.6 + 0.4 * math.cos(hour)
    return 0.05


# Octopus's other tariffs, for the comparison: (code, display name, direction, fuels)
OTHER_PRODUCTS = [('VAR-22-11-01', 'Flexible Octopus', 'IMPORT', 'eg'), ('AGILE-24-10-01', 'Agile Octopus', 'IMPORT', 'e'),
                  ('GO-VAR-22-10-14', 'Octopus Go', 'IMPORT', 'e'), ('OE-FIX-12M-26-11-09', 'Octopus 12M Fixed', 'IMPORT', 'eg'),
                  ('AGILE-OUTGOING-19-05-13', 'Agile Outgoing Octopus', 'EXPORT', 'e'), ('COSY-22-12-08', 'Cosy Octopus', 'IMPORT', 'e')]


def agile_p(t):
    """A half-hourly price: cheap overnight, dear at teatime, now and then below zero."""
    hour = (t % DAY) / 3600
    p = 18 + 6 * math.sin((hour - 9) / 24 * 2 * math.pi)
    if 16 <= hour < 19:
        p += 14
    if 2 <= hour < 5 and (t // DAY) % 9 == 0:
        p = -2.5
    return round(p, 3)


def product_rates(code, fuel, kind, start, end):
    """Rows as Octopus returns them, newest first."""
    rows = []
    if kind == 'standing-charges':
        value = {'VAR-22-11-01': 53.0 if fuel == 'electricity' else 31.0, 'AGILE-24-10-01': 48.0, 'GO-VAR-22-10-14': 49.5,
                 'OE-FIX-12M-26-11-09': 47.0 if fuel == 'electricity' else 30.0}.get(code, 50.0)
        rows.append({'value_exc_vat': value, 'value_inc_vat': value, 'valid_from': '2024-10-01T00:00:00Z', 'valid_to': None, 'payment_method': None})
    elif code == 'AGILE-24-10-01':
        for t in range(max(start, int(_clock.time()) - 420 * DAY) // 1800 * 1800, end, 1800):
            rows.append({'value_exc_vat': agile_p(t), 'value_inc_vat': agile_p(t), 'valid_from': iso(t), 'valid_to': iso(t + 1800), 'payment_method': None})
    elif code == 'GO-VAR-22-10-14':
        for day in range(start // DAY * DAY - DAY, end + DAY, DAY):
            for a, b, p in ((day + 1800, day + 5.5 * 3600, 8.5), (day + 5.5 * 3600, day + DAY + 1800, 28.0)):
                if b > start and a < end:
                    rows.append({'value_exc_vat': p, 'value_inc_vat': p, 'valid_from': iso(int(a)), 'valid_to': iso(int(b)), 'payment_method': None})
    elif code == 'VAR-22-11-01':
        change = int(_clock.time()) // DAY * DAY - 40 * DAY
        base = 24.5 if fuel == 'electricity' else 6.2
        for method, extra in (('DIRECT_DEBIT', 0), ('NON_DIRECT_DEBIT', 1.5)):
            rows.append({'value_exc_vat': base + 1 + extra, 'value_inc_vat': base + 1 + extra, 'valid_from': iso(change), 'valid_to': None, 'payment_method': method})
            rows.append({'value_exc_vat': base + extra, 'value_inc_vat': base + extra, 'valid_from': '2024-10-01T00:00:00Z', 'valid_to': iso(change), 'payment_method': method})
    elif code == 'OE-FIX-12M-26-11-09':
        p = 23.9 if fuel == 'electricity' else 5.8
        rows.append({'value_exc_vat': p, 'value_inc_vat': p, 'valid_from': '2026-11-09T00:00:00Z', 'valid_to': None, 'payment_method': None})
    rows = [r for r in rows if parse(r['valid_from']) < end and (r['valid_to'] is None or parse(r['valid_to']) > start)]
    return sorted(rows, key=lambda r: r['valid_from'], reverse=True)


def octopus_backend(query, auth):
    if not auth:
        return {'data': {'savingSessions': None}, 'errors': [{'message': "'Authorization' header not provided.", 'extensions': {
            'errorCode': 'OE-0101', 'errorDescription': 'Please provide the Authorization header to this query/mutation.'}}]}
    now = int(_clock.time())
    today = now // DAY * DAY
    events = [  # two past sessions (one joined), one tomorrow, one power-up in another region
        {'id': 101, 'code': 'EVENT_101', 'rewardPerKwhInOctoPoints': 1800, 'startAt': iso(today - 6 * DAY + 17 * 3600 + 1800),
         'endAt': iso(today - 6 * DAY + 18 * 3600 + 1800), 'eventType': 'TURN_DOWN', 'targetRegion': []},
        {'id': 102, 'code': 'EVENT_102', 'rewardPerKwhInOctoPoints': 1600, 'startAt': iso(today - 2 * DAY + 17 * 3600),
         'endAt': iso(today - 2 * DAY + 18 * 3600), 'eventType': 'TURN_DOWN', 'targetRegion': [{'regionId': '_N'}]},
        {'id': 103, 'code': 'EVENT_103', 'rewardPerKwhInOctoPoints': 2000, 'startAt': iso(today + DAY + 17 * 3600 + 1800),
         'endAt': iso(today + DAY + 18 * 3600 + 1800), 'eventType': 'TURN_DOWN', 'targetRegion': []},
        {'id': 104, 'code': 'EVENT_104', 'rewardPerKwhInOctoPoints': 0, 'startAt': iso(today + DAY + 13 * 3600),
         'endAt': iso(today + DAY + 14 * 3600), 'eventType': 'TURN_UP', 'targetRegion': [{'regionId': '_A'}]},
    ]
    account = {'hasJoinedCampaign': True, 'canJoinCampaign': True, 'signedUpMeterPoint': {'regionId': '_N'},
               'joinedEvents': [{'eventId': 101, 'startAt': events[0]['startAt'], 'endAt': events[0]['endAt'],
                                 'rewardGivenInOctoPoints': 1240, 'eventType': 'TURN_DOWN'},
                                {'eventId': 103, 'startAt': events[2]['startAt'], 'endAt': events[2]['endAt'],
                                 'rewardGivenInOctoPoints': None, 'eventType': 'TURN_DOWN'}]}
    if 'savingSessions' in query:
        return {'data': {'savingSessions': {'events': events, 'account': account if OCTOPUS_ACCOUNT in query else None}}}
    return {'data': {}}


def octopus_graphql(query, auth):
    if 'obtainKrakenToken' in query:
        if OCTOPUS_KEY not in query:
            return {'errors': [{'message': 'Invalid data.', 'path': ['obtainKrakenToken'], 'extensions': {
                'errorType': 'VALIDATION', 'errorCode': 'KT-CT-1139', 'errorDescription': 'Authentication failed.'}}],
                'data': {'obtainKrakenToken': None}}
        import base64
        claims = base64.urlsafe_b64encode(json.dumps({'exp': int(_clock.time()) + 3600}).encode()).decode().rstrip('=')
        return {'data': {'obtainKrakenToken': {'token': 'eyJhbGciOiJIUzI1NiJ9.' + claims + '.sig'}}}
    if not auth:
        return {'errors': [{'message': "'Authorization' header not provided.", 'extensions': {
            'errorType': 'AUTHORIZATION', 'errorCode': 'KT-CT-1112', 'errorDescription': 'You must provide the AUTHORIZATION header.'}}],
            'data': None}
    data = {}
    if 'loyaltyPointLedgers' in query:
        data['loyaltyPointLedgers'] = [{'balanceCarriedForward': '4321'}]
    if 'account(accountNumber:' in query:
        if OCTOPUS_ACCOUNT not in query:
            return {'errors': [{'message': 'Unauthorized.', 'extensions': {'errorType': 'NOT_FOUND', 'errorCode': 'KT-CT-4123'}}],
                    'data': {'account': None}}
        tariffs = octopus_tariffs()
        agreements = lambda prefix: [{'validFrom': iso(a), 'validTo': iso(b) if b else None,  # noqa: E731
                                      'tariff': {'productCode': code, 'tariffCode': prefix + '-1R-' + code + '-N'}}
                                     for a, b, code, *_ in [(max(x[0], int(_clock.time()) - 500 * DAY),) + x[1:] for x in tariffs]]
        data['account'] = {
            'electricityAgreements': [{'meterPoint': {'mpan': MPAN, 'direction': 'IMPORT', 'meters': [
                {'serialNumber': ELEC_SERIAL, 'activeFrom': '2023-03-01', 'smartImportElectricityMeter': {'deviceId': OCTOPUS_DEVICE}}],
                'agreements': agreements('E')}}],
            'gasAgreements': [{'meterPoint': {'mprn': MPRN, 'meters': [
                {'serialNumber': GAS_SERIAL, 'activeFrom': '2023-03-01', 'consumptionUnits': 'm³'}],
                'agreements': agreements('G')}}]}
    now = int(_clock.time())
    for alias, device, grouping, start, end in re.findall(
            r'(\w+): smartMeterTelemetry\(deviceId: "([^"]+)", grouping: (\w+), start: "([^"]+)", end: "([^"]+)"\)', query):
        start, end = parse(start), min(parse(end), now)
        rows = []
        if grouping == 'TEN_SECONDS':
            for t in range(start - start % 10, end - 20, 10):
                rows.append({'readAt': iso(t).replace('Z', '+00:00'), 'consumptionDelta': '%.1f' % (home_w(t) / 360), 'demand': '%.1f' % home_w(t)})
        elif grouping == 'HALF_HOURLY':
            for t in range(start - start % 1800, end, 1800):
                stop = min(t + 1800, end)
                wh = sum(home_w(x) for x in range(t, stop, 60)) / 60
                rows.append({'readAt': iso(t).replace('Z', '+00:00'), 'consumptionDelta': '%.1f' % wh, 'demand': '%.1f' % home_w(stop - 1)})
        data[alias] = rows
    return {'data': data}


def octopus_rest(path, q, auth):
    public = path.startswith('/octopus/v1/products/')
    if not public and not auth.startswith('Basic '):
        return 401, {'detail': 'Authentication credentials were not provided.'}
    m = re.match(r'^/octopus/v1/(electricity|gas)-meter-points/(\w+)/meters/(\w+)/consumption/$', path)
    if m:
        fuel = m.group(1)
        if (fuel == 'electricity' and (m.group(2), m.group(3)) != (MPAN, ELEC_SERIAL)) or \
                (fuel == 'gas' and (m.group(2), m.group(3)) != (MPRN, GAS_SERIAL)):
            return 404, {'detail': 'Not found.'}
        lag = int(_clock.time()) // DAY * DAY - (0 if fuel == 'electricity' else DAY)   # readings up to midnight UTC
        start, end = parse(q['period_from']), min(parse(q.get('period_to', iso(lag))), lag)
        start = max(start, int(_clock.time()) - 450 * DAY)
        start -= start % 1800
        size, page = int(q.get('page_size', 100)), int(q.get('page', 1))
        times = list(range(start, end, 1800))
        chunk = times[(page - 1) * size: page * size]
        results = []
        for t in chunk:
            if fuel == 'electricity':
                value = round(sum(home_w(x) for x in range(t, t + 1800, 60)) / 60 / 1000, 3)
            else:
                value = round(home_gas_kwh(t) * 3.6 / (1.02264 * 39.5), 3)
            results.append({'consumption': value, 'interval_start': iso(t).replace('Z', '+00:00'), 'interval_end': iso(t + 1800).replace('Z', '+00:00')})
        following = ('https://elsewhere.example/v1/consumption/?page=%d&page_size=%d' % (page + 1, size)) if page * size < len(times) else None
        return 200, {'count': len(times), 'next': following, 'previous': None, 'results': results}
    if path == '/octopus/v1/products/':
        at = parse(q['available_at']) if q.get('available_at') else int(_clock.time())
        results = []
        for code, name, direction, fuels in OTHER_PRODUCTS:
            if code.startswith('OE-FIX-12M-26-11') and at < int(_clock.time()) - 5 * DAY:
                continue
            results.append({'code': code, 'direction': direction, 'display_name': name, 'full_name': name, 'is_variable': 'FIX' not in code,
                            'is_green': False, 'is_tracker': False, 'is_prepay': False, 'is_business': False, 'brand': 'OCTOPUS_ENERGY',
                            'available_from': '2024-10-01T00:00:00+01:00', 'available_to': None})
        results.append({'code': 'BUS-AGILE-1', 'direction': 'IMPORT', 'display_name': 'Agile Octopus', 'is_business': True,
                         'available_from': '2024-10-01T00:00:00Z', 'available_to': None, 'brand': 'OCTOPUS_ENERGY'})
        return 200, {'count': len(results), 'next': None, 'previous': None, 'results': results}
    m = re.match(r'^/octopus/v1/products/([\w-]+)/(electricity|gas)-tariffs/([\w-]+)/(standard-unit-rates|standing-charges)/$', path)
    if m and any(m.group(1) == p[0] for p in OTHER_PRODUCTS):
        code, fuel, tariff, kind = m.groups()
        info = [p for p in OTHER_PRODUCTS if p[0] == code][0]
        if (fuel == 'gas' and 'g' not in info[3]) or not tariff.endswith('-' + code + '-N'):
            return 404, {'detail': 'Not found.'}
        start = parse(q['period_from']) if q.get('period_from') else int(_clock.time()) - 30 * DAY
        end = parse(q['period_to']) if q.get('period_to') else int(_clock.time()) + DAY
        rows = product_rates(code, fuel, kind, start, end)
        size, page = int(q.get('page_size', 100)), int(q.get('page', 1))
        chunk = rows[(page - 1) * size: page * size]
        following = ('https://api.octopus.energy%s?page=%d' % (path[len('/octopus'):], page + 1)) if page * size < len(rows) else None
        return 200, {'count': len(rows), 'next': following, 'previous': None, 'results': chunk}
    m = re.match(r'^/octopus/v1/products/([\w-]+)/(electricity|gas)-tariffs/([\w-]+)/(standard-unit-rates|standing-charges)/$', path)
    if m:
        for start, end, code, e_unit, e_standing, g_unit, g_standing in octopus_tariffs():
            if code == m.group(1):
                value = {('electricity', 'standard-unit-rates'): e_unit, ('electricity', 'standing-charges'): e_standing,
                         ('gas', 'standard-unit-rates'): g_unit, ('gas', 'standing-charges'): g_standing}[(m.group(2), m.group(4))]
                return 200, {'count': 1, 'next': None, 'previous': None, 'results': [
                    {'value_exc_vat': value, 'value_inc_vat': value, 'valid_from': '2025-08-01T00:00:00Z', 'valid_to': None, 'payment_method': None}]}
        return 404, {'detail': 'No such product.'}
    return 404, {'detail': 'Not mocked.'}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype='application/json'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        path = url.path
        if path == '/control':
            FAIL.clear()
            FAIL.update(x for x in q.get('fail', '').split(',') if x)
            MODE['region'] = q.get('region', 'normal')
            MODE['warn'] = q.get('warn', 'none')
            return self.send(200, {'fail': sorted(FAIL), 'mode': MODE})
        for name in FAIL:
            if name in path:
                return self.send(503, {'error': 'mock failure'})
        if path.startswith('/octopus/'):
            code, body = octopus_rest(path, q, self.headers.get('Authorization') or '')
            return self.send(code, body)
        if path == '/commons/w/index.php':
            title = q.get('title', '')
            if not title.startswith('Special:FilePath/') or 'Missing' in title:
                return self.send(404, 'No such file', 'text/plain')
            return self.send(200, mock_photo(title), 'image/png')
        if path == '/bmrs/api/v1/datasets/FUELINST/stream':
            start, end = parse(q['publishDateTimeFrom']), parse(q['publishDateTimeTo'])
            out = []
            t = start - start % 300
            while t <= end:
                period_start = t - 300  # published five minutes after the period starts
                if period_start + 300 <= end:
                    f, _, _ = fuels(period_start)
                    day = datetime.fromtimestamp(period_start, timezone.utc).date()
                    for fuel, mw in f.items():
                        out.append({'dataset': 'FUELINST', 'publishTime': iso(t), 'startTime': iso(period_start),
                                    'settlementDate': day.isoformat(), 'settlementPeriod': 1, 'fuelType': fuel,
                                    'generation': mw})
                t += 300
            return self.send(200, out)
        if path == '/bmrs/api/v1/system/frequency/stream':
            start, end = parse(q['from']), parse(q['to'])
            out = []
            t = start - start % 15
            while t <= end - 60:
                hz = 50 + 0.06 * math.sin(t / 97.0) + 0.03 * math.sin(t / 13.0) + trip_offset(t)
                out.append({'measurementTime': iso(t), 'frequency': round(hz, 3)})
                t += 15
            return self.send(200, out)
        if path == '/entsoe/api':
            status, xml = entsoe_xml(q)
            return self.send(status, xml, 'text/html' if status == 401 else 'application/xml')
        if path == '/openmeteo/forecast':
            return self.send(*open_meteo(q))
        if path == '/odre/catalog/datasets/eco2mix-national-tr/records':
            return self.send(*odre_records(q))
        if path == '/energinet/dataset/CO2Emis':
            return self.send(*energinet_co2(q))
        if path == '/gas/instantaneousflow/sites':
            if gas_limited():
                return self.send(429, {'error': {'code': '429', 'message': 'Too many requests. You are temporarily blocked from accessing this resource.'}})
            return self.send(200, gas_sites_payload())
        if path.startswith('/bmrs/api/v1/balancing/settlement/system-prices/'):
            day = date.fromisoformat(path.rsplit('/', 1)[1])
            rows = []
            for sp in range(1, settlement_periods_mock(day) + 1):
                t = settlement_start(day, sp)
                if t + 1800 + 600 > _clock.time():
                    break
                price, niv = imbalance(t)
                rows.append({'settlementDate': day.isoformat(), 'settlementPeriod': sp, 'startTime': iso(t), 'systemSellPrice': price,
                             'systemBuyPrice': price, 'netImbalanceVolume': niv, 'priceDerivationCode': 'P'})
            return self.send(200, {'metadata': {'datasets': ['DISEBSP']}, 'data': rows})
        if path == '/bmrs/api/v1/datasets/DISBSAD':
            start, end = parse(q['from']), parse(q['to'])
            if end - start > 24 * 3600:          # as Elexon: a day at a time
                return self.send(400, {'status': 400, 'errors': {'': ['The date range must not exceed 1 day']}})
            rows = []
            t = start - start % 1800
            while t < min(end, _clock.time() - 1800):
                rows.extend(disbsad(t))
                t += 1800
            return self.send(200, {'data': rows})
        if path == '/bmrs/api/v1/temperature':
            first, last = date.fromisoformat(q['from']), date.fromisoformat(q['to'])
            if (last - first).days > 366:
                return self.send(400, {'status': 400, 'errors': {'': ['The date range between From and To inclusive must not exceed 367 days']}})
            rows = []
            d = last
            while d >= first:
                if TEMP_START <= d <= datetime.fromtimestamp(_clock.time(), timezone.utc).date():
                    rows.append(temperature(d))
                d -= timedelta(days=1)
            return self.send(200, {'metadata': {'datasets': ['TEMP']}, 'data': rows})
        if path == '/bmrs/api/v1/balancing/pricing/market-index':
            start, end = parse(q['from']), parse(q['to'])
            out = []
            t = start - start % 1800
            while t < end - 1800:
                price = mid_price(t)
                out.append({'startTime': iso(t), 'dataProvider': 'APXMIDP', 'settlementDate': '2026-11-04',
                            'settlementPeriod': 1, 'price': price, 'volume': 900.5})
                out.append({'startTime': iso(t), 'dataProvider': 'N2EXMIDP', 'settlementDate': '2026-11-04',
                            'settlementPeriod': 1, 'price': 0, 'volume': 0})
                t += 1800
            return self.send(200, {'data': [x for x in out if x['dataProvider'] == q.get('dataProviders', 'APXMIDP')]})
        if path.startswith('/carbon/regional/intensity/') and 'regionid' not in path:
            parts = path.split('/')
            frm = parse(parts[4])
            start, end = (frm - 86400, frm) if parts[5] == 'pt24h' else (frm, frm + 48 * 3600)
            data = []
            t = start - start % 1800
            while t < end:
                data.append({'from': iso_min(t), 'to': iso_min(t + 1800),
                             'regions': [region_entry(rid, t) for rid in range(1, 19)]})
                t += 1800
            return self.send(200, {'data': data})
        if path.startswith('/carbon/intensity/') or path.startswith('/carbon/regional/intensity/'):
            parts = path.split('/')
            regional = parts[2] == 'regional'
            frm = parse(parts[4] if regional else parts[3])
            kind = parts[5] if regional else parts[4]
            now = 1e18 if kind != 'fw48h' else None
            if kind == 'pt24h':
                start, end = frm - 86400, frm
            elif kind == 'fw48h':
                start, end = frm, frm + 48 * 3600
            else:
                start, end = frm, parse(kind)
            data = []
            t = start - start % 1800
            import time as _time
            real_now = _time.time()
            while t < end:
                v = carbon(t)
                if regional:
                    v = {'zero': 0, 'low': int(3 + 3 * math.sin(t / 9000.0))}.get(MODE['region'], max(5, int(v * 0.35)))
                entry = {'from': iso_min(t), 'to': iso_min(t + 1800),
                         'intensity': {'forecast': v if regional and MODE['region'] in ('zero', 'low') else v + 4, 'actual': (v if (t + 1800 <= real_now and not regional) else None),
                                       'index': index(v)}}
                if regional:
                    entry['intensity'].pop('actual')
                    mix = ({'wind': 61.8, 'nuclear': 33.4, 'hydro': 4.8} if MODE['region'] in ('zero', 'low')
                           else {'wind': 41.2, 'nuclear': 24.6, 'gas': 18.3, 'imports': 9.1, 'hydro': 6.8})
                    entry['generationmix'] = [{'fuel': fuel, 'perc': mix.get(fuel, 0)} for fuel in
                                              ('biomass', 'coal', 'imports', 'gas', 'nuclear', 'other', 'hydro', 'solar', 'wind')]
                data.append(entry)
                t += 1800
            if regional and MODE['region'] == 'empty':
                return self.send(200, {'data': {'regionid': 2, 'dnoregion': 'SP Distribution',
                                                'shortname': 'South Scotland', 'data': []}})
            if regional and MODE['region'] == 'allregions':
                return self.send(200, {'data': [{'from': e['from'], 'to': e['to'], 'regions': [
                    {'regionid': 1, 'shortname': 'North Scotland', 'intensity': {'forecast': 1, 'index': 'very low'}},
                    {'regionid': 2, 'shortname': 'South Scotland', 'intensity': e['intensity']}]} for e in data]})
            if regional:
                return self.send(200, {'data': {'regionid': 2, 'dnoregion': 'SP Distribution',
                                                'shortname': 'South Scotland', 'data': data}})
            return self.send(200, {'data': data})
        if path == '/bmrs/api/v1/reference/bmunits/all':
            return self.send(200, [{'nationalGridBmUnit': u['ngc'], 'elexonBmUnit': u['elexon'],
                                    'eic': '48W000' + u['ngc'], 'fuelType': u['fuel'] or None,
                                    'leadPartyName': u['party'], 'bmUnitType': u['type'], 'fpnFlag': True,
                                    'bmUnitName': u['name'] or None,
                                    'generationCapacity': str(round(u['cap'])) if u['cap'] > 0 else '0'}
                                   for u in FLEET])
        if path == '/bmrs/api/v1/datasets/PN':
            from datetime import date as _date
            day = _date.fromisoformat(q['settlementDate'])
            period = int(q['settlementPeriod'])
            start = settlement_start(day, period)
            if start > _clock.time() + 3 * 3600:
                return self.send(200, {'data': []})
            points = [start, start + 900, start + 1800]
            levels = [unit_levels(p) for p in points]
            rows = []
            for unit in FLEET:
                for i in range(2):
                    rows.append({'dataset': 'PN', 'settlementDate': day.isoformat(), 'settlementPeriod': period,
                                 'timeFrom': iso(points[i]), 'timeTo': iso(points[i + 1]),
                                 'levelFrom': levels[i][unit['ngc']], 'levelTo': levels[i + 1][unit['ngc']],
                                 'nationalGridBmUnit': unit['ngc'], 'bmUnit': unit['elexon']})
            return self.send(200, {'data': rows})
        if path == '/bmrs/api/v1/datasets/B1610':
            # Metered output a week after the day: what each unit said it would do, give or take,
            # with wind farms making a tenth less than they said, as they often do
            from datetime import date as _date
            day = _date.fromisoformat(q['settlementDate'])
            period = int(q['settlementPeriod'])
            start = settlement_start(day, period)
            B1610_ASKED.append((day.isoformat(), period))
            if start > _clock.time() - B1610_LAG_DAYS * 86400:
                return self.send(200, {'data': []})
            mid = unit_levels(start + 900)
            rows = []
            for unit in FLEET:
                level = mid[unit['ngc']] * (0.9 if unit.get('fuel') == 'WIND' else 1.0) * (1 + 0.04 * math.sin(start / 5000.0 + len(unit['ngc'])))
                rows.append({'dataset': 'B1610', 'psrType': 'Generation', 'bmUnit': unit['elexon'], 'nationalGridBmUnitId': unit['ngc'],
                             'settlementDate': day.isoformat(), 'settlementPeriod': period, 'quantity': round(level / 2, 3)})
            rows.append({'dataset': 'B1610', 'bmUnit': '2__AALAB000', 'nationalGridBmUnitId': None, 'settlementDate': day.isoformat(),
                         'settlementPeriod': period, 'quantity': -0.136})
            return self.send(200, {'data': rows})
        if path == '/bmrs/api/v1/datasets/BOALF':
            start, end = parse(q['from']), parse(q['to'])
            now = _clock.time()
            block = int(now // 3600) * 3600
            rows = []
            for n, ngc in enumerate(CURTAILED):
                a = block + 600 * n
                pn = unit_levels(a)[ngc]
                low = round(pn * 0.2, 1)
                profile = [(a, pn), (a + 300, low), (a + 2700, low), (a + 3000, unit_levels(a + 3000)[ngc])]
                for (t0, l0), (t1, l1) in zip(profile, profile[1:]):
                    if start <= t0 <= end:
                        rows.append({'dataset': 'BOALF', 'settlementDate': '', 'settlementPeriodFrom': 1,
                                     'settlementPeriodTo': 2, 'timeFrom': iso(t0), 'timeTo': iso(t1),
                                     'levelFrom': l0, 'levelTo': l1, 'nationalGridBmUnit': ngc,
                                     'bmUnit': 'T_' + ngc, 'acceptanceNumber': 1000 + int(block // 3600) % 1000 * 10 + n,
                                     'acceptanceTime': iso(a - 120), 'deemedBoFlag': False, 'soFlag': True,
                                     'storFlag': False, 'rrFlag': False})
            return self.send(200, {'data': rows})
        if path.startswith('/bmrs/api/v1/balancing/settlement/indicative/cashflows/all/') or \
                path.startswith('/bmrs/api/v1/balancing/settlement/acceptance/volumes/all/'):
            from datetime import date as _date
            parts = path.split('/')
            side, day, period = parts[-3], _date.fromisoformat(parts[-2]), int(parts[-1])
            if settlement_start(day, period) + 1800 + 900 > _clock.time():
                return self.send(200, {'data': []})
            return self.send(200, {'data': balancing_rows('cash' if 'cashflows' in path else 'vol', side, day, period)})
        if path == '/bmrs/api/v1/balancing/bid-offer/all':
            rows = []
            for unit in FLEET:
                if unit['fuel'] in ('WIND', 'CCGT', 'OCGT', 'BATTERY'):
                    r = h01(unit['ngc'])
                    bid = -(60 + 40 * r) if unit['fuel'] == 'WIND' else 30 + 40 * r
                    offer = 120 + 80 * r
                    for pair in (-1, 1):
                        rows.append({'settlementDate': q['settlementDate'], 'settlementPeriod': int(q['settlementPeriod']),
                                     'nationalGridBmUnit': unit['ngc'], 'bmUnit': unit['elexon'], 'levelFrom': pair * 50,
                                     'levelTo': pair * 50, 'bid': round(bid, 2), 'offer': round(offer, 2), 'pairId': pair})
            return self.send(200, {'data': rows})
        if path == '/neso/api/3/action/package_show' and q.get('id') == 'constraint-breakdown':
            return self.send(200, {'success': True, 'result': {'resources': [
                {'id': 'cb-2025', 'name': 'Constraint Breakdown 2025-2026', 'datastore_active': True},
                {'id': 'cb-2026', 'name': 'Constraint Breakdown 2026-2027', 'datastore_active': True}]}})
        if path == '/neso/api/3/action/datastore_search' and q.get('resource_id', '').startswith('cb-'):
            records = constraint_records()
            records = records[:120] if q['resource_id'] == 'cb-2026' else records[120:]
            return self.send(200, {'success': True, 'result': {'records': records, 'total': len(records)}})
        if path == '/bmrs/api/v1/forecast/system/loss-of-load':
            start, end = parse(q['from']), parse(q['to'])
            rows = []
            t = start - start % 1800
            while t <= end:
                for horizon in (1, 2, 4, 8, 12):
                    publish = t - horizon * 3600
                    if publish <= _clock.time():
                        margin = 8000 + 4000 * math.sin(t / 20000.0) - 300 * horizon
                        rows.append({'publishTime': iso(publish), 'startTime': iso(t), 'forecastHorizon': horizon,
                                     'lossOfLoadProbability': 0.0 if margin > 3000 else 0.002, 'deratedMargin': round(margin, 3)})
                t += 1800
            return self.send(200, {'data': rows})
        if path == '/bmrs/api/v1/remit/list/by-event':
            return self.send(200, {'data': [{'id': 900000 + k, 'mrid': 'MOCK-%d' % k, 'revisionNumber': 1} for k in range(len(mock_remit()))]})
        if path == '/bmrs/api/v1/remit':
            ids = [int(v) for v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('messageId', [])]
            events = mock_remit()
            return self.send(200, {'data': [dict(events[i - 900000], id=i, mrid='MOCK-%s-%s' % (events[i - 900000]['assetId'], events[i - 900000]['eventStartTime'][:13]), revisionNumber=1)
                                            for i in ids if 0 <= i - 900000 < len(events)]})
        if path == '/bmrs/api/v1/system/warnings':
            return self.send(200, {'data': mock_warnings(parse(q['publishDateTimeFrom']), parse(q['publishDateTimeTo']))})
        if path.startswith('/pvlive/api/v4/pes/'):
            pes = int(path.rsplit('/', 1)[1])
            share = 1.0 if pes == 0 else PES_SOLAR_SHARE.get(pes, 0.05)
            start, end = parse(q['start']), parse(q['end'])
            real_now = _clock.time()
            rows = []
            t = start - start % 1800
            while t <= end:
                if t <= real_now - 360:
                    rows.append([pes, iso(t), round(solar_mw(t - 900) * share, 1)])
                t += 1800
            return self.send(200, {'data': rows, 'meta': ['pes_id', 'datetime_gmt', 'generation_mw']})
        if path == '/neso/api/3/action/resource_show':
            return self.send(200, {'success': True, 'result': {
                'id': q.get('id'), 'url': 'http://%s/neso/files/202611041425_embedded_forecast.csv' % self.headers.get('Host', '127.0.0.1:%d' % PORT)}})
        if path == '/neso/files/202611041425_embedded_forecast.csv':
            import time as _time
            now = _time.time()
            lines = ['DATE_GMT,TIME_GMT,SETTLEMENT_DATE,SETTLEMENT_PERIOD,EMBEDDED_WIND_FORECAST,'
                     'EMBEDDED_WIND_CAPACITY,EMBEDDED_SOLAR_FORECAST,EMBEDDED_SOLAR_CAPACITY']
            day = (datetime.fromtimestamp(now, timezone.utc) - timedelta(hours=2)).date()
            for d in range(0, 3):
                current = day + timedelta(days=d)
                for period in range(1, 51):
                    start = settlement_start(current, period)
                    if start >= uk_midnight_utc(current + timedelta(days=1)):
                        break
                    if start < now - 3600:
                        continue
                    _, emb_wind, sol = fuels(start + 900)
                    g = datetime.fromtimestamp(start, timezone.utc)
                    lines.append('%sT00:00:00,%s,%s,%d,%d,6600,%d,17000' % (
                        g.date().isoformat(), g.strftime('%H:%M'), current.isoformat(), period,
                        emb_wind * 1.03, sol * 1.05))
            return self.send(200, '\n'.join(lines) + '\n', 'text/csv')
        if path.endswith('/download/demanddataupdate.csv'):
            import time as _time
            now = _time.time()
            header = ('SETTLEMENT_DATE,SETTLEMENT_PERIOD,ND,FORECAST_ACTUAL_INDICATOR,TSD,ENGLAND_WALES_DEMAND,'
                      'EMBEDDED_WIND_GENERATION,EMBEDDED_WIND_CAPACITY,EMBEDDED_SOLAR_GENERATION,EMBEDDED_SOLAR_CAPACITY,'
                      'NON_BM_STOR,PUMP_STORAGE_PUMPING,SCOTTISH_TRANSFER,IFA_FLOW,IFA2_FLOW,BRITNED_FLOW,MOYLE_FLOW,'
                      'EAST_WEST_FLOW,NEMO_FLOW,NSL_FLOW,ELECLINK_FLOW,VIKING_FLOW,GREENLINK_FLOW')
            lines = [header]
            today = datetime.fromtimestamp(now, timezone.utc).date()
            for back in range(9, -3, -1):
                current = today - timedelta(days=back)
                for period in range(1, 51):
                    start = settlement_start(current, period)
                    if start >= uk_midnight_utc(current + timedelta(days=1)):
                        break
                    _, emb_wind, sol = fuels(start + 900)
                    flag = 'A' if start < now - 86400 else 'F'
                    date_text = current.strftime('%d-%b-%Y').upper() if back % 2 else current.isoformat()
                    lines.append('%s,%d,25000,%s,26000,23000,%d,6600,%d,17000,0,0,0,0,0,0,0,0,0,0,0,0,0' % (
                        date_text, period, flag, emb_wind, sol))
            return self.send(200, '\n'.join(lines) + '\n', 'text/csv')
        if path == '/neso/api/3/action/package_show' and q.get('id') == 'transmission-entry-capacity-tec-register':
            return self.send(200, {'success': True, 'result': {'resources': [
                {'id': 'tec-csv', 'name': 'TEC Register CSV', 'datastore_active': False},
                {'id': 'tec', 'name': 'TEC Register', 'datastore_active': True, 'last_modified': TEC_VERSION[0]}]}})
        if path == '/neso/api/3/action/datastore_search' and q.get('resource_id') == 'tec':
            TEC_ASKED.append(q.get('limit'))
            records = tec_records()
            return self.send(200, {'success': True, 'result': {'records': records[:int(q.get('limit', 100))], 'total': len(records)}})
        if path == '/neso/api/3/action/package_show' and q.get('id') == 'system-inertia':
            return self.send(200, {'success': True, 'result': {'resources': inertia_resources(), 'notes': INERTIA_NOTES[0]}})
        if path == '/neso/api/3/action/datastore_search' and q.get('resource_id', '').startswith('in-') and q['resource_id'] != 'in-cost':
            records = inertia_records(int(q['resource_id'][3:]))
            if 'desc' in q.get('sort', ''):
                records = records[::-1]
            offset, limit = int(q.get('offset', 0)), int(q.get('limit', 100))
            INERTIA_ASKED.append(q['resource_id'])
            return self.send(200, {'success': True, 'result': {'records': records[offset:offset + limit], 'total': len(records)}})
        if path == '/neso/api/3/action/package_show' and q.get('id') == 'eac-auction-results':
            return self.send(200, {'success': True, 'result': {'resources': [
                {'id': 'eac-daily', 'name': 'NESO Response-Reserve Daily Results Summary', 'datastore_active': True},
                {'id': 'eac-sum', 'name': 'NESO Response-Reserve Results Summary', 'datastore_active': True},
                {'id': 'eac-arch', 'name': 'NESO Response-Reserve Results Summary FY2023 (Archive)', 'datastore_active': True}]}})
        if path == '/neso/api/3/action/datastore_search' and q.get('resource_id') == 'eac-sum':
            now = _clock.time()
            first = int((now - 2 * 86400) // 14400) * 14400 - 3600
            records = []
            products = [('Dynamic Containment LF', 1150), ('Dynamic Containment HF', 900), ('DML', 480), ('DMH', 450),
                        ('DRL', 260), ('DRH', 310), ('PQR', 320), ('NQR', 180)]
            for block in range(first, int(now + 86400), 14400):
                for name, base in products:
                    records.append({'auctionID': 100, 'auctionProduct': name, 'serviceType': 'Response',
                                    'deliveryStart': iso(block), 'deliveryEnd': iso(block + 14400),
                                    'clearedVolume': round(base * (0.85 + 0.3 * abs(math.sin(block / 50000.0)))),
                                    'clearingPrice': round(2 + 3 * abs(math.sin(block / 70000.0)), 2)})
            records.reverse()
            return self.send(200, {'success': True, 'result': {'records': records}})
        if path == '/neso/api/3/action/package_show' and q.get('id') in ('day-ahead-constraint-flows-and-limits', 'thermal-constraint-costs',
                                                                            'wind-bmu-boa-volumes'):
            resources = {
                'day-ahead-constraint-flows-and-limits': [{'id': 'dacfl', 'name': 'Day Ahead Constraint Flows and Limits', 'datastore_active': True},
                                                          {'id': 'diag', 'name': 'Network Diagram Scotland', 'datastore_active': False}],
                'thermal-constraint-costs': [{'id': 'tcc-old', 'name': 'Thermal Constraint Costs 20-21', 'datastore_active': False},
                                             {'id': 'tcc-2025', 'name': 'Thermal Constraint Costs Data 25-26', 'datastore_active': True},
                                             {'id': 'tcc-2026', 'name': 'Thermal Constraint Costs Data 26-27', 'datastore_active': True}],
                'wind-bmu-boa-volumes': [{'id': 'wboa-2026', 'name': 'Wind BOA Volumes 2026/27', 'datastore_active': True},
                                         {'id': 'wboa-2024', 'name': 'Wind BOA Volumes 2024/25', 'datastore_active': True},
                                         {'id': 'wboa-2025', 'name': 'Wind BOA Volumes 2025/26', 'datastore_active': True}],
            }[q['id']]
            return self.send(200, {'success': True, 'result': {'resources': resources}})
        if path == '/neso/api/3/action/datastore_search_sql' and 'hgm' not in q.get('sql', ''):
            records = neso_sql(q.get('sql', ''))
            if records == 'firewall':
                body = b'<!DOCTYPE html><html><body>Access denied</body></html>'
                self.send_response(403)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if records == 'forbidden':
                return self.send(403, {'success': False, 'error': {'message': "Access denied: {'permissions': ['Not authorized to call function']}"}})
            if records is not None:
                return self.send(200, {'success': True, 'result': {'records': records}})
        if path == '/neso/api/3/action/package_show' and q.get('id') == 'historic-generation-mix':
            return self.send(200, {'success': True, 'result': {'resources': [
                {'id': 'hgm-csv', 'datastore_active': False}, {'id': 'hgm', 'datastore_active': True}]}})
        if path == '/neso/api/3/action/datastore_search_sql':
            sql = q.get('sql', '')
            since = re.search(r'"DATETIME" > \'([^\']+)\'', sql)
            limit = re.search(r'LIMIT (\d+)', sql)
            if not since or not limit or '"hgm"' not in sql:
                return self.send(400, {'success': False, 'error': {'message': 'bad sql'}})
            start = max(parse(since.group(1)) + 1800, HISTORY_START)
            start -= start % 1800
            end = min(start + int(limit.group(1)) * 1800, int(_clock.time()) - 2 * 86400)
            end -= end % 1800
            return self.send(200, {'success': True, 'result': {'records': [history_row(t) for t in range(start, end, 1800)]}})
        if path in ('/bmrs/api/v1/forecast/demand/day-ahead/latest', '/bmrs/api/v1/forecast/demand/day-ahead'):
            if 'from' not in q:
                q['from'], q['to'] = iso_min(_clock.time() - _clock.time() % 1800), iso_min(_clock.time() + 18 * 3600)
            start, end = parse(q['from']), parse(q['to'])
            rows = []
            for t in range(start - start % 1800, end, 1800):
                for boundary in ('N', 'Z1'):
                    rows.append({'publishTime': iso(start - 3600), 'startTime': iso(t), 'boundary': boundary,
                                 'nationalDemand': round(demand_mw(t) - solar_mw(t) * 0.8), 'transmissionSystemDemand': round(demand_mw(t) + 600)})
            return self.send(200, {'data': rows})
        if path == '/bmrs/api/v1/forecast/generation/wind/latest':
            start, end = parse(q['from']), parse(q['to'])
            return self.send(200, {'data': [{'publishTime': iso(start - 3600), 'startTime': iso(t), 'generation': round(wind_total(t) * 0.82)}
                                            for t in range(start - start % 3600, end, 3600)]})
        return self.send(404, {'error': 'not mocked: ' + path})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if any(name in path for name in FAIL):
            return self.send(503, {'error': 'mock failure'})
        if path == '/gas/publications/gasday':
            if gas_limited():
                return self.send(429, {'error': {'code': '429', 'message': 'Too many requests. You are temporarily blocked from accessing this resource.'}})
            try:
                code, payload = gas_publications(json.loads(body))
            except (ValueError, KeyError, TypeError):
                return self.send(400, {'error': {'code': '1000', 'message': 'Bad request'}})
            return self.send(code, payload)
        if path == '/octopus-backend/v1/graphql/':
            try:
                query = json.loads(body)['query']
            except (ValueError, KeyError, TypeError):
                return self.send(400, {'errors': [{'message': 'Must provide query string.'}]})
            return self.send(200, octopus_backend(query, self.headers.get('Authorization') or ''))
        if path != '/octopus/v1/graphql/':
            return self.send(404, {'error': 'not mocked: ' + path})
        try:
            query = json.loads(body)['query']
        except (ValueError, KeyError, TypeError):
            return self.send(400, {'errors': [{'message': 'Must provide query string.'}]})
        return self.send(200, octopus_graphql(query, self.headers.get('Authorization') or ''))


if __name__ == '__main__':
    ThreadingHTTPServer((sys.argv[3] if len(sys.argv) > 3 else '127.0.0.1', PORT), Handler).serve_forever()
