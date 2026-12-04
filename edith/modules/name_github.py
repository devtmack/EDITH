"""People on GitHub whose profile name matches (public API, free).

GitHub profiles often carry a location, website, social handle and sometimes a
public email, all published by the account owner. Name collisions are common,
so an exact name match is only medium and anything looser is low. A free
GITHUB_TOKEN raises GitHub's rate limits but isn't required.
"""

from __future__ import annotations

import httpx

from . import Finding, Module, ModuleResult

SEARCH = "https://api.github.com/search/users"
USER = "https://api.github.com/users/{}"
MAX_PROFILES = 10


def _norm(s: str | None) -> str:
    return " ".join((s or "").casefold().split())


def finding_from_user(u: dict, query: str) -> Finding:
    exact = _norm(u.get("name")) == _norm(query)
    links = [x for x in (u.get("blog"),) if x]
    if u.get("twitter_username"):
        links.append(f"https://x.com/{u['twitter_username']}")
    summary = " · ".join(x for x in (u.get("name"), u.get("company"), u.get("location")) if x)
    return Finding(
        site=f"GitHub: {u.get('login')}",
        url=u.get("html_url") or f"https://github.com/{u.get('login')}",
        confidence="medium" if exact else "low",
        summary=summary,
        data={
            "domain": "github.com",
            "names": [u["name"]] if u.get("name") else [],
            "usernames": [u["login"]] + ([u["twitter_username"]] if u.get("twitter_username") else []),
            "emails": [u["email"]] if u.get("email") else [],
            "locations": [u["location"]] if u.get("location") else [],
            "links": links,
            "bio": u.get("bio"),
            "created_at": u.get("created_at"),
        },
    )


class GithubNameModule(Module):
    name = "github_name"
    label = "GitHub profiles by name"
    kinds = ("name",)
    description = "Public GitHub accounts whose profile name matches."

    def run(self, query: str, settings, client: httpx.Client | None = None) -> ModuleResult:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "EDITH-OSINT"}
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        own = client is None
        client = client or httpx.Client(timeout=20, proxy=settings.proxy)
        try:
            r = client.get(SEARCH, params={"q": f'fullname:"{query}"', "per_page": MAX_PROFILES}, headers=headers)
            if r.status_code == 403:
                raise RuntimeError("GitHub rate limit hit; try again in a minute or set GITHUB_TOKEN")
            r.raise_for_status()
            body = r.json()
            users = []
            for item in body.get("items", [])[:MAX_PROFILES]:
                ur = client.get(USER.format(item["login"]), headers=headers)
                if ur.status_code == 200:
                    users.append(ur.json())
        finally:
            if own:
                client.close()
        findings = [finding_from_user(u, query) for u in users]
        total = body.get("total_count", len(findings))
        msg = f"{total} GitHub account{'s' if total != 1 else ''} match"
        if total > len(findings):
            msg += f"; showing the top {len(findings)}"
        return ModuleResult(findings=findings, stats={"total": total, "shown": len(findings)}, message=msg)
