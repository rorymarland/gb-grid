# Changelog

Notable changes in each release. Version numbers follow
[semantic versioning](https://semver.org/), so the `1` image tag only moves to
releases that keep working with your existing settings and data.

## 1.21.0 (2026-12-30)

There was no 1.20.0: its changes are all here.

- **Listen.** A year of electricity as a piece of music, with a day to a step
  and a week to a bar of 7/8: wind is the melody, gas the chords, nuclear the
  bass, and the drums rest at weekends as demand does. Or the grid now as a
  drone, its hum tuned to the live frequency so you can hear it drift from
  50 Hz. A year can be saved as a WAV or as MIDI, a track for each voice.
- **The Map is more accurate.** Station figures are no longer scaled to each
  fuel's national total. Against four weeks of meter readings that takes the
  typical miss from 12% to 10%, hydro's from 54% to 5% and storage's from 28%
  to 18%. (Correcting each station by its own record was tried too, and made
  things worse.)
- **2026's carbon intensity corrected.** The figure in NESO's historic mix has
  run 12 to 24% too high since March. From 2026 the dashboard uses NESO's
  Carbon Intensity record instead, on History, Year in review, Your home and
  in the scores on Forecasts.
- **Wind droughts.** Weather shows how much wind farms should make each day of
  the week ahead, and three still days running become an event on the timeline
  (so a notification too), a major one if it's also cold. There's a Home
  Assistant sensor for it.
- **Home Assistant.** A package to copy in (`home-assistant/gb_grid.yaml`)
  adds sensors for carbon intensity, the cleanest hours ahead, demand, the
  mix, spare capacity and NESO's notices, a briefing for a morning message,
  and a command that works out the CO₂ of a car charge from its times and kWh.
  A second file receives the timeline's events. Behind them are two small
  endpoints, `/api/ha` and `/api/ha/charge`, whose keys will stay put.
- **The year in a picture.** Year in review can draw the year as a ring with a
  spoke for each day, coloured by source, to save or share. Your home's
  figures stay off it unless you tick the box.
- Carbon intensity is now kept for 400 days rather than `HISTORY_DAYS`, so a
  charge can be looked up later (about 40,000 small rows).
- **Faster records and Year in review.** The all-time records (History) and
  each year's review group 300,000-odd half hours by UK day; that now runs as
  a range join on a small table of UK days instead of a Python call per half
  hour, cutting the first load from about 3 to 4 seconds to under a second.
  As the database is shared, other pages and the feeds no longer wait behind
  it either. Working out the UK time from a timestamp, used everywhere, is
  also several times quicker.
- **Wind's share of the balancing bill.** Balancing's day summary now says
  what wind farms were paid to turn down (or paid back, when they bid above
  zero), a figure the dashboard already had but didn't show.
- Tidied unused code found by linting, including a variable declared twice on
  Now. The weekly build's Saving Sessions test no longer fails on some dates.

## 1.19.0 (2026-12-02)

- **A new top menu.** The single row of 18 pages is now four sections across
  the top bar (Now, Running the grid, Over time and Explore), each opening a
  menu of its pages with a line on what each is for, and a pinned row under
  it with just the pages of the section you're in. Keyboard: arrow keys move
  between sections and through a menu, Escape closes it. On a phone the
  current section's pages sit in a row to swipe along under the top bar.
- **The dashboard's own figures, scored,** on the Forecasts page: carbon
  intensity now (NESO's live figure and the dashboard's own) against NESO's
  final figure, and each station's output on the Map against what Elexon says
  it metered a week later, by kind of station and with the stations it was
  furthest out on. Kept from the day you update; Map scores start about a
  week later, carbon ones when NESO's historic generation mix catches up.
  Eight requests to Elexon a day.
- The dashboard's own carbon intensity, used when NESO's live figure is
  missing, now counts imports at each neighbour's live figure, not a typical
  one.
- **Station capacities corrected.** 22 stations, 20 of them wind farms, had
  their capacity counted twice when the station list was built, about 1.7 GW
  in all: Stronelairg showed 456 MW, not 228. Seabank
  showed one of its two units. 47 stations with no capacity now have the one
  in NESO's TEC register. This sharpens the Map's rings, the storm warnings'
  capacities and the wind weighting on the Weather page.
  `tools/check_capacities.py` checks the list against the register.
- Tried and left out: a nowcast for wind from small farms on local networks,
  scaling NESO's forecast by how the big wind farms run against theirs. Over
  a month of real data it did far worse, as the big farms run under their
  forecast mostly because NESO turns them down for constraints, and NESO's
  later outturn for the small ones is its own estimate, within 1% of the
  forecast, so nothing could be shown to beat it.

## 1.18.4 (2026-11-23)

- Fixed: the History page stuck on "Downloading the history from NESO…".
  It counted the download as finished only once its newest half hour was
  under ten days old, and NESO's historic generation mix has fallen further
  behind than that (on 23 November it still ended on 4 November). It now
  counts as finished once it reaches the end of NESO's record, however old
  that is, and says when NESO hasn't published anything newer. The same rule
  had stopped NESO's revised figures being re-read, and records being noted
  on the Events page; both work again. While caught up, it checks NESO for
  new figures every six hours rather than every poll.

## 1.18.3 (2026-11-16)

- Ireland no longer uses ENTSO-E. Its all-island figures had no gas at all
  over three days, though gas is Ireland's biggest source, and peaked at
  only about 3.2 GW a day, well short of what the island uses, so the
  carbon intensity they gave (about 100 g/kWh) was far too low. Ireland is back on NESO's
  typical figure. ENTSO-E figures stored before this are fetched again (one
  request for each of the five remaining zones), and Ireland's are dropped.

## 1.18.2 (2026-11-16)

- Fixed: ENTSO-E's figure for a neighbour could come from a period that only
  some of its sources had reported. Ireland showed 297 g/kWh from pumped
  storage, peat and hydro alone. A period now counts only if at least 80% of
  the sources the zone has reported over the last week are in, and its total
  is at least a fifth of the zone's usual daily peak. Each zone's sources and
  peaks are remembered between polls. ENTSO-E figures stored before this are
  fetched again (one request per zone).
- `--test-entsoe` looks at three days rather than six hours, so it knows each
  zone's usual sources, and says why any later periods don't count yet.

## 1.18.1 (2026-11-16)

- Fixed a test that failed on some days of the week, which stopped the
  1.18.0 image from being published. It worked out a Saving Session's
  baseline from the previous ten weekdays even when the mock's session fell
  on a weekend, where Octopus (and the dashboard) use the previous four
  weekend days. The dashboard itself is unchanged from 1.18.0.

## 1.18.0 (2026-11-16)

- **What's being built,** a new page under Over time, from NESO's TEC
  register: every project with an agreement to connect, built or queuing. How
  much is connected and queuing by kind and stage (with a switch to leave out
  scoping), when it's due year by year, the largest projects due in the next
  12 months, how much has a Gate 2 offer, and how the queue moves with each
  version NESO publishes. Checked every six hours (`POLL_PIPELINE_SECONDS`);
  the register itself is read only when NESO changes it.
- **Inertia** on the Frequency page: NESO paused its inertia figures in July
  2026, so the panel was left waiting. It now shows an estimate for now from
  the generation mix, a fit of NESO's own figures that's tested on the 120
  days it isn't fitted to (about 7% out on average) and only shown if it's
  within 10%, with the last two days. A new panel shows **inertia since
  2017**, each month's average and lowest, and the lowest half hours. All of
  NESO's figures since April 2017 are now kept (about ten requests once, then
  one an hour to check), in their own table rather than for 90 days.
