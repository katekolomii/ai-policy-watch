"""
Procurement radar: technology solicitations and awards by state and local governments.

Buying decisions are when governments most need help, and many never reach a
council agenda. Three public sources, none needing a key:

  * Virginia eVA (eva.virginia.gov): every solicitation posted by about 190
    Virginia local bodies and the state, through the public search behind its
    "All Opportunities" page. Records carry a title, a long description, the
    agency, status and dates. Detail pages are protected by reCAPTCHA, so we
    only link to them.
  * Bonfire portals (bonfirehub.com) for Maryland and Virginia governments and
    school systems that use them. Titles and close dates only.
  * USAspending.gov: federal State and Local Cybersecurity Grant Program
    (ALN 97.137) subawards to local governments. A grant usually comes before
    the purchase, so it is an early signal.

Maryland's eMMA portal and OpenGov Procurement block automated access, so
they are not here. See docs/IDEAS.md for other sources worth adding.

Every result passes the same keyword net as the other sources (topics.py),
then classify.py checks it like any other record.

    python procurement_source.py               # since the last run (first run: 120 days)
    python procurement_source.py --days 365
    python procurement_source.py --only eva
"""

import argparse
import re
import sys
import time
from datetime import date, timedelta
from urllib.parse import quote, urlencode

import requests

import governments
import store
from topics import is_relevant, tag_topics

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
LEVEL = {"county": "County", "municipality": "City", "township": "City", "school district": "School board",
         "regional council": "Regional council", "transit authority": "Transit authority", "other authority": "Authority"}

# ---------- Virginia eVA ----------
EVA_PAGE = "https://mvendor.cgieva.com/Vendor/public/AllOpportunities.jsp"
EVA_SOLR = "https://mvendor.cgieva.com/Vendor/public/solrconnect.jsp"
# The search fields are case-sensitive strings, so terms are wildcards that skip the first letter.
EVA_TERMS = ["oftware", "OFTWARE", "SaaS", "hatbot", "rtificial", "ERP", "nterprise Resource", "CRM", "311", "ebsite",
             "EBSITE", "yber", "YBER", "ata Platform", "ata Management", "ata Governance", "pen Data", "nalytics", "loud",
             "igital", "IGITAL", "roadband", "ROADBAND", "ccessibility", "ermitting System", "icensing System", "utomat"]
# NIGP commodity classes: 208/209 software, 920 data processing and IT services
EVA_QUERY = "shortdesc:(%s) OR longdesc:(%s) OR commcode:(208* OR 209* OR 920*)" % (
    " OR ".join("*%s*" % t.replace(" ", "\\ ") for t in EVA_TERMS), " OR ".join("*%s*" % t.replace(" ", "\\ ") for t in EVA_TERMS))
AWARDED = ("Awarded", "Intent Posted")
# Long descriptions are full of boilerplate ("submit online", "electronic bids"), so a record is kept on its
# title: it passes the keyword net, or it plainly buys software or IT services.
TECH_TITLE = re.compile(r"software|\bsaas\b|cloud|platform|\bapplication\b|information technology|\bIT\b (services|support)|"
                        r"system (implementation|replacement|modernization)|data (processing|management|services)|"
                        r"\bgis\b|\bcrm\b|\berp\b|cyber|network|wireless|telecommunication|licens(e|ing) (renewal|management)",
                        re.I)


def in_scope(title):
    return bool(title) and (is_relevant(title) or bool(TECH_TITLE.search(title)))


def tags(title):
    t = tag_topics(title or "")
    return t if "Technology procurement" in t else ["Technology procurement"] + t


def eva_session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": EVA_PAGE})
    s.get(EVA_PAGE, timeout=60)               # sets the load-balancer cookies the search expects
    return s


def eva_search(s, params):
    # spaces must be %20: with "+" the search answers with an empty body
    url = EVA_SOLR + "?" + urlencode(params, doseq=True, quote_via=quote)
    for attempt in range(3):
        r = s.get(url, timeout=90)
        r.encoding = "utf-8"
        if r.ok and r.text.strip():
            return r.json()
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("eVA search returned nothing (HTTP %s)" % r.status_code)


def eva_link(d):
    if d.get("app") == "IV":
        return ("https://mvendor.cgieva.com/Vendor/public/IVDetails.jsp?PageTitle=SO%%20Details&rfp_id_lot=%s&rfp_id_round=%s"
                % (d.get("internalid"), d.get("version", "0")))
    return EVA_PAGE


