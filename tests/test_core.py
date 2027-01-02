"""Tests for the shared pieces: keyword net, levels, storage, search, video links, talk parsing, matching.

    pip install pytest
    python -m pytest -q
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import topics  # noqa: E402
import video  # noqa: E402


# ---------- keyword net and topics ----------
@pytest.mark.parametrize("text,expected", [
    ("Briefing on artificial intelligence policy", True),
    ("Approve contract with Tyler Technologies for ERP replacement", True),
    ("Consent agenda: approve minutes", False),
    ("Resolution approving data center rezoning", True),
    ("Update on new website and online permit portal", True),          # two weak terms
    ("Fiber optic cable and broadband franchise", True),
    ("Approve AIRPORT paving contract", False),                           # "AI" inside a word is not AI
    ("Annual audit report", False),
])
def test_keyword_net(text, expected):
    assert topics.is_relevant(text) is expected


def test_topics_tagged_and_grouped():
    t = topics.tag_topics("Police department pilot of facial recognition and license plate readers")
    assert "Government use of AI" in t and "Policing and surveillance" in t
    assert t.index("Government use of AI") < t.index("Policing and surveillance")      # technology topics first
    assert set(topics.TOPICS) == set(topics.TECH) | set(topics.AREAS)


def test_old_topic_names_migrate():
    assert topics.migrate_topics(["Energy, land use and data centers", "Nonsense"]) == ["Data centers, energy and land use"]


@pytest.mark.parametrize("item,level", [
    ({"type": "Ordinance", "title": "An ordinance on artificial intelligence procurement"}, 5),
    ({"type": "Hearing or briefing", "agenda_ai": [{"title": "Adopt AI acceptable use policy"}]}, 5),
    ({"type": "Hearing or briefing", "agenda_ai": [{"title": "Briefing on artificial intelligence"}]}, 4),
    ({"type": "Hearing or briefing", "agenda_ai": [{"title": "Website and online services update"}]}, 3),
    ({"type": "Hearing or briefing", "moments": [{"text": "AI"}]}, 2),
    ({"type": "Hearing or briefing", "moments": [{"text": "AI"}] * 3}, 3),
])
def test_level_guess(item, level):
    assert topics.guess_level(item) == level


def test_claude_level_wins():
    assert topics.level_of({"ai": {"level": 1}, "type": "Ordinance", "title": "artificial intelligence"}) == 1


# ---------- video links ----------
def test_video_links():
    assert video.video_at("https://www.youtube.com/watch?v=abc", 75) == "https://www.youtube.com/watch?v=abc&t=75s"
    assert "entrytime=90" in video.video_at("https://x.granicus.com/MediaPlayer.php?view_id=2&clip_id=5", 90)
    assert video.video_at("https://vimeo.com/123", 10) == "https://vimeo.com/123#t=10s"
    assert video.video_at("https://example.org/meeting.mp4", 12.7) == "https://example.org/meeting.mp4#t=12"
    assert video.video_at(None, 5) is None


# ---------- talk analysis ----------
def test_talk_windows_and_quote_check():
    import talk
    utt = [{"start_time_ms": t * 1000, "speaker_name": "Chair", "speaker_role": None, "text": "line %d" % t} for t in range(0, 600, 30)]
    text = talk.windows(utt, [{"start": 300, "end": 300}])
    assert "[0:04:00]" in text and "[0:08:00]" in text and "[0:01:00]" not in text
    src = "[0:05:00] (Council Member Diaz) How do we know the vendor is not training on our data?"
    remarks = [
        {"speaker": "Diaz", "role": "elected official", "kind": "question", "stance": "neutral", "topic": "Privacy",
         "gist": "Is the vendor training on our data?", "quote": "How do we know the vendor is not training on our data", "at": "0:05:00"},
        {"speaker": "", "role": "unknown", "kind": "claim", "stance": "neutral", "topic": "Privacy",
         "gist": "x", "quote": "words that are not in the transcript", "at": "0:05:00"},
    ]
    out = talk.clean(remarks, src, "https://www.youtube.com/watch?v=z")
    assert len(out) == 1
    assert out[0]["start"] == 300 and out[0]["link"].endswith("t=300s")


# ---------- storage and search ----------
@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.sqlite"))
    monkeypatch.chdir(tmp_path)
    return db


def test_store_roundtrip_and_search(tmpdb):
    import store
    data = {"items": [
        {"id": "a", "place": "va-hampton-city", "jurisdiction": "Hampton, VA", "type": "Solicitation", "date": "2099-01-05",
         "title": "Asset management software as a service", "summary": "Cloud SaaS for the public works department",
         "topics": ["Technology procurement"]},
        {"id": "b", "place": "pg", "jurisdiction": "Prince George's County, MD", "type": "Hearing or briefing", "date": "2020-01-01",
         "title": "Council meeting", "moments": [{"start": 10, "at": "0:00:10", "text": "our data governance plan"}],
         "topics": ["Energy, land use and data centers"]},
    ], "sources": {"x": {"label": "X"}}, "places": [], "people": []}
    store.save(store.upgrade(store._defaults(data)), "tracker.json")
    back = store.load("tracker.json")
    assert {i["id"] for i in back["items"]} == {"a", "b"}
    b = next(i for i in back["items"] if i["id"] == "b")
    assert b["state"] == "MD"
    con = tmpdb.connect()
    assert [i["id"] for i, _ in tmpdb.search(con, '"data governance"')] == ["b"]
    assert [i["id"] for i, _ in tmpdb.search(con, "softw")] == ["a"]                 # prefix match on the last word
    assert [i["id"] for i, _ in tmpdb.search(con, "software", upcoming=True)] == ["a"]
    assert tmpdb.search(con, "software", state="MD") == []
    exported = json.load(open("tracker.json"))                                     # the export is valid JSON
    assert len(exported["items"]) == 2 and "coverage" in exported
    # removing an item from the set deletes it everywhere
    back["items"] = [i for i in back["items"] if i["id"] == "a"]
    store.save(back, "tracker.json")
    assert tmpdb.search(con, '"data governance"') == []


def test_merge_keeps_human_and_claude_fields():
    import store
    data = {"items": [{"id": "x", "title": "old", "ai": {"level": 4}, "remarks": [{"text": "q"}], "first_seen": "2026-01-01"}]}
    store.merge(data, [{"id": "x", "title": "new"}])
    x = data["items"][0]
    assert x["title"] == "new" and x["ai"] == {"level": 4} and x["remarks"] == [{"text": "q"}] and x["first_seen"] == "2026-01-01"


def test_coverage_counts_meeting_sources_only():
    import store
    govs = [{"id": "a", "state": "VA", "kind": "county", "sources": [{"platform": "Legistar", "meetings": True}]},
            {"id": "b", "state": "VA", "kind": "county", "sources": [{"platform": "Virginia eVA", "meetings": False}]},
            {"id": "c", "state": "VA", "kind": "municipality"}]
    c = store.coverage(govs)["VA"]
    assert (c["total"], c["reached"]) == (3, 1)
    assert c["by_kind"]["county"] == {"total": 2, "reached": 1}


# ---------- government name matching ----------
@pytest.mark.skipif(not os.path.exists(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "governments", "VA.csv")),
                    reason="government lists not built")
@pytest.mark.parametrize("state,name,gid", [
    ("VA", "City of Virginia Beach", "va-virginia-beach-city"),
    ("VA", "Henrico County Government", "va-henrico-county"),
    ("VA", "Town of Leesburg", "va-leesburg-city"),
    ("VA", "Fairfax County Public Schools", "va-fairfax-county-public-schools"),
    ("VA", "Arlington Co. Govt", "va-arlington-county"),
    ("MD", "Baltimore Co. BOE", "md-baltimore-county-public-schools"),
    ("MD", "Baltimore City Public Schools", "md-baltimore-city-public-schools"),
    ("MD", "Prince George's County", "pg"),
])
def test_matcher(state, name, gid):
    import governments
    assert governments.matcher(["MD", "VA"])(state, name) == gid
