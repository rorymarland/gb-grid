#!/usr/bin/env python3
"""Check app/stations.csv's capacities against NESO's TEC register.

Usage: python3 -I tools/check_capacities.py [--min 50]

Reads the register (one request to NESO), matches each station to the register's built projects
by name, and lists:
  - stations whose capacity differs from what the register says is connected by over a quarter;
  - stations with no capacity that the register can fill in;
  - stations it couldn't match.
It changes nothing: a difference can be a wrong capacity in the station list, or a register entry
that covers a different set of units (an extension, several phases under one name, a site that
has closed but kept a sliver of its agreement). Corrections go in OVERRIDES in
tools/build_stations.py, by hand, once checked.

The register's figure is what a station may export, which for a wind or solar farm is usually
its installed capacity and for a thermal plant can be a little under it."""
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'app'))

from gridlive import pipeline  # noqa: E402
from gridlive.config import STATIONS_PATH  # noqa: E402
from gridlive.store import Store  # noqa: E402
from gridlive.units import Fleet  # noqa: E402

# Words that say what a site is rather than which one it is
GENERIC = {'wind', 'farm', 'windfarm', 'offshore', 'onshore', 'power', 'station', 'energy', 'storage', 'battery', 'solar',
           'park', 'project', 'limited', 'ltd', 'the', 'of', 'and', 'phase', 'bess', 'ccgt', 'ocgt', 'gt', 'plc',
           'generation', 'site', 'scheme', 'hydro', 'pv', 'chp', 'substation', 'kv', 'centre', 'development', 'community'}
# Words that make a project a different one from the station of the same name
OTHER_PART = {'extension', 'ii', 'iii', 'iv', '2', '3', '4', 'repowering', 'repower', 'tertiary', 'expansion'}


def words(name):
    return [w for w in re.findall(r'[a-z0-9]+', name.lower().replace("'", ''))]


def key_words(name):
    return {w for w in words(name) if w not in GENERIC and w not in OTHER_PART and len(w) > 2}


def match(station, projects):
    """The built projects that are this station: every distinctive word of the station's name is
    in the project's, and the project isn't an extension or later phase the station's name
    doesn't mention."""
    mine = key_words(station['name'])
    parts = set(words(station['name'])) & OTHER_PART
    if not mine:
        return []
    found = []
    for p in projects:
        theirs = set(words(p['name']))
        if mine <= theirs and (theirs & OTHER_PART) <= parts:
            found.append(p)
    return found


def main():
    smallest = float(sys.argv[sys.argv.index('--min') + 1]) if '--min' in sys.argv else 50.0
    store = Store(tempfile.mkdtemp())
    pipeline.Pipeline(store).poll()
    projects = [{'num': r[0], 'name': r[1], 'site': r[2], 'mw': r[3], 'kind': r[4]} for r in store.query(
        "SELECT num, name, site, connected, kind FROM tec WHERE status = 'built' AND connected > 0")]
    fleet = Fleet(STATIONS_PATH)
    stations = sorted(fleet.stations.values(), key=lambda s: -(s['capacity'] or 0))
    claimed = {}
    for s in stations:
        for p in match(s, projects):
            claimed.setdefault(p['num'], []).append(s['id'])
    differ, fill, unmatched, shared = [], [], [], []
    for s in stations:
        found = match(s, projects)
        if not found:
            if (s['capacity'] or 0) >= smallest:
                unmatched.append(s)
            continue
        if any(len(claimed[p['num']]) > 1 for p in found):
            shared.append((s, found))
            continue
        mw = sum(p['mw'] for p in found)
        if not s['capacity']:
            fill.append((s, mw, found))
        elif abs(mw - s['capacity']) > 0.25 * s['capacity'] and max(mw, s['capacity']) >= smallest:
            differ.append((s, mw, found))

    def names(found):
        return '; '.join('%s (%d MW)' % (p['name'], round(p['mw'])) for p in found)

    print('Stations: %d, %d with a capacity. Built projects in the register: %d.\n' % (
        len(stations), sum(1 for s in stations if s['capacity']), len(projects)))
    print('Capacity differs from the register by over a quarter (%d):' % len(differ))
    for s, mw, found in sorted(differ, key=lambda x: -abs(x[1] - x[0]['capacity'])):
        print('  %5d  %-34s %6d MW listed, %6d MW in the register: %s' % (s['id'], s['name'][:34], s['capacity'], round(mw), names(found)))
    print('\nNo capacity listed, the register has one (%d):' % len(fill))
    for s, mw, found in fill:
        print('  %5d  %-34s %6d MW: %s' % (s['id'], s['name'][:34], round(mw), names(found)))
    print('\nMatched a register entry another station matched too, so left alone (%d):' % len(shared))
    for s, found in shared:
        print('  %5d  %-34s %s' % (s['id'], s['name'][:34], names(found)))
    print('\nNot found in the register, %d MW or more (%d):' % (smallest, len(unmatched)))
    for s in unmatched:
        print('  %5d  %-34s %6s MW' % (s['id'], s['name'][:34], round(s['capacity']) if s['capacity'] else '-'))


if __name__ == '__main__':
    main()
