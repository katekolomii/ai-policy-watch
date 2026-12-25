"""
Claude check for every new record: is it in scope (AI, data, digital service
delivery), how much does it matter (the five levels in topics.py), and which
topics apply.

Patterns adapted from Tal Roded's NYC pipeline (TalR24/nycur-data-website):
  * structured output with a JSON schema, so every answer has the same fields
  * fixed instructions in a cached block first, per-item text last (prompt caching)
  * one function builds the request params, reused for sync calls and batches
  * a quote check: the model must quote the AI-relevant passage, and the quote
    has to appear in the source text or the item is sent to review
  * a canary call before a paid run, so a bad schema or key costs one request

The keyword net in topics.py stays as a cheap, high-recall first pass. This
step decides which of those candidates are really in scope, sets the level,
and assigns topics. Records it calls off topic are dropped unless they need
review.

Run:
    pip install anthropic
    export ANTHROPIC_API_KEY=...
    python classify.py --canary              # one test call
    python classify.py                       # classify tracker.json in place
"""

import argparse
import json
import re
import sys
import time

import anthropic

import store
import topics

MODEL = "claude-haiku-5-5"   # cheap and fast; switch to claude-sonnet-5-5 if the gold set says so
TEXT_CAP = 12000

TOPIC_LIST = list(topics.TOPICS) + ["Other"]

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["in_scope", "involves_ai", "level", "topics", "one_line", "quote", "engagement"],
    "properties": {
        "in_scope": {"type": "boolean"},
        "involves_ai": {"type": "boolean"},
        "level": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        "topics": {"type": "array", "items": {"type": "string", "enum": TOPIC_LIST}},
        "one_line": {"type": "string"},
        "quote": {"type": "string"},
        "engagement": {"type": "string", "enum": ["public_hearing", "comment_period", "briefing", "none"]},
    },
}

FIXED = """You review state and local government records (bills, agenda items, meeting transcripts, solicitations)
for a university team that gives governments just-in-time help with artificial intelligence, data, and digital
service delivery, and that studies how governments handle those subjects.

In scope: artificial intelligence and automated decision systems (including facial recognition, biometric and
automated surveillance analytics, generative AI, chatbots, deepfakes); data governance, data sharing, open data
and privacy; digital service delivery (online services, websites, 311 and CRM systems, permitting and benefits
systems, service design); buying technology (software, ERP, SaaS, IT contracts); cybersecurity; digital
accessibility; broadband and digital equity; and data centers, including their energy and land use. Out of scope:
routine equipment purchases with no technology decision in them, plain CCTV or speed cameras with no analytics,
and procedural items that only name a technology office.

Fields:
- in_scope: true if the record itself deals with an in-scope subject.
- involves_ai: true if artificial intelligence or automated decisions are part of it.
- level: how much the record matters for our subjects.
    5 = Decision point: the body is set to vote on, adopt, fund, buy or create something in scope (a bill,
        ordinance, policy, contract, budget line, task force).
    4 = Focused discussion: an agenda item, briefing, presentation or debate mainly about an in-scope subject.
    3 = Part of a broader item: discussed for a while inside a wider item.
    2 = Passing mention: named in passing.
    1 = Off topic: the keywords matched but the record is not about our subjects.
- topics: every topic that applies, from the allowed list. The first ten are technology topics; the rest are
  policy areas where they show up. Use "Other" only if none fit.
- one_line: one plain sentence, under 30 words, saying what the record does. No dashes.
- quote: the shortest verbatim passage (5 to 40 words) from the record that shows the in-scope connection. Copy
  it exactly. Empty string if in_scope is false.
- engagement: "public_hearing" if the record schedules or is a public hearing, "comment_period" if it invites
  written comment, "briefing" if it is a briefing or work session open to the public, otherwise "none".

The record follows."""


def cached_content(fixed, variable, ttl=None):
    cc = {"type": "ephemeral"}
    if ttl:
        cc["ttl"] = ttl
    return [{"type": "text", "text": fixed, "cache_control": cc},
            {"type": "text", "text": variable}]


def record_text(item):
    parts = [
        "Jurisdiction: %s" % (item.get("jurisdiction") or "unknown"),
        "Record type: %s" % item.get("type"),
        "Number: %s" % (item.get("number") or "none"),
        "Body: %s" % (item.get("body") or "unknown"),
        "Title: %s" % (item.get("title") or ""),
        "Text: %s" % (item.get("full_text") or item.get("summary") or ""),
    ]
    return "\n".join(parts)[:TEXT_CAP]


