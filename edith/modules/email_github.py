"""The GitHub account behind an email, from public commits and profiles (free).

Two public searches:

1. Commits whose author email is this address. When GitHub links such a commit
   to an account, that account has the address on it as a verified email, so
   the match is rated high. Commits it can't link still give the name the
   person types into git and when they committed. Commit dates come from the
   author's computer and can be set to anything, so they are shown as "dated".
2. Profiles that show this address as their public email.

A free GITHUB_TOKEN raises GitHub's search limit (10 a minute without one).
"""

from __future__ import annotations

from collections import defaultdict
from urllib.parse import quote_plus

import httpx

from ..enrich import parse_date, picture_url
from . import Finding, Module, ModuleResult
from .name_github import USER, finding_from_user

COMMITS = "https://api.github.com/search/commits"
USERS = "https://api.github.com/search/users"
MAX_PROFILES = 3
MAX_REPOS = 10


def _headers(settings) -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "EDITH-OSINT"}
    if settings.github_token:
        h["Authorization"] = f"Bearer {settings.github_token}"
    return h


def _get(client: httpx.Client, url: str, params: dict, headers: dict) -> dict:
    r = client.get(url, params=params, headers=headers)
    if r.status_code in (403, 429):
        raise RuntimeError("GitHub rate limit hit; try again in a minute or set GITHUB_TOKEN")
    if r.status_code == 422:  # GitHub refuses some queries outright; that's "nothing found"
        return {"total_count": 0, "items": []}
    r.raise_for_status()
    return r.json()


def findings_from_commits(items: list[dict], email: str) -> list[Finding]:
    """One finding per GitHub account the commits are linked to, plus one for unlinked commits."""
    groups: dict[str, dict] = defaultdict(lambda: {"names": [], "dates": [], "repos": [], "account": None})
    for it in items:
        author = it.get("author") or None
        c = (it.get("commit") or {}).get("author") or {}
        if str(c.get("email") or "").lower() != email.lower():
            continue
        key = (author or {}).get("login") or ""
        g = groups[key]
        g["account"] = g["account"] or author
        if c.get("name"):
            g["names"].append(str(c["name"]))
        if c.get("date"):
            g["dates"].append(str(c["date"]))
        repo = (it.get("repository") or {}).get("full_name")
        if repo:
            g["repos"].append(repo)
    out = []
    for login, g in sorted(groups.items(), key=lambda kv: kv[0] == ""):
        names = list(dict.fromkeys(g["names"]))
        dates = sorted(d for d in (parse_date(x) for x in g["dates"]) if d)
        repos = list(dict.fromkeys(g["repos"]))[:MAX_REPOS]
        span = f"commits dated {dates[0]} to {dates[-1]}" if len(set(dates)) > 1 else (
            f"commit dated {dates[0]}" if dates else "")
        events = []
        if dates:
            events.append({"date": dates[0], "what": "Earliest commit dated with this email"})
            if dates[-1] != dates[0]:
                events.append({"date": dates[-1], "what": "Latest commit dated with this email"})
        data = {
            "domain": "github.com",
            "names": names,
            "emails": [email],
            "events": events,
            "repos": repos,
        }
        if login:
            acct = g["account"] or {}
            avatar = picture_url(acct.get("avatar_url"))
            data["usernames"] = [login]
            if avatar:
                data["avatars"] = [avatar]
            out.append(Finding(
                site=f"GitHub: {login}",
                url=acct.get("html_url") or f"https://github.com/{login}",
                confidence="high",
                summary=" · ".join(x for x in ("verified email on this account", ", ".join(names[:2]), span) if x),
                data=data,
            ))
        else:
            out.append(Finding(
                site="Git commits (no GitHub account linked)",
                url=f"https://github.com/search?q={quote_plus(email)}&type=commits",
                confidence="medium",
                summary=" · ".join(x for x in (", ".join(names[:3]), span) if x),
                data=data,
            ))
    return out


class GithubEmailModule(Module):
    name = "github_email"
    label = "GitHub account by email"
    kinds = ("email",)
    description = "The GitHub account with this email, from public commits and profiles."

    def run(self, query: str, settings, client: httpx.Client | None = None) -> ModuleResult:
        headers = _headers(settings)
        own = client is None
        client = client or httpx.Client(timeout=20, proxy=settings.proxy)
        try:
            q = {"q": f"author-email:{query}", "per_page": 100, "sort": "author-date"}
            first = _get(client, COMMITS, {**q, "order": "asc"}, headers)
            items = list(first.get("items") or [])
            if first.get("total_count", 0) > len(items):
                items += _get(client, COMMITS, {**q, "order": "desc", "per_page": 30}, headers).get("items") or []
            findings = findings_from_commits(items, query)
            users = _get(client, USERS, {"q": f"{query} in:email", "per_page": MAX_PROFILES}, headers)
            linked = {u for f in findings for u in f.data.get("usernames", [])}
            for item in (users.get("items") or [])[:MAX_PROFILES]:
                ur = client.get(USER.format(item["login"]), headers=headers)
                if ur.status_code != 200:
                    continue
                u = ur.json()
                f = finding_from_user(u, "")
                shown = str(u.get("email") or "").lower() == query.lower()
                f.confidence = "high" if shown or u.get("login") in linked else "medium"
                f.summary = " · ".join(x for x in (
                    "shows this email publicly" if shown else "matched GitHub's email search", f.summary) if x)
                f.data["emails"] = list(dict.fromkeys([query, *f.data.get("emails", [])]))
                if u.get("login") in linked:  # same account as a commit match: merge into that one
                    for g in findings:
                        if u["login"] in g.data.get("usernames", []):
                            for k in ("names", "locations", "links", "avatars", "events", "work"):
                                g.data[k] = list({repr(x): x for x in g.data.get(k, []) + f.data.get(k, [])}.values())
                            for k in ("bio", "stats"):
                                if f.data.get(k):
                                    g.data[k] = f.data[k]
                    continue
                findings.append(f)
        finally:
            if own:
                client.close()
        commits = first.get("total_count", 0)
        accounts = sum(1 for f in findings if f.data.get("usernames"))
        msg = f"{accounts} GitHub account{'s' if accounts != 1 else ''}"
        msg += f", {commits} public commit{'s' if commits != 1 else ''} with this email"
        return ModuleResult(findings=findings, stats={"accounts": accounts, "commits": commits}, message=msg)
