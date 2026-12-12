"""
Which sources reach which government.

Coverage counts a government as reached when at least one source reads its
meetings or legislation:
  * a Legistar place in places.py,
  * Montgomery County's own system,
  * Hamlet transcripts (the places Hamlet reported on its last run),
  * an agenda portal listed in data/reference/agenda_portals.csv (agendas.py
    reads these for upcoming meetings).
Procurement sources are listed on a government's profile but do not count
toward coverage, since they say nothing about its meetings.
"""

import csv
import os
from collections import defaultdict

from places import PLACES

HERE = os.path.dirname(os.path.abspath(__file__))
PORTALS = os.path.join(HERE, "data", "reference", "agenda_portals.csv")
PLATFORM_NAMES = {"legistar": "Legistar", "granicus": "Granicus", "primegov": "PrimeGov", "civicclerk": "CivicClerk",
                  "escribe": "eScribe", "agendacenter": "CivicPlus AgendaCenter", "boarddocs": "BoardDocs"}
PROCUREMENT = {"Virginia eVA", "Bonfire", "USAspending.gov"}


def portals():
    """Rows of the agenda portal registry: id, state, name, platform, tenant, url, enabled, note."""
    if not os.path.exists(PORTALS):
        return []
    with open(PORTALS, newline="") as f:
        return [r for r in csv.DictReader(f) if r.get("id")]


def reach(data):
    """(government id, source) pairs for every source that reaches a government."""
    out = []
    for p in PLACES:
        if not p.get("enabled"):
            continue
        if p["kind"] == "legistar":
            out.append((p["key"], {"platform": "Legistar", "url": "https://%s.legistar.com" % p["client"], "meetings": True,
                                   "upcoming": True, "label": "council records"}))
        elif p["kind"] == "mocolims":
            out.append((p["key"], {"platform": "Montgomery County LIMS", "meetings": True, "label": "council records"}))
    for p in data.get("places") or []:
        if p.get("via") == "hamlet":
            out.append((p["key"], {"platform": "Hamlet transcripts", "meetings": True}))
    for r in portals():
        if r.get("enabled", "yes").lower() in ("yes", "true", "1"):
            out.append((r["id"], {"platform": PLATFORM_NAMES.get(r["platform"], r["platform"]), "url": r.get("url"),
                                  "meetings": True, "upcoming": True, "label": "agenda portal"}))
    seen = defaultdict(set)
    for it in data.get("items") or []:
        src = it.get("source")
        if src in PROCUREMENT and src not in seen[it.get("place")]:
            seen[it.get("place")].add(src)
            out.append((it.get("place"), {"platform": src, "meetings": False, "label": "procurement"}))
    return out
