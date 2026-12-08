# EDITH C1 — Maigret confidence taxonomy

**Decision.** Score each result for evidence that an exact account exists on a platform. A shared handle alone contributes **0** to the claim that two accounts belong to the same person. Treat the weights below as initial ranking weights on a 0–1 scale. Calibrate them against labeled fixtures before interpreting them as probabilities.

## Detection rule and weight

Apply the rows in precedence order. Use `platform_observed` for an exact account supported by first-party evidence and `third_party` when EDITH only has a Maigret inference or a mirror. A dash means no positive account claim. Those two basis names are documented in the delegation plan. The enum and numeric scale for the unreleased engine were unavailable for verification.

| Check type or result | False-positive risk | EDITH `Basis` | Weight | Detection rule |
|---|---|---|---:|---|
| Blocked, unknown, invalid, or confirmed missing | Indeterminate or no positive evidence | — | 0.00 | CAPTCHA, login wall, consent page, rate limit, timeout, upstream failure, or ambiguous redirect yields unknown. A known hard 404, documented missing-user redirect, or recognized soft 404 yields absent. Invalid input and unchecked sites yield no evidence. |
| `is_similar=true` | Very high for exact matching | — | 0.00 | Keep as a lead if it identifies a concrete candidate. The flag comes from site configuration and says nothing about the similarity of a particular result. Score an exact match only after separate verification. |
| Any mode with a first-party structured account object | Low for existence | `platform_observed` | 0.95 | Parse a successful response from the platform's account endpoint. Require an account object and an exact canonical handle under the platform's case rules. A successful search response containing only other accounts earns zero. |
| `message` with account-specific presence and absence markers | Low to moderate | `platform_observed` | 0.80 | Require a first-party profile whose matched marker establishes the exact account, plus configured missing-user markers checked against the response. A search form or error page echo of the query never qualifies. |
| `response_url` with an account-specific presence marker | Moderate | `platform_observed` | 0.75 | Require an original-URL 2xx and an exact account-specific marker. A redirect is neutral unless the site's behavior identifies it as missing or blocked. Some sites redirect valid handles to canonical URLs. |
| `message` with profile-specific presence only, or generic account template with absence checks | Moderate to high | `third_party` | 0.45 | Require a genuine profile template. Template markers can appear on default pages, and presence-only checks have less protection against soft 404s. Generic words and navigation markers earn zero. |
| `status_code` or `response_url` with paired site controls | Moderate | `platform_observed` | 0.60 | A tested first-party endpoint can support a claim when an owned fixture returns 2xx and a missing fixture reliably returns a clear missing response via the same method. A 2xx on a shared shell or landing page fails this check. |
| `status_code` or `response_url` with no paired controls or useful markers | High | `third_party` | 0.20 | A bare 2xx is a lead. This includes status checks that follow a redirect to an unverified landing page and redirect checks with no positive marker. |
| `message` with absence markers only | High | `third_party` | 0.15 | The absence list failed to match. A translated missing-user page, new template, consent wall, or generic page can pass. Keep as a lead only. |
| `message` with no relevant markers, unsupported mode, or insufficient metadata | Very high or unknown | — | 0.00 | Keep a diagnostic reason. Never infer a strong detector from a site name, probe URL, rank, or `Claimed` label alone. |

## Adapter rules

1. **Evaluate the effective site configuration.** Read the resolved `check_type`, `presense_strs` (upstream spelling), `absence_strs`, `similar_search`, and probe settings after engine defaults are applied. A `urlProbe` can point to a first-party API or an intermediary. The displayed URL by itself does not establish where the evidence came from.
2. **Respect checker behavior and classify soft 404s before positive scoring.** The checked upstream code treats empty presence markers as satisfied for many nonempty bodies. `message` checks a presence match and the absence list without a general 2xx gate after upstream error handling. `response_url` disables redirects and requires 2xx plus satisfied presence. EDITH should also veto positive scores on known missing-user bodies and generic/error responses, even when the upstream mode does not check absence strings. HTTP 999 is ambiguous for EDITH's purposes unless the site contract establishes otherwise.
3. **Use metadata that survives the adapter boundary.** The in-process result has `site`, `http_status`, and `is_similar`; it does not populate the response body by default. JSON/NDJSON report generation keeps only `Claimed` results. If a positive marker, exact account object, or paired site controls cannot be verified, do not assign a weight that requires them. Without effective detector metadata, use the zero-weight row.
4. **Deduplicate by underlying platform and canonical handle.** Retain the strongest evidence item per account. A mirror, a second probe, and repeat observations add provenance without increasing the score. Third-party observations cannot inherit a first-party basis from the display URL.
5. **Treat the 47% figure as a catalog diagnostic.** The upstream weak-signal counter adds status-code sites and message sites missing either marker list, then divides by enabled catalog entries. It does not measure live false positives. Evaluate precision separately for each scoring row using deterministic fixtures and report denominator and coverage.

## Offline acceptance cases

| Fixture | Expected outcome |
|---|---|
| HTTP 200 account JSON with the exact canonical handle, then JSON with only a different handle | 0.95 for the exact account; 0 for the other response |
| Real profile and HTTP 200 missing-profile page that both echo the username | Score the verified account; 0 for the known soft 404 |
| HTTP 200 application shell, CAPTCHA, and HTTP 429 | Bare shell stays a lead at most; CAPTCHA and 429 are unknown |
| Missing handle redirects to a known 404 route; valid handle redirects to canonical casing | Missing route yields absent; canonical redirect needs independent exact verification |
| Configured similar-search result marked `Claimed` | Lead only, with 0 exact-account weight |
| First-party account result and two mirror results for the same account | One account score using the strongest evidence; 0 cross-platform identity weight |
| A `Claimed` record containing only a site label and public URL | 0, insufficient detector metadata |

## Sources and verification

- Upstream [checker implementation](https://github.com/soxoj/maigret/blob/main/maigret/checking.py#L785), [request setup](https://github.com/soxoj/maigret/blob/main/maigret/checking.py#L1102), and [report export](https://github.com/soxoj/maigret/blob/main/maigret/report.py#L922) were inspected directly. The checker blob was `67efc2ec85036fedc67ba5333e7ee40f79c01f03`.
- The [site configuration and statistics](https://github.com/soxoj/maigret/blob/main/maigret/sites.py#L710) and [contributor guide](https://github.com/soxoj/maigret/blob/main/CONTRIBUTING.md) document the marker configuration, probe URLs, and weak-signal count.
- **Test output:** research-only deliverable. No live accounts queried and no engine tests run. The table above specifies fixtures for implementation.
- **Risk and open question:** site definitions drift and the weights are uncalibrated. Confirm the engine's scale and `Basis` contract before integration, then pin the checker and catalog versions used for validation.
