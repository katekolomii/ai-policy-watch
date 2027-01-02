"""
The master list of governments the tracker aims to reach, with profile facts.

Built from public files, all free and keyless:
  * Census Government Units List (Census of Governments, 2026 snapshot): every
    county, municipality, township and special district, with a stable ID
    (PID6), FIPS codes and a self-reported website.
  * NCES Common Core of Data, 2025-26 school district directory, plus the NCES
    F-33 school finance file, which links each district to its Census ID and
    gives its budget. In Maryland and Virginia school systems are not separate
    governments in the Census list, so their boards come from NCES.
  * Census population estimates, Vintage 2025 (counties, places, townships).
  * Census of Governments 2022 finance file: total spending per government.
  * data/reference/regional_bodies.csv: regional councils and transit
    authorities, checked by hand (Maryland and Virginia so far). For other
    states, Census special districts for public transit stand in.
  * data/reference/government_facts.csv: facts we add by hand, such as an AI
    policy link or the name of a technology leader, each with its source.

    python governments.py build --states MD VA     # writes data/governments/MD.csv and VA.csv
    python governments.py summary                  # data/governments/national_summary.csv

Building downloads about 150 MB into data/cache/ (ignored by git) the first
time. The per-state CSVs are committed; the daily run only reads them.

Each government's id matches the place keys the sources use (places.py), so
records, coverage and profiles line up.
"""

import argparse
import csv
import io
import os
import re
import sys
import zipfile
from collections import Counter, defaultdict

from places import local_key

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "data", "governments")
REF_DIR = os.path.join(HERE, "data", "reference")
CACHE = os.path.join(HERE, "data", "cache")

URLS = {
    "gus": "https://www2.census.gov/programs-surveys/gus/datasets/2026/gov_units_2026.zip",
    "ccd": "https://nces.ed.gov/ccd/Data/zip/ccd_lea_029_2526_w_1a_072926.zip",
    "f33": "https://nces.ed.gov/ccd/Data/txt/sdf24_1a.txt",
    "places_pop": "https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/cities/totals/sub-est2025.csv",
    "county_pop": "https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/counties/totals/co-est2025-alldata.csv",
    "finance": "https://www2.census.gov/programs-surveys/gov-finances/tables/2022/2022_Individual_Unit_File.zip",
    "dotgov": "https://raw.githubusercontent.com/cisagov/dotgov-data/main/current-full.csv",
}
POP_YEAR, FIN_YEAR = 2025, 2022
COLUMNS = ["id", "state", "name", "kind", "county", "census_id", "nces_id", "parent_id", "population", "population_year",
           "expenditure", "finance_year", "website", "dotgov"]


# ---------- downloads ----------
def fetch(name):
    import requests
    os.makedirs(CACHE, exist_ok=True)
    url = URLS[name]
    path = os.path.join(CACHE, os.path.basename(url))
    if not os.path.exists(path):
        print("downloading %s" % url, file=sys.stderr)
        with requests.get(url, stream=True, timeout=300, headers={"User-Agent": "ai-policy-watch research tracker"}) as r:
            r.raise_for_status()
            with open(path + ".part", "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        os.replace(path + ".part", path)
    return path


def read_gus():
    """Rows from every tab of the Census Government Units List."""
    from openpyxl import load_workbook                # only needed to build
    with zipfile.ZipFile(fetch("gus")) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".xlsx"))
        wb = load_workbook(io.BytesIO(z.read(name)), read_only=True)
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        head = [str(h or "").strip() for h in next(rows)]
        for r in rows:
            d = {h: ("" if v is None else str(v).strip()) for h, v in zip(head, r)}
            d["_SHEET"] = ws.title
            yield d


def read_csv(path, encoding="utf-8", delimiter=","):
    with open(path, encoding=encoding, newline="") as f:
        yield from csv.DictReader(f, delimiter=delimiter)


