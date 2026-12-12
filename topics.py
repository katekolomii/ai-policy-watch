"""
What the tracker looks for, shared by every source.

Scope: artificial intelligence, data, and digital service delivery in state and
local government. Three things live here:

  * the keyword net (STRONG terms qualify a record alone, WEAK terms need a
    second hit), a cheap high-recall first pass before the Claude check;
  * the topic list, in two groups (technology topics and the policy areas they
    show up in), with the keywords that tag each one;
  * the relevance scale, five levels from "Decision point" to "Off topic",
    and a keyword guess at the level for records Claude has not checked yet.

Every source imports from here, so adding a term or a topic is one edit.
"""

import re

# ---------- relevance scale ----------
# Five ordered levels. Claude assigns them in classify.py; guess_level() below
# gives a first estimate from keywords so ranking works without an API key.
LEVELS = {
    5: "Decision point",          # a vote, adoption, contract, budget line, policy or task force on an in-scope subject
    4: "Focused discussion",      # its own agenda item, briefing, presentation or real debate
    3: "Part of a broader item",  # discussed for a while inside a wider item
    2: "Passing mention",         # named in passing
    1: "Off topic",               # the keywords matched but the record is not about our subjects
}
LEVEL_HELP = {
    5: "The body is set to vote on, adopt, fund or buy something in scope.",
    4: "An agenda item, briefing or debate that is mainly about something in scope.",
    3: "Discussed for a while as part of a wider item.",
    2: "Mentioned in passing.",
    1: "Matched a keyword but is not about our subjects.",
}

# ---------- topics ----------
# Technology topics say what the record is about; policy areas say where it shows up.
# A record can carry several of each.
TECH = {
    "Government use of AI": [
        r"artificial intelligence", r"(?-i:\bA\.?I\b)", r"machine learning", r"generative", r"chatbot",
        r"large language model", r"(?-i:\bLLMs?\b)", r"ChatGPT", r"(?-i:Copilot)", r"automated decision",
        r"algorithm", r"computer vision", r"predictive analytics", r"deepfake", r"synthetic media",
    ],
    "Data governance": [
        r"data governance", r"data sharing", r"data[- ]sharing agreement", r"chief data officer", r"data strategy",
        r"data standards?", r"data inventory", r"data management", r"data warehouse", r"data quality",
        r"data[- ]driven", r"data analytics", r"records management",
    ],
    "Open data": [
        r"open data", r"open government", r"data portal", r"transparency portal", r"public dashboard",
        r"open checkbook", r"FOIA portal",
    ],
    "Digital service delivery": [
        r"digital services?", r"digital transformation", r"online (portal|services?|permit\w*|application)",
        r"e-?government", r"(?-i:\b311\b)", r"customer relationship management", r"(?-i:\bCRM\b)",
        r"website (redesign|modernization|replacement|upgrade)", r"new website", r"permitting (software|system)",
        r"user experience", r"human[- ]centered design", r"service design", r"modernization", r"mobile app",
        r"self[- ]service", r"plain language",
    ],
    "Technology procurement": [
        r"enterprise resource planning", r"(?-i:\bERP\b)", r"software", r"software as a service", r"(?-i:\bSaaS\b)",
        r"(software|technology|IT) (contract|purchase|agreement|license|subscription)",
        r"(request for proposals?|RFP|RFI)\b.*\b(software|technology|system|platform)",
        r"Tyler Technologies", r"Accela", r"Workday", r"Salesforce", r"Granicus", r"OpenGov",
        r"computer[- ]aided dispatch", r"records management system",
    ],
    "Cybersecurity": [
        r"cyber", r"ransomware", r"data breach", r"phishing", r"security incident", r"multi[- ]factor",
        r"information security",
    ],
    "Privacy": [
        r"privacy", r"personal (data|information)", r"personally identifiable", r"(?-i:\bPII\b)",
        r"data protection", r"data retention",
    ],
    "Accessibility": [
        r"(?-i:\bWCAG\b)", r"web accessibility", r"digital accessibility", r"section 508",
        r"(?-i:\bADA\b).{0,40}(web|digital|online|title ii)", r"accessib\w+ (website|web|online|digital|technology)",
        r"screen reader", r"language access",
    ],
    "Broadband and digital equity": [
        r"broadband", r"digital (equity|divide|inclusion|literacy|navigator)", r"(?-i:\bBEAD\b)",
        r"internet (access|service)", r"fiber", r"affordable connectivity", r"hotspots?", r"wi-?fi",
    ],
    "Data centers, energy and land use": [
        r"data cent(er|re)s?", r"hyperscale", r"server farm",
    ],
}

AREAS = {
    "Policing and surveillance": [
        r"police", r"surveillance", r"facial recognition", r"license plate", r"(?-i:\bA?LPR\b)", r"camera",
        r"sheriff", r"biometric", r"ShotSpotter", r"Flock", r"drones?", r"real[- ]time crime", r"body[- ]worn",
        r"predictive policing", r"public safety", r"911",
    ],
    "Education": [r"education", r"school", r"universit", r"college", r"curricul", r"instruction", r"teacher",
                  r"board of education"],
    "Children and youth safety": [r"child", r"minors?\b", r"youth", r"student", r"social media", r"online safety"],
    "Health and human services": [r"health", r"hospital", r"medicaid", r"social services", r"behavioral",
                                  r"benefits", r"(?-i:\bSNAP\b)", r"housing"],
    "Workforce and economic development": [r"workforce", r"employ", r"jobs?\b", r"economic development", r"business",
                                           r"innovation", r"training"],
    "Elections and information integrity": [r"election", r"deepfake", r"synthetic media", r"campaign",
                                            r"misinformation", r"voter"],
    "Transportation": [r"transit", r"traffic", r"transportation", r"autonomous vehicle", r"self-driving",
                       r"speed camera", r"parking"],
}