- **Storm shutdowns** on the Weather page: the hours in the week ahead when
  the wind at any of the dozen wind points is forecast near or over 25 m/s,
  where turbines stop to protect themselves, with the capacity nearby. The
  Map's wind arrows turn amber at 22 m/s and red at 25 m/s, and the
  Display's weather slide warns when it's within two days. No extra requests.
- The What if? page fits its inertia line to the latest year of NESO's
  figures.
- Glossary: Transmission Entry Capacity, Gate 1 and Gate 2, cut-out speed.
- `/api/pipeline` is new; `/api/weather` gains `storms`; `/api/frequency`'s
  `inertia` is now `{published, estimate, no_estimate}`.

## 1.17.0 (2026-11-15)

- **Wind on the map:** an arrow at each of the dozen points among the wind
  farms that the Weather page uses, pointing the way the wind is blowing 100
  metres up and longer the stronger it is, with its speed, for this hour.
  It has its own switch with the others. Wind direction comes in the same
  hourly Open-Meteo request as wind speed, so there are no extra requests.
- `/api/map` gains `wind_points`.

## 1.16.0 (2026-11-15)

- **Also on the map**, each with a switch: wind farms NESO is turning down
  now, as a dashed ring sized for what they'd otherwise make; stations with
  an outage now, as a dashed red ring the size of the capacity that's out,
  with the reason and when it's due back on hover; and the transmission
  boundaries, with B4 and B6 coloured and labelled by NESO's day-ahead
  forecast of flow against limit for this half hour. The time machine shows
  none of them, as they're about now.
