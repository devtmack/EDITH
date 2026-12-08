"""Phone numbers: what the numbering plan itself tells us, offline.

No network, no key, no rate limit — libphonenumber is a table lookup. It answers
questions that are true by construction: which country and region the number was
issued in, whether it is a mobile or a landline, and the formats that other
sources want to be handed. It cannot say who currently owns the number: carriers
are stale after porting, which is why that fact is a *separate* source with a
paid key and a lower reliability.
"""

from __future__ import annotations

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat, PhoneNumberType, carrier, geocoder

from ..model import Basis, Entity, Kind, Predicate
from ..sources.base import Cost, RateLimit, Source, SourceContext, SourceMeta, SourceResult

_LINE_TYPES = {
    PhoneNumberType.MOBILE: "mobile",
    PhoneNumberType.FIXED_LINE: "fixed_line",
    PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed_or_mobile",
    PhoneNumberType.TOLL_FREE: "toll_free",
    PhoneNumberType.PREMIUM_RATE: "premium_rate",
    PhoneNumberType.SHARED_COST: "shared_cost",
    PhoneNumberType.VOIP: "voip",
    PhoneNumberType.PERSONAL_NUMBER: "personal",
    PhoneNumberType.PAGER: "pager",
    PhoneNumberType.UAN: "uan",
    PhoneNumberType.VOICEMAIL: "voicemail",
}


class PhoneNumberSource(Source):
    """[libphonenumber] Country, region and line type for a number. Offline."""

    meta = SourceMeta(
        name="libphonenumber",
        label="Phone numbering plan",
        accepts=frozenset({Kind.PHONE}),
        produces=frozenset({Kind.LOCATION}),
        basis=Basis.PLATFORM,
        cost=Cost.LOCAL,
        rate=RateLimit(per_minute=6000, concurrency=1),
        citation="https://github.com/daviddrysdale/python-phonenumbers",
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        try:
            number = phonenumbers.parse(subject.value, None)
        except NumberParseException:
            return ctx.result(complete=False, stats={"valid": False})

        if not phonenumbers.is_valid_number(number):
            return ctx.result(complete=False, stats={"valid": False})

        region = phonenumbers.region_code_for_number(number) or ""
        # Where the number was issued, from the numbering plan's own data: far more
        # useful than a bare "us", and still only a claim about the number.
        place = ""
        try:
            place = geocoder.description_for_number(number, "en") or geocoder.country_name_for_number(number, "en") or ""
        except Exception:
            place = ""
        if not place and region:
            place = geocoder.country_name_for_number(number, "en") or region
        if place:
            ctx.claim(
                subject, Predicate.LOCATED_IN, ctx.entity(Kind.LOCATION, place),
                raw="numbering plan area for this number",
            )

        line_type = _LINE_TYPES.get(phonenumbers.number_type(number))
        if line_type:
            ctx.claim(subject, Predicate.HAS_LINE_TYPE, line_type)

        carrier_name = carrier.name_for_number(number, "en") or ""
        if carrier_name:
            # The *original* carrier. Stale after porting, so trust it less.
            ctx.claim(subject, Predicate.HAS_CARRIER, carrier_name, reliability=0.7)

        return ctx.result(
            stats={
                "valid": True,
                "region": region,
                "place": place,
                "line_type": line_type,
                "e164": phonenumbers.format_number(number, PhoneNumberFormat.E164),
                "international": phonenumbers.format_number(number, PhoneNumberFormat.INTERNATIONAL),
                "national": phonenumbers.format_number(number, PhoneNumberFormat.NATIONAL),
            }
        )
