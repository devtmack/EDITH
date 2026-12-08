"""Put profile details from many sources into one shape.

Sites describe the same things in different ways: a profile picture is `image`,
`avatar` or `picture`; a sign-up date is an ISO string, a Unix time or "March
2015". The helpers here turn those into the finding `data` keys the rest of
EDITH reads:

  avatars   [url, ...]                         profile pictures, http(s) only
  events    [{"date": "2019-04", "what": ...}]  dated activity for the timeline
  bio       str
  stats     {"followers": 120, ...}
  work      [str, ...]                          company, job title, school
  emails, phones, locations, names              lists of strings

Dates are kept to the precision the source gave: "2019", "2019-04" or
"2019-04-02". Those strings sort in time order.
"""

from __future__ import annotations

import ast
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterable
from urllib.parse import urljoin

# Field names, as socid_extractor and the sites' own APIs spell them.
AVATAR_KEYS = ("image", "avatar", "avatar_url", "image_url", "profile_image", "profile_image_url",
               "photo", "picture", "profile_pic_url", "userpic")
EVENT_KEYS = {
    "created_at": "Account created",
    "creation_date": "Account created",
    "registered": "Account created",
    "registration_date": "Account created",
    "joined": "Account created",
    "updated_at": "Profile updated",
    "latest_activity_at": "Last active",
    "last_seen": "Last seen",
    "last_online": "Last online",
    "last_login": "Last logged in",
}
STAT_KEYS = {
    "follower_count": "followers", "followers": "followers", "following_count": "following",
    "friends_count": "friends", "posts_count": "posts", "videos_count": "videos", "video_count": "videos",
    "photos_count": "photos", "reviews_count": "reviews", "comments_count": "comments",
    "likes_count": "likes", "karma": "karma", "reputation": "reputation",
}
WORK_KEYS = ("company", "occupation", "organization", "title", "school")
EMAIL_KEYS = ("email", "emails", "business_email")
PHONE_KEYS = ("phone", "phone_number", "phones")
BIO_KEYS = ("bio", "description", "about")

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
EARLIEST_YEAR = 1990  # older dates are placeholders or typos, not activity


def _valid(y: int, m: int = 1, d: int = 1) -> bool:
    try:
        when = datetime(y, m, d, tzinfo=timezone.utc)
    except ValueError:
        return False
    return EARLIEST_YEAR <= y and when <= datetime.now(timezone.utc)