- Each **interconnector** on the map is labelled with its country's carbon
  intensity, live or typical, and its hover card says where the figure
  comes from.
- `/api/map` gains `dn` (MW of wind turned down) and `ol` (an outage now) on
  stations, and `boundaries`.

## 1.15.0 (2026-11-15)

- **Find a power station** on the Map: type a few letters of its name and
  pick it (arrow keys and Enter work) to zoom to it and open its card, even
  if its type is hidden.
- A **neighbours slide** on the Display, after constraints: the carbon
  intensity of what's coming in against Britain's own generation, and each
  neighbour's flow and carbon intensity now.
- Glossary: ENTSO-E and bidding zone.
- Fixed: a pause National Gas asks for (after refusing a request as too
  many) now survives a restart, instead of the dashboard asking again
  straight away.
- Fixed: `/api/neighbours` counted the hours wrongly for a neighbour that
  reports hourly, so with an ENTSO-E key Norway, Denmark and others could
  wait twice as long for their average. Now a day of figures is a day,
  whichever way they come.
- The README's Overview, Map, Regions and Display screenshots show the
  current pages.

## 1.14.0 (2026-11-13)

- **ENTSO-E (optional):** with a free security token in `ENTSOE_API_KEY`, every
  neighbour's carbon intensity is live, worked out from its generation mix as
  reported to ENTSO-E, at NESO's factors: the Netherlands, Belgium, southern
  Norway and Ireland, and a fallback for France and western Denmark when
  RTE's or Energinet's figure is late. Check it with
  `docker compose exec gb-grid python /app/server.py --test-entsoe`.
- **Britain and its neighbours** on Regions is now a small chart for each
  neighbour with a live figure, against Britain's, with both averages over
  the same half hours, and it says why when a source isn't coming through
  instead of hiding.
- New settings: `ENTSOE_API_KEY` (or `ENTSOE_API_KEY_FILE`) and
  `POLL_ENTSOE_SECONDS` (default 900, at least 600).
- Fixed: `docker-compose.yml` didn't pass several settings from `.env` to the
  container (`GAS_CALORIFIC_VALUE`, `GAS_KG_CO2_PER_KWH` and the newer
  `POLL_*_SECONDS`), so changing them in `.env` did nothing. Update your copy
  of `docker-compose.yml` to pick them up.

## 1.13.0 (2026-11-13)

- **Weather** (`/weather`): the weather where it matters to the grid, from
  Open-Meteo with no key. Wind 100 metres up among the wind farms, temperature
  where people live and sunshine where the solar panels are, each one figure
  for Britain, now and hour by hour from two days ago to a week ahead, with
  the windiest, coldest and sunniest times ahead. Below, the last 90 days of
  how the grid answered: wind farms against the wind (a power curve, counting
  what they were turned down), each day's demand against its temperature,
  with how much each degree colder adds on a working day, and solar against
  sunshine. Three requests an hour, after fetching the last 92 days once.
- A **weather slide** on the Display, after gas.
- Glossary: hub height and power curve.
- New setting: `POLL_WEATHER_SECONDS` (default 3600, at least 1800).

## 1.12.0 (2026-11-13)

