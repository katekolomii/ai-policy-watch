"""
What people actually say at meetings about our subjects.

For each meeting with a transcript, Claude reads the passages around every
in-scope mention and pulls out "remarks": who spoke (role, and name when the
transcript gives one), what kind of remark it was (a question, a sign of
confusion, a request for help, a concern, support, opposition, a commitment),
the topic, and a short verbatim quote with its timestamp.

That one set of remarks feeds three views on the dashboard (which does the
counting, so the rules for each view live in dashboard.html):
  * What people ask: questions, confusion and requests for help, grouped by
    topic. Evidence of demand for training, and a research corpus of what
    officials do not yet understand.
  * Public comment: what residents say, kept apart from officials, with
    support and opposition over time (data centers and surveillance first).
  * Champions: officials and staff who keep raising our subjects.

Hamlet's terms forbid bulk copies of transcripts, so this keeps only short
quotes (40 words at most) and the facts above. Every quote is checked against
the transcript; one that is not found is dropped.

hamlet_source.py calls analyze() while it has a transcript in hand. To work
through records already saved (using their stored excerpts):
    python talk.py --canary
    python talk.py                 # records with transcript passages not yet read
    python talk.py --limit 50
"""

import argparse
import json
import re
import sys

import store
import topics

MODEL = "claude-haiku-5-5"
WINDOW_BEFORE = 60        # seconds of talk to include before a mention
WINDOW_AFTER = 180        # and after it
TEXT_CAP = 14000
QUOTE_WORDS = 40

ROLES = ["elected official", "staff", "resident", "presenter or vendor", "unknown"]
KINDS = ["question", "confusion", "request for help", "concern", "support", "opposition", "commitment", "claim"]
DEMAND = ("question", "confusion", "request for help")       # what the training view counts

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["remarks"],
    "properties": {
        "remarks": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["speaker", "role", "kind", "stance", "topic", "gist", "quote", "at"],
                "properties": {
                    "speaker": {"type": "string"},
                    "role": {"type": "string", "enum": ROLES},
                    "kind": {"type": "string", "enum": KINDS},
                    "stance": {"type": "string", "enum": ["support", "oppose", "mixed", "neutral"]},
                    "topic": {"type": "string", "enum": list(topics.TOPICS)},
                    "gist": {"type": "string"},
                    "quote": {"type": "string"},
                    "at": {"type": "string"},
                },
            },
        },
    },
}

FIXED = """You read excerpts of local government meeting transcripts for a university team that helps
governments with artificial intelligence, data and digital service delivery, and studies how they handle them.
In scope: AI and automated decisions, data governance and privacy, open data, digital services, technology
purchases, cybersecurity, digital accessibility, broadband and digital equity, and data centers.

List the remarks in these excerpts that deal with an in-scope subject. One remark per speaker turn that
matters; skip procedural talk, roll calls and remarks that only name a technology in passing.

For each remark:
- speaker: the name if the transcript gives it, otherwise "".
- role: "elected official" (council or board member, mayor, chair), "staff" (government employees,
  department heads, the county or city attorney or manager), "resident" (public comment, members of the public),
  "presenter or vendor" (consultants, companies, outside experts), or "unknown".
- kind: "question" (asks for information), "confusion" (shows they do not understand how something works or
  what it means), "request for help" (asks for guidance, training, a model policy or outside expertise),
  "concern" (worries about risk or harm), "support", "opposition", "commitment" (promises an action or a
  follow-up), or "claim" (states a fact or belief about the technology).
- stance: the speaker's position on the matter under discussion.
- topic: the one topic that fits best.
- gist: what they want to know or are saying, in plain words, under 20 words. For a question, phrase it as the
  question itself.
- quote: the shortest verbatim passage, 5 to 40 words, that shows it. Copy it exactly from the excerpt.
- at: the timestamp shown on the line the quote comes from, like 1:02:33.

Return an empty list if nothing qualifies. The excerpts follow, each line as [timestamp] (speaker, role) text."""