def population():
    out = {}
    for r in read_csv(fetch("county_pop"), "latin-1"):
        if r["SUMLEV"] == "050":
            out[("c", r["STATE"], r["COUNTY"])] = int(r["POPESTIMATE%d" % POP_YEAR])
    for r in read_csv(fetch("places_pop"), "latin-1"):
        if r["SUMLEV"] == "162":
            out[("p", r["STATE"], r["PLACE"])] = int(r["POPESTIMATE%d" % POP_YEAR])
        elif r["SUMLEV"] == "061":
            out[("m", r["STATE"], r["COUNTY"], r["COUSUB"])] = int(r["POPESTIMATE%d" % POP_YEAR])
    return out


# Census finance item codes, summed into total spending (amounts are in $ thousands):
# current operations, capital outlay, assistance, interest, intergovernmental, insurance-trust benefits.
EXP_Y = {"Y05", "Y06", "Y14", "Y53"}


def finance(states_fips):
    """PID6 -> total expenditure in dollars, from the 2022 Individual Unit File."""
    tot = defaultdict(int)
    with zipfile.ZipFile(fetch("finance")) as z:
        dat = next(n for n in z.namelist() if re.search(r"FinEstDAT.*\.txt$", n))
        with z.open(dat) as f:
            for raw in io.TextIOWrapper(f, encoding="latin-1"):
                rid, code, amt = raw[0:12], raw[12:15], raw[15:27]
                if rid[0:2] not in states_fips:
                    continue
                if code[0] in "EFGJILMNQS" or code in EXP_Y:
                    tot[rid[6:12]] += int(amt) * 1000
    return tot


def dotgov():
    """(state, normalized organization name) -> domain."""
    out = {}
    for r in read_csv(fetch("dotgov")):
        if r.get("Domain type", "").startswith(("City", "County")):
            out.setdefault((r.get("State"), simple(r.get("Organization name"))), r["Domain name"].lower())
    return out


