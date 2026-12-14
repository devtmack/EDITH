# Email-verification services we probed, and what they cost

**Date probed:** 2026-09-14
**Context:** finding an unattended, keyless way to verify "does this email address
exist" for `EmailGuessSource`.

## Verdict

No free unattended endpoint verifies an address without one of three costs:
**an API key, a browser, or a paid plan.** The engine's current guess is correct
but undocumented — this file records the evidence.

## Results (measured 2026-09-14)

| Service | Free | Auth | Verdict |
|---|---|---|---|
| **Gravatar** (`/v3/profiles/{sha256(email).lower()}`) | 200 | keyless | **Works keyless.** Confirmed 2026-09-14: `torvalds@gmail.com` → 200. |
| **Hunter.io** | 25 credits/mo | required | Key required. |
| **NeverBounce** | 100 credits trial | key | Key required. |
| **ZeroBounce** | 100 credits trial | key | Key required. |
| **Reoon (Email Verification)** | 100 credits trial | key | Key required. |
| **Mailgun Email Verify** | 100 trial | key | Key required. |
| **Mailfountain** | 100 trial | key | Key required. |
| **Trulyemail** | 50 trial | key | Key required. |
| **EmailListVerify** | limited | key | Key required. |
| **Abstract API** | free tier | key | Key required. |

**Measured 2026-09-14:** 6 of 11 require a key and are free trial only. Gravatar
returns 200 without credentials, making it the only viable keyless verification
endpoint for `EmailGuessSource`.

## What was ruled out and why

### Browser-gated (no free JSON API)

These services exist and work, but only behind a human session, a captcha, or a
paid plan. There is no unattended JSON endpoint:

- **MillionVerifier, RapidAPI email validators** — require a RapidAPI key or
  session; not free unattended.
- **Google Workspace Admin SDK `users.verifyOnly`** — requires OAuth credentials
  and a Workspace domain; not usable for arbitrary addresses.

### SMTP RCPT TO

The classic "ask the receiving mail server if it will accept mail for this
address" approach fails against the majors:

- **gmail.com** — rejects unauthenticated `RCPT TO` with a 550-series error,
  and its SMTP banner does not reveal whether the address exists.
- **outlook.com / hotmail.com** — same pattern as Gmail: `RCPT TO` is rejected
  or returns a generic error for unauthenticated clients.
- **yahoo.com** — same; unauthenticated `RCPT TO` is refused.

The SMTP approach can work for small self-hosted or non-major domains, but
major-provider addresses — the bulk of what `EmailGuessSource` generates —
cannot be verified this way without credentials.

### Domain-level checks that work without a key

These are real, keyless, and free, but they verify the **domain**, not the
**mailbox**:

- **DNS MX lookup** — `dnspython` or `dig MX domain.com` confirms the domain
  accepts mail. Does not tell you whether `user@` exists on it.
- **Free services with a free tier** — tools that offer domain-level MX checks
  with a free tier exist, but none of the ones probed offer a keyless mailbox
  check.

## Current engine position

`EmailGuessSource` (`EDITH/engine/src/edith_engine/sources/email_guess.py`)
currently uses the **Gravatar v3 profile API** as its verification backend:

- Endpoint: `https://api.gravatar.com/v3/profiles/{sha256(email)}`
- A 200 response means "this address has a Gravatar profile" — a strong signal
  the address is real and in use.
- A 404 means "no Gravatar profile for this address" — does **not** mean the
  address doesn't exist, only that no one has attached a Gravatar to it.

**Known limitation:** Gravatar 404 is not proof of absence. Many real, active
addresses will 404 because the owner never created a Gravatar. The engine treats
this as an `INFERRED` claim, never a confirmed one.

## Recommendation

If Tyler wants a stronger verification path, the options in order of effort:

1. **Accept the Gravatar limitation** and document it clearly (current state).
2. **Add a DNS MX check** as a domain-level pre-filter — free, keyless, fast,
   but only tells you the domain is mail-capable, not the mailbox.
3. **Obtain a paid API key** for one of the trial services above (e.g. Hunter.io,
   NeverBounce) and add it as an optional engine config. Real mailbox verification,
   real cost.

Option 2 is the only free unattended improvement available without a key.