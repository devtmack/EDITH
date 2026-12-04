"""Live carrier and caller name from Twilio Lookup (paid, optional).

Unlike the offline data, this reflects porting: the current carrier and line
type. Caller name (CNAM) is US numbers only and costs extra, so it is off
unless TWILIO_CALLER_NAME=true. Off unless TWILIO_ACCOUNT_SID and
TWILIO_AUTH_TOKEN are set.
"""

from __future__ import annotations

from urllib.parse import quote

import httpx

from . import Finding, Module, ModuleResult

API = "https://lookups.twilio.com/v2/PhoneNumbers/{}"


def finding_from_lookup(j: dict) -> Finding:
    lti = j.get("line_type_intelligence") or {}
    cnam = j.get("caller_name") or {}
    name = cnam.get("caller_name")
    bits = [x for x in (lti.get("type"), lti.get("carrier_name"), name) if x]
    return Finding(
        site="Twilio Lookup",
        confidence="high" if j.get("valid") else "low",
        summary=", ".join(bits) or "no carrier data",
        data={
            "valid": j.get("valid"),
            "current_carrier": lti.get("carrier_name"),
            "line_type": lti.get("type"),
            "mcc": lti.get("mobile_country_code"),
            "mnc": lti.get("mobile_network_code"),
            "caller_name": name,
            "caller_type": cnam.get("caller_type"),
            "names": [name] if name else [],
        },
    )


class TwilioLookupModule(Module):
    name = "twilio"
    label = "Live carrier and caller name (Twilio)"
    kinds = ("phone",)
    description = "Current carrier after porting, and US caller name if enabled."

    def enabled(self, settings) -> tuple[bool, str]:
        if not (settings.twilio_account_sid and settings.twilio_auth_token):
            return False, "Off: no Twilio credentials set"
        return True, ""

    def run(self, query: str, settings, client: httpx.Client | None = None) -> ModuleResult:
        fields = ["line_type_intelligence"] + (["caller_name"] if settings.twilio_caller_name else [])
        own = client is None
        client = client or httpx.Client(timeout=20, proxy=settings.proxy)
        try:
            r = client.get(
                API.format(quote(query, safe="+")),
                params={"Fields": ",".join(fields)},
                auth=(settings.twilio_account_sid or "", settings.twilio_auth_token or ""),
            )
        finally:
            if own:
                client.close()
        if r.status_code == 401:
            raise RuntimeError("Twilio rejected the credentials (401)")
        r.raise_for_status()
        f = finding_from_lookup(r.json())
        return ModuleResult(findings=[f], stats={}, message=f.summary)
