"""
Hamlet source: local meeting agendas and transcripts for Maryland and Virginia.

Hamlet (myhamlet.com) transcribes local government meeting video. This script
reads every meeting under the Maryland and Virginia locations your API key is
entitled to, finds the agenda items and transcript passages that mention AI,
and merges them into tracker.json as "Hearing or briefing" items.

API reference: https://api.myhamlet.com/openapi.json
    GET /v1/locations
    GET /v1/locations/{uuid}/government-bodies
    GET /v1/meetings                      (filters: updated_since, government_body_uuid)
    GET /v1/meetings/{uuid}/agenda
    GET /v1/meetings/{uuid}/transcript    (returns a link to a JSONL file)

Run:
    export HAMLET_API_KEY=...
    python hamlet_source.py --coverage        # Maryland and Virginia places on Hamlet
    python hamlet_source.py --days 30         # backfill
    python hamlet_source.py                   # later: only what changed since the last run
    python classify.py

The API allows about 30 requests a minute and each meeting takes up to two, so
a 30 day backfill takes around 20 minutes. Progress is saved as it goes. With
--max-minutes the script stops early and the next run carries on.

Terms: free research access requires citing "Source: Hamlet (myhamlet.com)"
and forbids bulk redistribution. This script stores short excerpts, never full
transcripts, in tracker.json.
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
import talk
from places import dashboard_places, local_key, local_name
from topics import SPOKEN, is_relevant, tag_topics
from video import video_at

BASE = os.environ.get("HAMLET_BASE", "https://api.myhamlet.com")
KEY = os.environ.get("HAMLET_API_KEY")
STATES = ("MD", "VA")
CURSOR = "hamlet:mdva"
LABEL = "Meeting agendas and transcripts, MD and VA (Hamlet)"
EXCERPT_CHARS = 400        # keep excerpts short (attribution terms, no bulk copies)
WINDOW_SECONDS = 90        # merge AI mentions closer than this into one moment
MAX_MOMENTS = 8            # per meeting
SAVE_EVERY = 20            # meetings


def request(url, **kwargs):
    """GET with retries for rate limits and passing server or network errors."""
    for attempt in range(5):
        try:
            r = requests.get(url, timeout=60, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 4:
                raise
            time.sleep(5 * (attempt + 1))
            continue
        if attempt < 4 and (r.status_code == 429 or r.status_code >= 500):
            time.sleep(int(r.headers.get("Retry-After") or 10 * (attempt + 1)))
            continue
        r.raise_for_status()
        return r


def get(path, params=None):
    if not KEY:
        sys.exit("Set HAMLET_API_KEY first. Free research access: help@myhamlet.com")
    r = request(BASE + path, params=params or {},
                headers={"Authorization": "Bearer " + KEY, "Accept": "application/json"})
    if int(r.headers.get("X-Ratelimit-Remaining-Minute", 99)) < 1:
        time.sleep(int(r.headers.get("X-Ratelimit-Reset", 60)) + 1)
    return r.json()


def get_all(path, params=None):
    params = dict(params or {}, per_page=100)
    out = []
    while True:
        payload = get(path, params)
        out.extend(payload["data"])
        if not payload.get("next_cursor"):
            return out
        params["cursor"] = payload["next_cursor"]


def optional(path):
    """None when Hamlet has no such document for this meeting."""
    try:
        return get(path)
    except requests.HTTPError as e:
        if e.response.status_code == 404:
            return None
        raise


def level_of(location):
    # Hamlet types Goochland as a city; Virginia has no such city, only the county
    if (location.get("state_abbreviation"), location["name"]) == ("VA", "Goochland"):
        return "County"
    return "County" if location["type"] == "COUNTY" else "City"


def local_locations():
    """uuid -> place record for every Maryland and Virginia location."""
    out = {}
    for loc in get_all("/v1/locations"):
        st, level = loc.get("state_abbreviation"), level_of(loc)
        if st in STATES and loc["type"] != "STATE":
            out[loc["uuid"]] = {"key": local_key(st, loc["name"], level), "name": local_name(st, loc["name"], level),
                                "level": level, "enabled": True, "via": "hamlet"}
    return out


def agenda_matches(text):
    return is_relevant(text)


def flatten_agenda(items):
    for it in items:
        yield it
        yield from flatten_agenda(it.get("children") or [])


def agenda_hits(agenda):
    hits = []
    for it in flatten_agenda((agenda or {}).get("items") or []):
        text = " ".join([it.get("item_title") or "", it.get("item_description") or ""]
                        + [t.get("name") or "" for t in it.get("matched_topics") or []])
        if agenda_matches(text):
            hits.append({"title": (it.get("item_title") or it.get("item_description") or "")[:200]})
    return hits


def excerpt(text):
    """A short passage around the first strong term, or None. Speech is long and
    loose, so the weak terms are not used on transcripts."""
    found = [m.start() for m in (re.search(p, text, re.I) for p in SPOKEN) if m]
    if not found:
        return None
    start = max(0, min(found) - EXCERPT_CHARS // 3)
    return text[start:start + EXCERPT_CHARS]


def hms(s):
    s = int(s or 0)
    return "%d:%02d:%02d" % (s // 3600, (s % 3600) // 60, s % 60)


def ai_moments(utterances):
    moments = []
    for u in utterances:
        text = excerpt(u.get("text") or "")
        if text is None:
            continue
        t = (u.get("start_time_ms") or 0) / 1000
        if moments and t - moments[-1]["end"] <= WINDOW_SECONDS:
            m = moments[-1]
            m["end"] = t
            m["text"] = (m["text"] + " " + text)[:EXCERPT_CHARS]
        else:
            moments.append({"start": t, "end": t, "speaker": u.get("speaker_name") or u.get("speaker_role"), "text": text})
    for m in moments:
        m["at"] = hms(m["start"])
    return moments


def transcript(meeting_uuid):
    """(utterances, video link). The utterances stay in memory only."""
    info = optional("/v1/meetings/%s/transcript" % meeting_uuid)
    if not info:
        return [], None
    # A presigned storage link: it must not be sent the API key.
    body = request(info["download_url"]).content.decode("utf-8")
    return [json.loads(line) for line in body.split("\n") if line.strip()], info.get("video_source_url")


def build_item(meeting, place, hits, moments, video_url=None, agenda_url=None):
    d, body = meeting["date"], meeting.get("government_body_name") or "Public body"
    shown = moments[:MAX_MOMENTS]
    for m in shown:
        m["link"] = video_at(video_url, m["start"]) if video_url else None
    excerpts = [a["title"] for a in hits] + ["[%s] %s" % (m["at"], m["text"]) for m in shown]
    upcoming = d >= date.today().isoformat()
    return {
        "id": "hamlet-%s" % meeting["uuid"],
        "place": place["key"],
        "jurisdiction": place["name"],
        "level": place["level"],
        "type": "Hearing or briefing",
        "number": None,
        "title": "%s: %s meeting" % (place["name"], body),
        "summary": "Our topics came up in %d agenda item(s) and %d transcript passage(s)." % (len(hits), len(moments)),
        "full_text": "\n".join(excerpts)[:6000],   # input for classify.py, short excerpts only
        "status": "Upcoming" if upcoming else "Held",
        "body": body,
        "date": d,
        "agenda_ai": hits,
        "moments": shown,
        "engage": upcoming,
        "url": video_url or agenda_url,             # the API gives no public page for a meeting
        "video_url": video_url,
        "agenda_url": agenda_url,
        "topics": tag_topics(" ".join(excerpts)),
        "source": "Hamlet (myhamlet.com)",
    }


def process(meeting, place, client=None):
    agenda = optional("/v1/meetings/%s/agenda" % meeting["uuid"]) if meeting.get("has_agenda") else None
    hits = agenda_hits(agenda)
    utterances, video_url = transcript(meeting["uuid"]) if meeting.get("has_transcript") else ([], None)
    moments = ai_moments(utterances)
    if not (hits or moments):
        return None
    item = build_item(meeting, place, hits, moments, video_url, (agenda or {}).get("source_url"))
    if moments and client is not None:
        try:                                     # read what was said while the transcript is in memory
            item["remarks"] = talk.analyze(client, item, utterances)
            item["talk_checked"] = True
        except Exception as e:  # noqa: BLE001  the record is still worth keeping
            print("  talk analysis skipped for %s: %s" % (meeting["uuid"], type(e).__name__), file=sys.stderr)
    return item


def coverage():
    places = sorted(local_locations().values(), key=lambda p: p["name"])
    for st in STATES:
        mine = [p for p in places if p["name"].endswith(", " + st)]
        print("\n== %s: %d locations" % (st, len(mine)))
        for p in mine:
            print("  %s (%s)" % (p["name"], p["level"]))


def run(args):
    st = store.read_state()
    cursor = None if args.days else st["cursors"].get(CURSOR)
    if cursor:
        updated_since, floor = cursor, st.get("hamlet_floor") or (date.today() - timedelta(days=30)).isoformat()
    else:
        floor = (date.today() - timedelta(days=args.days or 30)).isoformat()
        # agendas can be posted weeks before the meeting date
        updated_since = (date.fromisoformat(floor) - timedelta(days=30)).isoformat() + "T00:00:00Z"
    st["hamlet_floor"] = floor

    data = store.load(args.out)
    found, new_ids, held = [], set(), []
    places = {}

    def checkpoint(position, ok=True, error=None, note=None):
        new_ids.update(store.merge(data, found))
        found.clear()
        data["new_this_run"] = sorted(new_ids)
        keys = {i.get("place") for i in data["items"] if i.get("source") == "Hamlet (myhamlet.com)"}
        data["places"] = dashboard_places(data["places"], [p for p in places.values() if p["key"] in keys])
        count = sum(1 for i in data["items"] if i.get("source") == "Hamlet (myhamlet.com)")
        store.record_source(data, CURSOR, LABEL, ok, count=count, error=error, note=note)
        data["sources"][CURSOR]["note"] = note
        store.save(data, args.out)
        if position:    # never move past a meeting that failed, so it is tried again
            st["cursors"][CURSOR] = min([position] + held)
            store.write_state(st)

    position = None
    try:
        places = local_locations()
        meetings = [m for m in get_all("/v1/meetings", {"updated_since": updated_since})
                    if m["location_uuid"] in places and not m.get("is_cancelled") and m["date"] >= floor
                    and (m.get("has_agenda") or m.get("has_transcript"))]
        meetings.sort(key=lambda m: m["updated_at"])
        print("%d Maryland and Virginia locations, %d meetings to read (dated %s or later)"
              % (len(places), len(meetings), floor), file=sys.stderr)
        deadline = time.monotonic() + args.max_minutes * 60 if args.max_minutes else None
        client = talk.client_or_none()
        done = 0
        for m in meetings:
            if deadline and time.monotonic() > deadline:
                break
            try:
                item = process(m, places[m["location_uuid"]], client)
                if item:
                    found.append(item)
            except (requests.RequestException, ValueError) as e:
                if getattr(getattr(e, "response", None), "status_code", None) in (401, 403):
                    raise
                held.append(m["updated_at"])
                print("  skipped %s %s: %s" % (m["location_name"], m["date"], type(e).__name__), file=sys.stderr)
                if len(held) >= 10:
                    raise RuntimeError("10 meetings failed, stopping")
            position = m["updated_at"]
            done += 1
            if done % SAVE_EVERY == 0:
                checkpoint(position)
                print("  %d of %d read, %d new items" % (done, len(meetings), len(new_ids)), file=sys.stderr)
    except Exception as e:  # noqa: BLE001  keep what was read
        # a presigned link in an error message would carry a temporary credential
        msg = re.sub(r"\?\S+", "", str(e))
        checkpoint(position, ok=False, error=msg)
        print("Hamlet FAILED: %s" % msg, file=sys.stderr)
        return 1

    left = len(meetings) - done
    note = "%d meetings still to read; the next run continues." % left if left else None
    if held:
        note = " ".join(filter(None, [note, "%d meetings failed and will be retried." % len(held)]))
    checkpoint(position, note=note)
    print("Read %d meetings: %d new items with AI mentions in %s. %s" % (done, len(new_ids), args.out, note or ""),
          file=sys.stderr)
    return 1 if held else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, help="backfill window; without it, resume from state.json (first run: 30)")
    ap.add_argument("--max-minutes", type=int, help="stop after this long; the next run continues")
    ap.add_argument("--coverage", action="store_true", help="list Maryland and Virginia locations on Hamlet")
    ap.add_argument("--out", default=store.OUT)
    args = ap.parse_args()
    if args.coverage:
        return coverage()
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