TOPICS = dict(TECH, **AREAS)
TOPIC_GROUPS = {"Technology": list(TECH), "Policy area": list(AREAS)}

# Names used before December 2026, mapped to the current list.
RENAMED = {
    "Energy, land use and data centers": "Data centers, energy and land use",
    "Data privacy and security": "Privacy",
}

# ---------- the keyword net ----------
# STRONG: one hit is enough. Case-sensitive acronyms use (?-i:...).
STRONG = [
    # AI
    r"artificial intelligence", r"(?-i:\bA\.?I\b)", r"machine learning", r"algorithm", r"automated decision",
    r"generative", r"chatbot", r"large language model", r"(?-i:\bLLMs?\b)", r"ChatGPT", r"(?-i:Copilot)",
    r"facial recognition", r"biometric", r"predictive (policing|analytics)", r"deepfake", r"synthetic media",
    r"computer vision",
    # data
    r"data governance", r"open data", r"chief data officer", r"data[- ]sharing agreement", r"data strategy",
    r"data portal", r"data privacy", r"personally identifiable", r"data breach",
    # digital services and technology
    r"digital services?", r"digital transformation", r"customer relationship management",
    r"website (redesign|modernization|replacement)", r"enterprise resource planning", r"(?-i:\bERP\b)",
    r"software as a service", r"(?-i:\bSaaS\b)", r"permitting (software|system)", r"human[- ]centered design",
    r"chief (information|technology|innovation) officer",
    # security and access
    r"cybersecurity", r"cyber ?attack", r"ransomware", r"(?-i:\bWCAG\b)", r"(web|digital) accessibility",
    r"broadband", r"digital (equity|divide|inclusion|literacy)",
    # surveillance technology
    r"license plate reader", r"(?-i:\bA?LPR\b)", r"surveillance technology", r"ShotSpotter", r"Flock Safety",
    r"real[- ]time crime cent", r"drone as first responder",
    # data centers
    r"data cent(er|re)", r"hyperscale",
]
# WEAK: need two hits (any two different terms).
WEAK = [
    r"surveillance", r"automated", r"camera", r"privacy", r"personal (data|information)", r"cyber",
    r"information technology", r"software", r"digital", r"technology", r"online", r"website",
    r"\bdata\b", r"analytics", r"dashboard", r"portal", r"platform", r"modernization", r"innovation",
    r"accessibility", r"internet", r"fiber", r"contract", r"procure", r"license agreement", r"subscription",
]
# Spoken words are long and loose: transcripts use only these.
SPOKEN = STRONG

_compiled = {}


def _rx(p):
    r = _compiled.get(p)
    if r is None:
        r = _compiled[p] = re.compile(p, re.I)
    return r


def hits(text, patterns):
    return [p for p in patterns if _rx(p).search(text or "")]


def is_relevant(text):
    """The keyword net: one strong term, or two different weak terms."""
    if hits(text, STRONG):
        return True
    return len(hits(text, WEAK)) >= 2


def tag_topics(text):
    """Every topic whose keywords appear. Technology topics come first; a record
    with no technology topic gets the closest one the net matched."""
    tech = [t for t, pats in TECH.items() if hits(text, pats)]
    areas = [t for t, pats in AREAS.items() if hits(text, pats)]
    if not tech:
        tech = ["Government use of AI"] if hits(text, STRONG[:17]) else ["Digital service delivery"]
    return tech + areas


def migrate_topics(topics):
    out = []
    for t in topics or []:
        t = RENAMED.get(t, t)
        if t in TOPICS and t not in out:
            out.append(t)
    return out


# ---------- a first guess at the relevance level ----------
DECISION = (r"\b(approv\w*|adopt\w*|award\w*|authoriz\w*|appropriat\w*|enact\w*|establish\w*|ordinance|"
            r"resolution|contract|agreement|purchase|procure\w*|grant|executive order|amend\w*|vote|"
            r"public hearing|introduc\w*|first reading|second reading)\b")
FOCUS = r"\b(briefing|presentation|update|report|work ?session|overview|discussion|study|plan|strategy|roadmap)\b"
DECISION_TYPES = ("Bill", "State bill", "Ordinance", "Resolution", "Executive order", "Board policy",
                  "Solicitation", "Contract award", "Budget Item", "Charter Amendment", "Zoning Text Amendment")


def guess_level(item):
    """A keyword estimate of the relevance level, used until Claude checks the
    record. Errs toward the middle; never says "Off topic"."""
    agenda = [a.get("title") or "" for a in item.get("agenda_ai") or []]
    moments = item.get("moments") or []
    head = " ".join(filter(None, [item.get("title"), item.get("summary") if not moments else ""]))
    typ = item.get("type") or ""
    if typ.startswith(DECISION_TYPES) or any(typ == t for t in DECISION_TYPES):
        return 5 if hits(head, STRONG) or item.get("matter_id") else 4
    if any(_rx(DECISION).search(a) and hits(a, STRONG) for a in agenda):
        return 5
    if any(hits(a, STRONG) for a in agenda):
        return 4 if any(_rx(FOCUS).search(a) or len(a) < 120 for a in agenda) else 3
    if agenda:                          # only weak-term agenda matches
        return 3
    if len(moments) >= 3:
        return 3
    return 2


def level_of(item):
    """Claude's level when there is one, otherwise the keyword guess."""
    ai = item.get("ai") or {}
    if isinstance(ai.get("level"), int):
        return ai["level"]
    return item.get("level_guess") or guess_level(item)
