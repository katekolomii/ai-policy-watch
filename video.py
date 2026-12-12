"""
Links that open a meeting video at a given second.

Each video host has its own way to start playback at a time. Unknown hosts get
a media fragment (#t=SECONDS), which browsers honor for direct video files and
which is harmless elsewhere. dashboard.html has the same rules in videoAt().
"""

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def _with_query(url, **params):
    parts = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in params]
    q += [(k, str(v)) for k, v in params.items()]
    return urlunsplit(parts._replace(query=urlencode(q), fragment=""))


def video_at(url, seconds):
    """The video link, set to start at this many seconds."""
    if not url or seconds is None:
        return url
    s = max(0, int(seconds))
    host = urlsplit(url).netloc.lower()
    if "youtube.com" in host or "youtu.be" in host:
        return _with_query(url, t="%ds" % s)
    if "granicus.com" in host or "MediaPlayer.php" in url:
        return _with_query(url, entrytime=s)              # Granicus MediaPlayer.php?clip_id=..&entrytime=..
    if "vimeo.com" in host:
        return re.sub(r"#.*$", "", url) + "#t=%ds" % s
    if "facebook.com" in host:
        return url                                        # no supported way to seek
    return re.sub(r"#.*$", "", url) + "#t=%d" % s
