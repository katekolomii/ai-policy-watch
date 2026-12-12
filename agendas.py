"""
Upcoming meeting agendas from the platforms most local governments use.

Most local agendas sit on a handful of platforms, so one reader per platform
covers thousands of governments:

    legistar      Legistar Web API             webapi.legistar.com/v1/<client>
    granicus      Granicus agenda RSS          <client>.granicus.com
    primegov      PrimeGov public portal API   <client>.primegov.com
    civicclerk    CivicClerk OData API         <client>.api.civicclerk.com
    escribe       eScribe meetings calendar    pub-<client>.escribemeetings.com
    agendacenter  CivicPlus AgendaCenter       <government website>/AgendaCenter
    boarddocs     BoardDocs (school boards)    go.boarddocs.com/<state>/<org>

data/reference/agenda_portals.csv lists which government uses which portal.
For every portal this reads meetings from three days ago to four weeks ahead,
reads each meeting's agenda items, and keeps meetings where an item passes the
keyword net in topics.py. Those become "Hearing or briefing" records with the
matching agenda items, links to the agenda and video, and the meeting date, so
they show on the home page's "Coming up" list. classify.py then checks them.

    python agendas.py                          # every enabled portal
    python agendas.py --state VA --platform boarddocs
    python agendas.py --max-minutes 25         # stop early; the next run carries on
    python agendas.py discover --state VA      # look for portals we do not know yet

Places already read by pg_tracker.py (Legistar) are skipped here.
"""

import argparse
import csv
import html
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlencode, urlsplit

import requests

import governments
import platforms
import store
from places import PLACES
from topics import is_relevant, tag_topics

UA = "Mozilla/5.0 (compatible; ai-policy-watch/1.0; public meeting research)"
BEHIND, AHEAD = 3, 28                    # days
PAUSE = 0.7                              # seconds between requests to one host
LEVEL = {"county": "County", "municipality": "City", "township": "City", "school district": "School board",
         "regional council": "Regional council", "transit authority": "Transit authority", "other authority": "Authority"}

_last = {}


def get(url, method="GET", **kw):
    """A polite request: a pause per host, retries on rate limits and server errors."""
    host = urlsplit(url).netloc
    wait = PAUSE - (time.monotonic() - _last.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    kw.setdefault("timeout", 45)
    kw.setdefault("headers", {})["User-Agent"] = UA
    for attempt in range(3):
        try:
            r = requests.request(method, url, **kw)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))
            continue
        _last[host] = time.monotonic()
        if r.status_code in (429, 502, 503, 504) and attempt < 2:
            time.sleep(int(r.headers.get("Retry-After") or 5 * (attempt + 1)))
            continue
        r.raise_for_status()
        return r


def text_of(fragment):
    t = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", fragment or "")
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()