- **The carbon of imports:** each interconnector's country now shows its
  grid's carbon intensity, on the Overview and the Map. France's is live from
  RTE (French generation) and Denmark's from Energinet (electricity used in
  western Denmark, where Viking Link lands), every 15 minutes, with no key;
  the rest are NESO's typical figures, and Norway, almost all hydro, an
  estimate. The Overview compares what's coming in with what Britain is
  generating itself, and the Display's power station slide gives the figure
  too.
- **Britain and its neighbours** on Regions: the last week's carbon
  intensity for Britain, France and western Denmark, half hour by half hour,
  with each one's average.
- New setting: `POLL_NEIGHBOURS_SECONDS` (default 900, at least 600).

## 1.11.0 (2026-11-13)

- **Gas** (`/gas`): Britain's gas system, from National Gas's open data with
  no key. What's coming in now and from where (Norway through Langeled, the
  North Sea, LNG, the continent and storage) and where it's going (local
  networks, power stations, industry, exports and storage), every five
  minutes; the gas day so far, from 05:00, with linepack against National
  Gas's prediction for where it will close and its demand forecast; a rough
  efficiency for gas power stations; and the last year of daily use and
  supply, in GWh, and the System Average Price, against your own gas unit
  rate when Octopus is set up. The year downloads once, a request every
  20 seconds, then daily figures are checked every 3 hours; if National Gas
  ever turns a request away as too many, the dashboard waits half an hour.
- A **gas slide** on the Display, after constraints.
- Glossary: linepack, the gas day, LNG and the System Average Price.
- New setting: `POLL_GAS_SECONDS` (default 300, at least 240).

## 1.10.0 (2026-11-13)

- **The imbalance price** on Balancing: each half hour's system price against
  the market price, for today and yesterday, with the day's average,
  highest and lowest, and a chart of whether the system was short or long
  and by how much. From Elexon, every 15 minutes; a week is kept.
- **Trades outside the Balancing Mechanism:** NESO's other balancing costs,
  mostly trades across the interconnectors (Elexon's DISBSAD), are added to
  each day's total on Balancing and to each half hour's tooltip. On
  12 November they came to £722,000 net.
- **Temperature:** Elexon's daily temperature for Britain, against normal
  for the date, back to April 2021 when its record starts. Forecasts shows
  it with the demand forecast's latest and worst days, and the year in
  review gives each month's and the year's.
- Balancing's volume chart now gives its unit (MWh) on the axis.
- Glossary: imbalance price, and short and long.

## 1.9.0 (2026-11-13)

- **Forecasts** (`/forecasts`): how good NESO's forecasts are. The latest
  day of each against what happened; a scorecard of the typical miss and
  lean over the last 30 days against a year earlier, with the worst day of
  the last year; and each month's typical miss since the records began.
  Wind (the day before, since 2018), demand (the day before, since 2021) and
  carbon intensity (half an hour ahead, since 2018) come from NESO's own
  records, downloaded once (about 50 requests and two minutes) and then
  checked every 6 hours. Wind is scored against what wind farms made plus
  what NESO paid them to turn down, back to 2018, so constraints don't count
  as misses: that alone takes this year's typical miss from 5.8% of capacity
  to 4.2%.
- **Forecasts kept by the dashboard:** NESO doesn't publish its day-before
  carbon intensity and solar forecasts with what followed, so from this
  version the dashboard keeps them, as they stand at noon the day before,
  and scores them once the half hour is over. The scores fill in over the
  following month.
- NESO's firewall refuses SQL queries containing `IS NOT NULL`; the mock
  now refuses them too, so the tests catch one.

## 1.8.0 (2026-11-13)

- **Year in review** (`/review`): a calendar year on one page, worth
  keeping. Carbon intensity every year since 2009 with this one picked out;
  the year's figures against the year before (the same days of it while
  the year is going); the mix for the year and month by month; highs and
  lows, marked where they're the highest or lowest since 2009; wind turned
  down and constraint costs; the timeline's major moments; and your home's
  year, with electricity, gas, cost and carbon by month, your timing and
  your Saving Sessions. Any year since 2009 can be picked. Two weeks after
  a year ends it's saved as it stands, so it still reads the same once the
  timeline and NESO's data have moved on. It prints or saves as a PDF
  without the site around it, and it's a Display slide from 15 December to
  the end of January (or any time with `views=…,review`). No requests to
  Octopus or anyone else.
