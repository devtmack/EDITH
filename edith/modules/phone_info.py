"""Offline phone number intelligence with Google's libphonenumber (Apache-2.0).

Gives country and region, number type (mobile, landline, VoIP, toll-free...),
the carrier the number block was originally assigned to, time zones and every
standard format. All of it comes from public numbering-plan data, so it is
deterministic; the carrier can be out of date if the number was ported.
"""

from __future__ import annotations

from . import Finding, Module, ModuleResult

_TYPES = {
    0: "landline", 1: "mobile", 2: "landline or mobile", 3: "toll-free", 4: "premium rate",
    5: "shared cost", 6: "VoIP", 7: "personal number", 8: "pager", 9: "UAN", 10: "voicemail",
}


def describe(e164: str) -> dict:
    import phonenumbers
    from phonenumbers import carrier, geocoder, number_type, timezone

    n = phonenumbers.parse(e164, None)
    fmt = phonenumbers.PhoneNumberFormat
    return {
        "valid": phonenumbers.is_valid_number(n),
        "country_code": n.country_code,
        "region": phonenumbers.region_code_for_number(n) or "",
        "location": geocoder.description_for_number(n, "en") or "",
        "carrier": carrier.name_for_number(n, "en") or "",
        "line_type": _TYPES.get(number_type(n), "unknown"),
        "time_zones": [z for z in timezone.time_zones_for_number(n) if z != "Etc/Unknown"],
        "formats": {
            "e164": phonenumbers.format_number(n, fmt.E164),
            "international": phonenumbers.format_number(n, fmt.INTERNATIONAL),
            "national": phonenumbers.format_number(n, fmt.NATIONAL),
            "digits": phonenumbers.format_number(n, fmt.E164).lstrip("+"),
        },
    }


class PhoneInfoModule(Module):
    name = "phoneinfo"
    label = "Number details (libphonenumber)"
    kinds = ("phone",)
    description = "Country, region, line type, original carrier and time zone. Offline."

    def run(self, query: str, settings) -> ModuleResult:
        d = describe(query)
        bits = [d["line_type"], d["location"] or d["region"]]
        if d["carrier"]:
            bits.append(f"originally {d['carrier']}")
        if not d["valid"]:
            bits.insert(0, "not a valid assigned number")
        f = Finding(
            site="Numbering plan",
            confidence="high" if d["valid"] else "low",
            summary=", ".join(b for b in bits if b),
            data={**d, "locations": [d["location"]] if d["location"] else []},
        )
        msg = "Valid number" if d["valid"] else "Number is possible but not valid in its country's plan"
        return ModuleResult(findings=[f], stats={"valid": d["valid"]}, message=msg)