def day(s):
    """An ISO date from the many formats platforms use."""
    if not s:
        return None
    s = str(s)
    m = re.search(r"(\d{4})[-/](\d{2})[-/](\d{2})", s)
    if m:
        return "%s-%s-%s" % m.groups()
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2)))
    m = re.search(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m:
        return "%s-%s-%s" % m.groups()
    m = re.search(r"/Date\((\d+)", s)
    if m:
        return datetime.utcfromtimestamp(int(m.group(1)) / 1000).date().isoformat()
    return None


# ---------- one reader per platform ----------
# Each returns meetings: {"uid", "date", "time", "body", "url", "agenda_url", "video_url",
#                         "items": [{"title", "url"}], "text": optional full agenda text}

def legistar(tenant, start, end, row):
    base = "https://webapi.legistar.com/v1/%s" % tenant
    flt = "EventDate ge datetime'%sT00:00:00' and EventDate le datetime'%sT00:00:00'" % (start, end)
    out = []
    for e in get(base + "/events", params={"$filter": flt, "$orderby": "EventDate asc"}).json():
        items = []
        for it in get(base + "/events/%s/eventitems" % e["EventId"]).json():
            title = " ".join(filter(None, [it.get("EventItemTitle"), it.get("EventItemMatterName")]))
            if title:
                items.append({"title": title[:400]})
        out.append({"uid": e["EventId"], "date": day(e.get("EventDate")), "time": e.get("EventTime"), "body": e.get("EventBodyName"),
                    "url": e.get("EventInSiteURL"), "agenda_url": e.get("EventAgendaFile"), "video_url": e.get("EventVideoPath"),
                    "items": items})
    return out


def civicclerk(tenant, start, end, row):
    base = "https://%s.api.civicclerk.com/v1" % tenant
    params = {"$filter": "startDateTime ge %sT00:00:00Z and startDateTime lt %sT23:59:59Z" % (start, end),
              "$orderby": "startDateTime"}
    events, url = [], base + "/Events"
    while url:                                   # 15 events a page
        j = get(url, params=params).json()
        events += j.get("value", [])
        url, params = j.get("@odata.nextLink"), None
    out = []
    for e in events:
        # many tenants create placeholder events years ahead; only ones with an agenda say anything
        if not e.get("agendaId") and not e.get("publishedFiles"):
            continue
        items = []
        if e.get("agendaId"):
            try:
                j = get(base + "/Meetings/%s" % e["agendaId"]).json()
                for it in flatten(j.get("items") or []):
                    t = " ".join(filter(None, [it.get("agendaObjectItemName") or it.get("name"), text_of(it.get("agendaObjectItemDescription") or "")]))
                    if t.strip():
                        items.append({"title": text_of(t)[:400]})
            except requests.HTTPError:
                pass
        out.append({"uid": e["id"], "date": day(e.get("startDateTime")), "body": e.get("categoryName") or e.get("eventName"),
                    "title": e.get("eventName"), "url": "https://%s.portal.civicclerk.com/event/%s/overview" % (tenant, e["id"]),
                    "video_url": e.get("externalMediaUrl") or None, "items": items,
                    "text": text_of(e.get("eventDescription") or "")})
    return out


def flatten(items):
    for it in items or []:
        yield it
        yield from flatten(it.get("childItems") or it.get("children") or it.get("items") or [])


def primegov(tenant, start, end, row):
    base = "https://%s.primegov.com" % tenant
    meetings = get(base + "/api/v2/PublicPortal/ListUpcomingMeetings").json()
    out = []
    for m in meetings:
        d = day(m.get("dateTime") or m.get("date"))
        if not d or not (start <= d <= end):
            continue
        items, agenda_url = [], None
        for doc in m.get("documentList") or []:
            if "agenda" in (doc.get("templateName") or doc.get("compileOutputType") or "").lower() or not agenda_url:
                agenda_url = "%s/Portal/Meeting?meetingTemplateId=%s" % (base, doc.get("templateId"))
                try:
                    page = get(agenda_url).text
                    blocks = re.split(r'<div[^>]*class="[^"]*meeting-item[^"]*"[^>]*data-itemid', page)[1:]
                    items = [{"title": text_of(b)[:400]} for b in blocks if text_of(b)]
                    if not items:
                        items = [{"title": text_of(page)[:4000]}]
                except requests.HTTPError:
                    pass
        out.append({"uid": m.get("id"), "date": d, "time": m.get("time"), "body": m.get("title"), "url": base + "/public/portal",
                    "agenda_url": agenda_url, "video_url": m.get("videoUrl") or None, "items": items})
    return out


def escribe(tenant, start, end, row):
    base = "https://pub-%s.escribemeetings.com" % tenant
    r = get(base + "/MeetingsCalendarView.aspx/GetCalendarMeetings", method="POST",
            json={"calendarStartDate": start, "calendarEndDate": end}, headers={"Content-Type": "application/json"})
    out = []
    for m in r.json().get("d", []):
        mid = m.get("ID") or m.get("Id")
        url = "%s/Meeting.aspx?Id=%s&Agenda=Agenda&lang=English" % (base, mid)
        items = []
        try:
            page = get(url).text
            items = [{"title": text_of(t)[:400]} for t in re.findall(r'class="AgendaItemTitle"[^>]*>([\s\S]*?)</(?:div|a|span)>', page)]
        except requests.HTTPError:
            pass
        out.append({"uid": mid, "date": day(m.get("StartDate")), "body": m.get("MeetingName"),
                    "url": url, "items": items})
    return out


def granicus(tenant, start, end, row):
    """Granicus publishes agendas as an RSS feed per view (view_id in the tenant, as client:view)."""
    client, _, view = tenant.partition(":")
    feed = get("https://%s.granicus.com/ViewPublisherRSS.php" % client, params={"view_id": view or "1", "mode": "agendas"}).text
    out = []
    for it in re.findall(r"<item>([\s\S]*?)</item>", feed):
        title = text_of((re.search(r"<title>([\s\S]*?)</title>", it) or [None, ""])[1])
        link = html.unescape((re.search(r"<link>([\s\S]*?)</link>", it) or [None, ""])[1]).strip()
        d = day((re.search(r"<pubDate>([\s\S]*?)</pubDate>", it) or [None, ""])[1]) or day(title)
        m = re.search(r"(\w{3}),? (\d{1,2}) (\w{3}) (\d{4})", it)
        if m and not d:
            d = datetime.strptime(" ".join(m.groups()[1:]), "%d %b %Y").date().isoformat()
        if not d or not (start <= d <= end):
            continue
        items = []
        if link:
            try:
                items = [{"title": t} for t in agenda_lines(get(link).text)]
            except requests.HTTPError:
                pass
        clip = re.search(r"clip_id=(\d+)", link or "")
        out.append({"uid": (re.search(r"(event_id|clip_id)=(\d+)", link) or [None, None, link])[2], "date": d, "body": title,
                    "url": link, "agenda_url": link,
                    "video_url": "https://%s.granicus.com/MediaPlayer.php?view_id=%s&clip_id=%s" % (client, view or "1", clip.group(1)) if clip else None,
                    "items": items})
    return out


def agenda_lines(page):
    """Agenda items from an HTML agenda: its lines, short enough to be item titles."""
    # split at block tags, then drop the rest of each opening tag (its attributes) before taking the text
    lines = [text_of(x.split(">", 1)[-1]) for x in re.split(r"<(?:p|tr|li|h\d|div)\b", page)]
    return [x[:400] for x in lines if 12 <= len(x) <= 600][:400]


def agendacenter(tenant, start, end, row):
    """CivicPlus AgendaCenter on the government's own site; tenant is the site root."""
    base = tenant.rstrip("/")
    to_us = lambda d: "%s/%s/%s" % (d[5:7], d[8:10], d[0:4])
    q = urlencode({"term": "", "CIDs": "all", "startDate": to_us(start), "endDate": to_us(end), "dateRange": "", "dateSelector": ""})
    page = get("%s/AgendaCenter/Search/?%s" % (base, q)).text
    out = []
    for cat in re.split(r'<div class="listing[^"]*" id="cat', page)[1:]:
        cname = text_of((re.search(r"<h2[^>]*>([\s\S]*?)</h2>", cat) or [None, ""])[1])
        for rowhtml in re.split(r'<tr id="row', cat)[1:]:
            m = re.search(r'id="_(\d{8})-(\d+)"', rowhtml)
            if not m:
                continue
            title = text_of((re.search(r"<p>([\s\S]*?)</p>", rowhtml) or [None, ""])[1])
            path = "/AgendaCenter/ViewFile/Agenda/_%s-%s" % (m.group(1), m.group(2))
            items = []
            try:
                r = get(base + path + "?html=true")
                # clean HTML only when the agenda was built in CivicPlus; otherwise this is the PDF
                if "html" in r.headers.get("content-type", ""):
                    items = [{"title": t} for t in agenda_lines(r.text)]
            except requests.HTTPError:
                pass
            if not items:
                items = [{"title": title}]
            mmddyyyy = m.group(1)
            out.append({"uid": m.group(2), "date": "%s-%s-%s" % (mmddyyyy[4:], mmddyyyy[:2], mmddyyyy[2:4]),
                        "body": cname, "title": title, "url": base + path, "agenda_url": base + path, "items": items})
    return out


def boarddocs(tenant, start, end, row):
    """BoardDocs: tenant is the path after go.boarddocs.com, like va/fcps."""
    base = "https://go.boarddocs.com/%s/Board.nsf" % tenant.strip("/")
    pub = get(base + "/Public").text
    committees = dict.fromkeys(re.findall(r'committeeid="([A-Z0-9]+)"', pub)) or {"": None}
    lo, hi = start.replace("-", ""), end.replace("-", "")
    out = []
    for cid in committees:
        ms = get(base + "/BD-GetMeetingsList?open", method="POST", data={"current_committee_id": cid} if cid else {}).json()
        for m in ms:
            nd = m.get("numberdate")
            if not nd or not (lo <= nd <= hi):
                continue
            printed = get(base + "/PRINT-AgendaDetailed?open", method="POST", data={"id": m["unique"]}).text
            items = [{"title": t[:400]} for t in agenda_lines(printed)]
            out.append({"uid": m["unique"], "date": day(nd), "body": "School board", "title": text_of(m.get("name")),
                        "url": "%s/goto?open&id=%s" % (base, m["unique"]), "agenda_url": "%s/goto?open&id=%s" % (base, m["unique"]),
                        "items": items})
    return out


READERS = {"legistar": legistar, "civicclerk": civicclerk, "primegov": primegov, "escribe": escribe,
           "granicus": granicus, "agendacenter": agendacenter, "boarddocs": boarddocs}


# ---------- turning meetings into records ----------
def build(meeting, row, gov):
    hits = [it for it in meeting.get("items") or [] if is_relevant(it["title"])]
    if not hits and meeting.get("text") and is_relevant(meeting["text"]):
        hits = [{"title": meeting["text"][:400]}]
    if not hits:
        return None
    today = date.today().isoformat()
    name = gov.get("name") or row.get("name")
    place_name = "%s, %s" % (name, gov.get("state") or row["state"])
    body = meeting.get("body") or "Public meeting"
    title = meeting.get("title")
    if not title or re.fullmatch(r"(one time|regular|special)?\s*(event|meeting)", title.strip(), re.I):
        title = "%s meeting" % body
    upcoming = (meeting.get("date") or "") >= today
    return {
        "id": "%s-%s-%s" % (row["platform"], re.sub(r"[^a-z0-9]+", "-", row["tenant"].lower()).strip("-"), meeting["uid"]),
        "place": row["id"], "state": gov.get("state") or row["state"], "jurisdiction": place_name,
        "level": LEVEL.get(gov.get("kind"), "City"), "type": "Hearing or briefing", "number": None,
        "title": "%s: %s" % (place_name, title),
        "summary": "Agenda items in scope: " + "; ".join(h["title"][:160] for h in hits[:3]),
        "agenda_ai": [{"title": h["title"][:300], "url": h.get("url")} for h in hits[:20]],
        "status": "Upcoming" if upcoming else "Held", "body": body, "date": meeting.get("date"), "time": meeting.get("time"),
        "url": meeting.get("url"), "agenda_url": meeting.get("agenda_url"), "video_url": meeting.get("video_url"),
        "topics": tag_topics(" ".join(h["title"] for h in hits)), "engage": upcoming,
        "source": "Agenda portal (%s)" % platforms.PLATFORM_NAMES.get(row["platform"], row["platform"]),
    }


def run(args):
    rows = [r for r in platforms.portals() if r.get("enabled", "yes").lower() in ("yes", "true", "1")]
    legistar_done = {p.get("client") for p in PLACES if p.get("kind") == "legistar" and p.get("enabled")}
    rows = [r for r in rows if not (r["platform"] == "legistar" and r["tenant"] in legistar_done)]
    if args.state:
        rows = [r for r in rows if r["state"] == args.state.upper()]
    if args.platform:
        rows = [r for r in rows if r["platform"] == args.platform]
    govs = {g["id"]: g for g in governments.load()}
    data, st = store.load(args.out), store.read_state()
    start = (date.today() - timedelta(days=BEHIND)).isoformat()
    end = (date.today() + timedelta(days=AHEAD)).isoformat()
    # carry on where the last run stopped, so every portal gets its turn
    pos = st["cursors"].get("agendas:position", 0) % max(1, len(rows))
    rows = rows[pos:] + rows[:pos]
    deadline = time.monotonic() + args.max_minutes * 60 if args.max_minutes else None
    stats = {}
    done = 0
    for row in rows:
        if deadline and time.monotonic() > deadline:
            break
        reader = READERS.get(row["platform"])
        s = stats.setdefault(row["platform"], {"portals": 0, "failed": [], "meetings": 0, "kept": 0})
        s["portals"] += 1
        try:
            meetings = reader(row["tenant"], start, end, row)
            found = [b for b in (build(m, row, govs.get(row["id"], {})) for m in meetings) if b]
            store.merge(data, found)
            s["meetings"] += len(meetings)
            s["kept"] += len(found)
            print("  %s %s: %d meetings, %d in scope" % (row["platform"], row["id"], len(meetings), len(found)), file=sys.stderr)
        except Exception as e:  # noqa: BLE001  one portal failing must not stop the rest
            s["failed"].append(row["id"])
            print("  %s %s FAILED: %s" % (row["platform"], row["id"], str(e)[:160]), file=sys.stderr)
        done += 1
        if done % 20 == 0:
            store.save(data, args.out)
    st["cursors"]["agendas:position"] = (pos + done) % max(1, len(rows))
    for plat, s in stats.items():
        ok = len(s["failed"]) < s["portals"]
        note = "%d of %d portals read; %d meetings, %d with items in scope." % (s["portals"] - len(s["failed"]), s["portals"], s["meetings"], s["kept"])
        if s["failed"]:
            note += " Failed: %s." % ", ".join(s["failed"][:8])
        count = sum(1 for i in data["items"] if i.get("source") == "Agenda portal (%s)" % platforms.PLATFORM_NAMES.get(plat, plat))
        store.record_source(data, "agendas:" + plat, "Upcoming agendas, %s" % platforms.PLATFORM_NAMES.get(plat, plat),
                            ok, count=count, error=None if ok else "every portal failed", note=note)
    store.save(data, args.out)
    store.write_state(st)
    left = len(rows) - done
    print("Read %d portals%s." % (done, ", %d left for the next run" % left if left else ""), file=sys.stderr)
    return 1 if any(len(s["failed"]) == s["portals"] for s in stats.values()) else 0


# ---------- finding portals we do not know yet ----------
def slugs(g):
    """Likely tenant names for a government: 'fairfaxcounty', 'fairfaxcountyva', 'cityofhampton'..."""
    base = re.sub(r"[^a-z0-9]", "", re.sub(r"\b(county|city|town|public schools?)\b", "", g["name"].lower()))
    st = g["state"].lower()
    if g["kind"] == "county":
        return [base + "county", base + "county" + st, base + "co", base + st, base]
    if g["kind"] == "municipality":
        return ["cityof" + base, base + st, base, "townof" + base, base + "-" + st]
    if g["kind"] == "school district":
        return [base + "schools", base + "ps", base]
    return [base]


def probe(platform, slug, g):
    """The tenant if this slug answers like a real portal, else None."""
    try:
        if platform == "legistar":
            r = requests.get("https://webapi.legistar.com/v1/%s/bodies" % slug, timeout=20, headers={"User-Agent": UA})
            return slug if r.ok and r.headers.get("content-type", "").startswith("application/json") and r.json() else None
        if platform == "civicclerk":
            r = requests.get("https://%s.api.civicclerk.com/v1/EventCategories" % slug, timeout=20, headers={"User-Agent": UA})
            return slug if r.ok and r.json().get("value") else None
        if platform == "primegov":
            r = requests.get("https://%s.primegov.com/api/v2/PublicPortal/ListUpcomingMeetings" % slug, timeout=20, headers={"User-Agent": UA})
            return slug if r.ok and r.text.strip().startswith("[") else None
        if platform == "boarddocs":
            r = requests.get("https://go.boarddocs.com/%s/%s/Board.nsf/Public" % (g["state"].lower(), slug), timeout=20, headers={"User-Agent": UA})
            return "%s/%s" % (g["state"].lower(), slug) if r.ok and "committeeid" in r.text else None
        if platform == "agendacenter" and g.get("website"):
            site = "{0.scheme}://{0.netloc}".format(urlsplit(g["website"]))
            r = requests.get(site + "/AgendaCenter", timeout=20, headers={"User-Agent": UA}, allow_redirects=True)
            return site if r.ok and "AgendaCenter" in r.url and "agenda" in r.text.lower() else None
    except (requests.RequestException, ValueError):
        return None
    return None


def discover(args):
    known = {r["id"] for r in platforms.portals()}
    govs = [g for g in governments.load([args.state.upper()]) if g["id"] not in known]
    govs.sort(key=lambda g: -(g.get("population") or 0))
    if args.limit:
        govs = govs[:args.limit]
    found = []
    for g in govs:
        plats = ["boarddocs"] if g["kind"] == "school district" else ["agendacenter", "legistar", "civicclerk", "primegov"]
        for plat in plats:
            cands = [None] if plat == "agendacenter" else slugs(g)
            hit = None
            for slug in cands:
                hit = probe(plat, slug, g)
                time.sleep(0.3)
                if hit:
                    break
            if hit:
                url = hit if plat == "agendacenter" else {
                    "legistar": "https://%s.legistar.com", "civicclerk": "https://%s.portal.civicclerk.com",
                    "primegov": "https://%s.primegov.com/public/portal", "boarddocs": "https://go.boarddocs.com/%s/Board.nsf/Public"}[plat] % hit
                # a portal on the government's own website is certain; a guessed name needs a person to check it
                found.append({"id": g["id"], "state": g["state"], "name": g["name"], "platform": plat, "tenant": hit, "url": url,
                              "enabled": "yes" if plat == "agendacenter" else "check", "note": "found by discover %s" % date.today()})
                print("  %s: %s %s" % (g["name"], plat, hit), file=sys.stderr)
                break
    if found:
        exists = os.path.exists(platforms.PORTALS)
        with open(platforms.PORTALS, "a", newline="") as f:
            w = csv.DictWriter(f, ["id", "state", "name", "platform", "tenant", "url", "enabled", "note"])
            if not exists:
                w.writeheader()
            w.writerows(found)
    print("Checked %d governments, found %d portals. Rows marked 'check' need a look before you set enabled to yes."
          % (len(govs), len(found)), file=sys.stderr)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "discover"])
    ap.add_argument("--state")
    ap.add_argument("--platform", choices=list(READERS))
    ap.add_argument("--max-minutes", type=int)
    ap.add_argument("--limit", type=int, help="discover: only the N largest governments")
    ap.add_argument("--out", default=store.OUT)
    args = ap.parse_args()
    if args.cmd == "discover":
        if not args.state:
            sys.exit("discover needs --state")
        return discover(args)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
