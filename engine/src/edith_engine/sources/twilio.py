"""Twilio Lookup v2: the current carrier for a number, and optionally its CNAM name.

Paid per call, so it is off until TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN are set.
libphonenumber already gives the *original* carrier offline; this source is the
one that knows where the number lives after porting, which is why its carrier
claim is platform-observed and not down-weighted.

Caller name (CNAM, US only, an extra charge per call) is requested only when
TWILIO_CALLER_NAME=true. It is mostly useful for landlines and VoIP; mobiles
usually come back empty.

A bad key is a 401. That is "couldn't check", never "nothing here", so it is
returned as complete=False with a note rather than swallowed.
"""

from __future__ import annotations

import base64
from urllib.parse import quote

from ..model import Basis, Entity, Kind, Match, Predicate
from ..sources.base import (
    Cost,
    RateLimit,
    Source,
    SourceContext,
    SourceMeta,
    SourceResult,
)

API = "https://lookups.twilio.com/v2/PhoneNumbers"
TRUE = {"1", "true", "yes", "on"}


def caller_name_on(ctx: SourceContext) -> bool:
    return str(ctx.secrets.get("TWILIO_CALLER_NAME") or "").strip().casefold() in TRUE


def auth_header(ctx: SourceContext) -> dict[str, str]:
    sid = ctx.secrets.get("TWILIO_ACCOUNT_SID") or ""
    token = ctx.secrets.get("TWILIO_AUTH_TOKEN") or ""
    pair = base64.b64encode(f"{sid}:{token}".encode()).decode()
    return {"authorization": f"Basic {pair}", "accept": "application/json"}


def _clean(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


class TwilioLookupSource(Source):
    """[Twilio Lookup] Current carrier, and CNAM caller name when enabled. Paid."""

    meta = SourceMeta(
        name="twilio",
        label="Twilio Lookup (carrier, caller name)",
        accepts=frozenset({Kind.PHONE}),
        produces=frozenset({Kind.NAME}),
        basis=Basis.PLATFORM,
        cost=Cost.PAID,
        rate=RateLimit(per_minute=60, concurrency=2),
        requires=("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN"),
        citation="https://www.twilio.com/docs/lookup/v2-api",
        # Paid per call: a day's cache saves money on repeat lookups of one person.
        cache_ttl=86400,
    )

    async def run(self, subject: Entity, ctx: SourceContext) -> SourceResult:
        fields = ["line_type_intelligence"]
        want_name = caller_name_on(ctx)
        if want_name:
            fields.append("caller_name")
        url = f"{API}/{quote(subject.value, safe='+')}?Fields={','.join(fields)}"

        response = await ctx.fetch(url, headers=auth_header(ctx))

        if response.status_code == 401:
            ctx.note("Twilio rejected the account SID or auth token (401)")
            return ctx.result(complete=False, stats={"status": 401, "reason": "bad credentials"})
        if response.status_code == 404:
            return ctx.result(stats={"found": False})
        if response.status_code != 200:
            return ctx.result(complete=False, stats={"status": response.status_code})
        try:
            payload = response.json()
        except ValueError:
            return ctx.result(complete=False, stats={"reason": "not JSON"})
        if not isinstance(payload, dict):
            return ctx.result(complete=False, stats={"reason": "unexpected shape"})

        if payload.get("valid") is False:
            return ctx.result(stats={"found": False, "valid": False})

        complete = True
        stats: dict[str, object] = {"found": True, "valid": True}

        line = payload.get("line_type_intelligence")
        if isinstance(line, dict):
            if line.get("error_code"):
                complete = False
                stats["line_type_error"] = line.get("error_code")
            carrier = _clean(line.get("carrier_name"))
            if carrier:
                ctx.claim(
                    subject, Predicate.HAS_CARRIER, carrier,
                    basis=Basis.PLATFORM, url=url, raw="Twilio line type intelligence",
                )
            stats["carrier"] = carrier
            stats["line_type"] = _clean(line.get("type"))
        else:
            complete = False

        if want_name:
            cnam = payload.get("caller_name")
            if isinstance(cnam, dict):
                if cnam.get("error_code"):
                    complete = False
                    stats["caller_name_error"] = cnam.get("error_code")
                name = _clean(cnam.get("caller_name"))
                if name:
                    try:
                        person = ctx.entity(Kind.NAME, name)
                    except ValueError:
                        person = None
                    if person is not None:
                        ctx.claim(
                            subject, Predicate.HAS_NAME, person,
                            # A CNAM record is a carrier's note about the line, often
                            # stale or a business name: a name match, not an identity.
                            basis=Basis.PLATFORM, match=Match.NAME, url=url,
                            raw="Twilio caller name (CNAM)",
                        )
                stats["caller_name"] = name
                stats["caller_type"] = _clean(cnam.get("caller_type"))
            else:
                complete = False

        return ctx.result(complete=complete, stats=stats)
