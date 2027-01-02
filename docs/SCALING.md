# Storage and scale

## Now: SQLite

All records live in `data/tracker.sqlite` (see `db.py`):

- `items`: one row per record (bill, meeting, solicitation), with indexed columns for state, place, date,
  relevance level and source, and the full record as JSON.
- `item_topics`: one row per record and topic, for counts and filters.
- `items_fts`: a full-text index (SQLite FTS5) over titles, summaries, agenda items, transcript excerpts and
  remarks. Try `python db.py search '"data governance"' --state VA`.
- `remarks`: what people said at meetings (`talk.py`), one row per remark.
- `governments`: the master list of governments, with profile fields and the sources that reach each one.
- `people`, `sources`, `meta`.

The scheduled workflow downloads the database from the GitHub release named `data`, runs every source, uploads
it again, and keeps a dated copy for the last 14 days. It also commits `tracker.json`, the export the dashboard
reads, so the database can always be rebuilt with `python db.py import tracker.json`.

## When to move to Postgres

SQLite is fine for one writer and a few million rows. Move when any of these happens:

- more than one process needs to write at the same time (for example a web form for team notes),
- the dashboard needs live queries instead of one exported file,
- the database passes about 2 GB, the largest file a GitHub release asset comfortably holds.

## How to move

1. Create a Postgres database (Neon, Supabase or Georgetown's own hosting all work). Put its address in a
   `DATABASE_URL` secret.
2. In `db.py`, open a Postgres connection when `DATABASE_URL` is set. The tables use plain types, so the schema
   carries over; replace the FTS5 table with a `tsvector` column and a GIN index, and `bm25()` with `ts_rank()`.
3. Run `python db.py import tracker.json` once against the new database.

No other file touches SQL, so the sources do not change.

## The dashboard file at national scale

`tracker.json` holds every record today (about 7 MB). With thousands of governments it will need to shrink:

1. Export only what the dashboard shows by default: upcoming meetings, the last 18 months, and every decision
   point. Older records stay searchable in the database.
2. Split the export by state (`tracker-MD.json` and so on) and load a state's file when it is picked.
3. When that is not enough, serve the dashboard from a small API over the database instead of a file.