def eva(since, find):
    s = eva_session()
    items, start = [], 0
    while True:
        res = eva_search(s, [("q", EVA_QUERY), ("fq", "agency:L*"), ("fq", "pubdate:[%sT00:00:00Z TO NOW]" % since),
                             ("sort", "pubdate desc"), ("wt", "json"), ("rows", "200"), ("start", str(start))])
        docs = res["response"]["docs"]
        for d in docs:
            if not in_scope(d.get("shortdesc")):
                continue
            items.append(eva_item(d, find))
        start += len(docs)
        if not docs or start >= res["response"]["numFound"]:
            break
        time.sleep(2)
    return items


def eva_item(d, find):
    gid = find("VA", d.get("agencyname"))
    g = GOVS.get(gid, {})
    award = d.get("status") in AWARDED or d.get("doccd") == "SS"
    close = (d.get("closedate") or "")[:10] or None
    item = {
        "id": "eva-%s" % d["id"],
        "place": gid or "va-eva-" + (d.get("agency") or "unknown").lower(),
        "state": "VA",
        "jurisdiction": g.get("display") or "%s, VA" % d.get("agencyname"),
        "level": LEVEL.get(g.get("kind"), "City"),
        "type": "Contract award" if award else "Solicitation",
        "number": "%s %s" % (d.get("doccd") or "", d.get("externalid") or d["id"]),
        "title": d.get("shortdesc"),
        "summary": (d.get("longdesc") or "")[:1500] or None,
        "status": d.get("status"),
        "body": d.get("agencyname"),
        "date": (d.get("pubdate") or "")[:10],
        "close_date": close,
        "url": eva_link(d),
        "topics": tags(d.get("shortdesc")),
        "source": "Virginia eVA",
    }
    if close and close >= date.today().isoformat() and d.get("status") == "Open":
        item["next"] = {"date": close, "action": "Responses due"}
        item["engage"] = True
    return item


# ---------- Bonfire ----------
# Portals with recent public listings (checked December 2026). Add a portal: its subdomain, state and name.
BONFIRE = [
    ("harfordcountymd", "MD", "Harford County"), ("hcpss", "MD", "Howard County Public School System"),
    ("fcps", "VA", "Fairfax County Public Schools"), ("pwcs", "VA", "Prince William County Public Schools"),
    ("alexandriava", "VA", "City of Alexandria"), ("fairfaxcounty", "VA", "Fairfax County"),
]
BONFIRE_PAUSE = 10        # the host answers 429 to faster requests


def bonfire(since, find):
    items = []
    for sub, st, name in BONFIRE:
        gid = find(st, name)
        g = GOVS.get(gid, {})
        for which in ("Open", "Past"):
            url = "https://%s.bonfirehub.com/PublicPortal/get%sPublicOpportunitiesSectionData" % (sub, which)
            r = requests.get(url, headers={"User-Agent": UA}, timeout=60)
            time.sleep(BONFIRE_PAUSE)
            if r.status_code == 429:
                print("  bonfire %s: rate limited, skipped" % sub, file=sys.stderr)
                continue
            r.raise_for_status()
            projects = (r.json().get("payload") or {}).get("projects") or {}
            for p in (projects.values() if isinstance(projects, dict) else projects):
                close = (p.get("DateClose") or "")[:10]
                if not in_scope(p.get("ProjectName")) or (which == "Past" and close < since):
                    continue
                item = {
                    "id": "bonfire-%s-%s" % (sub, p["ProjectID"]), "place": gid or "%s-bonfire-%s" % (st.lower(), sub),
                    "state": st, "jurisdiction": g.get("display") or "%s, %s" % (name, st),
                    "level": LEVEL.get(g.get("kind"), "City"),
                    "type": "Contract award" if p.get("IsPublicAward") else "Solicitation",
                    "number": p.get("ReferenceID"), "title": p.get("ProjectName"), "status": "Open" if which == "Open" else "Closed",
                    "body": name, "date": close or None, "close_date": close or None,
                    "url": "https://%s.bonfirehub.com/opportunities/%s" % (sub, p["ProjectID"]),
                    "topics": tags(p.get("ProjectName")), "source": "Bonfire",
                }
                if which == "Open" and close >= date.today().isoformat():
                    item["next"] = {"date": close, "action": "Responses due"}
                    item["engage"] = True
                items.append(item)
    return items


