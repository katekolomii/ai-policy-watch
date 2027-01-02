# Expanding state by state

The master list of governments comes from the Census Bureau's Government Units List (Census of Governments,
2026 snapshot). `data/governments/national_summary.csv` counts every state's governments by kind. Maryland and
Virginia are built in full (`data/governments/MD.csv`, `VA.csv`); every other state is one command away.

## How big the job is

There are about 91,700 local governments in the country, but they are not equally worth reaching:

- **Counties, cities and towns** (about 38,800) hold most public decisions on technology. This is the core.
- **Townships** (about 16,200) are concentrated in 20 Midwestern and Northeastern states. Most are small, meet
  rarely and post little online. Leave them for last, and only the larger ones.
- **School districts** (about 12,500 independent ones, plus systems run by counties and cities in states such as
  Maryland, Virginia, North Carolina and Tennessee). Boards decide on student data, AI in classrooms and edtech
  purchases. Most post agendas on BoardDocs; the reader is written but switched off until Diligent gives
  permission, since its robots.txt asks crawlers to stay away (see `docs/IDEAS.md`).
- **Special districts** (about 39,500) are mostly water, fire, drainage and housing bodies. We keep only transit
  authorities and regional councils, which the Census list partly misses, so each state needs a short hand-made
  list like `data/reference/regional_bodies.csv`.

Reach is measured by population, not by count. In most states the largest 10 to 15 percent of governments serve
80 percent or more of residents, and those are also the ones most likely to use an agenda platform with a feed.

## Order

| Wave | States | Why |
| --- | --- | --- |
| 0 (done) | MD, VA | Home region. Full master lists, regional bodies and procurement. |
| 1 | DC, DE, NC, SC, GA, TN, FL | County-centered states like Virginia: few governments, mostly large, many on Legistar, Granicus and BoardDocs. North Carolina, Tennessee and Maryland-style dependent school systems map the same way. |
| 2 | CA, TX, AZ, CO, WA, OR, NV, UT, NM | Large cities and counties that are active on AI and data policy and run modern agenda portals (Legistar, PrimeGov, Granicus). Start with governments over 25,000 residents. |
| 3 | NY, NJ, PA, OH, MI, IL, IN, WI, MN, MA, CT | Township states. Counties, cities and school boards first; townships over 10,000 residents only. |
| 4 | Everyone else | Mostly rural states: counties and the largest cities and school districts. |

Change the order whenever the team's work points elsewhere, for example a state where we already have partners or
a new state AI law that local governments must act on.

## Checklist for one state

1. `python governments.py build --states NC` writes `data/governments/NC.csv` (counties, municipalities,
   townships, independent school districts, school systems from NCES, and transit districts).
2. Add the state's regional councils and transit authorities to `data/reference/regional_bodies.csv` (the state
   association of regional councils lists them).
3. `python agendas.py discover --state NC` probes each government for the agenda platforms we read (Legistar,
   Granicus, PrimeGov, CivicClerk, eScribe, CivicPlus AgendaCenter, BoardDocs) and adds what it finds to
   `data/reference/agenda_portals.csv`. Review the new rows: names repeat across states, so check that each
   portal really belongs to that government.
4. Add the state legislature to `places.py` (Open States covers every state).
5. Look for the state's procurement portal. Some, like Virginia's eVA, have a public search that works without a
   login; many do not. Note what you find in `docs/IDEAS.md`.
6. Run the daily refresh by hand and check the coverage line for the state on the home page and the Places page.

## What to watch

- **Lead time.** The Sources tab shows how many days ahead we found each meeting. If a platform posts agendas
  only a day or two ahead, scheduled meetings without agendas (which several platforms list weeks ahead) are the
  better signal.
- **Run time.** Each agenda platform is polite-rate-limited. At a few thousand portals the daily run should be split
  by state into parallel jobs, and the database should move to Postgres (`docs/SCALING.md`).
- **Name collisions.** "Franklin" is a county, a city and a town in several states. Government ids always carry the
  state and kind, and discovered portals are only enabled once their meeting bodies look right.
