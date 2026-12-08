> **Scope note (2026-12-08):** the photo, reverse-image and face-matching sections below
> are research only and are **out of scope** for the engine build; image tooling is being
> handled separately. They are kept for reference, not as a backlog.

# OSINT Source Catalog — People Profiling (verified Dec 2026)

Verification: live HTTP probes + vendor pricing/ToS pages on 2026-12-08. `[n]` = source ref at end. `UNVERIFIED` = could not confirm from the vendor itself.

## 0. What changed in 2026 (read first)

- **WhatsMyName is dead as a project.** Repo archived 2026-11-09: *"Final dataset of 691 websites… No longer maintained."* [6] Its JSON still resolves, so anything built on it (blackbird, namechk-likes, many APIs) now runs on a frozen list.
- **Bing Visual Search API retired 2025-08-11** [51]. Microsoft's replacement (Grounding with Bing) is an LLM-grounding product, not reverse image search.
- **Maigret is now 16,654 site entries / 15,676 enabled**, but self-reports that **46.8% of enabled checks are weak-signal** and **38% are status-code-only** [2]. That is your false-positive floor, published by the maintainer.
- **X API is pay-per-use credits, no subscriptions** ("The X API uses pay-per-usage pricing. No subscriptions") [34]. The old $200 Basic / $5k Pro tiers are gone from current docs.
- **HIBP repriced**: Core from $4.39/mo (annual), Pro from $379/mo [17]. Free tier no longer includes breach lookup by API.
- **OpenCorporates API is now £2,250/yr for 500 calls/month** [38] — effectively out of reach for a solo dev.
- **IntelX starts at €3,000/yr** for API access [21] — also out of reach.

---

## 1. USERNAME → accounts

Detection is uniform across all six: **GET the profile URL, then decide existence from (a) HTTP status, (b) an error/absence string in the body, (c) a redirect.** Nobody does authenticated or DOM-level verification. So precision is a function of how many sites use message checks with both presence *and* absence markers.

| Source | In | Out | API / auth | Price | Limits | Precision | Auto | Legal / ToS |
|---|---|---|---|---|---|---|---|---|
| **maigret** [1][2][3] | username, email, URL (`--parse`) | accounts across 15,676 enabled sites (default run = top 500 by traffic), extracted profile fields (name, bio, links) via `socid_extractor`, recursive pivots | No HTTP API; Python lib (MIT), CLI, self-hosted web UI | Free | None imposed by tool; you absorb per-site rate limits | 61.5% message-checks w/ strings; 46.8% weak-signal; 38% status-code-only [2]. Has `--self-check --auto-disable` to prune bad sites | Yes (proxies/Tor, FlareSolverr for CF) | MIT. Each probe is a request to a third-party site → per-site ToS breach is your problem |
| **sherlock** [4][5] | username | accounts across **481** sites (counted from `sherlock_project/resources/data.json`) | No API; Python lib/CLI | Free | None | Message/status/regex rules (`errorType`, `regexCheck`); ships a known-FP site list (easyen, Coderwall, Ghost, Google Developer, Arduino, Tinder, OnlyFans, OK); maintainers' own guidance: "a found result is a candidate, not a confirmation" | Yes | MIT |
| **blackbird** [8] | username **and email** | 600+ platforms + email-registration check | No API; CLI | Free | None | Claims low FP via WMN-derived rules; **but its dataset is `data/wmn-metadata.json` pulled from the now-archived WMN** → will rot | Yes | No SPDX license detected on repo (treat as unlicensed) |
| **social-analyzer** [9] | username | 1000+ sites; per-site 0–100 confidence rating from multiple detection modules | Local REST API + CLI + web app (self-host) | Free | Self-hosted | Rating model is genuinely better than binary; but selenium/tesseract paths are slow and heavy; optional Google/DuckDuckGo keys | Partly (selenium screenshots) | AGPL-3.0 — network-copyleft, matters if you SaaS it |
| **whatsmyname** [6][7] | username | 691 sites | None (JSON dataset) | Free | — | e_code/e_string/m_code/m_string rules; cleanest schema of the lot | Dataset yes | **Archived Nov 2026. Frozen. Do not depend on it for new sites** |
| **namechk** | username / domain | availability across ~100 popular platforms | None | Free web only | — | Shallow list, Cloudflare | **No** | Scraping = ToS breach + CF blocks |

**Verdict.** *Most complete + most maintainable as a library:* **maigret**. MIT, async, DB auto-updates daily from GitHub, embeds cleanly (`import maigret`), 15.7k enabled sites, extracting profile fields and doing recursive pivots — nobody else does the recursion. *Fastest to ship:* sherlock (small, stable, 481 sites). *Do not use:* whatsmyname (archived), namechk (unautomatable).