# ---------- names ----------
def keep(name):
    """Like simple(), but keeps "county" and "city": Baltimore County and Baltimore City schools differ."""
    n = re.sub(r"public schools?|school (board|division|system)|schools?|\bpublic\b|\bthe\b|\bof\b", " ", (name or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def simple(name):
    n = (name or "").lower().replace("&", "and")
    n = re.sub(r"\b(the|of|county|city|town|village|borough|township|government|commissioners|board)\b", " ", n)
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def nice(name):
    """'COUNTY OF ST. MARY'S' -> "St. Mary's"."""
    words = re.sub(r"^(COUNTY|CITY|TOWN|VILLAGE|BOROUGH|TOWNSHIP) OF\s+", "", name.strip(), flags=re.I).lower().split()
    keep_low = {"of", "and", "the", "de", "la", "du"}
    out = []
    for n, w in enumerate(words):
        if n and w in keep_low:
            out.append(w)
        else:
            out.append(re.sub(r"(^|[-./(])([a-z])", lambda m: m.group(1) + m.group(2).upper(), w))
    name = " ".join(out)
    return NAME_FIX.get(name, name)


# Census drops apostrophes from some names
NAME_FIX = {"Prince Georges": "Prince George's", "Queen Annes": "Queen Anne's", "St. Marys": "St. Mary's",
            "St Marys": "St. Mary's", "Prince Georges County Public Schools": "Prince George's County Public Schools"}


def gp_kind(row):
    t = row.get("UNIT_TYPE", "")
    if t.startswith("1"):
        return "county"
    if t.startswith("3"):
        return "township"
    return "municipality"


def gov_key(state, name, kind):
    level = "County" if kind == "county" else "City"
    return local_key(state, name, level)


# ---------- building ----------
def build(states):
    states = [s.upper() for s in states]
    gus = [r for r in read_gus() if r.get("STATE") in states and r.get("ACTIVE", r.get("IS_ACTIVE", "Y")) in ("Y", "y", "Yes", "1", "")]
    fips = {r["FIPS_STATE"] for r in gus if r.get("FIPS_STATE")}
    pops, spend, domains = population(), finance(fips), dotgov()
    regional = list(read_csv(os.path.join(REF_DIR, "regional_bodies.csv")))
    by_state = defaultdict(list)
    county_names = {}

    for r in gus:
        if r["_SHEET"].startswith("General"):
            st, kind = r["STATE"], gp_kind(r)
            name = nice(r["UNIT_NAME"])
            if kind == "county":
                county_names[(r["FIPS_STATE"], r["FIPS_COUNTY"])] = name + " County"
                pop = pops.get(("c", r["FIPS_STATE"], r["FIPS_COUNTY"]))
            elif kind == "township":
                pop = pops.get(("m", r["FIPS_STATE"], r["FIPS_COUNTY"], r["FIPS_PLACE"]))
            else:
                pop = pops.get(("p", r["FIPS_STATE"], r["FIPS_PLACE"]))
            by_state[st].append({
                "id": gov_key(st, name, kind), "state": st, "name": name + (" County" if kind == "county" else ""),
                "kind": kind, "county": nice(r.get("COUNTY_AREA_NAME", "")), "census_id": r["CENSUS_ID_PID6"],
                "population": pop or (r.get("POPULATION") or "").replace(",", ""), "population_year": POP_YEAR if pop else "",
                "expenditure": spend.get(r["CENSUS_ID_PID6"], ""), "finance_year": FIN_YEAR if r["CENSUS_ID_PID6"] in spend else "",
                "website": normal_url(r.get("WEB_ADDRESS")),
                "dotgov": domains.get((st, simple(r["UNIT_NAME"])), ""),
            })
        elif r["_SHEET"].startswith("School"):              # independent school districts
            st = r["STATE"]
            by_state[st].append(school_row(st, nice(r["UNIT_NAME"]), r["CENSUS_ID_PID6"], "", r.get("COUNTY_AREA_NAME", ""),
                                           spend.get(r["CENSUS_ID_PID6"], ""), r.get("WEB_ADDRESS")))
        elif r["_SHEET"].startswith("Special") and "TRANSIT" in r.get("FUNCTION_NAME", "").upper():
            st = r["STATE"]
            if not any(st in x["states"].split(";") for x in regional):     # hand-checked list wins where it exists
                by_state[st].append({"id": "%s-%s" % (st.lower(), slug(nice(r["UNIT_NAME"]))), "state": st,
                                     "name": nice(r["UNIT_NAME"]), "kind": "transit authority",
                                     "county": nice(r.get("COUNTY_AREA_NAME", "")), "census_id": r["CENSUS_ID_PID6"],
                                     "expenditure": spend.get(r["CENSUS_ID_PID6"], ""),
                                     "finance_year": FIN_YEAR if r["CENSUS_ID_PID6"] in spend else "",
                                     "website": normal_url(r.get("WEB_ADDRESS"))})

    # school boards for dependent systems (and any district the Census list missed), from NCES
    have_census = {g["census_id"] for gs in by_state.values() for g in gs}
    f33 = {r["LEAID"]: r for r in read_csv(fetch("f33"), "latin-1", "\t")}
    with zipfile.ZipFile(fetch("ccd")) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        ccd = list(csv.DictReader(io.TextIOWrapper(z.open(name), encoding="latin-1")))
    for r in ccd:
        st = r["ST"]
        if st not in states or not r["LEA_TYPE"].startswith(("1", "2")) or r["SY_STATUS"][:1] not in "13458":
            continue
        fin = f33.get(r["LEAID"], {})
        pid = fin.get("PID6") if fin.get("PID6", "N") not in ("N", "") else ""
        if pid and pid in have_census:
            continue
        exp = fin.get("TOTALEXP", "")
        exp = int(exp) if exp.lstrip("-").isdigit() and int(exp) > 0 else ""
        county = county_names.get((fin.get("CONUM", "")[:2], fin.get("CONUM", "")[2:]), "")
        by_state[st].append(school_row(st, r["LEA_NAME"], pid, r["LEAID"], county, exp, r.get("WEBSITE"), fin_year=2024))

    for x in regional:
        for st in x["states"].split(";"):
            if st in states:
                by_state[st].append({"id": x["id"], "state": st, "name": x["name"], "kind": x["kind"],
                                     "website": x["website"], "parent_id": ""})

    os.makedirs(OUT_DIR, exist_ok=True)
    for st in states:
        rows = dedupe(by_state[st])
        rows.sort(key=lambda g: (KIND_ORDER.index(g["kind"]) if g["kind"] in KIND_ORDER else 9, g["name"]))
        with open(os.path.join(OUT_DIR, "%s.csv" % st), "w", newline="") as f:
            w = csv.DictWriter(f, COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        print("%s: %d governments %s" % (st, len(rows), dict(Counter(g["kind"] for g in rows))), file=sys.stderr)


KIND_ORDER = ["county", "municipality", "township", "school district", "regional council", "transit authority", "other authority"]


def school_row(st, name, pid, leaid, county, exp, web, fin_year=FIN_YEAR):
    name = name if name.isupper() is False else nice(name)
    return {"id": "%s-%s" % (st.lower(), slug(name)), "state": st, "name": name, "kind": "school district",
            "county": county, "census_id": pid, "nces_id": leaid, "expenditure": exp,
            "finance_year": fin_year if exp else "", "website": normal_url(web)}


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "").replace("’", "")).strip("-")


def normal_url(u):
    u = (u or "").strip()
    if not u or u.lower() in ("none", "n/a"):
        return ""
    return u if u.startswith("http") else "https://" + u.lstrip("/")


def dedupe(rows):
    seen, out = set(), []
    for g in rows:
        if g["id"] in seen:
            g["id"] = "%s-%s" % (g["id"], g.get("census_id") or g.get("nces_id") or len(out))
        seen.add(g["id"])
        out.append(g)
    return out


def summary():
    """Counts by state and kind for every state, for planning the expansion."""
    counts = defaultdict(Counter)
    for r in read_gus():
        st = r.get("STATE")
        if not st:
            continue
        sheet = r["_SHEET"]
        kind = gp_kind(r) if sheet.startswith("General") else "school district (independent)" if sheet.startswith("School") \
            else "school system (dependent)" if sheet.startswith("DEP") else "special district" if sheet.startswith("Special") else None
        if kind:
            counts[st][kind] += 1
            if sheet.startswith("Special") and "TRANSIT" in r.get("FUNCTION_NAME", "").upper():
                counts[st]["transit district"] += 1
    kinds = ["county", "municipality", "township", "school district (independent)", "school system (dependent)",
             "special district", "transit district"]
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "national_summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["state"] + kinds + ["general purpose total"])
        for st in sorted(counts):
            c = counts[st]
            w.writerow([st] + [c[k] for k in kinds] + [c["county"] + c["municipality"] + c["township"]])
    print("wrote national_summary.csv for %d states" % len(counts), file=sys.stderr)


# ---------- reading, for the export ----------
def load(states=None):
    """Every committed state list, with hand-entered facts attached."""
    out = []
    if not os.path.isdir(OUT_DIR):
        return out
    for fn in sorted(os.listdir(OUT_DIR)):
        if not re.fullmatch(r"[A-Z]{2}\.csv", fn) or (states and fn[:2] not in states):
            continue
        for r in read_csv(os.path.join(OUT_DIR, fn)):
            g = {k: v for k, v in r.items() if v not in ("", None)}
            for k in ("population", "expenditure", "population_year", "finance_year"):
                if k in g:
                    g[k] = int(float(g[k]))
            if g.get("population"):
                g["population_source"] = "Census estimate, %s" % g.get("population_year", POP_YEAR)
            if g.get("expenditure"):
                g["expenditure_source"] = "Total spending, Census of Governments %s" % g.get("finance_year", FIN_YEAR)
            out.append(g)
    facts = os.path.join(REF_DIR, "government_facts.csv")
    if os.path.exists(facts):
        by_id = {g["id"]: g for g in out}
        for r in read_csv(facts):
            g = by_id.get(r["id"])
            if not g:
                continue
            if r["fact"] == "leader":
                g.setdefault("leaders", []).append({"name": r["value"], "title": r.get("detail"), "source_url": r.get("source_url"),
                                                     "checked": r.get("checked")})
            elif r["fact"] == "ai_policy":
                g["ai_policy"] = {"status": "adopted", "title": r["value"], "url": r.get("source_url"),
                                  "date": r.get("detail") or None, "note": "Entered by hand"}
    return out


def attach(data):
    """The governments list for the export: the master list, the sources that
    reach each government, and its AI policy if a record shows one."""
    govs = load()
    if not govs:
        return []
    by_id = {g["id"]: g for g in govs}
    import platforms
    for gid, src in platforms.reach(data):
        g = by_id.get(gid)
        if g is not None:
            g.setdefault("sources", [])
            if not any(s["platform"] == src["platform"] for s in g["sources"]):
                g["sources"].append(src)
    for it in data.get("items", []):
        g = by_id.get(it.get("place"))
        if g is None or g.get("ai_policy"):
            continue
        if re.search(r"policy|executive order|resolution|ordinance", it.get("type") or "", re.I) \
                and re.search(r"\b(AI|A\.I\.|artificial intelligence|generative)\b", it.get("title") or "") \
                and re.search(r"adopt|enact|in effect|approved|passed|signed", it.get("status") or "", re.I):
            g["ai_policy"] = {"status": "adopted", "item_id": it["id"], "title": it.get("title"), "date": it.get("date")}
    return govs


def matcher(states=None):
    """A function (state, name) -> government id, for sources that name a
    government in their own words ("Henrico County Government", "City of
    Hampton", "Fairfax County Public Schools")."""
    idx = defaultdict(dict)
    for g in load(states):
        kind = g["kind"]
        group = "school" if kind == "school district" else kind if kind in ("county", "municipality") else "other"
        idx[g["state"]].setdefault((group, simple(g["name"].replace("Public Schools", ""))), g["id"])
        if group == "school":
            idx[g["state"]].setdefault(("school+", keep(g["name"])), g["id"])
        idx[g["state"]].setdefault(("any", simple(g["name"])), g["id"])
        idx[g["state"]].setdefault(("other", simple(re.sub(r"\(.*?\)", " ", g["name"]))), g["id"])

    def find(state, name):
        n = (name or "").lower().replace("pdc", "planning district commission")
        n = re.sub(r"\|.*$", "", n)                                      # "Bedford County Public Schools | 540..."
        n = re.sub(r"^county of (.+?)(,|$)", r"\1 county\2", n)
        n = re.sub(r",?\s*\b(maryland|virginia|md|va)\b\s*(-.*)?$", "", n.strip())
        n = re.sub(r"\b(board of supervisors|county council|city council|local government|school district|"
                   r"burgess (and|&) commissioners of)\b", lambda m: " schools " if "school" in m.group(0) else
                   " county " if m.group(0) in ("board of supervisors", "county council") else " ", n)
        n = re.sub(r"\bboe\b|board of education", " school ", n)
        base = simple(re.sub(r"public school (system|division)|public schools?|school (board|division|system)|schools?|public|govt\.?|government|\bco\.?(?=\s|$)", " ", n))
        tries = []
        if re.search(r"school", n):
            tries += [("school+", keep(re.sub(r"\bco\b\.?", "county", n))), ("school", base)]
        if re.search(r"\bcounty\b|\bco\b\.?", n):
            tries.append(("county", base))
        if re.search(r"\b(city|town|village)\b", n):
            tries.append(("municipality", base))
        tries += [("county", base), ("municipality", base), ("other", simple(re.sub(r"\(.*?\)", " ", n))), ("any", simple(name))]
        for t in tries:
            gid = idx[state].get(t)
            if gid:
                return gid
        return None
    return find


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--states", nargs="+", default=["MD", "VA"])
    sub.add_parser("summary")
    args = ap.parse_args()
    if args.cmd == "build":
        build(args.states)
    else:
        summary()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