def parse_date(value: Any) -> str | None:
    """A date as "YYYY", "YYYY-MM" or "YYYY-MM-DD", or None when it can't be read."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and re.fullmatch(r"\d{9,13}(\.\d+)?", value.strip())):
        ts = float(value)
        if ts > 1e11:  # milliseconds
            ts /= 1000
        try:
            when = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
        return when.strftime("%Y-%m-%d") if _valid(when.year, when.month, when.day) else None
    s = str(value).strip()
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        y, mo, d = map(int, m.groups())
        return f"{y:04d}-{mo:02d}-{d:02d}" if _valid(y, mo, d) else None
    m = re.match(r"^(\d{1,2})([./])(\d{1,2})[./](\d{4})\b", s)
    if m:
        a, sep, b, y = int(m.group(1)), m.group(2), int(m.group(3)), int(m.group(4))
        if sep == "." or a > 12:  # 02.04.2019 is day first; so is 25/04/2019
            d, mo = a, b
        elif b > 12:  # 04/25/2019
            mo, d = a, b
        else:  # 04/02/2019 could be either: keep the year only
            return str(y) if _valid(y) else None
        return f"{y:04d}-{mo:02d}-{d:02d}" if _valid(y, mo, d) else None
    m = re.match(r"^(\d{4})-(\d{1,2})$", s)
    if m:
        y, mo = map(int, m.groups())
        return f"{y:04d}-{mo:02d}" if _valid(y, mo) else None
    try:  # RFC 2822, as in HTTP and RSS
        when = parsedate_to_datetime(s)
        if when and _valid(when.year, when.month, when.day):
            return when.strftime("%Y-%m-%d")
    except (TypeError, ValueError, IndexError):
        pass
    low = s.lower().replace(",", " ")
    m = re.search(r"\b([a-z]{3})[a-z]*\.?\s+(\d{1,2})\s+(\d{4})\b", low)  # April 2 2019
    if m and m.group(1) in _MONTHS:
        y, mo, d = int(m.group(3)), _MONTHS[m.group(1)], int(m.group(2))
        return f"{y:04d}-{mo:02d}-{d:02d}" if _valid(y, mo, d) else None
    m = re.search(r"\b(\d{1,2})\s+([a-z]{3})[a-z]*\.?\s+(\d{4})\b", low)  # 2 April 2019
    if m and m.group(2) in _MONTHS:
        y, mo, d = int(m.group(3)), _MONTHS[m.group(2)], int(m.group(1))
        return f"{y:04d}-{mo:02d}-{d:02d}" if _valid(y, mo, d) else None
    m = re.search(r"\b([a-z]{3})[a-z]*\.?\s+(\d{4})\b", low)  # April 2019, joined apr 2019
    if m and m.group(1) in _MONTHS:
        y, mo = int(m.group(2)), _MONTHS[m.group(1)]
        return f"{y:04d}-{mo:02d}" if _valid(y, mo) else None
    m = re.fullmatch(r"(?:since |joined (?:in )?)?(\d{4})", low)
    if m and _valid(int(m.group(1))):
        return m.group(1)
    return None


def as_list(value: Any) -> list[str]:
    """A field that may be a list, a single value or a list written as text ("['a', 'b']")."""
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    s = str(value).strip()
    if s.startswith("[") and s.endswith("]"):
        try:
            parsed = ast.literal_eval(s)
        except (ValueError, SyntaxError):
            parsed = None
        if isinstance(parsed, (list, tuple)):
            return [str(v).strip() for v in parsed if str(v).strip()]
    return [s] if s else []


def picture_url(value: Any, base: str = "") -> str | None:
    """An http(s) picture URL, or None. Resolves "//host/x" and, given the profile URL, "/x"."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s.startswith("//"):
        s = "https:" + s
    elif base and s.startswith("/"):
        s = urljoin(base, s)
    if not re.match(r"^https?://[^\s/]+\.[^\s/]+", s, re.I) or len(s) > 2000:
        return None
    return s


def _number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().replace(",", "").replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kKmM]?)", s)
    if not m:
        return None
    n = float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2).lower()]
    return int(n)


def event(date: Any, what: str, **extra: Any) -> dict | None:
    d = parse_date(date)
    if not d:
        return None
    return {"date": d, "what": what, **{k: v for k, v in extra.items() if v not in (None, "")}}


def profile_details(fields: dict[str, Any], base_url: str = "") -> dict[str, Any]:
    """The standard keys found in one profile's raw fields. Empty keys are left out."""
    out: dict[str, Any] = {}
    avatars = [u for k in AVATAR_KEYS for v in as_list(fields.get(k)) if (u := picture_url(v, base_url))]
    if avatars:
        out["avatars"] = list(dict.fromkeys(avatars))
    events = [e for k, what in EVENT_KEYS.items() if (e := event(fields.get(k), what))]
    if events:
        out["events"] = _dedupe_events(events)
    bio = next((str(fields[k]).strip() for k in BIO_KEYS if str(fields.get(k) or "").strip()), "")
    if bio:
        out["bio"] = bio[:1000]
    stats = {}
    for k, label in STAT_KEYS.items():
        n = _number(fields.get(k)) if fields.get(k) not in (None, "") else None
        if n is not None and label not in stats:
            stats[label] = n
    if stats:
        out["stats"] = stats
    work = [v for k in WORK_KEYS for v in as_list(fields.get(k))]
    if work:
        out["work"] = list(dict.fromkeys(work))
    emails = [v for k in EMAIL_KEYS for v in as_list(fields.get(k)) if "@" in v]
    if emails:
        out["emails"] = list(dict.fromkeys(emails))
    phones = [v for k in PHONE_KEYS for v in as_list(fields.get(k)) if sum(c.isdigit() for c in v) >= 7]
    if phones:
        out["phones"] = list(dict.fromkeys(phones))
    return out


def _dedupe_events(events: Iterable[dict]) -> list[dict]:
    seen, out = set(), []
    for e in events:
        key = (e["date"], e["what"])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out
