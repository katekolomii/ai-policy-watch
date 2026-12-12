"""
AI policy tracker: Legistar source (v0.2)

For every Legistar place in places.py, pulls council legislation and meetings
from the public Legistar Web API, keeps the items that touch AI, data or digital
services (topics.py), and merges them into tracker.json for the dashboard.

What it builds for each bill or resolution:
  * a timeline of every action (introduced, referred, hearing, vote) with the
    tally and, where Legistar has a roll call, how each member voted
  * the meetings where it is on the agenda, so a bill and its hearings are one
    item instead of several
  * its sponsors, plus cards for everyone on the committees that hold it
Meetings with AI agenda items that are not tied to a bill (briefings, work
sessions) become their own items.

Run:
    pip install requests
    python pg_tracker.py --days 365      # first run: backfill a year
    python pg_tracker.py                 # later: only what changed since the last run
    python pg_tracker.py --place pg      # one place only

Exits with status 1 if any place failed, after saving what did work, so the
scheduled workflow can open an alert.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import date, timedelta

import requests

import store
from places import dashboard_places, legistar_places

PAGE = 1000  # Legistar caps $top at 1000

# What counts as in scope, the topic list and the relevance levels live in topics.py.
from topics import is_relevant, tag_topics  # noqa: E402


def iso(d):
    if not d:
        return None
    return d[:10]


class Legistar:
    def __init__(self, place):
        self.place = place
        self.base = "https://webapi.legistar.com/v1/" + place["client"]
        self.web = "https://%s.legistar.com" % place["client"]
        self.token = os.environ.get(place.get("token_env") or "")
        self.prefix = place.get("id_prefix", place["key"] + "-")

    def get(self, path, params=None):
        params = dict(params or {})
        if self.token:
            params["token"] = self.token
        for attempt in range(4):
            try:
                r = requests.get(self.base + path, params=params, timeout=60)
            except (requests.ConnectionError, requests.Timeout):
                if attempt == 3:
                    raise
            else:
                if r.status_code not in (429, 502, 503, 504) or attempt == 3:
                    break
            time.sleep(5 * (attempt + 1))
        r.raise_for_status()
        return r.json()

    def get_all(self, path, params):
        out, skip = [], 0
        while True:
            batch = self.get(path, dict(params, **{"$top": PAGE, "$skip": skip}))
            out.extend(batch)
            if len(batch) < PAGE:
                return out
            skip += PAGE

    def try_get(self, path, default):
        try:
            return self.get(path)
        except requests.HTTPError:
            return default

    def record_type(self, file_no, type_name):
        for pat, label in self.place.get("type_map", []):
            if re.search(pat, file_no or "", re.I) or re.search(pat, type_name or "", re.I):
                return label
        return type_name or "Other"


def build_matter(api, m):
    """One tracked bill or resolution with its full action timeline."""
    text = " ".join(filter(None, [m.get("MatterName"), m.get("MatterTitle")]))
    history = []
    for h in api.try_get("/matters/%s/histories" % m["MatterId"], []):
        d = iso(h.get("MatterHistoryActionDate"))
        if not d:
            continue
        history.append({
            "date": d,
            "action": h.get("MatterHistoryActionName"),
            "body": h.get("MatterHistoryActionBodyName"),
            "result": h.get("MatterHistoryPassedFlagName"),
            "tally": h.get("MatterHistoryTally"),
            "text": (h.get("MatterHistoryActionText") or "")[:300] or None,
            "event_id": h.get("MatterHistoryEventId"),
        })
    history.sort(key=lambda h: h["date"])
    sponsors = []
    for s in sorted(api.try_get("/matters/%s/sponsors" % m["MatterId"], []), key=lambda s: s.get("MatterSponsorSequence") or 0):
        sponsors.append({"name": s.get("MatterSponsorName"), "person_id": s.get("MatterSponsorNameId")})
    return {
        "id": "%smatter-%s" % (api.prefix, m["MatterId"]),
        "matter_id": m["MatterId"],
        "place": api.place["key"],
        "jurisdiction": api.place["name"],
        "level": api.place["level"],
        "type": api.record_type(m.get("MatterFile"), m.get("MatterTypeName")),
        "number": m.get("MatterFile"),
        "title": m.get("MatterName") or m.get("MatterTitle"),
        "summary": m.get("MatterTitle"),
        "status": m.get("MatterStatusName"),
        "body": m.get("MatterBodyName"),
        "body_id": m.get("MatterBodyId"),
        "sponsor": ", ".join(s["name"] for s in sponsors if s["name"]) or None,
        "sponsors": sponsors,
        "date": iso(m.get("MatterIntroDate")),
        "enacted": iso(m.get("MatterEnactmentDate")),
        "history": history,
        "meetings": [],
        "topics": tag_topics(text),
        "url": "%s/LegislationDetail.aspx?ID=%s" % (api.web, m["MatterId"]),
        "source": "Legistar API",
    }


def fetch_matters(api, since, incremental):
    field = "MatterLastModifiedUtc" if incremental else "MatterIntroDate"
    flt = "%s ge datetime'%sT00:00:00'" % (field, since)
    tracked = {}
    for m in api.get_all("/matters", {"$filter": flt, "$orderby": "MatterIntroDate desc"}):
        if is_relevant(" ".join(filter(None, [m.get("MatterName"), m.get("MatterTitle")]))):
            tracked[m["MatterId"]] = build_matter(api, m)
    return tracked


def fetch_events(api, since, until, tracked):
    """Attach meetings and roll-call votes to tracked bills. Returns standalone
    meeting items and the ids of meetings that are now fully attached."""
    flt = "EventDate ge datetime'%sT00:00:00' and EventDate le datetime'%sT00:00:00'" % (since, until)
    today = date.today().isoformat()
    standalone, attached_events = [], []
    for e in api.get_all("/events", {"$filter": flt, "$orderby": "EventDate asc"}):
        d = iso(e.get("EventDate"))
        meeting = {
            "event_id": e["EventId"], "date": d, "time": e.get("EventTime"), "body": e.get("EventBodyName"),
            "location": e.get("EventLocation"), "agenda_url": e.get("EventAgendaFile"),
            "video_url": e.get("EventVideoPath"), "url": e.get("EventInSiteURL"), "upcoming": d >= today,
        }
        loose = []
        for it in api.try_get("/events/%s/eventitems" % e["EventId"], []):
            text = " ".join(filter(None, [it.get("EventItemTitle"), it.get("EventItemMatterName")]))
            mid = it.get("EventItemMatterId")
            if mid and mid not in tracked and is_relevant(text):
                m = api.try_get("/matters/%s" % mid, None)     # bill introduced before the window
                if m:
                    tracked[mid] = build_matter(api, m)
            if mid and mid in tracked:
                entry = dict(meeting, action=it.get("EventItemActionName"), result=it.get("EventItemPassedFlagName"))
                if it.get("EventItemRollCallFlag") or it.get("EventItemPassedFlagName"):
                    votes = api.try_get("/eventitems/%s/votes" % it["EventItemId"], [])
                    entry["votes"] = [{"name": v.get("VotePersonName"), "vote": v.get("VoteValueName")} for v in votes]
                bill = tracked[mid]
                if not any(x["event_id"] == e["EventId"] for x in bill["meetings"]):
                    bill["meetings"].append(entry)
                for h in bill["history"]:
                    if h.get("event_id") == e["EventId"] and entry.get("votes"):
                        h["votes"] = entry["votes"]
            elif is_relevant(text):
                loose.append(it.get("EventItemTitle"))
        if loose:
            standalone.append({
                "id": "%sevent-%s" % (api.prefix, e["EventId"]),
                "place": api.place["key"], "jurisdiction": api.place["name"], "level": api.place["level"],
                "type": "Hearing or briefing", "number": None,
                "title": "%s: %s meeting" % (api.place["name"], e.get("EventBodyName")),
                "summary": "Agenda items in scope: " + "; ".join(t or "" for t in loose[:3]),
                "agenda_ai": [{"title": (t or "")[:200]} for t in loose],
                "status": "Upcoming" if d >= today else "Held",
                "body": e.get("EventBodyName"), "date": d, "time": e.get("EventTime"),
                "location": e.get("EventLocation"), "agenda_url": e.get("EventAgendaFile"),
                "video_url": e.get("EventVideoPath"), "topics": tag_topics(" ".join(t or "" for t in loose)),
                "engage": d >= today, "url": e.get("EventInSiteURL"), "source": "Legistar API",
            })
        elif any(x["event_id"] == e["EventId"] for b in tracked.values() for x in b["meetings"]):
            attached_events.append("%sevent-%s" % (api.prefix, e["EventId"]))
    return standalone, attached_events


def finish_bill(bill):
    today = date.today().isoformat()
    bill["meetings"].sort(key=lambda x: x["date"])
    future = [h["date"] for h in bill["history"] if h["date"] >= today] + \
             [x["date"] for x in bill["meetings"] if x["date"] >= today]
    if future:
        d = min(future)
        src = next((x for x in bill["meetings"] if x["date"] == d), None) or next(h for h in bill["history"] if h["date"] == d)
        bill["next"] = {"date": d, "body": src.get("body"), "action": src.get("action") or "Scheduled meeting"}
    bill["engage"] = bool(future)
    return bill


def fetch_people(api, items):
    """Sponsors, plus current members of every committee that holds a tracked bill."""
    people = {}

    def add(pid, name, role=None, item_id=None):
        if not pid:
            return None
        p = people.setdefault(pid, {"id": "%sperson-%s" % (api.prefix, pid), "place": api.place["key"], "name": name,
                                    "roles": [], "sponsored": [], "committee_items": []})
        if role and role not in p["roles"]:
            p["roles"].append(role)
        if item_id and item_id not in p["sponsored"]:
            p["sponsored"].append(item_id)
        return p

    for it in items:
        for s in it.get("sponsors") or []:
            add(s.get("person_id"), s.get("name"), item_id=it["id"])

    today = date.today().isoformat()
    body_items = {}
    for it in items:
        if it.get("body_id"):
            body_items.setdefault(it["body_id"], []).append(it["id"])
    for bid, ids in body_items.items():
        flt = "OfficeRecordBodyId eq %s and OfficeRecordEndDate ge datetime'%sT00:00:00'" % (bid, today)
        try:
            recs = api.get("/officerecords", {"$filter": flt})
        except requests.HTTPError:
            continue
        for r in recs:
            role = "%s, %s" % (r.get("OfficeRecordTitle") or "Member", r.get("OfficeRecordBodyName") or "")
            p = add(r.get("OfficeRecordPersonId"), r.get("OfficeRecordFullName"), role=role)
            if p:
                p["committee_items"] = sorted(set(p["committee_items"]) | set(ids))

    for pid, p in people.items():
        rec = api.try_get("/persons/%s" % pid, None)
        if not rec:
            continue
        p["name"] = rec.get("PersonFullName") or p["name"]
        p["email"] = rec.get("PersonEmail") or None
        p["phone"] = rec.get("PersonPhone") or None
        p["url"] = rec.get("PersonWWW") or None
        if not rec.get("PersonActiveFlag", 1):
            p["inactive"] = True
    return sorted(people.values(), key=lambda p: (-len(p["sponsored"]), -len(p["committee_items"]), p["name"] or ""))


def run_place(place, data, st, args):
    api = Legistar(place)
    key = "legistar:" + place["key"]
    incremental = False
    if args.since:
        since = args.since
    elif args.days:
        since = (date.today() - timedelta(days=args.days)).isoformat()
    elif st["cursors"].get(key):
        since, incremental = st["cursors"][key], True
    else:
        since = (date.today() - timedelta(days=365)).isoformat()
    until = (date.today() + timedelta(days=60)).isoformat()
    events_since = min(since, (date.today() - timedelta(days=14)).isoformat())

    log = lambda msg: print("[%s] %s" % (place["key"], msg), file=sys.stderr)
    log("bills %s %s" % ("modified since" if incremental else "introduced since", since))
    tracked = fetch_matters(api, since, incremental)
    log("  %d AI-related bills and resolutions" % len(tracked))
    log("meetings %s to %s" % (events_since, until))
    standalone, attached = fetch_events(api, events_since, until, tracked)
    bills = [finish_bill(b) for b in tracked.values()]
    log("  %d bills on meeting agendas, %d other meetings with AI items"
        % (sum(1 for b in bills if b["meetings"]), len(standalone)))

    new_ids = store.merge(data, bills + standalone, drop_ids=attached)
    log("people")
    mine = [i for i in data["items"] if i.get("place", "pg") == place["key"] and i.get("source") == "Legistar API"]
    people = fetch_people(api, mine)
    data["people"] = [p for p in data["people"] if p.get("place", "pg") != place["key"]] + people
    log("  %d people" % len(people))
    store.record_source(data, key, "%s council (Legistar)" % place["name"], True, count=len(mine))
    st["cursors"][key] = date.today().isoformat()
    return len(new_ids)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None, help="backfill window; without it, resume from state.json")
    ap.add_argument("--since")
    ap.add_argument("--place", help="key from places.py, e.g. pg")
    ap.add_argument("--out", default=store.OUT)
    args = ap.parse_args()

    data, st = store.load(args.out), store.read_state()
    places = [p for p in legistar_places() if not args.place or p["key"] == args.place]
    failed = []
    for place in places:
        try:
            run_place(place, data, st, args)
        except Exception as e:  # noqa: BLE001  one place failing must not lose the others
            print("[%s] FAILED: %s" % (place["key"], e), file=sys.stderr)
            store.record_source(data, "legistar:" + place["key"], "%s council (Legistar)" % place["name"], False, error=e)
            failed.append(place["key"])
        store.save(data, args.out)              # keep finished places if a long run is interrupted
        store.write_state(st)

    if os.path.exists("manual_items.json"):
        with open("manual_items.json") as f:
            store.merge(data, json.load(f))
        store.record_source(data, "manual", "Hand-entered items", True,
                            count=sum(1 for i in data["items"] if "manual entry" in (i.get("source") or "")))

    data["places"] = dashboard_places(data["places"])
    store.save(data, args.out)
    store.write_state(st)                       # cursors only move for places that succeeded
    print("Wrote %s (%d items)" % (args.out, len(data["items"])), file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