- **NESO's corrections are picked up:** NESO revises its historic generation
  mix after publishing it, but the dashboard only ever fetched new half
  hours. It now reads the last 400 days again once a week (two or three
  requests to NESO), changing only the rows NESO has revised.
- **A check on NESO's carbon figures:** the year in review compares each
  month's published carbon intensity with what NESO's own mix implies.
  From 2011 to 2025 the two never part by more than about 6%; from March
  to October 2026 NESO's figure is about 28% higher than its mix suggests,
  while the Carbon Intensity API's own figures agree with the mix. Months
  like that are marked, the page leads with the zero-carbon share instead
  of the carbon comparison, and the year isn't saved for good until
  1 April, giving NESO time to correct it.
- **Fixed:** History's records and yearly figures grouped half hours by UTC
  day and year, so in summer a "day" ran from 01:00 to 01:00. They now use
  UK days and years.

## 1.7.0 (2026-11-13)

- **Constraints** (`/constraints`), a new page on why Scottish wind gets
  turned down. NESO's day-ahead forecast of each transmission boundary's
  flow against its limit, today and tomorrow, with B4 and B6 coloured on a
  map; a chart of any boundary's flow and limit for the last week and
  tomorrow; the wind farms paid to turn down, by day and by farm, and what
  share of wind's output that was; and constraint costs by reason and by
  boundary for the last year. A year of history downloads on the first
  start (a minute or two), then it checks every 3 hours
  (`POLL_CONSTRAINTS_SECONDS`). All from NESO's open data: no key, and no
  Octopus requests. There's a Constraints slide on the Display too; it's in
  the default slide list, and a `views=` list can add `constraints`.
- **Your home on the Display:** a new slide after Right now, with what your
  home is drawing, the last hour of readings, today so far, yesterday and the
  last 30 days. It's in the default slide list and drops out by itself when
  Octopus isn't set up; with a `views=` list, add `home` where you want it.
  While a Display shows it, live readings are fetched every two minutes
  (about 32 requests an hour to Octopus).
- **Longer live chart** on Your home: the last hour by default, or 6 or 24
  hours. The server now keeps a day of the Home Mini's 10-second readings, so
  the longer views cost no extra requests, survive a restart, and each live
  request only asks for readings since the last one.
- **What other tariffs would have cost** on Your home: your last 12 months
  of half-hourly use priced on Flexible Octopus, Agile Octopus, Octopus Go and
  today's Octopus 12M Fixed for your region, against what you paid, with
  each month's difference. Prices come from Octopus's public price list once
  a day, without your key.
- **Saving Sessions** on Your home: your Octoplus points, upcoming sessions
  with your baseline worked out Octopus's way, a reminder under the live
  figure the day before, and how you did in recent sessions (points Octopus
  gave, or an estimate until it does). `--test-octopus` checks these too.
- Tariff prices for your own tariff are now fetched without the key, as
  they're public; only meter readings and your account's data use it.
- **Fixed:** Saving Session results now follow Octopus's rules: each half
  hour is scored on its own (a half hour below its baseline earns points
  even if the session as a whole didn't), bank holidays are left out of
  weekday baselines, and power-ups show how much more than usual you used.
- **Fixed:** Saving Sessions for your region could have been hidden if
  Octopus wrote the region two different ways.
- **Fixed:** meter readings that arrive more than two days late are now
  picked up (it looks back a week).
- **Security:** if an upstream server redirected to a different host, the
  request's credentials (your Octopus key or token, or an ntfy token) went
  with it, because Python's HTTP client forwards them. They're now dropped
  on any redirect to another host or from https to http.
- **Faster:** working out UK clock time is about ten times quicker, so the
  tariff comparison takes a quarter of a second rather than nearly three,
  and Your home's figures half as long.
- **Fixed:** the last 30 days chart's axis now gives its unit (kg or kWh, as
  well as £), and so does today's.

## 1.6.0 (2026-11-11)