Speed (ESTIMATE, network-bound): 500 sites ≈ 1–3 min on 20–50 concurrent connections; full 15.7k ≈ 1–3 h and a lot of 403s. Budget residential proxies; datacenter IPs turn ~10–20% of checks into false negatives.

---

## 2. EMAIL → accounts / identity

| Source | In | Out | API / auth | Price | Limits | Precision | Auto | Legal / ToS |
|---|---|---|---|---|---|---|---|---|
| **Gravatar v3** [13] | email, md5, sha256, **or username** | `display_name`, `description`, `job_title`, `company`, `location`, `avatar_url`, **`verified_accounts[]`** (service + URL, e.g. WordPress, X) | `GET https://api.gravatar.com/v3/profiles/{id}` — **no auth** | Free | Unpublished; be polite | Very high: it is self-published and account links are *verified* by Automattic | Yes | Public data, Automattic ToS. Best free email→social pivot that exists |
| **holehe** [11] | email | which of ~121 sites have an account, via forgot-password flow (no email sent to target) | Python lib, no API | Free | — | Good on big sites; **repo last pushed 2024-09-10** → 27 months unmaintained, many modules rotted | Yes | GPL-3.0. Password-reset enumeration violates most platforms' ToS; expect bans |
| **Epieos** [12] | email, phone | Google/GAIA account, registered services, breach exposure, phone carrier, "related identities" | Yes — API on Pro+ | Free 5/mo; €19/100; €49/500 + API; €149/2000 + API | Monthly quota | High (does the same enumeration server-side, maintained) | Yes (API) | Paid; they carry the ToS risk, you carry GDPR purpose-limitation |
| **GHunt** [14] | email (Google account) | GAIA ID, display name, profile photo, YouTube channel, Maps reviews, Calendar, Play Games, Drive/Docs presence | No official API; internal `batchexecute` | Free | — | High when it works; breaks on Google changes | **Semi** — needs your own Google session cookies (companion extension) | Violates Google ToS; account-ban risk; unauthorized-access exposure in some jurisdictions |
| **Hudson Rock (Cavalier)** [15] | email, username, domain | infostealer infection record: machine/user, malware family, date, #corporate & #user services | `GET cavalier.hudsonrock.com/api/json/v2/osint-tools/search-by-email` — **no key** | Free tier; paid API | Unpublished | Medium-high (their data) | Yes | Free-tools tier; commercial redistribution needs a license |
| **XposedOrNot** [16] | email | breach names + analytics (industry, data classes, year, password-risk) | `GET api.xposedornot.com/v1/check-email/{email}` — **no key** | Free; xonAPI+ from $9/mo | **2/s, 25/h, 100/day** per IP | Medium (coverage smaller than HIBP) | Yes | Free, no key. Best free breach-metadata endpoint |
| **HIBP** [17][18] | email | breach names, dates, data classes | Yes, `hibp-api-key` | **Core 1 $4.39/mo** (10 RPM, 1 domain); Pro from $379/mo | 10 RPM floor | High (curated, 1,060 breaches / 18B addresses) | Yes | **ToS problem**: search is limited to a "Permitted Purpose"; prohibits searching addresses "not submitted to you… in order to contact or market", and third-party/on-behalf-of searches. Not licensed as a people-search API. Attribution required |
| **DeHashed** [19] | email, username, phone, name, address, IP | raw breach records incl. addresses & phones | Yes | ~$29.99/mo Plus (third-party report); $0.02/query overage | 100 searches/day (Plus) | Medium (raw, un-deduplicated) | Yes | Sells PII; GDPR/CCPA exposure sits with you |
| **LeakCheck** [20] | email, username, keyword | breach records + source | Yes, 3 RPS | $2.99/24h (15 q); $9.99/mo (200/day); $69.99 lifetime (400/day) | 200–400/day | Medium | Yes | Sells PII |
| **Intelligence X** [21] | email, phone, domain, BTC, IBAN, SSN, etc. | leaks, pastes, whois, darknet, phonebook | Yes | **€3,000/yr (Researcher, fair-use API) → €20,000/yr**; free = 50/day, no API | 500/day paid | Medium | Yes but priced out | Contract-only; API resale restricted |
| **Snusbase** [22] | email, username, name, last-IP, hash | breach records | Yes for members | **Login-gated, price not public** | 2,048 req/day | Medium | Yes | Sells PII |

### 2b. Email → username / identity via public artifacts (all free, all verified live)

