"""
State bills from Open States (open.pluralpolicy.com) for every state in places.py
with kind "openstates" (currently Maryland and Virginia).

Neither legislature publishes a documented API, so this uses Open States, which collects every state legislature's bills and publishes them
through a free API (data in the public domain, no attribution required).

Get a free key at https://open.pluralpolicy.com (account profile page), then:

    export OPENSTATES_API_KEY=...
    python state_source.py --probe       # check field names once
    python state_source.py               # bills updated since the last run
    python state_source.py --days 365

Searches each state's bills for AI terms, keeps the relevant ones, and merges them
into tracker.json with their action history and floor votes.

Endpoint and parameters (documented): GET https://v3.openstates.org/bills,
header X-API-KEY, params jurisdiction, q, updated_since, sort, include,
page, per_page. The shape of the included actions and votes is not in the
public docs; the code reads them defensively. Run --probe once to confirm.
"""

import argparse
import json
import os
import sys
import time
from datetime import date, timedelta

import requests

import store
from pg_tracker import is_relevant, tag_topics
from places import PLACES

BASE = "https://v3.openstates.org"
KEY = os.environ.get("OPENSTATES_API_KEY")
# One search per phrase; topics.py then decides which results are in scope.
QUERIES = ["artificial intelligence", "algorithm", "machine learning", "facial recognition",
           "automated decision", "deepfake", "generative", "synthetic media", "biometric", "data center",
           "data governance", "open data", "chief data officer", "data sharing", "digital services",
           "information technology", "cybersecurity", "broadband", "digital equity", "web accessibility",
           "procurement technology", "license plate reader", "consumer data privacy"]
PER_PAGE = 20
PAUSE = 1.2   # seconds between calls; free keys are rate limited


def get(path, params):
    for attempt in range(4):
        try:
            r = requests.get(BASE + path, params=params, headers={"X-API-KEY": KEY}, timeout=90)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 3:
                raise
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code in (429, 502, 503, 504) and attempt < 3:
            time.sleep(int(r.headers.get("Retry-After", 15 * (attempt + 1))))
            continue
        r.raise_for_status()
        time.sleep(PAUSE)
        return r.json()
    r.raise_for_status()


def search(place, q, since):
    params = {"jurisdiction": place["jurisdiction"], "q": q, "sort": "updated_desc", "per_page": PER_PAGE,
              "include": ["sponsorships", "actions", "votes", "abstracts"], "page": 1}
    if since:
        params["updated_since"] = since
    out = []
    while True:
        payload = get("/bills", params)
        out.extend(payload.get("results", []))
        pg = payload.get("pagination") or {}
        if params["page"] >= (pg.get("max_page") or 1):
            return out
        params["page"] += 1


def to_item(b, place):
    abstracts = " ".join(a.get("abstract", "") for a in b.get("abstracts") or [])
    text = " ".join([b.get("title") or "", abstracts, " ".join(b.get("subject") or [])])
    if not is_relevant(text):
        return None
    history = []
    for a in b.get("actions") or []:
        history.append({"date": (a.get("date") or "")[:10], "action": a.get("description"),
                        "body": (a.get("organization") or {}).get("name"),
                        "result": ", ".join(a.get("classification") or []) or None})
    for v in b.get("votes") or []:
        counts = {c.get("option"): c.get("value") for c in v.get("counts") or []}
        history.append({
            "date": (v.get("start_date") or "")[:10], "action": v.get("motion_text"),
            "body": (v.get("organization") or {}).get("name"), "result": v.get("result"),
            "tally": "%s yes, %s no" % (counts.get("yes", "?"), counts.get("no", "?")) if counts else None,
            "votes": [{"name": x.get("voter_name"), "vote": x.get("option")} for x in v.get("votes") or []],
        })
    history = sorted([h for h in history if h["date"]], key=lambda h: h["date"])
    sponsors = [{"name": s.get("name"), "primary": s.get("primary")} for s in b.get("sponsorships") or []]
    primary = [s["name"] for s in sponsors if s.get("primary")] or [s["name"] for s in sponsors[:2]]
    return {
        "id": "%s-%s" % (place["key"], (b.get("id") or "").replace("ocd-bill/", "bill-")),
        "place": place["key"], "jurisdiction": place["name"].replace(" (state)", ""), "level": "State",
        "type": "State bill", "number": "%s (%s)" % (b.get("identifier"), b.get("session")),
        "title": b.get("title"), "summary": abstracts[:600] or None,
        "status": b.get("latest_action_description"),
        "date": b.get("first_action_date") or (history[0]["date"] if history else None),
        "latest_action_date": b.get("latest_action_date"),
        "sponsor": ", ".join(filter(None, primary)) or None, "sponsors": sponsors,
        "history": history, "meetings": [], "topics": tag_topics(text),
        "url": b.get("openstates_url"), "source": "Open States",
    }


def probe():
    payload = get("/bills", {"jurisdiction": "Maryland", "q": "artificial intelligence", "per_page": 1,
                             "include": ["sponsorships", "actions", "votes", "abstracts"]})
    def shape(x, depth=0):
        if isinstance(x, dict):
            return {k: shape(v, depth + 1) for k, v in x.items()} if depth < 4 else "{...}"
        if isinstance(x, list):
            return [shape(x[0], depth + 1)] if x else []
        return type(x).__name__
    print(json.dumps(shape(payload), indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int)
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--state", help="one state only, e.g. va")
    ap.add_argument("--out", default=store.OUT)
    args = ap.parse_args()
    if not KEY:
        print("OPENSTATES_API_KEY not set; skipping Maryland state bills.", file=sys.stderr)
        return 0
    if args.probe:
        return probe()

    data, st = store.load(args.out), store.read_state()
    failed = []
    for place in [p for p in PLACES if p["kind"] == "openstates" and p.get("enabled") and args.state in (None, p["key"])]:
        key, label = "openstates:" + place["key"], "%s legislature (Open States)" % place["name"].replace(" (state)", "")
        if args.days:
            since = (date.today() - timedelta(days=args.days)).isoformat()
        else:
            since = st["cursors"].get(key) or (date.today() - timedelta(days=365)).isoformat()
        seen, items = set(), []
        try:
            for q in QUERIES:
                for b in search(place, q, since):
                    if b.get("id") in seen:
                        continue
                    seen.add(b.get("id"))
                    it = to_item(b, place)
                    if it:
                        items.append(it)
                print("  [%s] %-24s %d relevant so far" % (place["key"], q, len(items)), file=sys.stderr)
        except Exception as e:  # noqa: BLE001  one state failing must not lose the other
            store.merge(data, items)       # keep what was read; the cursor does not move
            store.record_source(data, key, label, False, error=e)
            print("[%s] Open States FAILED: %s" % (place["key"], e), file=sys.stderr)
            failed.append(place["key"])
            continue
        new_ids = store.merge(data, items)
        store.record_source(data, key, label, True, count=sum(1 for i in data["items"] if i.get("place") == place["key"]))
        st["cursors"][key] = date.today().isoformat()
        print("[%s] merged %d bills (%d new)" % (place["key"], len(items), len(new_ids)), file=sys.stderr)
    store.save(data, args.out)
    store.write_state(st)
    return 1 if failed else 0

if __name__ == "__main__":
    raise SystemExit(main())
