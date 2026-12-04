"""Which sites an email is registered on, with holehe (GPL-3.0).

holehe asks each site's sign-up or login form whether the email is taken. It
never logs in. Four of its checks (adobe, mail_ru, odnoklassniki, samsung) go
through a password-recovery flow, which can alert the account owner, so they
are off unless EDITH_HOLEHE_PASSWORD_RECOVERY=true.

A positive answer from the site itself is rated high. Rate-limited checks are
counted as unknown, never as hits.
"""

from __future__ import annotations

from typing import Any, Callable

from . import Finding, Module, ModuleResult

PASSWORD_RECOVERY_CHECKS = ("adobe", "mail_ru", "odnoklassniki", "samsung")


def findings_from_results(out: list[dict[str, Any]]) -> ModuleResult:
    findings: list[Finding] = []
    counts = {"checked": len(out), "found": 0, "not_found": 0, "unknown": 0}
    for r in sorted(out, key=lambda x: str(x.get("name", ""))):
        if r.get("rateLimit"):
            counts["unknown"] += 1
            continue
        if not r.get("exists"):
            counts["not_found"] += 1
            continue
        counts["found"] += 1
        domain = str(r.get("domain") or r.get("name") or "")
        extras = {
            k: r[k]
            for k in ("emailrecovery", "phoneNumber", "others")
            if r.get(k) not in (None, "", {}, [])
        }
        summary = []
        if "emailrecovery" in extras:
            summary.append(f"recovery email {extras['emailrecovery']}")
        if "phoneNumber" in extras:
            summary.append(f"recovery phone {extras['phoneNumber']}")
        findings.append(
            Finding(
                site=domain,
                url=f"https://{domain}" if domain else "",
                confidence="high",
                summary=", ".join(summary),
                data={"domain": domain.lower().removeprefix("www."), **extras},
            )
        )
    msg = f"Registered on {counts['found']} of {counts['checked']} sites"
    if counts["unknown"]:
        msg += f"; {counts['unknown']} rate-limited or failed"
    return ModuleResult(findings=findings, stats=counts, message=msg)


def _checks(include_recovery: bool) -> list[Callable]:
    from holehe.core import get_functions, import_submodules

    modules = import_submodules("holehe.modules")
    funcs = get_functions(modules)
    if include_recovery:
        return funcs
    return [f for f in funcs if f.__name__ not in PASSWORD_RECOVERY_CHECKS]


class HoleheModule(Module):
    name = "holehe"
    label = "Accounts by email (holehe)"
    kinds = ("email",)
    description = "Asks ~120 sites' sign-up forms whether this email has an account."

    def run(self, query: str, settings) -> ModuleResult:
        import httpx
        import trio
        from holehe.core import launch_module

        checks = _checks(settings.holehe_password_recovery)
        out: list[dict] = []

        async def main() -> None:
            kwargs: dict[str, Any] = {"timeout": settings.holehe_timeout}
            if settings.proxy:
                kwargs["proxy"] = settings.proxy
            async with httpx.AsyncClient(**kwargs) as client:
                async with trio.open_nursery() as nursery:
                    for check in checks:
                        nursery.start_soon(launch_module, check, query, client, out)

        trio.run(main)
        return findings_from_results(out)