| Vector | Endpoint | What you get | Caveats |
|---|---|---|---|
| **PGP: keys.openpgp.org** [23] | `GET /vks/v1/by-email/{email}` | Public key, UIDs, sometimes photo UID | **Only returns keys whose email was verified (opt-in)** — 404 otherwise. Highest-trust signal when present |
| **PGP: keyserver.ubuntu.com** [24] | `GET /pks/lookup?op=get&search={email}` | Key + UIDs | No verification — UID is a self-claim, trivially forged |
| **Proton keyserver** | WKD/`api.protonmail.ch` | Key for Proton addresses | UNVERIFIED in 2026 |
| **GitHub commit email** [25] | `GET /search/commits?q=author-email:{email}` | Commits → repo → **author login** → name, avatar, other repos | Works unauthenticated at 10 req/min search. *This is the single most reliable free email→username link.* `author-name:` + `author-email:` combines |
| **GitHub user search by email** | `/search/users?q=email:…` | **Nothing** — qualifier unsupported, returns 0 | Confirmed dead end |
| **PyPI** [26] | `GET /pypi/{pkg}/json` → `info.author_email` / `maintainer_email` | Real emails, often unmasked (e.g. `requests` exposes 3) | Requires pkg→maintainer direction, or scan packages by author |
| **GitLab** [27] | `/api/v4/users?username={u}` | `public_email` (usually empty), name, avatar; commit emails leak in project history | Unauthenticated OK |
| **npm** | `registry.npmjs.org/-/user/...` | **401 / no email exposed** | Dead end |
| **Signup-flow enumeration** | per-site forgot-password | account exists (and sometimes masked hints) | This is holehe/Epieos; ToS-hostile per site |

---

## 3. PHONE → identity

| Source | In | Out | API / auth | Price | Limits | Precision | Auto | Legal / ToS |
|---|---|---|---|---|---|---|---|---|
| **libphonenumber** [28] | number | validity, E.164, region, **original** carrier, line type, timezone, geocoding (city-ish) | Offline library (Java/C++/JS/Python ports) | Free, Apache-2.0 | None | High for format/validity; **carrier data is porting-stale** (metadata update lag, no portability DB) | Yes, offline | None |
| **Twilio Lookup** [29] | number | line type $0.008, line status $0.007, **caller name (US only) $0.01**, SMS pumping risk $0.025, SIM-swap/reassigned (tiered, down to $0.0015), Identity Match $0.10 | Yes, Basic auth | Per-query, no minimum | Account-level | High; only real caller-name source a dev can buy | Yes | Twilio AUP; using lookup for eligibility/FCRA decisions or without consent is restricted |
| **NumVerify** [30] | number | valid, carrier, line type, country/location | Yes, key | Free 100/mo; $14.99/5k; $59.99/50k; $129.99/mo | 100/mo free | Medium — carrier/location spotty outside US/EU | Yes | apilayer ToS |
| **AbstractAPI** [31] | number | valid, carrier, line type, location, messaging, registration, risk | Yes, key | Free 100 total; Starter $17/mo (~60k/yr) | 3 req/s | Medium | Yes | Standard API ToS |
| **Truecaller** [32] | — | **No lookup API.** Only consent SDKs: the *user* verifies their own number in their app | SDK only | n/a | n/a | n/a | **No** | Reverse-engineering the app / unofficial endpoints = ToS breach + CFAA-adjacent |
| **Sync.me** | — | Consumer caller-ID app; **no API**; development effectively abandoned | None | n/a | n/a | Low | No | — |
| **PhoneInfoga** [33] | number | carrier/line type/format + Google-dork footprint links + scanners | Self-hosted REST API | Free | — | **Low.** It's a wrapper: usefulness = your dorks, and outputs are noisy | Yes | GPL-3.0; Google dorking violates Google ToS |

**What works with zero paid keys:** libphonenumber (fully offline), NumVerify/AbstractAPI free tiers (100 lookups), PhoneInfoga (dorks). Everything else that claims caller-name resolution is either US-only paid (Twilio) or a consent SDK (Truecaller). There is no legitimate open path from an arbitrary number to a name.

---

## 4. NAME → people

