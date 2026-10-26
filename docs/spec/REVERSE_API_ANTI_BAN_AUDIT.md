# Microsoft Reverse API Anti Ban and WAF Risk Audit

**Audit date:** 2026-10-26  
**Scope:** `auth_flow.py`, `harvester.py`, `balance_adapter.py`, `jitter.py`, and `transport.py`, with the balance-check coordinator reviewed where its concurrency and failure handling affect those components.  
**Purpose:** identify reliability and account safety risks in the current Microsoft sign-in and balance lookup flow. This is a source review, not a live test against Microsoft or Akamai.

## Executive summary

The implementation has useful protections: browser harvesting uses a semaphore, the service limits slow authentication operations, the browser and curl-cffi transport share the same configured Chrome 131 User-Agent, 429 errors carry an integer `Retry-After` when available, expired payment tokens are refreshed once, and browser-visible restriction/MFA/CAPTCHA states stop the login flow.

The current controls do not establish a safe request rate across accounts or application instances. Random delays are per operation and are not a rate limiter. A batch can still fan out up to ten balance checks, each issuing requests, while three full logins can proceed at once. A 429 becomes a failed result, but no shared cooldown prevents the next batch from immediately retrying. HTTP 403 is not consistently treated as a WAF/security challenge: payment requests map it to generic authentication failure, while token acquisition maps it to token expiry and can initiate another login.

The strongest security finding is in the manually followed AMC JWT redirect chain: cookies are passed to each response `Location` without checking its origin. A redirect to an untrusted host could receive Microsoft session cookies. This deserves remediation ahead of tuning request timing.

Do not interpret User-Agent or TLS fingerprint matching as a means to defeat WAF controls. Header/TLS coherence is only a compatibility observation; challenge responses should be treated as a stop signal, not worked around. The safest long term option is an approved Microsoft API and documented authorization flow.

## Findings

### F-01 — High: Redirect destinations can receive harvested session cookies

`MicrosoftAuthFlow.exchange_amc_jwt` starts at `account.microsoft.com`, then assigns the raw `Location` header to `current_url` and sends the full `merged_cookies` dictionary on the next request. The loop permits up to five hops, with no scheme, host, or origin allowlist. A hostile or compromised redirect response could therefore cause authenticated Microsoft cookies to be sent to an unrelated origin. A similar single-hop follow-up in `authenticate_credentials` resolves a continuation URL and sends the combined cookies without validating the resulting origin.

**Evidence:** `auth_flow.py:110-127` and `auth_flow.py:163-179`.

**Mitigation:** validate every redirect as HTTPS and against an explicit allowlist of Microsoft authentication/account hosts before forwarding any cookies; reject user-info, unexpected ports, and non-HTTPS destinations. Prefer origin-scoped cookie jars over manually attaching a flat cookie dictionary. On rejection, stop the flow and clear or retain credentials only according to the app's normal encrypted-session policy. Add mocked tests for absolute external redirects, protocol-relative redirects, downgrade URLs, and valid Microsoft redirects.

### F-02 — High: No shared cooldown after 429 or WAF 403

The service schedules all distinct account IDs through `asyncio.gather`. It has an outer concurrency limit of ten and a slow-operation semaphore of three. The slow semaphore is held around `_perform_full_login` only; token acquisition after login and normal balance/address calls are outside it. More importantly, neither the service nor the transport has a shared rate limiter or a cooldown keyed by host. Each API call may have a short jitter, but simultaneous tasks still overlap, and a later batch starts immediately after a 429.

**Evidence:** `balance_check_service.py:25-36,75-80`; `balance_adapter.py:190-206,219-255`; `harvester.py:35-48`.

**Mitigation:** introduce one shared per-host request budget covering login, token, balance, and profile endpoints, not just full logins. Make 429 establish a cooldown that all in-flight and future work observes. Honor `Retry-After` safely, including HTTP-date form, and apply bounded exponential backoff with additional random spread only when retry is permitted. Do not automatically replay credential submissions or challenge flows. Make batch work consume a bounded queue so creating a large `gather` does not enqueue an unbounded number of ready requests. Persist a retry-after/blocked-until state so repeated UI actions cannot defeat the cooldown.

