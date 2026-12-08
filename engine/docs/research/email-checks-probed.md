# Email registration endpoints already probed

Recorded so a delegate does not spend an afternoon rediscovering that a site is walled.
Verified 2026-12-08 with a random `@gmail.com` address through the engine's SafeClient.

| Endpoint | Outcome | Usable? |
|---|---|---|
| `api.twitter.com/i/users/email_available.json` | `{"valid":true,"taken":false}` | **yes** — row added |
| `www.chess.com/callback/email/available` | `{"isEmailAvailable":true,"reason":"Email Available"}` | **yes** — row added |
| `api.venmo.com/v1/users` | 401, OAuth required | no |
| `imgur.com/signin/ajax_email_available` | 412 security check | no |
| `www.pinterest.com/resource/EmailExistsResource` | 403 Invalid Resource Request | no |
| `replit.com/api/v1/users/email` | 404 HTML shell | no |
| `patreon.com/api/email/available` | 404 | no |
| `spclient.wg.spotify.com/signup/public/v1/account?validate=1` | 200 but no registered/unregistered field; status 1 either way | needs a real registered address to interpret |
| `poshmark.com/vm-rest/users/check_email` | 200 `{"error":{"errorType":"NotFoundError"}}` | **maybe** — needs the registered case confirmed |
| `www.wattpad.com/api/v3/users?email=` | 200 `[]` | **maybe** — needs the registered case confirmed |
| Keybase `lookup.json?email=` | 200, `MISSING_PARAMETER` | no (no email lookup) |

Two lessons for the next batch:

1. Big consumer sites mostly require a session token or captcha; the usable checks are
   second-tier sites, which is why holehe's 121 are what they are.
2. A probe with only an unregistered address is not enough for a row. You must confirm the
   registered answer — with an address you control on that site — or the row will call
   every real address "not registered".