| Source | In | Out | API / auth | Price | Limits | Precision | Auto | Legal / ToS |
|---|---|---|---|---|---|---|---|---|
| **GitHub user search** [25] | name (`fullname:`), location, language, followers | logins, repos, commit emails, org | Yes, REST | Free | 10 search req/min unauth, 60 core/hr; 30/min auth | High (self-published) | Yes | Fine within API |
| **LinkedIn** [35] | — | **No self-serve people search.** Partner Program only, for incorporated companies; profile data only with member consent | Partner API | n/a | n/a | n/a | **No** | Scraping breaches the User Agreement; hiQ/Bright Data line of cases: public scraping survived CFAA but *contract* claims survived too. Account bans routine |
| **X / Twitter** [34] | username, name | profile, posts | Yes, v2 | **Pay-per-use credits, no subscriptions**; per-endpoint rates only in console; small free credit grant | Endpoint-specific | High | Yes | Developer terms restrict bulk redistribution |
| **Facebook / Instagram** | — | No name/profile search API; Graph API covers only assets you own | Graph API | Free | — | n/a | **No** | Scraping = ToS breach + active litigation |
| **Voter files** [45] | name + address/DOB | DOB, address, party, turnout history | No API — per-state purchase, usually CSV | **Free → $37,000** depending on state (Jul 2026) | State law | High (official) | No (manual procurement) | State statutes restrict commercial use & harassment; some states redact |
| **County assessor / property** | name or address | owner, sale history, parcel, mailing address | Some publish ArcGIS REST/GeoAPI | Free | Varies | High | Sometimes | Public records; bulk re-publication often restricted |
| **PACER** [36] | name, case no. | dockets, filings, parties | Yes (PACER API / RECAP) | $0.10/page, **capped at 30 pages ($3.00)/doc**; waived if quarterly < $30 | — | High | Semi (auth + fees) | Court rules on sealed docs |
| **CourtListener / RECAP** [37] | name, case | opinions + crowdsourced dockets | Yes, REST | Free (token) | ~5k/hr authenticated (UNVERIFIED exact) | High | Yes | Free, open |
| **OpenCorporates** [38] | company, officer | officers, registered addresses | Yes | **£2,250/yr for 500 calls/mo**; £6,600/yr for 2,500 | 200–1,000 calls/day | High | Yes but unaffordable | ODbL share-alike; free only for public-benefit projects |
| **SEC EDGAR** [39] | name, company, CIK | filings, **Form 3/4 insider holdings**, business addresses | Yes, free, `User-Agent` required | Free | 10 req/s | High | Yes | Public domain-ish; respect fair-access |
| **Whitepages Pro** [40] | name, address, phone | person + property records | Yes | **$0.35/query one-time (100–2,500 packs); $0.15–0.22/query monthly; 50-query free trial** | Tiered; 429s free | Medium-high | Yes | FCRA: not for eligibility decisions (credit/insurance/employment) |
| **People Data Labs** [41] | name, email, phone, company, LinkedIn | full person profile **incl. contact info on paid** | Yes | Free 100 credits/mo (**no contact fields**); Pro self-serve **~$0.20–0.28/profile** | Credit-based | High | Yes | Acceptable-use policy; no FCRA use |
| **FullContact** | email, name | enrichment (demographics, social) | Yes | Acumen from $99/mo; Enrich = contact sales | — | High | Yes | Contract |
| **TLO / TLOxp (TransUnion)** [43] | name, address, SSN-fragment | 10,000+ sources, API/batch | Yes | Enterprise contract | — | High | No | **Permitted-purpose + licensed-investigator only; FCRA/GLBA** |
| **Pipl** | name, email, phone | identity graph | Enterprise API | Contract | — | High | No | Enterprise ToS (rev. Oct 2026) |
| **Spokeo** | name, address, email | people profiles | **No public API** | Consumer subscription | — | Low-med | **No** | Scraping = ToS breach |
| **BeenVerified** | — | **No lookup API** — their "API" is OAuth self-present (user shares their *own* verified identity) | OAuth | n/a | n/a | n/a | **No** | — |
| **Obituaries** (Legacy.com, Find a Grave) | name | death date, age, city, surviving relatives | **No API** | Free web | — | Medium-high (great for DOB/city/kin) | **No** (scrape) | ToS |
| **GDELT** [46] | name/keywords | global news articles, tone, entities | Yes, free | Free | **1 request / 5 s** | Medium (namesake collisions) | Yes | Free |
| **News archives** (NewsAPI, Event Registry) | name | articles | Yes | Paid | — | Medium | Yes | Contract |

**Which a solo dev can actually buy:** Whitepages Pro ($0.35/query, no subscription), PDL (self-serve credits), FullContact Acumen ($99/mo), Twilio (per-query), Whoxy, HIBP. **Not buyable:** TLO, Pipl, IntelX, OpenCorporates, LinkedIn, Spokeo/BeenVerified (no product exists). **Scraping-only:** Spokeo, BeenVerified, obituaries, LinkedIn, Yandex.

---

## 5. PHOTO → identity / location