### F-03 — High: 403 challenge and denial handling can trigger inappropriate reauthentication

`_request_json` maps 401 to `TokenExpiredError`, 429 to `RateLimitedError`, and all other non-2xx responses (including 403) to `AuthenticationError`. `BalanceCheckService` marks every `AuthenticationError` as `NEEDS_REAUTH`. A 403 can represent a WAF denial, policy restriction, or other non-token issue, so classifying it as invalid credentials can prompt an avoidable fresh login. Conversely, `acquire_pifd_token` maps any 403 to `TokenExpiredError`; `fetch_balance` then attempts a full login after another token request fails. That can increase authentication traffic while Microsoft is actively denying requests.

**Evidence:** `balance_adapter.py:103-116,223-241`; `auth_flow.py:141-160`; `balance_check_service.py:44-58`.

**Mitigation:** distinguish token expiry (401 or a verified expired-session signal) from access denial and WAF/challenge responses. Model a dedicated blocked/challenge outcome that marks the account or host as requiring operator review and suppresses automatic retries/login. On any 403 or recognizable challenge page, stop the current account flow and activate the shared host cooldown. Keep response-body and header diagnostics sanitized; never record challenge cookies or tokens.

### F-04 — Medium: `Retry-After` parsing is incomplete and does not drive scheduling

Both rate-limit handlers accept only an integer `Retry-After`. The standard HTTP-date form is discarded, and missing or malformed values produce no delay. The raised exception carries the delay, but the service only records `FAILED`; it does not schedule a retry or suppress subsequent requests.

**Evidence:** `auth_flow.py:34-41`; `balance_adapter.py:106-112`; `balance_check_service.py:52-54`.

**Mitigation:** parse both delta-seconds and HTTP-date values, clamp unreasonable values to an operational maximum without retrying earlier than the server requested, and propagate a host-level not-before time. When the header is absent or malformed, use a conservative local backoff and stop after a bounded retry budget. Keep retry scheduling outside the request call and avoid retry storms.

### F-05 — Medium: Browser/curl identity is partly aligned, but coherence is unverified

Both Patchright and `CurlCffiTransport` use the shared `DEFAULT_CHROME_USER_AGENT`, currently Chrome 131 on Windows, and curl-cffi impersonates `chrome131`. This prevents a simple User-Agent version mismatch in the checked configuration. However, Patchright emits browser-managed headers such as client hints and uses its own TLS/network stack; curl-cffi independently emulates a TLS/browser profile. The code does not define or test a unified client-hint set, locale, timezone, or transport profile. The pinned Chrome 131 identity may also become stale over time. The source review cannot establish the actual on-wire fingerprints, which depend on deployed library and browser versions.

**Evidence:** `transport.py:78-107`; `harvester.py:84-93`.

**Mitigation:** do not handcraft client hints or rotate fingerprints to evade WAF detection. If this reverse flow must remain for a controlled environment, document the supported versions, keep the browser and transport profile intentionally consistent, and detect configuration drift in local tests without probing production WAFs. Prefer Microsoft-supported APIs for production use. Treat a challenge as a stop condition rather than trying a different fingerprint.

### F-06 — Medium: Jitter provides short pauses, not human behavior or safety guarantees

Jitter uses uniform random delays of 0.4–1.0 seconds before API dispatch, 0.3–0.7 seconds before fallback calls, and longer delays around browser stages. It is injectable and can be disabled. These values do not enforce minimum spacing across accounts, processes, or endpoints and do not create realistic human interaction. A uniformly random delay should not be presented as an anti-ban control.

**Evidence:** `jitter.py:16-35` and call sites in `balance_adapter.py:153,231`, `auth_flow.py:66,168`, and `harvester.py:125-132,153-157`.