def params_for(item, ttl=None):
    return {
        "model": MODEL,
        "max_tokens": 800,
        "messages": [{"role": "user", "content": cached_content(FIXED, record_text(item), ttl)}],
        "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
    }


def norm(t):
    return re.sub(r"\s+", " ", t or "").strip().lower()


def finish(item, msg):
    text = next((b.text for b in msg.content if b.type == "text"), "")
    out = json.loads(text)
    out["about_ai"] = out["in_scope"]           # older dashboards read this name
    review = []
    if out["in_scope"] and norm(out["quote"]) not in norm(record_text(item)):
        review.append("quote not found in source text")
    if out["in_scope"] and out["level"] == 2 and item.get("upcoming"):
        review.append("upcoming meeting with only a passing mention")
    item["ai"] = out
    item["needs_review"] = review
    if out["in_scope"] and out["topics"]:
        item["topics"] = [t for t in out["topics"] if t != "Other"] or item.get("topics", [])
    if out["one_line"]:
        item["one_line"] = out["one_line"]
    if out["engagement"] != "none":
        item["engage"] = True
    return item


class Throttled(Exception):
    """The API kept refusing with 429 after every retry."""


def classify(client, item):
    for attempt in range(3):
        try:
            msg = client.messages.create(**params_for(item))
            return finish(item, msg), msg
        except anthropic.RateLimitError as e:
            if attempt == 2:
                raise Throttled() from e
            wait = int((e.response.headers.get("retry-after") or 0)) if e.response is not None else 0
            time.sleep(max(wait, 30 * (attempt + 1)))
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise                                    # a bad key fails every record: stop the run, flag nothing
        except (json.JSONDecodeError, KeyError) as e:
            if attempt == 2:
                item["needs_review"] = ["classification failed: %s" % e]
                return item, None
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                item["needs_review"] = ["classification failed: %s" % e]
                return item, None
            time.sleep(2 ** attempt)
    return item, None


def canary(client):
    sample = {"type": "Resolution", "number": "CR-0-2026", "body": "County Council",
              "title": "Establishing an Artificial Intelligence Task Force",
              "summary": "A RESOLUTION establishing an Artificial Intelligence Task Force to study the use of "
                         "artificial intelligence in county services and workforce development."}
    item, msg = classify(client, sample)
    print(json.dumps(item.get("ai"), indent=2))
    ok = bool(item.get("ai", {}).get("in_scope")) and item["ai"].get("level", 0) >= 4
    print("canary ok" if ok else "CANARY FAILED")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=store.OUT, help="where to export the dashboard file")
    ap.add_argument("--canary", action="store_true")
    ap.add_argument("--all", action="store_true", help="reclassify items that already have a result")
    args = ap.parse_args()

    store.load_env()                            # ANTHROPIC_API_KEY may be in .env
    client = anthropic.Anthropic()
    if args.canary:
        return canary(client)

    data = store.load(args.out)

    items = data["items"]
    kept, dropped, calls, cache_reads, done = [], 0, 0, 0, 0
    todo = sum(1 for i in items if not i.get("ai") and not i.get("source", "").endswith("(manual entry)"))

    def save(upto):
        """Write what is checked so far; records not reached yet stay as they were."""
        data["items"] = kept + items[upto:]
        store.save(data, args.out)

    stopped = False
    for n, item in enumerate(items):
        if item.get("source", "").endswith("(manual entry)") or (item.get("ai") and not args.all):
            kept.append(item)
            continue
        try:
            item, msg = classify(client, item)
        except (Throttled, anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            why = "is rate limited" if isinstance(e, Throttled) else "was rejected (%s)" % type(e).__name__
            print("Stopped: the API key %s. %d of %d checked and saved; run again to continue."
                  % (why, done, todo), file=sys.stderr)
            save(n)
            stopped = True
            break
        done += 1
        if msg is not None:
            calls += 1
            cache_reads += getattr(msg.usage, "cache_read_input_tokens", 0) or 0
        ai = item.get("ai")
        if ai and not ai["in_scope"] and not item.get("needs_review"):
            dropped += 1
        else:
            kept.append(item)
        if done % 25 == 0:
            save(n + 1)
            print("  %d of %d checked, %d dropped as off topic" % (done, todo, dropped), file=sys.stderr)

    if not stopped:
        save(len(items))
    print("%d calls, %d cache-read tokens, %d dropped as off topic, %d kept, %d need review"
          % (calls, cache_reads, dropped, len(data["items"]), sum(1 for i in data["items"] if i.get("needs_review"))),
          file=sys.stderr)
    if calls > 1 and cache_reads == 0:
        print("note: no cache reads. The fixed prompt may be below the minimum cacheable length.", file=sys.stderr)
    return 2 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