| Source | In | Out | API / auth | Price | Limits | Precision | Auto | Legal |
|---|---|---|---|---|---|---|---|---|
| **Google Vision — Web Detection** [47] | image URL / base64 | pages containing the image, matching images, entities, best-guess label | Yes, API key/SA | **First 1,000 units/mo free, then $3.50/1,000** | Per-project quota | Medium — finds *pages*, not identity | Yes | Generic image search, no biometric template → outside BIPA |
| **Google Lens** | image | visual matches, "about this image", source pages | **No official API**; only via scrapers (SerpApi Lens endpoint [57]) | SerpApi credit plans (price UNVERIFIED) | Scraper-dependent | Medium-high | Via 3rd party | Google ToS prohibits scraping; SerpApi sells the bypass |
| **Yandex Images** | image | best-in-class face & location matches | **No API**; captcha wall | Free web | — | High for faces/places | **No** | ToS; captcha |
| **Bing Visual Search** | — | **DEAD — retired 2025-08-11** [51] | — | — | — | — | No | — |
| **TinEye** [48] | image | exact/near-duplicate matches, first-seen dates | Yes, API key | **$200/5k images ($0.04/search); $300/10k; $1,000/50k; no monthly fee** | Purchase-based | High precision, low recall for faces | Yes | Clean commercial ToS |
| **PimEyes** [49] | face photo | face matches + source pages | **No public API**; "OSINT by PimEyes" is a sales-led institutional product | Consumer from ~$29.99/mo; Deep Search add-on $6.99/wk / $59.99/yr; tiers by searches/day (10 free, 75, 125, ∞) | Searches/day | High (face) | **No** (captcha, subscription, no API) | **Biometric.** BIPA (IL) $1,000–5,000/violation; GDPR Art. 9; EU AI Act Art. 5(1)(e) bans untargeted face scraping to build FR databases (in force 2025-02-02) [54] |
| **FaceCheck.ID** [50] | face photo | face matches + URLs | **Yes, paid API** | $19/150 credits (50 searches, $0.38 ea) → $597/10,000 credits ($0.18 ea) | Credit-based | Medium-high | Yes | Same biometric law exposure; their own ToS shift liability to you |
| **EXIF (exiftool)** | file | camera, lens, serial, GPS, timestamps, software | Offline lib | Free | None | High **when present** | Yes | Metadata is often personal data (GDPR) |
| **GeoCLIP** [52] | image | lat/long estimate from CLIP-aligned embeddings | Offline model (PyPI `geoclip`) | Free | GPU helpful | **Low-medium: country→region at best, rarely city**; useless for street | Yes | Open model license |

**Face-matching price reality:** consumer face search is subscription-only with captcha (PimEyes) or credit-based with an API (FaceCheck.ID, ~$0.18–0.38/search). There is no cheap, API-first, legally-clean face search. Google Vision finds *where an image appears*, not *who it is* — at $3.50/1k it is the only one you can put in a pipeline without a legal review.

**Legal red lines:** EU AI Act Art. 5(1)(e) — prohibited practice, applicable since 2025-02-02 — bans creating facial-recognition databases by untargeted scraping of internet/CCTV images [54]. Illinois BIPA requires written consent for face geometry, private right of action at $1,000 (negligent) / $5,000 (intentional) per violation; Texas CUBI and Washington HB 1493 add state analogues. GDPR treats biometric templates as Art. 9 special-category data — you need an explicit lawful basis, and "legitimate interest" is very hard to sustain for a people-search product.

---

## 6. CROSS-CUTTING

