"""
Shared helpers for reading and writing the tracker's data.

Every source calls load(), merges its items, and calls save(). Records live in
the SQLite database (db.py); save() also exports tracker.json, the file the
dashboard reads. state.json holds one cursor per source, so one source failing
never skips data for another.

If the database is missing (a fresh checkout), load() starts from tracker.json,
so nothing is lost and the next save() rebuilds the database.
"""

import json
import os
from datetime import date, datetime

import db
import topics

OUT = "tracker.json"
STATE = "state.json"
ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")


def load_env(path=ENV_FILE):
    """Read API keys and other settings from .env (NAME=value lines), if it
    exists. Variables already set in the environment win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("export "):
                line = line[7:]
            name, sep, value = line.partition("=")
            if sep and not name.startswith("#"):
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


load_env()      # runs on import, before the other scripts read their keys

# Fields added by people, by Claude or by a slower pass that a fresh fetch must not overwrite.
KEEP_ON_REFRESH = ("ai", "one_line", "needs_review", "reviewed", "analyst_note", "remarks", "talk_checked")


def now():
    return datetime.now().isoformat(timespec="minutes")


def _defaults(data):
    for k, v in (("items", []), ("people", []), ("sources", {}), ("places", []), ("governments", [])):
        data.setdefault(k, v)
    return data


def load_json(path=OUT):
    if os.path.exists(path):
        with open(path) as f:
            data = json.load(f)
    else:
        data = {}
    return upgrade(_defaults(data))


def load(path=OUT):
    """Everything the sources need: items, people, sources, places, governments."""
    if not db.exists():
        return load_json(path)
    con = db.connect()
    data = {
        "items": db.read_items(con),
        "people": db.read_rows(con, "people"),
        "sources": db.read_rows(con, "sources"),
        "governments": db.read_rows(con, "governments"),
        "places": db.get_meta(con, "places", []),
        "new_this_run": db.get_meta(con, "new_this_run", []),
    }
    con.close()
    return upgrade(_defaults(data))


def upgrade(data):
    """Bring records saved by older versions up to date."""
    for it in data["items"]:
        if any(t in topics.RENAMED or t not in topics.TOPICS for t in it.get("topics") or []):
            it["topics"] = topics.tag_topics(" ".join(filter(None, [it.get("title"), it.get("summary"),
                                                                     it.get("full_text"), it.get("one_line")])))
        it.setdefault("state", db.state_of(it))
    return data


def finish_item(it):
    """Fields every record gets on save, whatever its source."""
    it["level_guess"] = topics.guess_level(it)
    it["relevance"] = topics.level_of(it)
    it["upcoming"] = (it.get("date") or "") >= date.today().isoformat()
    if it.get("first_seen") and it.get("date"):
        # how far ahead we found it: the number that matters for reaching out in time
        it["lead_days"] = (date.fromisoformat(it["date"]) - date.fromisoformat(it["first_seen"][:10])).days
    return it


def save(data, path=OUT, export=True):
    data["generated"] = now()
    data["items"] = sorted((finish_item(i) for i in data["items"]), key=lambda x: x.get("date") or "", reverse=True)
    con = db.connect()
    db.write_items(con, data["items"], lambda i: i["relevance"])
    db.write_rows(con, "people", data.get("people") or [])
    db.write_rows(con, "sources", list((data.get("sources") or {}).items()))
    if data.get("governments"):
        db.write_rows(con, "governments", data["governments"])
    db.set_meta(con, "places", data.get("places") or [])
    db.set_meta(con, "new_this_run", data.get("new_this_run") or [])
    con.close()
    if export:
        export_json(data, path)


def export_json(data, path=OUT):
    """The dashboard's file. One record per line, so it stays readable in a diff
    without the size that full indentation adds."""
    import governments                          # imported here so sources that never export stay light
    data["governments"] = governments.attach(data) or data.get("governments") or []
    out = {k: data.get(k) for k in ("generated", "new_this_run", "sources", "places", "people")}
    out["coverage"] = coverage(data["governments"])
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write("{\n")
        for k, v in out.items():
            f.write("%s: %s,\n" % (json.dumps(k), json.dumps(v, separators=(",", ":"))))
        for k in ("governments", "items"):
            rows = data.get(k) or []
            f.write('"%s": [\n' % k)
            f.write(",\n".join(json.dumps(r, separators=(",", ":")) for r in rows))
            f.write("\n]%s\n" % ("," if k == "governments" else ""))
        f.write("}\n")
    os.replace(tmp, path)


def coverage(governments):
    """Per state: how many governments exist and how many a working source reaches."""
    out = {}
    for g in governments:
        s = out.setdefault(g["state"], {"total": 0, "reached": 0, "upcoming_agendas": 0, "by_kind": {}})
        k = s["by_kind"].setdefault(g.get("kind") or "other", {"total": 0, "reached": 0})
        s["total"] += 1
        k["total"] += 1
        if any(x.get("meetings") for x in g.get("sources") or []):
            s["reached"] += 1
            k["reached"] += 1
        if any(x.get("upcoming") for x in g.get("sources") or []):
            s["upcoming_agendas"] += 1
    return out


def merge(data, fresh, drop_ids=()):
    """Merge fresh items into data. Returns the ids that are new."""
    existing = {i["id"]: i for i in data["items"] if i["id"] not in set(drop_ids)}
    new_ids = []
    for item in fresh:
        old = existing.get(item["id"])
        if old is None:
            new_ids.append(item["id"])
            item["first_seen"] = date.today().isoformat()
        else:
            item["first_seen"] = old.get("first_seen") or item.get("date")
            for keep in KEEP_ON_REFRESH:
                if keep in old and keep not in item:
                    item[keep] = old[keep]
            if old.get("ai"):
                item["topics"] = old.get("topics", item.get("topics"))
        existing[item["id"]] = item
    data["items"] = list(existing.values())
    data["new_this_run"] = new_ids
    return new_ids


def record_source(data, key, label, ok, count=0, error=None, note=None):
    s = data["sources"].get(key, {})
    s.update({"label": label, "last_attempt": now(), "status": "ok" if ok else "error"})
    if ok:
        s["last_success"] = s["last_attempt"]
        s["items"] = count
        s.pop("error", None)
    else:
        s["error"] = str(error)[:300]
    if note:
        s["note"] = note
    data["sources"][key] = s


def read_state():
    if not os.path.exists(STATE):
        return {"cursors": {}}
    with open(STATE) as f:
        st = json.load(f)
    if "cursor" in st and "cursors" not in st:      # state.json from the first version
        st = {"cursors": {"legistar:pg": st["cursor"]}}
    st.setdefault("cursors", {})
    return st


def write_state(st):
    with open(STATE, "w") as f:
        json.dump(st, f, indent=2)