def hms(s):
    s = int(s or 0)
    return "%d:%02d:%02d" % (s // 3600, (s % 3600) // 60, s % 60)


def seconds(at):
    try:
        parts = [int(x) for x in at.strip().split(":")]
    except (ValueError, AttributeError):
        return None
    while len(parts) < 3:
        parts.insert(0, 0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def windows(utterances, moments):
    """Utterances within the window around each mention, merged, as text lines."""
    spans = []
    for m in moments:
        a, b = m["start"] - WINDOW_BEFORE, m.get("end", m["start"]) + WINDOW_AFTER
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    lines = []
    for a, b in spans:
        for u in utterances:
            t = (u.get("start_time_ms") or 0) / 1000
            if a <= t <= b and (u.get("text") or "").strip():
                who = ", ".join(x for x in (u.get("speaker_name"), u.get("speaker_role")) if x) or "unknown"
                lines.append("[%s] (%s) %s" % (hms(t), who, u["text"].strip()))
        lines.append("...")
    return "\n".join(lines)[:TEXT_CAP]


def excerpt_text(item):
    """For saved records, which keep only short excerpts."""
    return "\n".join("[%s] (%s) %s" % (m.get("at") or hms(m.get("start")), m.get("speaker") or "unknown", m.get("text") or "")
                     for m in item.get("moments") or [])


def norm(t):
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", (t or "").lower())).strip()


def clean(remarks, source_text, video_url=None):
    """Keep remarks whose quote is really in the source, trimmed to the word cap."""
    from video import video_at
    src = norm(source_text)
    out = []
    for r in remarks:
        q = " ".join((r.get("quote") or "").split()[:QUOTE_WORDS])
        if not q or norm(q) not in src:
            continue
        start = seconds(r.get("at"))
        out.append({"speaker": r.get("speaker") or None, "role": r["role"], "kind": r["kind"], "stance": r["stance"],
                    "topic": r["topic"], "gist": r.get("gist") or "", "text": q, "at": r.get("at"), "start": start,
                    "link": video_at(video_url, start) if video_url else None})
    return out


def client_or_none():
    store.load_env()
    import os
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    import anthropic
    return anthropic.Anthropic()


def ask(client, text):
    msg = client.messages.create(
        model=MODEL, max_tokens=3000,
        messages=[{"role": "user", "content": [{"type": "text", "text": FIXED, "cache_control": {"type": "ephemeral"}},
                                               {"type": "text", "text": text}]}],
        output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
    )
    body = next((b.text for b in msg.content if b.type == "text"), "{}")
    return json.loads(body).get("remarks", [])


def analyze(client, item, utterances=None):
    """Remarks for one meeting record. With utterances (the full transcript, in
    memory only), reads the windows around each mention; otherwise reads the
    stored excerpts. Returns None when there is no client."""
    if client is None:
        return None
    text = windows(utterances, item.get("moments") or []) if utterances else excerpt_text(item)
    if not text.strip():
        return []
    return clean(ask(client, text), text, item.get("video_url"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--canary", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--out", default=store.OUT)
    args = ap.parse_args()
    client = client_or_none()
    if client is None:
        print("No ANTHROPIC_API_KEY: skipping the talk analysis.", file=sys.stderr)
        return 0
    if args.canary:
        sample = {"moments": [{"start": 60, "at": "0:01:00", "speaker": "Council Member Diaz",
                               "text": "How do we know the chatbot vendor isn't training on our residents' data? "
                                       "Is there a model policy other counties have used?"}]}
        print(json.dumps(analyze(client, sample), indent=2))
        return 0

    data = store.load(args.out)
    todo = [i for i in data["items"] if i.get("moments") and not i.get("talk_checked")]
    todo.sort(key=lambda i: i.get("date") or "", reverse=True)
    if args.limit:
        todo = todo[:args.limit]
    for n, it in enumerate(todo, 1):
        try:
            it["remarks"] = analyze(client, it)
            it["talk_checked"] = True
        except Exception as e:  # noqa: BLE001  one record failing must not lose the rest
            print("  %s: %s" % (it["id"], type(e).__name__), file=sys.stderr)
        if n % 25 == 0:
            store.save(data, args.out)
            print("  %d of %d read" % (n, len(todo)), file=sys.stderr)
    store.save(data, args.out)
    print("Read %d meetings, %d remarks" % (len(todo), sum(len(i.get("remarks") or []) for i in todo)), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
