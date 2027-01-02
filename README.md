# AI Policy Watch (prototype)

Tracks what Maryland and Virginia local governments and both state legislatures are doing on AI, data,
digital services, technology purchasing, cybersecurity, privacy, accessibility, broadband and data centers:
bills, resolutions, policies, upcoming meetings, what is said in those meetings, and technology
solicitations. The dashboard leads with meetings coming up in the next three weeks, so the team can reach a
government before it decides. Topics are listed in `topics.py`.

Each record has a relevance level from 1 to 5:
5 Decision point, 4 Focused discussion, 3 Part of a broader item, 2 Passing mention, 1 Off topic.
A keyword guess sets it first; Claude's check replaces the guess.

## Local coverage
The target is every local government: counties, cities and towns, school boards, regional councils and
transit authorities. `data/governments/MD.csv` and `VA.csv` are the master lists, built from the Census of
Governments, NCES school data and the hand-checked `data/reference/regional_bodies.csv`, with population and
spending. The dashboard's Places page and the coverage line on the home page show how many each source
reaches. `docs/EXPANSION.md` is the plan for other states. (`local_coverage.csv` is the older list and
can be retired.)

## Files
- `topics.py`: the topics, the keyword net every source uses, and the relevance levels.
- `db.py`: the SQLite database with full-text search (`python db.py search "chatbot"`).
- `governments.py`: builds the master list of governments (`python governments.py build --states MD VA`).
- `platforms.py`: which source reaches which government, for coverage.
- `agendas.py`: upcoming agendas from Legistar, Granicus, PrimeGov, CivicClerk, eScribe, CivicPlus
  AgendaCenter and BoardDocs, for the portals in `data/reference/agenda_portals.csv`. No key needed.
  `python agendas.py discover --state VA` looks for portals we do not know yet.
- `procurement_source.py`: technology solicitations and awards from Virginia eVA and Bonfire portals, and
  federal cybersecurity grants to local governments. No key needed.
- `talk.py`: reads meeting transcripts for what people actually said: questions, concerns, requests for
  help, public comment and support or opposition, each with a short quote and a link to that moment in
  the video. Needs `ANTHROPIC_API_KEY` and Hamlet transcripts.
- `video.py`: links to a moment in a meeting video.
- `places.py`: the Legistar places and the two states, and the naming shared by all sources.
- `pg_tracker.py`: county and city councils from the open Legistar API. For each AI-related bill it builds a
  timeline of actions with roll-call votes, the meetings where it is on the agenda, and sponsor and
  committee cards. Meetings not tied to a bill become their own items.
- `moco_source.py`: Montgomery County council bills and resolutions from the county's own system
  (its Legistar API stopped in 2023). No key needed.
- `state_source.py`: Maryland and Virginia state bills from Open States. Needs a free `OPENSTATES_API_KEY`.
- `hamlet_source.py`: meeting agendas and transcripts from Hamlet for every Maryland and Virginia place
  the key covers. Needs `HAMLET_API_KEY`.
- `classify.py`: Claude checks every new record: in scope or not, relevance level, topics. Needs `ANTHROPIC_API_KEY`.
  Without a key, use the Check with Claude button on the dashboard's Review tab instead.
- `digest.py`: weekly digest (`digest.md`, `digest.html`) and a health check (`--health`).
- `store.py`: shared reading and writing. Records live in `data/tracker.sqlite`; `tracker.json` is the
  export the dashboard reads. `state.json` holds one cursor per source.
- `docs/`: `IDEAS.md` (ideas and sources kept for later), `EXPANSION.md`, `SCALING.md` (database and
  growth) and `CONTINUITY.md` (what the project depends on, and handing it over).
- `manual_items.json`: hand-entered items the APIs do not cover.
- `dashboard.html`: the dashboard.
- `.github/workflows/daily_refresh.yml`: runs every source twice a day, commits the data, and opens a
  `tracker-alert` issue if a source fails or goes stale.
- `.github/workflows/weekly_digest.yml`: posts the digest as an issue every Monday, and emails it if
  SMTP secrets are set (see the top of `digest.py`).

## Run locally
    python3 -m venv .venv && source .venv/bin/activate
    pip install requests anthropic openpyxl pytest
    python db.py import tracker.json     # first time only: builds data/tracker.sqlite
    python pg_tracker.py --days 365
    python agendas.py --max-minutes 20   # upcoming agendas
    python procurement_source.py         # solicitations; first run reads 120 days
    python moco_source.py --since 2023   # Montgomery County; later runs read only new records
    python state_source.py --probe       # once you have an Open States key
    python state_source.py --days 365
    python hamlet_source.py --days 30    # once HAMLET_API_KEY is set; about 20 minutes
    python talk.py --limit 20            # what was said; needs ANTHROPIC_API_KEY
    python classify.py                   # Claude's check of new records
    python digest.py                     # writes digest.md
    python -m pytest -q                  # tests

## API keys
Put keys in a file named `.env` in this folder, one `NAME=value` per line. Every script reads it, and git
ignores it. Names: `OPENSTATES_API_KEY`, `HAMLET_API_KEY`, `ANTHROPIC_API_KEY`, `LEGISTAR_TOKEN`.
Never put a key in a code file. The scheduled workflows use repository secrets instead.

## Share data with the team
Open the dashboard, click Load tracker.json, then on the Sources tab click
"Share the loaded file with the team". Everyone who opens the page then sees that data.

## Repository settings
Settings > Actions > General > Workflow permissions: Read and write.
No secrets are set today, so the scheduled runs read only the sources that need no key (Legistar,
Montgomery County, agenda portals, procurement). Hamlet, Open States and Claude's check run only once
their keys are added.
Secrets (all optional): ANTHROPIC_API_KEY, OPENSTATES_API_KEY, HAMLET_API_KEY,
SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, DIGEST_FROM, DIGEST_TO.

## Credits
Pipeline patterns adapted from Tal Roded's NYC pipeline (TalR24/nycur-data-website).
Meeting transcripts: Source: Hamlet (myhamlet.com). State bills: Open States.