- **Your home** (`/home`, optional): your own electricity and gas from an
  Octopus Energy smart meter. What your home is drawing now from an Octopus
  Home Mini, and its CO₂ an hour at the grid's current carbon intensity;
  today's half hours coloured by how clean the grid was, with the forecast
  for the rest of the day; carbon, energy or cost for the last 30 days; how
  your timing compares with steady use; and month by month for a year. A year
  of half-hourly readings is downloaded on the first start. Off unless
  `OCTOPUS_API_KEY` (or `OCTOPUS_API_KEY_FILE`, for a Docker secret) and
  `OCTOPUS_ACCOUNT` are set; `python /app/server.py --test-octopus` checks
  them. The key is only ever sent to Octopus, and the server keeps well
  inside Octopus's limit of about 100 requests an hour.
- New API: `/api/home`. New settings: `OCTOPUS_API_KEY`, `OCTOPUS_API_KEY_FILE`,
  `OCTOPUS_ACCOUNT`, `OCTOPUS_LIVE_SECONDS`, `GAS_CALORIFIC_VALUE` and
  `GAS_KG_CO2_PER_KWH`.

## 1.5.0 (2026-11-10)

- **Station pages** (`/station?id=<id>`): each station's output now against
  its capacity, the last 24 hours or 7 days with energy generated, capacity
  factor, highest output and time running, its generating units one by one,
  its outages and the frequency events they set off, and what's known about
  it (year opened, owner and operator from Wikidata, turbines from the
  Renewable Energy Planning Database, a Wikipedia link, the nearest other
  stations). Reached from a station's card, from outages on the Timeline,
  and from search, which now finds power stations by name.
