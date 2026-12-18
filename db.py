"""
The tracker's database: SQLite with full-text search.

Every source still hands store.py a list of items; store.py keeps them here and
exports tracker.json for the dashboard. The database is the record of
everything; tracker.json is the view the dashboard reads.

Why SQLite now: one file, no server, no account, full-text search built in
(FTS5). The schema sticks to plain SQL types and keeps each record's full
detail in a JSON text column, so moving to Postgres later is a matter of
pointing at a DATABASE_URL and swapping FTS5 for a tsvector index (see
docs/SCALING.md). Nothing outside this file touches SQL.

Where the file lives: data/tracker.sqlite (git ignores it). The scheduled
workflow keeps it as an asset on a GitHub release named "data" between runs;
if it is ever lost, `python db.py import tracker.json` rebuilds it from the
last export.

    python db.py stats                      # counts by state, source, level
    python db.py search "chatbot procurement"
    python db.py search '"data governance"' --state VA --upcoming
    python db.py import tracker.json        # rebuild from an export
"""

import argparse
import json
import os
import sqlite3
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.environ.get("TRACKER_DB") or os.path.join(HERE, "data", "tracker.sqlite")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          TEXT PRIMARY KEY,
    place       TEXT,
    state       TEXT,
    jurisdiction TEXT,
    gov_level   TEXT,
    type        TEXT,
    date        TEXT,
    status      TEXT,
    source      TEXT,
    relevance   INTEGER,
    upcoming    INTEGER,
    first_seen  TEXT,
    data        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS items_date ON items(date);
CREATE INDEX IF NOT EXISTS items_place ON items(place);
CREATE INDEX IF NOT EXISTS items_state ON items(state);
CREATE INDEX IF NOT EXISTS items_relevance ON items(relevance);

CREATE TABLE IF NOT EXISTS item_topics (
    item_id TEXT NOT NULL,
    topic   TEXT NOT NULL,
    PRIMARY KEY (item_id, topic)
);
CREATE INDEX IF NOT EXISTS item_topics_topic ON item_topics(topic);

CREATE TABLE IF NOT EXISTS remarks (
    id         TEXT PRIMARY KEY,
    item_id    TEXT NOT NULL,
    place      TEXT,
    date       TEXT,
    speaker    TEXT,
    role       TEXT,
    kind       TEXT,
    stance     TEXT,
    topic      TEXT,
    text       TEXT,
    at_seconds REAL
);
CREATE INDEX IF NOT EXISTS remarks_item ON remarks(item_id);
CREATE INDEX IF NOT EXISTS remarks_kind ON remarks(kind);