| Source | In | Out | API / auth | Price | Limits | Precision | Auto | Notes |
|---|---|---|---|---|---|---|---|---|
| **RDAP** | domain | registrar, created/updated/expiry, status, nameservers, sometimes registrant (mostly redacted) | Yes, free, no auth (`rdap.verisign.com`, `rdap.org`) | Free | Per-registry | High for dates, **near-zero for owner post-GDPR** | Yes | Always try RDAP before WHOIS; port 43 WHOIS is being retired |
| **Whoxy** [53] | domain / email / name / company | WHOIS, **WHOIS history**, **reverse WHOIS** | Yes, key | **$10/5,000 WHOIS; $25/5,000 history; $50/5,000 reverse**; pay-as-you-go, no monthly fee | Credit packs | Medium (redaction), but history + reverse are unique | Yes | **Reverse WHOIS by email is the highest-leverage domain pivot you can buy** |
| **JSON-LD `sameAs`** | URL | declared social/profile links (`Person`, `Organization`) | No API — parse HTML | Free | — | High (self-declared, machine-readable) | Yes | Crawl about/contact/team pages; also `og:*`, `rel=me`, `twitter:creator` |
| **Social bio/link mining** | profile URL | name, location, employer, pronouns, follower count, outbound links (Linktree, personal site) | No API (per-site) | Free | — | Med-high | Yes | maigret's `socid_extractor` already does this generically |
| **Breach metadata** | email | breach, date, data classes | See §2 (HIBP/XON) | — | — | Medium | Yes | Metadata only — never the records |
| **Gravatar hash** | email → md5 (legacy) / **sha256 (current)** | avatar + profile | `avatar/{hash}`, `api.gravatar.com/v3/profiles/{hash}` | Free | — | High (exact hash match = same email) | Yes | sha256 is what the v3 API returns as `hash`; use it as the canonical avatar key |
| **Avatar fingerprint** | image | pHash/dHash | Offline (imagehash, PIL) | Free | — | **High precision when exact/near-exact**; near-zero when the user re-crops | Yes | Same pHash across 3 sites ≈ strong identity edge; store the hash, not the image |
| **PGP key fingerprint** | key | UIDs, signatures, cross-signing | Keyservers | Free | — | High (self-asserted, but cryptographic continuity) | Yes | Same key on GitHub + email signature + forum = strong link |

**Pivot graph that actually works** (edge types, strongest first): `exact email` > `exact phone (E.164)` > `same PGP fingerprint` > `same avatar pHash` > `same Gravatar hash` > `commit email` > `username string` > `name + city`. Materialize edges with a source + timestamp; never collapse two weak edges into an identity claim.

---

## 7. Ranked: top 10 by information gain per unit of engineering effort

| # | Source | Why it ranks here | Effort |
|---|---|---|---|
| 1 | **maigret** (library) [1] | 15.7k sites + profile-field extraction + recursive pivots out of one `pip install`; MIT; MIT-licensed DB auto-updates | 1 day to wrap |
| 2 | **Gravatar v3** [13] | Free, no auth, email/hash/username → name, job, company, location, **verified account URLs**. Highest signal-per-request in the entire catalog | 1 hour |
| 3 | **GitHub API** [25] | `search/commits?author-email=` gives email→login→name→org→other repos. Free, documented, 10 req/min | 2 hours |
| 4 | **XposedOrNot** [16] | Free breach metadata, no key, 100/day — enough for per-target enrichment; tells you *where* an email was used | 1 hour |
| 5 | **Hudson Rock** [15] | Free, no key: is this email/username on a stealer-infected machine? Wildly high value when it hits, and it's metadata, not logs | 1 hour |
| 6 | **libphonenumber** [28] | Offline, deterministic, Apache-2.0. Removes an entire class of junk input before you spend money on Lookup | 2 hours |
| 7 | **RDAP + Whoxy** [53] | Domain→registrant/history/reverse-WHOIS for $10/5k. Turns an email into a portfolio of domains | 4 hours |
| 8 | **HIBP Core 1** [17] | $4.39/mo for curated breach metadata at 10 RPM. Read the ToS first (§7 danger list) | 2 hours |
| 9 | **Whitepages Pro** [40] | $0.35/query with **no subscription** and a 50-query free trial — the only US name→address/phone product a solo dev can buy without a sales call | 4 hours |
| 10 | **SEC EDGAR + CourtListener** [39][37] | Free, high-precision legal/financial anchor records for name→entity→address | 1 day |

**Honorable mentions that lose on effort/economics:** Epieos Pro (€49/mo — best single email pivot, but you're renting someone else's enumeration and the liability), PDL (free tier hides contact fields; $0.20/profile is fair once you have budget), TinEye ($200 minimum buy-in), PimEyes (no API + legal exposure).

---

## 8. Dangerous / ToS-violating to automate