- New API: `/api/station?id=N&full=1` and `/api/stations`.
- **Notifications.** New timeline events can be pushed to your phone through
  [ntfy](https://ntfy.sh/) (`NOTIFY_NTFY_URL`) or to a webhook such as Home
  Assistant (`NOTIFY_WEBHOOK_URL`). Major events only by default;
  `NOTIFY_LEVEL`, `NOTIFY_KINDS` and `NOTIFY_QUIET_HOURS` tune it, and
  `PUBLIC_URL` makes each one link to its event. Off unless an address is
  set. `python /app/server.py --test-notification` sends a test, and
  `/api/status` reports what has been sent.
- **More station photos:** 131 stations now have one (was 87), covering 65%
  of capacity, including 75 wind farms (was 36). The new ones were chosen by
  eye from Wikimedia Commons, mostly Geograph photographs.
- **Fixed:** another 67 stations moved to better locations, 29 of them by
  more than 5 km. Fellside was on the Solent rather than at Sellafield, Fort
  Dunlop shared its coordinates, and Baillie, Carraig Gheal, Beinn Tharsuinn
  and Berry Burn wind farms were 30 km or more out. Onshore stations Wikidata
  doesn't list are now placed by the government's Renewable Energy Planning
  Database, or by the site they stand on; 214 of 246 stations no longer rely
  on the Power Station Dictionary's coordinates.
- **Power station names link to their pages** wherever they're listed: on
  Outages, Balancing and the Stations table.
- **Data sources** now sit at the foot of every page as one line ("Data
  sources: All 9 working", or the feed with a problem named), opening to the
  full list. They used to be at the bottom of the Overview only.
- **Outages on phones:** the tables of units offline, upcoming outages and the
  nuclear fleet no longer run off the side of the screen; each unit becomes a
  short block with what's out, when it's due back and why.
- **Map on phones:** fewer labels until you zoom in, so place and station
  names no longer pile on top of each other.
- **Balancing:** the figures are open rather than boxed, as on the Overview,
  and when nothing is being instructed the empty map is replaced by a line
  saying so.
- **Colours easier to tell apart**, including with colour-blindness: hydro is
  a deeper blue, biomass a slightly brighter green, and "other" a plain grey,
  so wind, hydro and storage no longer blur together. The Stations page
  heading matches the other pages.
- **Wide screens** (1560 px and up) give charts and maps more room; text keeps
  its reading width.
- Station locations are checked two new ways: against the map's coastline
  (in the tests), and against where each station's photo was taken (when the
  photo list is rebuilt).

## 1.4.0 (2026-11-10)

- **Station cards.** Select a station on the map, or a row on the Stations
  page, for its photo from Wikimedia Commons, credited to its photographer
  with its licence (87 stations so far, covering 57% of capacity; every photo
  was checked by eye), or a small locator map where there's no photo yet. The
  card also gives the station's GPS coordinates (with a copy button), its
  Ordnance Survey grid reference, and links to open it in Google Maps, Apple
  Maps, OpenStreetMap or Wikidata. The server fetches each photo once and
  keeps it in `/data/photos`, so browsers never contact Wikimedia;
  `STATION_PHOTOS=false` turns photos off. `/map?station=<id>` and
  `/stations?station=<id>` open a station's card directly.
- **Frequency page** (`/frequency`): live frequency against its limits, an hour
  to a week of 15-second readings, how steady it's been, NESO's inertia
  estimates and the frequency response held now. Sudden falls and rises are
  picked out as frequency events with their recovery time, likely cause and
  the response held at the time. Frequency readings are now kept for 8 days
  (about 46,000 rows) and backfilled on first start.
- **Timeline** (`/timeline`): notable moments kept for a year (frequency
  events, large unplanned outages, negative prices and spikes, grid notices,
  records, expensive constraint days and daily markers), filterable by kind.
  Recent ones open the map's time machine at that moment; the Map and History
  pages take `?at=<unix time>` for this. The Overview lists the latest few.
- **What if?** (`/sandbox`): trip a power station and watch the first minute
  (inertia, response services, governors, reserve, old loss-of-mains
  protection and demand disconnection), then a simplified merit order for the
  next hour with gas, carbon and European prices to play with. Starts from
  the grid now, a moment in the last week or a preset.
- New API endpoints: `/api/frequency`, `/api/events`, `/api/sandbox` and
  `/api/photo`. New settings: `POLL_RESPONSE_SECONDS` (default 3600),
  `POLL_EVENTS_SECONDS` (120) and `STATION_PHOTOS` (true).
- **A new look and easier navigation.** Pages are grouped (Now, Running the
  grid, Over time, Explore) in a bar that stays pinned as you scroll; on
  phones they're in a Menu with a line on what each page shows, instead of a
  sideways-scrolling strip. Search pages and glossary terms with `/` or
  `⌘K`/`Ctrl+K`. A site map in the footer and a skip-to-content link.
  Sections are open rather than boxed, with Hanken Grotesk for text and
  figures and Instrument Sans for headings, both served locally.
- **Light by default.** The theme button now offers Light, Dark or Match my
  device (it used to follow the device unless changed). Choices made before
  this version aren't carried over.
- **Fixed:** 120 stations sat in the wrong place on the map, 60 of them by
  more than 5 km (Baglan Bay was in Pembrokeshire, Torness out in the North
  Sea, Dinorwig outside its mountain). Locations now come from Wikidata
  wherever a station is matched there, which is 140 of 246 stations; the
  rest still use the Power Station Dictionary's.
- **Fixed:** the map's fuel list could blank the map. Tapping a fuel on an
  iPad left it highlighted, and clicking to hide one on a Mac kept
  highlighting the fuel just hidden, so every other station faded out. Now a
  click or tap only shows or hides; hovering with a mouse previews that fuel
  on its own, showing it even while it's hidden; and **Show all** and **Hide
  all** sit above the list (Option-click shows one fuel alone).
- **Fixed:** on an iPad, the map's full screen closed as soon as you dragged
  the map downwards, because iPad Safari's full screen claims that swipe for
  itself. iPads now fill the browser window instead, as iPhones always have.
- **Fixed:** on phones, dragging the map with one finger could zoom and jump
  instead of moving it. If a finger's lift went unreported (as Safari can when
  the map redraws under it), the next single touch was treated as a pinch
  against the missing finger; and lifting one finger out of a pinch made the
  map leap. One finger now always pans; pinch, double-tap, or double-tap and
  slide down or up zoom, as in Google and Apple Maps. The map's hint shows the
  touch gestures on touch screens.
- **Fixed:** at some desktop widths the page tabs overlapped the live status.
- **Fixed:** the Display's 24-hour chart cut off its time labels when the
  slide settled after the first draw; it now redraws when its box changes size.
- The image now runs Python 3.14 (was 3.13, which only gets security fixes
  now).