**Mitigation:** keep deterministic pacing and server-directed cooldowns as the safeguards. Remove any operational claim that jitter makes automation human-like or safe. Ensure production configuration cannot silently disable the shared rate budget; jitter may remain as load spreading after explicit authorization, but should not substitute for consent, supported APIs, or backoff.

### F-07 — Medium: Credential login retries are only partially controlled

The browser flow recognizes restricted account, step-up, Arkose, and timeout states and stops those individual login attempts. It does not itself establish a per-account cooldown after repeated bad credentials, restricted status, or challenge detection. `BalanceCheckService` records reauthentication state but does not prevent a user or queued batch from immediately trying again. The alternate HTTP auth flow also classifies some failures only after submitting credentials.

**Evidence:** `harvester.py:95-118,136-195`; `auth_flow.py:63-100`.

**Mitigation:** apply per-account and per-host circuit breakers for repeated authentication failures, restriction signals, and challenge responses. Require explicit user action after a restricted or challenge outcome. Avoid storing plaintext credentials beyond the existing decrypt-and-use scope and ensure exceptions/logs never include submitted form bodies.

### F-08 — Low/Medium: Session invalidation and profile fallback can hide denial signals

Balance 401 causes one token refresh and one repeated balance request. If the second attempt also expires, it propagates, which is bounded. The optional profile/address request catches every exception and silently ignores it, including rate limiting and access denial. This avoids a retry loop, but loses the opportunity to activate a host cooldown when the secondary call receives a 429/403. Existing session data is persisted after success; a failed token refresh does not explicitly clear it, so later calls may repeat the same stale attempt.

**Evidence:** `balance_adapter.py:223-255`.

**Mitigation:** preserve bounded token refresh, but propagate rate-limit and challenge signals from profile calls to the shared cooldown state. Mark a token invalid only on verified expiry, and avoid repeatedly attempting a known-invalid token. Keep optional profile enrichment non-blocking for balance results only when it does not suppress host-level throttle/security signals.

## Network and header inventory

| Flow | Requests | Headers/cookies | Current controls |
| --- | --- | --- | --- |
| Browser login | `login.live.com` navigation, form interactions, redirects | Shared Chrome 131 UA; browser-generated headers/cookies | Per-harvester semaphore defaults to 3; navigation timeout; stage jitter; detects restriction, MFA, Arkose |
| Direct login | Login bootstrap, credential POST, optional `fmHF` continuation, token request | Transport UA default; POST uses form content type and Referer; cookies attached explicitly | 429 integer `Retry-After`; 5xx classified; 401/403 in token acquisition treated as token expiry |
| Balance/address | `paymentinstruments.mp.microsoft.com` | Authorization token, Origin, Referer, Accept; transport UA default | 401 refresh; 429 exception; 5xx unavailable; generic 403/auth denial; no shared pacing |
| AMC profile | `account.microsoft.com` redirect chain | Full cookie dictionary passed on each hop | Up to 5 hops; no origin validation; broad exception swallowed |

No code in the scoped files explicitly sets `Sec-CH-UA` client hints. The actual emitted headers and TLS fingerprints were not measured in this source-only audit.

## Recommended control order

1. Fix redirect-origin validation and cookie scoping before any further use of the AMC redirect exchange.
2. Add shared per-host cooldown and bounded queue/rate control across all request classes. Honor 429 and stop on 403/challenge.
3. Separate token expiry, rate limiting, account restriction, and WAF/security denial in the error model and persisted sync state.
4. Add per-account authentication circuit breakers and an operator-visible cooldown state.
5. Keep fingerprint configuration static and documented; remove any reliance on jitter as an anti-detection measure.
6. Evaluate migration to documented Microsoft APIs and authorization flows. Reverse API endpoints and behavior can change without notice and may not be an approved integration surface.

## Verification limits

This audit did not send requests to Microsoft or Akamai, attempt to bypass a challenge, inspect packet captures, or validate the behavior of the deployed curl-cffi/Patchright versions. A green local test suite cannot establish a safe production request rate or guarantee that Microsoft will not throttle or restrict accounts. The code changes recommended above should be implemented and tested separately before this flow is used at larger scale.
