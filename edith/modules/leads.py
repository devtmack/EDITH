"""Search leads: ready-made web searches and username candidates.

Nothing is fetched. This builds exact-match searches for the query (and, for a
phone number, every common format) on several search engines, and for a full
name, the usernames people with that name most often pick, offered as pivots.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote_plus

from . import Finding, Module, ModuleResult

ENGINES = {
    "Google": "https://www.google.com/search?q={}",
    "Bing": "https://www.bing.com/search?q={}",
    "DuckDuckGo": "https://duckduckgo.com/?q={}",
}


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def username_candidates(full_name: str) -> list[str]:
    parts = [re.sub(r"[^a-z0-9]", "", _ascii(p).lower()) for p in full_name.split()]
    parts = [p for p in parts if p]
    if len(parts) < 2:
        return parts[:1]
    first, last = parts[0], parts[-1]
    out = [
        first + last, f"{first}.{last}", f"{first}_{last}", f"{first}-{last}",
        first[0] + last, f"{first[0]}.{last}", first + last[0], last + first, last + first[0],
    ]
    if len(parts) > 2:
        out.append(first[0] + parts[1][0] + last)
    return list(dict.fromkeys(out))


def search_terms(kind: str, query: str) -> list[str]:
    if kind == "phone":
        from .phone_info import describe

        f = describe(query)["formats"]
        national = f["national"]
        digits10 = re.sub(r"\D", "", national)
        dashed = f"{digits10[:3]}-{digits10[3:6]}-{digits10[6:]}" if len(digits10) == 10 else ""
        terms = [f["e164"], f["international"], national, dashed, digits10]
        return [f'"{t}"' for t in dict.fromkeys(t for t in terms if t)]
    return [f'"{query}"']


class LeadsModule(Module):
    name = "leads"
    label = "Search leads"
    kinds = ("username", "email", "phone", "name")
    description = "Exact-match web searches to open yourself, plus username ideas for a name."
    wants_kind = True

    def run(self, query: str, settings, kind: str = "username") -> ModuleResult:
        findings = []
        for term in search_terms(kind, query):
            for engine, url in ENGINES.items():
                findings.append(
                    Finding(site=f"{engine}: {term}", url=url.format(quote_plus(term)), confidence="low",
                            data={"lead": True})
                )
        candidates = []
        if kind == "name":
            candidates = [["username", u] for u in username_candidates(query)]
            findings.append(
                Finding(site="Likely usernames", confidence="low",
                        summary=", ".join(u for _, u in candidates),
                        data={"lead": True, "candidates": candidates})
            )
        return ModuleResult(findings=findings, stats={"leads": len(findings)},
                            message=f"{len(findings)} leads to check by hand")