- **Security:** images are rebuilt weekly on a fresh base image (for `latest`
  and the latest release's tags) and scanned with Trivy before publishing;
  Alpine packages are upgraded at build time and pip is removed from the
  image. The server closes connections idle for 30 seconds and accepts at
  most 100 at once. GitHub Actions are pinned to commit SHAs, updated to their
  current major versions, and kept current by Dependabot.
- README screenshots and feature notes brought up to date.
- The glossary has grown from 41 terms to 48.

## 1.3.0 (2026-11-07)

- **Plain English layer:** grid terms in the explanations are underlined and
  open a short definition; a new Glossary page (`/glossary`) lists all 41.
- **Today on the grid:** the Overview opens with a written summary of the day
  so far or yesterday, led by the most notable event (negative prices, a
  notice, the cleanest day of the week, heavy curtailment). The Display view
  has it as a slide too, so the default slide list is now
  `now,story,day,map,regions,balancing,outlook,outages,records`.

## 1.2.0 (2026-11-07)

- **Display mode rebuilt** with its own slides, each designed to fit one
  screen: right now, the last 24 hours, the station map, regions, balancing
  (with today's half hours), the next 48 hours, spare capacity and outages,
  and then and now. It no longer shows cropped copies of the other pages.
  Slide names for `views=` have changed: `now,day,map,regions,balancing,outlook,outages,records`.
- The header spans the full window on every page, and every page uses the
  wave logo as its favicon.
- Under the hood: the pages' scripts and styles moved into `static/` as ES
  modules with shared helpers, the station map became a reusable module,
  and `server.py` became the `gridlive` package. No change to settings or
  data.

## 1.1.0 (2026-11-07)

New pages and views. Existing settings and data keep working; the new feeds
start filling in on first start.

- **Page tabs and a grid warning banner** on every page while NESO has a
  margin notice or similar warning in force.
- **Map time machine:** replay the last seven days in 10-minute steps, with
  play at 1, 4 or 12 hours a second. Station history now keeps seven days.
- **Regions page:** NESO's 14 regions coloured by carbon intensity from 24
  hours ago to 48 hours ahead, each region's mix and solar output.
- **Balancing page:** live bids and offers on a map, what each half hour of
  balancing cost today and yesterday, the units paid most, and daily
  constraint costs.
- **Outages page:** spare capacity over the next 12 hours, large units offline
  and when they're due back, the nuclear fleet, upcoming outages and notices.
  The Overview shows a spare-capacity strip that links to it.
- **History page:** NESO's generation mix and carbon intensity since 2009 and
  wholesale prices since 2018, zoomable down to the half hour, with records,
  the latest day against a year earlier, and each year's mix. Downloads about
  20 MB once (about 20 minutes; prices take a few hours to fill in behind it);
  set `LONG_HISTORY=false` to skip it.
- **The next 48 hours** on the Overview: demand, wind, solar and carbon
  intensity forecasts.
- **Display mode** at `/display`: a kiosk view for a tablet or spare screen
  that cycles through the views and dims overnight.
- New settings: `POLL_WARNINGS_SECONDS`, `POLL_REGIONS_SECONDS`,
  `POLL_BALANCING_SECONDS`, `POLL_OUTAGES_SECONDS`, `POLL_OUTLOOK_SECONDS`,
  `LONG_HISTORY` and `POLL_LONG_HISTORY_SECONDS`.

## 1.0.0 (2026-11-07)

The first release.

- **Overview page:** live generation mix, demand, carbon intensity, wholesale
  price, grid frequency and interconnector flows, with 24-hour, 7-day and
  30-day history and the cleanest times to use electricity over the next day.
- **Regional carbon intensity** for any of NESO's 17 regions, with that
  region's generation mix and an explanation when it sits at 0 g/kWh.
- **Map page:** modelled output of each grid-connected power station, live
  interconnector flows, zoom, pan and full screen.
- **Stations page:** output by nation and by fuel, every station with its
  capacity and a 24-hour history, and the units that couldn't be placed.
- **Image:** `linux/amd64` and `linux/arm64`, Python standard library only,
  runs as a non-root user with a read-only root filesystem.