# ---------- USAspending: cybersecurity grants to local governments ----------
def usaspending(since, find, states=("MD", "VA")):
    body = {
        "filters": {"award_type_codes": ["02", "03", "04", "05"], "program_numbers": ["97.137"],
                    "recipient_locations": [{"country": "USA", "state": s} for s in states],
                    "time_period": [{"start_date": since, "end_date": date.today().isoformat()}]},
        "spending_level": "subawards",
        "fields": ["Sub-Award ID", "Sub-Awardee Name", "Sub-Award Amount", "Sub-Award Date", "Sub-Award Description",
                   "Prime Recipient Name", "Sub-Recipient Location"],
        "sort": "Sub-Award Date", "order": "desc", "limit": 100, "page": 1,
    }
    items = []
    while True:
        r = requests.post("https://api.usaspending.gov/api/v2/search/spending_by_award/", json=body, timeout=90)
        r.raise_for_status()
        res = r.json()
        for a in res.get("results", []):
            loc = a.get("Sub-Recipient Location") or {}
            st = loc.get("state_code") or ("MD" if "MARYLAND" in (a.get("Prime Recipient Name") or "").upper() else "VA")
            who = a.get("Sub-Awardee Name") or ""
            gid = find(st, who)
            if not gid:
                continue                              # keep local governments only
            g = GOVS.get(gid, {})
            amount = a.get("Sub-Award Amount") or 0
            items.append({
                "id": "usaspending-%s" % (a.get("Sub-Award ID") or a.get("internal_id")), "place": gid, "state": st,
                "jurisdiction": g.get("display") or who.title(), "level": LEVEL.get(g.get("kind"), "City"),
                "type": "Grant award", "number": a.get("Sub-Award ID"),
                "title": "Cybersecurity grant: %s" % (a.get("Sub-Award Description") or "project").strip().rstrip("."),
                "summary": "$%s from the State and Local Cybersecurity Grant Program, through %s."
                           % ("{:,.0f}".format(amount), (a.get("Prime Recipient Name") or "the state").title()),
                "status": "Awarded", "body": who.title(), "date": (a.get("Sub-Award Date") or "")[:10] or None,
                "url": "https://www.usaspending.gov/search", "topics": ["Cybersecurity", "Technology procurement"],
                "source": "USAspending.gov",
            })
        if not res.get("page_metadata", {}).get("hasNext"):
            break
        body["page"] += 1
        time.sleep(1)
    return items


SOURCES = {"eva": ("Virginia eVA solicitations", eva), "bonfire": ("Bonfire portals, MD and VA", bonfire),
           "usaspending": ("Federal cybersecurity grants to local governments", usaspending)}
GOVS = {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int)
    ap.add_argument("--only", choices=list(SOURCES))
    ap.add_argument("--out", default=store.OUT)
    args = ap.parse_args()

    for g in governments.load(["MD", "VA"]):
        g["display"] = "%s, %s" % (g["name"], g["state"])
        GOVS[g["id"]] = g
    find = governments.matcher(["MD", "VA"])
    data, st = store.load(args.out), store.read_state()
    failed = []
    for key, (label, fn) in SOURCES.items():
        if args.only and key != args.only:
            continue
        cursor = "procurement:" + key
        since = (date.today() - timedelta(days=args.days)).isoformat() if args.days else \
            st["cursors"].get(cursor) or (date.today() - timedelta(days=120)).isoformat()
        since = min(since, (date.today() - timedelta(days=7)).isoformat())   # re-read the last week for status changes
        try:
            found = fn(since, find)
            new = store.merge(data, found)
            mine = sum(1 for i in data["items"] if i.get("source") == found[0]["source"]) if found else 0
            store.record_source(data, cursor, label, True, count=mine)
            st["cursors"][cursor] = date.today().isoformat()
            print("%s: %d in scope, %d new" % (label, len(found), len(new)), file=sys.stderr)
        except Exception as e:  # noqa: BLE001  one source failing must not stop the others
            store.record_source(data, cursor, label, False, error=e)
            print("%s FAILED: %s" % (label, e), file=sys.stderr)
            failed.append(key)
        store.save(data, args.out)
        store.write_state(st)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