CREATE TABLE IF NOT EXISTS people (
    id    TEXT PRIMARY KEY,
    place TEXT,
    name  TEXT,
    data  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS governments (
    id    TEXT PRIMARY KEY,
    state TEXT,
    name  TEXT,
    kind  TEXT,
    data  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS governments_state ON governments(state);

CREATE TABLE IF NOT EXISTS sources (
    key  TEXT PRIMARY KEY,
    data TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    id UNINDEXED, title, body, tokenize = 'porter unicode61'
);
"""


def connect(path=None):
    path = path or PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def exists(path=None):
    return os.path.exists(path or PATH)


def state_of(item):
    j = item.get("jurisdiction") or ""
    if item.get("state"):
        return item["state"]
    if j.endswith(")") and "(state)" in j:
        return {"Maryland": "MD", "Virginia": "VA"}.get(j.split(" (")[0])
    place = item.get("place") or ""
    if place in ("pg", "moco", "md") or place.startswith("md-"):
        return "MD"
    if place == "va" or place.startswith("va-"):
        return "VA"
    tail = j.rsplit(", ", 1)
    return tail[1] if len(tail) == 2 and len(tail[1]) == 2 else (item.get("place") or "")[:2].upper() or None


def search_text(item):
    """Everything worth finding a record by, as one block of text."""
    parts = [item.get("one_line"), item.get("summary"), item.get("full_text"), item.get("body"),
             item.get("jurisdiction"), item.get("number"), item.get("sponsor")]
    parts += [a.get("title") for a in item.get("agenda_ai") or []]
    parts += [m.get("text") for m in item.get("moments") or []]
    parts += [r.get("text") for r in item.get("remarks") or []]
    parts += [h.get("action") for h in item.get("history") or []]
    return "\n".join(p for p in parts if p)


def _item_row(item, relevance):
    today = date.today().isoformat()
    return (item["id"], item.get("place"), state_of(item), item.get("jurisdiction"), item.get("level"),
            item.get("type"), item.get("date"), item.get("status"), item.get("source"), relevance,
            1 if (item.get("date") or "") >= today else 0, item.get("first_seen"), json.dumps(item))


def write_items(con, items, relevance_of):
    """Upsert these items and delete any stored item not among them."""
    keep = {i["id"] for i in items}
    have = {r[0] for r in con.execute("SELECT id FROM items")}
    gone = list(have - keep)
    with con:
        for chunk in range(0, len(gone), 500):
            ids = gone[chunk:chunk + 500]
            marks = ",".join("?" * len(ids))
            for table, col in (("items", "id"), ("item_topics", "item_id"), ("remarks", "item_id"), ("items_fts", "id")):
                con.execute("DELETE FROM %s WHERE %s IN (%s)" % (table, col, marks), ids)
        for it in items:
            con.execute("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", _item_row(it, relevance_of(it)))
            con.execute("DELETE FROM item_topics WHERE item_id = ?", (it["id"],))
            con.executemany("INSERT OR IGNORE INTO item_topics VALUES (?,?)", [(it["id"], t) for t in it.get("topics") or []])
            con.execute("DELETE FROM items_fts WHERE id = ?", (it["id"],))
            con.execute("INSERT INTO items_fts (id, title, body) VALUES (?,?,?)",
                        (it["id"], it.get("title") or "", search_text(it)))
            con.execute("DELETE FROM remarks WHERE item_id = ?", (it["id"],))
            for n, r in enumerate(it.get("remarks") or []):
                con.execute("INSERT OR REPLACE INTO remarks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            ("%s#%d" % (it["id"], n), it["id"], it.get("place"), it.get("date"), r.get("speaker"),
                             r.get("role"), r.get("kind"), r.get("stance"), r.get("topic"), r.get("text"), r.get("start")))


def read_items(con):
    return [json.loads(r["data"]) for r in con.execute("SELECT data FROM items ORDER BY date DESC")]


def write_rows(con, table, rows, key="id"):
    """Replace a whole small table (people, governments, sources)."""
    with con:
        con.execute("DELETE FROM %s" % table)
        for r in rows:
            if table == "people":
                con.execute("INSERT OR REPLACE INTO people VALUES (?,?,?,?)", (r["id"], r.get("place"), r.get("name"), json.dumps(r)))
            elif table == "governments":
                con.execute("INSERT OR REPLACE INTO governments VALUES (?,?,?,?,?)",
                            (r["id"], r.get("state"), r.get("name"), r.get("kind"), json.dumps(r)))
            elif table == "sources":
                con.execute("INSERT OR REPLACE INTO sources VALUES (?,?)", (r[0], json.dumps(r[1])))


def read_rows(con, table):
    if table == "sources":
        return {r["key"]: json.loads(r["data"]) for r in con.execute("SELECT key, data FROM sources")}
    return [json.loads(r["data"]) for r in con.execute("SELECT data FROM %s" % table)]


def set_meta(con, key, value):
    with con:
        con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json.dumps(value)))


def get_meta(con, key, default=None):
    r = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def fts_query(q):
    """Turn what a person types into an FTS5 query: quoted phrases stay
    phrases, other words must all appear (prefix match on the last one)."""
    import shlex
    try:
        words = shlex.split(q)
    except ValueError:
        words = q.replace('"', " ").split()
    terms = []
    for n, w in enumerate(words):
        w = w.replace('"', "")
        if not w:
            continue
        last = n == len(words) - 1
        terms.append('"%s"' % w if " " in w else '"%s"*' % w if last else '"%s"' % w)
    return " AND ".join(terms)


def search(con, q, state=None, upcoming=False, min_level=None, limit=50):
    sql = ["SELECT i.data, snippet(items_fts, 2, '[', ']', ' … ', 12) AS snip, bm25(items_fts) AS score",
           "FROM items_fts JOIN items i ON i.id = items_fts.id WHERE items_fts MATCH ?"]
    args = [fts_query(q)]
    if state:
        sql.append("AND i.state = ?")
        args.append(state.upper())
    if upcoming:
        sql.append("AND i.upcoming = 1")
    if min_level:
        sql.append("AND i.relevance >= ?")
        args.append(min_level)
    sql.append("ORDER BY score LIMIT ?")
    args.append(limit)
    return [(json.loads(r["data"]), r["snip"]) for r in con.execute(" ".join(sql), args)]


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("q")
    s.add_argument("--state")
    s.add_argument("--upcoming", action="store_true")
    s.add_argument("--min-level", type=int)
    s.add_argument("--limit", type=int, default=20)
    sub.add_parser("stats")
    i = sub.add_parser("import")
    i.add_argument("path", nargs="?", default="tracker.json")
    args = ap.parse_args()

    if args.cmd == "import":
        import store
        if os.path.exists(PATH):
            os.remove(PATH)
        data = store.load_json(args.path)
        store.save(data, export=False)
        print("Imported %d items into %s" % (len(data["items"]), PATH))
        return 0

    con = connect()
    if args.cmd == "search":
        for item, snip in search(con, args.q, args.state, args.upcoming, args.min_level, args.limit):
            print("%s  %s  %s\n    %s\n" % (item.get("date"), item.get("jurisdiction"), item.get("title"), snip.replace("\n", " ")))
    elif args.cmd == "stats":
        q = lambda sql: con.execute(sql).fetchall()
        print("items:", q("SELECT COUNT(*) FROM items")[0][0])
        for label, sql in (("by state", "SELECT state, COUNT(*) FROM items GROUP BY 1 ORDER BY 2 DESC"),
                           ("by source", "SELECT source, COUNT(*) FROM items GROUP BY 1 ORDER BY 2 DESC"),
                           ("by relevance", "SELECT relevance, COUNT(*) FROM items GROUP BY 1 ORDER BY 1 DESC"),
                           ("upcoming", "SELECT COUNT(*) FROM items WHERE upcoming = 1"),
                           ("by topic", "SELECT topic, COUNT(*) FROM item_topics GROUP BY 1 ORDER BY 2 DESC"),
                           ("remarks by kind", "SELECT kind, COUNT(*) FROM remarks GROUP BY 1 ORDER BY 2 DESC"),
                           ("governments", "SELECT state, kind, COUNT(*) FROM governments GROUP BY 1, 2")):
            print("\n" + label)
            for r in q(sql):
                print("  ", *r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