| Target | Why |
|---|---|
| **holehe-style signup enumeration at scale** | Every probe is a password-reset request against a third party that forbids it. Bans escalate to IP/ASN blocks; several sites now treat it as unauthorized access. Epieos/OSINT Industries absorb this risk for money — that's what you're paying for |
| **GHunt** | Drives Google's internal `batchexecute` with *your* session cookies. Clear Google ToS breach, ban risk on the account you log in with, and "access without authorization" arguments in some jurisdictions |
| **LinkedIn anything** | No people-search API exists for you. Scraping breaches the User Agreement; hiQ/Bright Data killed the CFAA theory but contract claims survived, and LinkedIn bans aggressively. Do not build a dependency here |
| **Yandex / Google Lens scraping** | Captcha walls plus explicit ToS bans; you'd be buying SerpApi credits to launder it |
| **PimEyes / FaceCheck.ID automation** | Biometric processing. BIPA private right of action ($1k–$5k/violation), GDPR Art. 9, and **EU AI Act Art. 5(1)(e)** which bans untargeted facial-image scraping outright (in force since 2025-02-02). This is the one category where the legal risk dwarfs the product value |
| **Truecaller unofficial API / app RE** | No lookup API exists; the workaround is credential/app reverse engineering → ToS + CFAA-adjacent |
| **Spokeo / BeenVerified scraping** | No API; pure ToS breach, and they litigate |
| **HIBP as a people-search backend** | ToS limits searches to a "Permitted Purpose", forbids searching on behalf of third parties, and forbids querying addresses not submitted to you in order to contact/market. A people-profiling engine is outside that grant |
| **Snapshotting Snusbase/DeHashed/IntelX contents** | Resale/redistribution clauses; and you'd be warehousing breach contents, which is out of scope here and a GDPR nightmare |
| **Voter-file re-publication** | State statutes restrict commercial use and harassment; several states require destruction/audit |

---

## 9. Realistic ceiling of open sources

Honest numbers for a *typical* adult in a Five Eyes country, using only the sources above, legal, no breach contents:

**(a) Username → real name — 40–70% (active users), 5–15% (deliberately pseudonymous).**
Works when: the handle is reused across ≥3 sites and one of them leaks a name (Gravatar, GitHub, Etsy, a forum profile, a personal site's JSON-LD). Dies when: the handle exists only on Reddit/X/Discord with no cross-links, or the person uses a distinct handle per site. The binding constraint is not coverage — maigret's 15.7k sites is plenty — it's that bios are free text and 47% of checks are weak-signal, so you get *candidates* and must corroborate.

**(b) Email → identity — 30–60%.**
High when: Gmail + Gravatar + GitHub commits + ≥1 breach. ~0% when: a fresh Proton/Fastmail address used only for banking, never in a breach, no Gravatar, no commits. The Google path (GHunt) is the strongest single link and the least legal to automate.

**(c) Phone → identity — 10–25% (US), ~0% elsewhere for prepaid/eSIM.**
Only two real mechanisms: US caller-name via Twilio ($0.01, landline/VoIP-biased, useless for mobiles) and breach records that happen to carry a number. Truecaller's graph is consent-gated and closed. Do not promise phone→name.

**(d) City — 50–75%.**
Cheap and usually right: self-declared location (Gravatar, GitHub, X), timezone from commit timestamps, language/locale, breach geo, employer HQ, IP-derived geolocation (city-level only, frequently VPN-poisoned). Treat as "plausible metro area", not a fact.

**(e) Street address — 5–15%, and only via paid/legal channels.**
Requires an exact name+state match against Whitepages Pro / PDL / property records, or a voter file. There is *no* free path from username/email to a street address in 2026, and GDPR-era WHOIS redaction killed the old domain shortcut. Anything that claims otherwise is selling you stolen data.

Corollary: **the pipeline's job is not to find the person, it's to rank candidate identities and show the edges that support each.** Precision at the identifier level (exact email/phone/PGP/avatar hash) is achievable; precision at the "this is definitely the human" level is not.

---

## 10. Credible confidence story per source

Three tiers, and they are not interchangeable — store the tier as a field, because it changes what you're allowed to claim downstream.

| Tier | Definition | Sources | What it supports |
|---|---|---|---|
| **Self-published** | The subject (or their account) asserts it | Gravatar profile, JSON-LD `sameAs`, GitHub profile fields, PGP UID, social bios, personal site | "The account claims X." High confidence in the *claim*, zero in its truth. Cannot alone link two accounts |
| **Third-party claim** | An intermediary asserts it about the subject | Breach records (HIBP/XON/LeakCheck/DeHashed), Hudson Rock, data brokers (PDL/Whitepages/FullContact), news/GDELT, court dockets | "A record exists linking X to Y." Match quality decides: exact email/phone is strong; name+city is weak; name alone is noise |
| **Corroborated** | ≥2 independent sources agree on the *same identifier* | PGP fingerprint seen in key + commit + forum signature; identical avatar pHash on 3 profiles; same email in Gravatar + GitHub commits + breach | "These accounts are one actor." This is the only tier that should produce an identity merge |

Scoring guidance that survives contact with data:
- Weight the **match key**, not the source count: exact-email > exact-E.164 phone > same PGP fingerprint > same avatar pHash > username string > name+city > name.
- Multiply by source reliability, don't average: HIBP 0.9, Gravatar 0.95 (for "as claimed"), XON 0.7, LeakCheck/DeHashed 0.6, Hudson Rock 0.7, data brokers 0.7–0.8, maigret hit (message check w/ both strings) 0.8, maigret hit (status-code-only) 0.4.
- A single weak-signal maigret hit + a name match is **not** a link. Two independent weak hits (different sites, different check types) on the same identifier is a candidate; add a hash or PGP match to promote.
- Record negative evidence too (`checked`, `not_found`, `blocked`) — "not on GitHub" is a real datum when you later score a candidate.

---

## Verification notes / UNVERIFIED

- Counted directly: sherlock 481 sites, WMN 691, maigret 15,676/16,654, blackbird 600+ (README; dataset = WMN-derived).
- Live-probed: Gravatar v3 (200 + `verified_accounts[]`), XON (breach array), HIBP (401 without key), Hudson Rock (JSON, no key), keys.openpgp.org (404 for unverified email), keyserver.ubuntu.com (200), GitHub `search/commits` (200, 10/min), `search/users?email:` (0 results), PyPI emails, GitLab users, Verisign RDAP, SEC EDGAR, GDELT (rate-limited), npm user endpoint (401).
- **UNVERIFIED:** Epieos exact API quotas (pricing from a third-party review, site is JS/anti-bot); DeHashed exact plan (third-party); Snusbase price (login-gated); PimEyes USD list price (geo-gated; $29.99/mo per third party, $6.99/wk deep-search add-on from their App Store page); SerpApi Lens pricing; Proton keyserver; CourtListener exact throttle; Sync.me status; X per-endpoint rates (console-only).
- Prices are list prices as displayed on 2026-12-08 and exclude tax/FX.

## Refs

[1] https://github.com/soxoj/maigret · [2] https://github.com/soxoj/maigret/blob/main/sites.md · [3] https://github.com/soxoj/maigret/blob/main/CHANGELOG.md · [4] https://github.com/sherlock-project/sherlock · [5] https://github.com/sherlock-project/sherlock/blob/master/sherlock_project/resources/data.json · [6] https://github.com/WebBreacher/WhatsMyName · [7] https://raw.githubusercontent.com/WebBreacher/WhatsMyName/main/wmn-data.json · [8] https://github.com/antoniaci/blackbird · [9] https://github.com/qeeqbox/social-analyzer · [11] https://github.com/megadose/holehe · [12] https://osintbench.com/tools/epieos/ · [13] https://docs.gravatar.com/api/profiles/ · [14] https://github.com/mxrch/GHunt · [15] https://www.hudsonrock.com/ · [16] https://xposedornot.com/api_doc · [17] https://haveibeenpwned.com/Subscription · [18] https://haveibeenpwned.com/TermsOfUse · [19] https://osintbench.com/tools/dehashed/ · [20] https://leakcheck.io/pricing · [21] https://intelx.io/product · [22] https://snusbase.com/ · [23] https://keys.openpgp.org · [24] https://keyserver.ubuntu.com · [25] https://docs.github.com/en/rest/search · [26] https://pypi.org/pypi/requests/json · [27] https://docs.gitlab.com/ee/api/users.html · [28] https://github.com/google/libphonenumber · [29] https://www.twilio.com/en-us/user-authentication-identity/pricing/lookup · [30] https://numverify.com/pricing · [31] https://www.abstractapi.com/api/phone-validation-api · [32] https://docs.truecaller.com/ · [33] https://github.com/sundowndev/phoneinfoga · [34] https://docs.x.com/x-api/getting-started/pricing · [35] https://developer.linkedin.com/ · [36] https://pacer.uscourts.gov/help/faqs/how-much-does-it-cost-access-documents-using-pacer · [37] https://www.courtlistener.com/api/rest/v4/ · [38] https://opencorporates.com/pricing/ · [39] https://www.sec.gov/os/accessing-edgar-data · [40] https://www.whitepages.com/pro-api/pricing · [41] https://www.peopledatalabs.com/blog/post/understanding-pricing-at-pdl · [43] https://www.transunion.com/industry/investigations-legal · [45] https://ballotpedia.org/Availability_of_state_voter_files · [46] https://api.gdeltproject.org/api/v2/doc/doc · [47] https://cloud.google.com/vision/pricing · [48] https://services.tineye.com/TinEyeAPI · [49] https://pimeyes.com/en/premium · [50] https://facecheck.id/Buy · [51] https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement · [52] https://github.com/VicenteVivanco/GeoCLIP · [53] https://www.whoxy.com/ · [54] https://artificialintelligenceact.eu/article/5/ · [57] https://serpapi.com/google-lens-api
