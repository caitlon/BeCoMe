# Security

What is actually implemented in BeCoMe to keep the product and its users' data safe, and how
to operate the pieces that need runbooks. This is a description of the running system, not a
wishlist. Deployment topology lives in [`environments.md`](environments.md). The academic
threat model (attack trees, residual-risk argument) is kept outside this repository, and this
page does not repeat it. Where each provider that handles user data runs, and how that was
checked, is in [`data-location.md`](data-location.md).

## Contents

- [Status at a glance](#status-at-a-glance)
- [Authentication](#authentication)
- [Registration and email verification](#registration-and-email-verification)
- [Session transport (cookies and CSRF)](#session-transport-cookies-and-csrf)
- [Authorization and tenant isolation](#authorization-and-tenant-isolation)
- [Rate limiting and abuse control](#rate-limiting-and-abuse-control)
- [Input validation](#input-validation)
- [Configuration and profiles](#configuration-and-profiles)
- [Network and edge](#network-and-edge)
- [Logging, observability, and privacy](#logging-observability-and-privacy)
- [Secrets](#secrets)
- [Dependencies and code scanning](#dependencies-and-code-scanning)
- [GDPR: export and erasure](#gdpr-export-and-erasure)
- [Accepted risks](#accepted-risks)
- [Database](#database)
    - [Roles and least privilege](#roles-and-least-privilege)
    - [Network exposure](#network-exposure)
    - [Audit logging](#audit-logging)
    - [Backups](#backups)
- [Data integrity and migrations](#data-integrity-and-migrations)

## Status at a glance

| Area | Status | Where |
|------|--------|-------|
| Authentication: JWT, refresh rotation, lockout | Implemented | `api/auth/`, `api/current_user.py` |
| Session transport: HttpOnly cookies + CSRF | Implemented | `api/auth/cookies.py`, `api/middleware/csrf.py` |
| Authorization and tenant isolation | Implemented | `api/dependencies.py` |
| Rate limiting and abuse control | Implemented | `api/middleware/rate_limit.py` |
| Bot check on the unauthenticated auth endpoints | Implemented | `api/human_check.py`, `api/services/turnstile_service.py` |
| Input validation | Implemented | `api/schemas/` |
| Configuration invariants per profile | Implemented | `api/config.py` |
| Network and edge: Cloudflare, Access on dev, CORS, headers | Implemented | `api/main.py`, `api/middleware/origin_lock.py`, Cloudflare |
| Logging, observability, and PII scrubbing | Implemented | `api/observability/logging_config.py`, `api/observability/logging_context.py` |
| Secrets management and rotation | Implemented | Railway variables, [below](#secrets) |
| Dependencies and code scanning | Implemented | `.github/dependabot.yml`, `.github/workflows/`, [below](#dependencies-and-code-scanning) |
| GDPR export and erasure | Implemented | `api/routes/users.py` |
| Database least-privilege, network, auditing | Implemented | `scripts/db/`, `api/db/engine.py` |
| Automated database backups | Partial, manual dumps | `scripts/db/backup.sh` |

## Authentication

Every route path below is relative to the `/api/v1` prefix the routers carry.

Sessions are stateless JWTs signed with `SECRET_KEY` (HS256). Login returns a short-lived
access token and a longer-lived refresh token. Refresh tokens rotate: each refresh mints a
fresh pair tied to a rotation family (a `sid` claim). The API treats the reuse of an
already-rotated refresh token as theft and revokes the entire family, so a stolen token
stops working the moment the legitimate client refreshes. The tabs of a browser share the refresh
cookie, so the web app refreshes from one tab at a time (`frontend/src/lib/refresh-lock.ts`). That
needs the Web Locks API, and a tab goes on by itself after 10 to 20 seconds behind one that hangs.
A refresh token minted before the
session model carries no `sid`, and `/auth/refresh` migrates it rather than rejecting it: the
route revokes the old `jti` and starts a fresh family, so its holder keeps a working session.
Changing the password stamps a
per-user cutoff that rejects every token issued before it. Both the change and the reset
route record that cutoff *before* they write the new password, so a revocation-store fault
aborts the operation instead of leaving a fresh password with every old session still alive.
They record it again after the write, which covers a session that starts in between; a fault
there is logged as an error, because the password is changed by then. A token carries its issue
time to the microsecond, taken before the password was checked and kept through every refresh, so
its order with the cutoff holds within one second as well.
The cutoff itself expires an hour after the longest-lived token would have, so the store
does not keep it forever.

bcrypt hashes the passwords. Because bcrypt silently truncates input at 72 bytes,
`api/auth/password.py` pre-hashes the password with SHA-256 and base64-encodes it first,
which is the approach bcrypt's own maintainers recommend. Registration and password change
both enforce a strength policy.

The login endpoint closes two abuse paths. Repeated failures lock the account for a cooldown
window (`api/auth/login_throttle.py`), which stops online brute force and credential stuffing
against a single account. Each attempt reserves a slot on the counter before the password is
checked, so requests running in parallel cannot pass more checks than the budget allows. An
unknown email still runs a dummy hash, so a wrong-email response takes the same time as a
wrong-password one. Login timing therefore reveals nothing about which addresses have accounts.

The two routes that confirm the current password, `PUT /users/me/password` and `DELETE
/users/me`, share one failure counter per account. A wrong current password on either one
spends from it, and once it reaches the threshold both answer `429` ("Too many failed password
attempts") even to the correct password, before anything else runs. Each check reserves a slot
on it first, as login does, so parallel requests cannot exceed the budget. It keys on the
signed-in account's id, so a caller rotating addresses gains nothing, and it is namespaced
apart from login's: whoever holds a stolen session can produce wrong current passwords at will,
and on the login counter they would lock the owner out of signing in. In turn a locked login
does not gate these two routes. Like login's it allows 10 failures per 15 minutes, refreshed by
each failure and cleared by a correct password, and like login's it fails open. It adds to the
login and activation budgets rather than sharing one with them (`api/auth/login_throttle.py`).

## Registration and email verification

Registration creates the account unverified, and nobody can log in to it until the address
is confirmed. Login checks `email_verified_at` only *after* the password verifies, and
answers `403`. Checking first would answer differently for an address that has an account
and one that does not, which is the enumeration oracle the uniform `401` exists to prevent.

`POST /auth/register` always answers `202` with one fixed body. Behind it,
`RegistrationService` picks one of three branches: a free address creates an unverified
account, a taken-but-unverified address writes nothing at all, and a taken-and-verified
address stays untouched while its owner gets a notice that someone tried to sign up with it.

**A demo service account answers as a fourth kind of address, without needing a fourth
branch.** Thirteen such accounts hold the opinions of every user's seeded example project
(`is_demo` on `users`, `api/data/example_project.py`), and `select_account_by_email`
(`api/services/query_helpers.py`) excludes them from every lookup that resolves an address:
login, registration, invitation, password reset, and activation resend alike, so each of
those five paths answers a demo address exactly as it answers one nobody has ever
registered. Registration therefore reads it as free: `_create_account` attempts the insert,
loses it to the unique index the demo row already occupies, and falls through the same
`IntegrityError` handling a race between two real submissions takes
(`api/services/registration_service.py`), landing on the uniform `202` with nothing to
activate. The exclusion is what makes this a security control rather than a display
convenience. A lookup that forgot it would let an outsider invite a demo account into a real
project or, had the migration not also inserted every demo row already verified, claim one
outright through the taken-but-unverified branch and read every project it sits in. Both
defenses hold independently: `is_demo` filtering keeps the accounts from being found at all,
and pre-verification means even a lookup that did find one could not fall into the branch
that mints it an activation token.

All three emails are written in English or Czech: the activation email, the password-reset
email, and the notice sent when someone signs up with an address that already has an account.
`register`, `resend-verification` and `forgot-password` take the language from the
`Accept-Language` request header. The header is untrusted input, so `get_email_language` in
`api/dependencies.py` reads only its first 200 characters and its first 10 ranges, reduces the
result to `en` or `cs`, and falls back to `en` for anything else. The raw value is never logged
and never echoed in a response, and a malformed header changes nothing about the answer, so it
cannot be used to tell one branch from another.

**A submission is bound to the link it mints, never to the account.** The activation token
carries the submitted password hash and names (`email_verification_tokens`, all three
columns `NOT NULL`), and the account receives them only when somebody redeems that specific
token. The alternative, storing the newest submission on the account row, is an
unauthenticated account-takeover primitive: whoever submits last would decide what every
outstanding link opens, so an attacker submits `victim@example.com` after the real owner
signed up, the owner clicks the link they already have, and the account activates on the
attacker's password.

**Redemption also requires the password the token carries.** `POST /auth/verify-email` takes
`{token, password, language}` and checks the password against the token's `hashed_password`,
never against the `users` row. That is what closes the class the binding above only narrows.
Anyone can cause an activation link to arrive at an address they do not control: a repeat
registration puts a fresh one at the top of the victim's inbox, and nothing distinguishes it
from their own. With the password required, the stranger's link is dead in both hands: the
recipient does not know the submitted password, and the submitter never sees the link. The
victim's own link, with the victim's own password, still works. Neither party can activate
the other's submission.

Three consequences follow. Issuing a link does **not** retire the outstanding ones, unlike
password reset: several live links for one unconfirmed address is the correct state, since
each is single-use and carries its own submission, and retiring them is exactly how one
submitter would kill another's pending link. The API refuses redemption once the address is
verified, with the same opaque `400` an unknown token gets: a token minted while the account
was unconfirmed carries a password, so redeeming it afterwards would rewrite the credentials
of an account somebody is already using, and refusing before it weighs the password also
keeps the endpoint from locking a live account out of its own login. And a completed
password reset sets `email_verified_at` too, which retires every outstanding activation link
in one move. A reset link proves control of the address exactly as an activation link does,
so reclaiming an address somebody pre-registered is one step for the credentials. It is not
one step for the display name. See "Accepted risks" below.

That makes an activation and a reset the two operations that can confirm the same account,
so both go through a `_claim_account` that writes `UPDATE ... WHERE email_verified_at IS
NULL` whenever the row it loaded was still pending, and lets the database pick the winner.
The loser writes nothing and gets the opaque `400`. On the reset side it deliberately leaves
its token unspent, so following the same link again succeeds against the now-confirmed
account. A reset whose account was already confirmed when its token resolved has nothing to
race, because the API refuses an activation redemption once `email_verified_at` is set, so
it writes by id alone. Reading the row and writing it back would instead let a reset that
started while the account was still pending overwrite the password an activation had just
applied, seconds after telling whoever redeemed it to sign in. bcrypt alone holds that
window open for a few hundred milliseconds.

A wrong password answers `403` with its own wording, not the opaque `400` the token errors
share. Whoever reaches that point already holds a live link, so admitting the link is fine
tells them nothing new, while telling a user who mistyped that their link is broken would
send them round the loop asking for another one that would fail the same way. The endpoint's
own per-token lockout (`api/auth/login_throttle.py`), namespaced apart from the one `/login`
uses, caps the guessing oracle that opens: only someone who already holds a live token can
trip it, so a run of failed logins, which anyone who knows the address can produce, can
never deny someone their own activation.

**The lockout keys on the token's hash, not the account.** Issuing a link never retires an
earlier one (see above), so one unconfirmed address can carry several live tokens at the
same time. A single bucket shared by all of them would reopen, one level down, the same
shape of denial the login/activation split above already prevents: anyone who obtains a
single token, forwarded by its recipient or intercepted rather than read from the mailbox
itself, could spend the account's entire activation budget against it and, because every
failure refreshes the window, keep it spent indefinitely, locking the real owner out of a
different, freshly resent link they hold instead. Keying on the token confines that damage
to the token somebody spent it against. It does not widen what one token exposes to
guessing: any single token still allows at most ten activation failures against its own
password, the same bound described below. Nor does it hand an attacker more guesses to
spend: `resend-verification` only ever mints a token carrying the password its own caller
submitted, and the mail carrying it goes to the account's address, not back to whoever
asked, so minting more tokens never buys a guess against a password the caller does not
already know.

**The two budgets are independent, and they add up.** Each endpoint allows 10 failures per
15 minutes and consults only its own counter, login's keyed per account and activation's per
token. Each attempt reserves a slot on its endpoint's counter before the password is
evaluated, so parallel requests cannot pass more than ten checks per endpoint in a window,
and each endpoint still evaluates ten guesses: twenty wrong passwords reachable against that
token's password inside a window. A shared counter is the only thing
that would bound the total, and a shared counter is exactly what the split exists to
prevent. Moving the login counter takes no credential and every failure refreshes its
expiry, so a stranger who knows nothing but the address can hold any endpoint that reads it
shut indefinitely. Moving the activation counter takes a live single-use token, and that
token exists in one place: the mailbox it went to. Whoever reaches the extra ten guesses has
therefore already read the mail, and reading the mail takes the account outright through
`forgot-password` without guessing at anything. The extra guesses hand an attacker a weaker
capability than the one they used to get them. A mismatch does still spend from the login
counter, which costs the guesser rather than bounding them: ten activation mismatches lock
`/login` too, so the total only grows when the login guesses come first. `POST
/auth/reset-password` clears the login lockout and the current-password lockout on success,
so an attacker's failed guesses cannot keep an account locked out of login, or out of
changing its password, after its owner has proven control of the address and set a new
password.

The notice mail carries a static `/forgot-password` link, never a minted reset token: an
unauthenticated registration attempt must never mail anyone a working reset link.

The flow closes two side channels alongside the response body. Every branch runs bcrypt on
the submitted password, including the one that writes nothing, so none gives itself away by
answering hundreds of milliseconds faster. And the emails the flow can trigger share one
per-address budget (`api/auth/email_throttle.py`, keyed by a hash of the address), so
submitting a victim's address in a loop from rotating IPs cannot flood the inbox past the
per-IP limiter. Suppression never changes the response.

Every send spends from that budget, including the one on the branch that creates the
account, which is the only branch never *denied* by it. The distinction matters in both
directions. Never denied, because that branch fires at most once per address (a second
submission is by definition no longer free), so charging it would let a stranger drain the
allowance with five unauthenticated `resend-verification` calls and pre-empt a signup that
has not happened yet: the victim would register, get the normal `202`, receive nothing, and
hold an account that cannot log in. Still spending, because a send that left the budget
clean would make two back-to-back submissions separate a free address from a taken one, the
free one mailing on both probes and the taken one going quiet after the first, and the
awaited round trip to the mail provider is exactly the difference the uniform `202` exists
to hide. A resend request for an address with nothing to send spends nothing, for the same
anti-denial reason as the creating branch, and it mails nothing either, so it opens no
timing difference.

Activation tokens otherwise follow the password-reset design: `secrets.token_urlsafe(32)`,
only the SHA-256 hash stored, single use, expiring after
`EMAIL_VERIFICATION_TOKEN_TTL_HOURS` (24 by default). Unknown, spent, and expired tokens all
get one opaque `400`. `POST /auth/resend-verification` takes `{email, password}` and answers
`202` identically for an unknown address, an unverified one, and an already-verified one.
Taking the password makes it a repeat registration minus the names: the link it mails
carries that password like any other, and the names come from the account, which is all a
resend request can know. An address-only resend would mint a link with nothing to prove,
which anyone receiving the mail could follow.

Before any of that touches the database, the submitted address goes through
`EmailAddressPolicy` (`api/services/email_policy.py`): a vendored disposable-domain
blocklist and an MX/A/AAAA reachability check that fails open. Only a definitive negative
rejects: NXDOMAIN, a confirmed absence of every record type, or an RFC 7505 null MX, which
is the domain itself declaring that it accepts no mail and which overrides the A/AAAA
fallback the way the RFC requires. Both verdicts depend only on the domain string, never on
database state, so their `400` leaks nothing about account existence. Each has a runtime
kill switch (`DISPOSABLE_EMAIL_BLOCKING_ENABLED`, `MX_CHECK_ENABLED`) in case either starts
rejecting real users.

**`language` on `/auth/verify-email` carries no authority and needs none.** A successful
redemption seeds the newly activated account's example project
(`ExampleProjectService.seed_for`), and `language` only picks which pre-written variant of
that project's text gets seeded. The request schema constrains it to the `Literal["en",
"cs"]` the seeded copy actually ships in, so it never reaches the database as free text and
cannot widen anything the token/password pair above already decided. Seeding runs after
activation succeeds, and the route swallows its failure (`api/routes/auth.py`): an account
that verified but got no example project is an acceptable outcome, an account nobody can log
in to because seeding raised is not.

## Session transport (cookies and CSRF)

The browser client keeps no token in JavaScript-readable storage. Login and refresh set the
access and refresh tokens as cookies marked `HttpOnly`, `SameSite=Strict`, and `Secure`. An
XSS payload therefore cannot read the session the way it could read `localStorage`. The answer's
body does not hand it over either: `access_token` and `refresh_token` are `null` there for a
browser (`_session_answer` in `api/routes/auth.py`).

The names carry prefixes the **browser** enforces: `__Host-access_token`,
`__Host-csrf_token`, `__Secure-refresh_token`. `__Host-` is the one that matters: the
browser accepts a cookie under that prefix only with `Secure`, `Path=/` and no `Domain`, and
only the exact host it belongs to can write it. That closes the gap `SameSite` leaves open:
a page on any sibling `becomify.app` subdomain counts as same-site here, so without the
prefix it could write a session cookie of its own and log the victim into the attacker's
account (session fixation). That is a different attack from the CSRF one below, and one no
amount of token derivation prevents. The refresh cookie takes `__Secure-` instead, because
`__Host-` would force `Path=/` and hand it to every request on the site rather than the auth
routes alone.

Two consequences worth knowing. `Secure` is now unconditional rather than following the
request scheme: a `__Host-` cookie without it is not a weaker cookie, it is one the browser
discards. And the deletions in `clear_auth_cookies` carry the same attributes, because a
deletion is a `Set-Cookie` like any other. The browser rejects one sent without `Secure`
outright, and logout would answer `204` with the session cookie still in place.

That is also why the e2e suite runs over HTTPS (`frontend/scripts/e2e-cert.mjs` mints a
throwaway certificate). Browsers treat `localhost` as a secure context and accept Secure
cookies there, except WebKit, which refuses to store them over plain `http://localhost` at
all, so on HTTP every authenticated Safari-engine test would fail on a cookie that was never
stored. Verified across all three engines before adopting the prefixes.

`SameSite=Strict` already stops the session cookies from riding along on cross-site
requests. On top of that, a CSRF check (`api/middleware/csrf.py`) defends the same-site
case, and the case `SameSite` does not cover at all: "site" means the registrable domain, so
a page on any `becomify.app` subdomain is same-site with the API and its requests do carry
the session cookies.

The token is **derived from the session**, not drawn at random and stored beside it:
`csrf_token_for(sid)` is an HMAC of the session id under the application secret
(`api/auth/cookies.py`). On a mutating request the middleware reads the session cookie,
takes the `sid` from it, recomputes the expected token, and compares it against the
`X-CSRF-Token` header. That comparison is against a value the server derives, never against
something the client sent.

The difference matters against an attacker who can write cookies for the API host, one
sitting on a sibling `becomify.app` subdomain, since a cookie set with `Domain=becomify.app`
shadows ours. A plain cookie-versus-header comparison loses to that attacker twice: they can
plant a value they know in the `csrf_token` cookie and echo it in the header, and they can
equally plant a token minted for a session they legitimately hold. Binding the token to the
victim's `sid` closes both, since forging one for a session you do not hold means forging an
HMAC.

Deriving it also means omission cannot waive the check. It keys on the *session* cookie, so
it checks any request that authenticates as somebody, where the old comparison armed itself
on the presence of the CSRF cookie and silently passed anything arriving without it. The
check skips bearer-token clients, which carry no session cookie, and every path under
`/api/v1/auth/` except logout. That is a prefix rule rather than a list, so a new auth route
is exempt by default. A stale cookie left by a revoked session can never block a fresh
login. Logout stays CSRF-protected.

A refused request gets a 403 with `detail` "CSRF token missing or invalid" and the stable
code `csrf_invalid`, the same for both failure reasons. The SPA branches on the code to ask
for a page reload. The usual cause is a sign-in in another tab: the first tab still holds the
token of the session it replaced. The client does not retry on its own, since the other tab may
have signed in as a different user.

Tabs of one browser also follow each other's sign-out. A sign-out, a refused session probe, or
an expired session once a probe has confirmed that the session ended, posts a `signed-out`
message in one tab on a same-origin `BroadcastChannel` (`frontend/src/lib/auth-broadcast.ts`),
and every other open tab drops its user, clears its query cache and the assistant's conversation
without a request. A sign-in posts `signed-in`, and the other tabs re-read the session. A message
carries its type and nothing else, never a user id, email or token. A browser without
`BroadcastChannel` falls back to each tab noticing at its own next request. A tab that was not open
hears nothing. When it is opened again and finds another account signed in, it removes the
assistant's conversations of every other account from its storage. Leaving or deleting a
project, or a 404 on its project page, posts the project's id on a second channel of the same
origin, `become-assistant`, and every open tab then erases its conversation of that project. A
message without a project's id in the right form is ignored. The id stands in the page address
and in the storage key already. A tab that was not open also misses this message, and a removal
by a project's admin posts none to any tab of the member. For both, a tab that holds a project's
conversation reads the whole project list, page by page, when a session starts and again when the
person comes back to the tab, and erases the conversations of projects missing from the list. A
return within five minutes of the last read asks for nothing, unless the network failed that read.
An incomplete list erases nothing: a page failed, or there are 5,000 projects or more. Such a
conversation then stays until the project's page or the assistant answers 404 for the project, the
person signs out, or a later look gets a complete list. A tab that nobody comes back to keeps it
until then.

Reading the `sid` deliberately skips expiry, revocation, and the per-user cutoff
(`session_id_from_access_token`). It still verifies the signature, but the rest is the
authentication layer's job, and checking it here would put three Redis round trips in front
of every mutating request. A token failing any of them runs into that refusal moments later
anyway, with the CSRF check already applied.

The SPA gets the value from a response header rather than from the cookie. Login and refresh
send it in an `X-CSRF-Token` **response** header, and `GET /auth/me`, the app's session
probe on mount, reports the token for the session it authenticates as, so a page reload
recovers it (`api/auth/cookies.py::set_csrf_header`). The header is what makes this workable
on the deploys: the cookie carries no `Domain` attribute, so it belongs to the API host, and
the app runs on a different one, where `document.cookie` shows it nothing while the browser
keeps sending it. Reading the cookie still works when the two share an origin, which is how
local development runs behind the Vite proxy, and stays the fallback. `CORSMiddleware` names
the header in `expose_headers`. Without that the browser withholds it from cross-origin
JavaScript.

The app counts the sign-ins and sign-outs it knows of, those of its other tabs included. An
answer to a request sent before the last one changes neither the token the app holds nor its
sign-in state, and a refused request of that time is not sent again
(`frontend/src/lib/api.ts::sessionChanged`).

Handing the value back changes nothing about the guarantee. The client that owns the session
is meant to read it, and CORS answers against an explicit origin allow-list, so a hostile
origin can no more read the header than the cookie. Widening the cookie with
`Domain=becomify.app` would look like the smaller fix and is the one to avoid: dev and
production both sit under that parent and would overwrite each other's token, breaking
whichever the user visited last. Deriving the token also retired a sharp edge on `/auth/me`,
which used to echo the caller's own cookie back: Starlette's RFC 2109 cookie unescape turns
`csrf_token="\012..."` into a real newline, and uvicorn writes response headers without
validating them, so that echo was a response-splitting primitive kept in check by a filter.
There is no client value on that path any more.

The other half of the same threat is an attacker on a sibling subdomain shadowing the
*session* cookie rather than the CSRF one, which logs the victim into the attacker's account
instead of forging a request. The `__Host-` prefix described at the top of this section
covers that half. Deriving the CSRF token would not have helped there: the two defenses
answer two different attacks, and the product needs both.

The `Authorization: Bearer` path stays alongside the cookie path for programmatic clients
and the test suite. It authenticates the same tokens without the cookie or CSRF machinery.
Such a client sends no session cookie, so it gets no header back either.

A programmatic client finds the tokens in the body of the answer. Two rules decide who does. A request
with a `Sec-Fetch-Site` or an `Origin` header comes from a browser and gets none: both are
forbidden header names, which a page script can neither set nor remove. A renewal gets them only
when the request's own body carried the refresh token in use, which a page script cannot read
from the cookie. The headers only ever take something away, so a client that forges them gains
nothing. Both answers carry `Cache-Control: no-store`.

## Authorization and tenant isolation

BeCoMe is multi-tenant: every project-scoped route runs through `RequireProjectAccess`
(`api/dependencies.py`) before it reads or writes anything. A caller who is not a member of
the project gets `404 Not Found`, the same answer as a project that does not exist, so the
API never confirms the existence of a project to someone with no business knowing about it.
A member who lacks the required role (an expert attempting an admin action) gets `403`,
since they already know the project is there. For audit, the API logs a denial as
`access_denied` and a missing project as `project_not_found`, both with the project and user id.

Another request can commit between the access check and the route's own work. Every write of an
admin therefore reads the caller's membership and role again, in the transaction that writes and
under the project's row lock (`api/services/project_lock.py`), and every submission of an opinion
the membership and the scale. A caller who has lost what the write needs changes nothing.

Row-level security is deliberately off (migration `c83186b79ad7`): the tables arrived from
Supabase with RLS enabled and forced but no policies, which is a no-op for a superuser and a
total lockout for the least-privilege `become_app` role. Authorization therefore has no
database backstop, since if a route does not check then nothing does, so
`tests/unit/api/test_route_authorization.py` enforces it structurally instead of trusting
review. It walks the application's real route table and asserts two things: every route
taking a `project_id` has `RequireProjectAccess` somewhere in its dependency tree, and every
route taking *any* path parameter is either guarded the same way or listed in
`UNGUARDED_BY_DESIGN` with the check that stands in for the dependency.

The second guard exists because the first cannot see the routes that matter most here: an
identifier like `{invitation_id}` points at somebody else's record just as squarely as a
project id does, and carries no `project_id` for the first check to notice. Three routes are
exempt today: the public avatar proxy, and accepting or declining an invitation, where
`InvitationService` compares `invitee_id` against the caller because there is no membership
to check until the invitation is accepted. A new route naming an object fails the suite
until somebody either wires in the dependency or records what replaces it.

## Rate limiting and abuse control

slowapi handles rate limiting, backed by Redis, with an in-memory fallback when Redis is
unreachable (`api/middleware/rate_limit.py`). Every route counts two default limits,
`300/minute` and a `20/second` burst, for each client address and request path. The dependency
`enforce_default_limits` applies them to the whole app. It runs before the route's other
dependencies, so a request that sign-in or the bot check refuses is counted too. A route's own
limit applies on top of the defaults:

| Limit | Value | Applied to |
|-------|-------|-----------|
| Auth | `5/minute` | Login, register, refresh |
| Password reset | `3/minute` | Forgot and reset password, verify and resend verification, change password, delete account. The last two also share the per-account current-password lockout described under Authentication |
| Write | `30/minute` | Submitting and withdrawing an opinion, inviting a member |
| Upload | `10/minute` | Photo upload |
| Standard | `60/minute` | GDPR export, standalone calculate, result export. Standalone calculate needs a signed-in user and counts per user, not per address |
| Photo | `120/minute` | The public avatar proxy, which a page loads once per member |
| Assistant chat | `20/minute` | The assistant's chat route, which exists only when `ASSISTANT_ENABLED` is on: on a developer's machine and on the dev and prod services |
| Assistant messages | `60/hour` per user | The same route, as a fixed one-hour window per account (`ASSISTANT_RATE_LIMIT_PER_HOUR`, `0` switches it off on a laptop). A spent budget answers `429` |
| Assistant per-address cap | `240/hour` per client address | The same route and `/chat/stream` together, as a fixed one-hour window per address (`ASSISTANT_ADDRESS_TURNS_PER_HOUR`, default 240; `0` switches it off on a laptop, and a deployed service refuses `0` and a value at or above the global ceiling). Everyone behind one address shares it, an office or university network included. The key is a keyed hash of the address (HMAC under `LOG_HASH_KEY`, or `SECRET_KEY` when unset), an IPv6 address cut to its /64, so this cap's counter key and its refusal record hold no address. It is taken before the turn slot and before either budget, and is given back when the turn is refused or fails before it is prepared. A spent cap answers `429` with `Retry-After`, and a fixed window allows up to twice the cap across a window edge |
| Assistant global ceiling | `600/hour` for all users | The same route, as one fixed one-hour window counted under the Redis key `assistant:chat:all` (`ASSISTANT_GLOBAL_TURNS_PER_HOUR`, `0` switches it off on a laptop). It is spent after the user's own budget, so an account with a spent budget cannot drain it; a turn the ceiling refuses gives the user's message back. A reached ceiling answers `503` with `Retry-After` set to the seconds until the window closes and the body of an unreachable model server plus `code: assistant_busy` |
| Assistant concurrent turns | `8` per process, `2` per user | The same route, as a count of turns running at once (`ASSISTANT_MAX_CONCURRENT_TURNS`); a streamed answer holds its slot until the stream ends. A full process, or a user already running two turns, answers `503` with `Retry-After: 5` and the body of an unreachable model server plus `code: assistant_busy`, instead of queueing, and spends no message of the hourly budget, since the slot is taken before the message limit |

Only those routes carry a limit of their own. The defaults do not count the health route
(`/api/v1/health`, marked `@limiter.exempt`), a path no route serves (`404`), the interactive
docs and the OpenAPI schema (`/docs`, `/redoc`, `/openapi.json`, which prod hides), or a body
FastAPI refuses as malformed before it runs any dependency (`422`). The count is per path, so a
client that fetches many different photo URLs has a count for each, while one URL asked for in a
loop reaches the burst limit. The four assistant caps (the hourly messages per
account, the hourly turns per client address, the global hourly ceiling counted for everyone, and
the concurrent turns per process) are applied through dependencies, and the `20/minute` per-IP
limit is one too. The per-IP limit runs first, so a request it refuses takes no slot, spends no
message and builds no API client. The per-address cap (`charge_address_turn`) follows, so a turn
it refuses takes no slot and spends no message of the hourly budget. The `hold_turn_slot`
dependency comes next, so a request refused for a full process spends no message of the hourly
budget, and the message limit comes last. It is no longer a route dependency:
`open_chat_turn` calls `enforce_message_limit` after the request body check and the documentation
retriever, so a message that is too long or an invalid body (`422`) and a retriever that cannot be
built (`503`) are refused before a message is spent.
`api/assistant/rate_limit.py` keeps the hourly counter in Redis when `REDIS_URL` is set and in
memory otherwise. A deployed service refuses to start with the per-user, the per-address or the
global hourly limit at `0`, so no cap can be switched off there, and with a per-address limit that
is not below the global one. A message the global ceiling refuses is
given back to the user's own budget, and a message a budget refuses is given back too: in
memory it is never stored, and in Redis its increment is given back by a guarded script. If that
give-back fails with a store error, the counter stays above its budget until the window closes.
A turn that fails while it is prepared, before the answer model is called (an unknown project, a
retrieval error, a timeout), gives back all three of its messages, the user's, the global
ceiling's and the address's; in the `agent` mode a project is looked up only when the model
calls a tool, so an unknown project there keeps them. A failure of the answer model, and a client
that goes away, keep them.

The slowapi limits and the user's and the address's hourly assistant caps answer `429` with a `Retry-After` header in whole
seconds: the time left in the limit's window, or until that user's or that address's hourly
window closes.
`CORSMiddleware` lists the header in `expose_headers`, so the SPA can read it and start its retry
timer.

The limiter keys on the real client IP, and the rule is not hop-based. `get_client_ip`
(`api/utils/client_ip.py`) reads `CF-Connecting-IP` only when the request carries the
`X-Origin-Verify` header matching `CLOUDFLARE_ORIGIN_SECRET`, or `CLOUDFLARE_ORIGIN_SECRET_PREVIOUS`
during a rotation. A deployed service refuses a request without it first (see [Network and
edge](#network-and-edge)). Anything that still reaches the limiter without the secret, including a
deployed service with no secret configured, keys under one constant. It never reads
`X-Forwarded-For`, so a client cannot spoof its way around the per-IP limits. The assistant's
in-process API client (`UserApiClient`) runs through the same limiter, so when the secret is set it
sends `X-Origin-Verify`, and the transport's peer address is the caller's key; the header never
leaves the process. Rate limiting fails **open**: `FallbackLimiter` and an in-memory fallback keep a
Redis outage from refusing traffic, at the cost of the shared counters. A request whose count fails
is counted again in the memory of the process, those in flight when Redis drops included. One that
cannot be counted there either passes. During an outage every route counts `LIMIT_FALLBACK`,
`60/minute` per client address and path in each process, in place of its shared limits. When Redis
refuses a write and answers the PING that slowapi sends at most once a second, the usual limits are
counted in memory instead. A route with its own limit also keeps counting the two default limits, in
the same process. The limiter's Redis client times out after 2 seconds on connect and on read. A
slow store does not hold the event loop: the default limits (`enforce_default_limits`), the limit
of an async route's own, the token check, the profile cache, the mail limits of registration,
resend-verification and forgot-password, and the cached verdict of an email domain are all asked
through `run_in_store_thread` (`api/store_threads.py`). These calls made from coroutines wait in up
to 40 threads of their own and further ones queue, while sync routes and dependencies that ask
Redis, such as sign-in, refresh and logout, and the assistant's limits wait in ordinary worker
threads. `/health` waits for no thread. slowapi reports its own failures to a logger that writes
nowhere, so a filter on that logger (`LimiterLog`) writes them on
`api.ratelimit`: `rate_limit_store_down`, a warning, when the counting moves into the process;
`rate_limit_store_recovered`, at INFO, once a request is counted in Redis again; and
`rate_limiter_record`, at slowapi's level, for anything else it reports at WARNING or above.
`FallbackLimiter` adds
`rate_limit_unavailable`, an error, when a limit could not be counted at all. None holds the key of
a limit. A process writes each kind once a minute at most, and the field `unwritten` says how many
it held back since the record before. When Redis drops or returns within that minute, the change is
written after it if it still holds. An error among them is one Sentry event. See "Accepted risks"
for the reasoning. A JSON body is capped at 2 MiB and a multipart body at the photo limit plus 64
KiB of framing. A body over its cap, declared in
`Content-Length` or streamed in chunks, gets a `413` before sign-in or the route runs, and the
request log records that status. The route still checks the file against its own 5 MB limit, and
reads the upload in bounded chunks rather than whole into memory.

A photo upload passes three independent checks (`api/services/storage/validation.py`): the
declared content type must be one of four image types, the leading magic bytes must match
that declaration, and the pixel canvas must fit the avatar budget (about 16.8 megapixels,
the area of 4096x4096, and no side over 8192). The last one exists because bytes and pixels
are not the same limit: image formats compress uniform areas so well that a 35 KB PNG can
declare a 25-megapixel canvas, which costs tens to hundreds of megabytes the moment anything
decodes it, depending on the mode.
The validator parses only the header, so rejecting such a file costs nothing.

What is stored is the picture alone (`api/services/storage/normalisation.py`): the pixels, turned
as the EXIF orientation tag says in a still photo, the colour profile, transparency and animation.
The file is rewritten by an allowlist of blocks, so embedded metadata blocks are left out, and a
file whose structure cannot be walked is refused as unreadable.

Rate limiting bounds how fast one caller can drive an endpoint. It does nothing about a
caller with a thousand addresses, and the four endpoints that take a request from nobody
in particular are exactly the ones worth driving: `POST /api/v1/auth/register`, `/login`,
`/forgot-password`, and `/resend-verification`. Each of those also requires a Cloudflare
Turnstile token, sent as the `X-Turnstile-Token` request header (`api/human_check.py`).
A header rather than a body field because login takes an OAuth2 form while the other three
take JSON: one mechanism covers all four and no request schema changes.

The check is fail-closed, and it verifies more than `success`
(`api/services/turnstile_service.py`). A missing header, a token Cloudflare rejects, one
minted for a different form (`action`) or on a hostname outside `TURNSTILE_HOSTNAMES`, a
siteverify timeout, a non-2xx answer, and a body that is not JSON all end in the same
`403` with the same wording, so the response reveals neither what the check saw nor
whether it is switched on. Verifying `action` and `hostname` is not optional: a sitekey is
public, so without them a token farmed from a copy of the site, or from another form on
this one, would open registration here. The endpoints that redeem an emailed link,
`/verify-email` and `/reset-password`, are deliberately not guarded: holding a live
single-use token is already evidence of a person, and no widget is rendered on those pages.

Every refusal writes one `turnstile_refused` record naming the reason, never the token, and
its level says which of three things happened. A request that carried no header at all is
**DEBUG**: scanners produce those in bulk and one WARNING each would bury the rest of the
drain. A token that was presented and did not check out (`rejected`, `action_mismatch`,
`hostname_mismatch`) is **WARNING**, and that is what an alert on bot traffic keys on. A
siteverify call that fails, answers non-2xx, or answers something that is not its JSON
(`siteverify_unreachable`, `siteverify_status`, `malformed_response`) is **ERROR**, the same
level as `turnstile_disabled` below.

The ERROR split is what makes an outage readable. Those three reasons say nothing about the
caller: Cloudflare is unreachable, and because the check is fail-closed every request to all
four endpoints is being refused for as long as it lasts. At WARNING that is indistinguishable
from a bot flood, and the two call for opposite responses - wait it out, or flip
`TURNSTILE_ENABLED` off. A run of ERROR refusals is the signal to reach for the kill switch.

`TURNSTILE_ENABLED` is the kill switch and it defaults to **off**, which is what lets a
laptop, CI, and a fresh clone run with no widget and no secret. It stays a working switch on
a deploy, because the check is fail-closed: while Cloudflare's siteverify is unreachable,
all four endpoints answer `403` to real users, and turning the check off is the only way out
of that which is not a revert and a redeploy. So `Settings._validate_deploy_invariants`
checks the configuration for consistency rather than demanding the check be on. With
`TURNSTILE_ENABLED` true, production and the Railway dev service refuse to start
without a secret and a non-empty hostname list, since every request would be refused for
want of configuration. With it false, the service starts and `api/main.py` records
`turnstile_disabled` at **ERROR** on startup: Sentry raises that as an event and the log
drain keeps it, so a deploy running without the bot check is a decision somebody can see
rather than a default nobody notices.

## Input validation

Request DTOs are Pydantic models with `extra="forbid"` (`api/schemas/`), so an unexpected field
draws a `422` rather than passing as a silently ignored parameter. So does a text with half of a
UTF-16 pair (`\ud800`), which UTF-8 cannot store. String fields carry length caps,
free-text names go through HTML sanitization, numeric fields that feed the calculation (fuzzy
bounds, the project scale) refuse `NaN` and infinity, and list endpoints clamp their page size
(`MAX_PAGE_SIZE = 100`, `api/pagination.py`) so a single request cannot ask the database for an
unbounded result set. The GDPR export is the one deliberate exception to the list caps, since
Article 20 requires the full dataset. `api/README.md` records the exemption, and the route itself
carries no note.

Stored user text is cleaned of more than HTML. A project's name, description and unit and an
opinion's position lose their tags and every character that renders as nothing: control characters
except the line break and the tab, Unicode format characters (bidirectional overrides, zero-width
characters, the soft hyphen), variation selectors and the other default-ignorable code points
(`api/utils/invisible.py`, called from `sanitize_text`). Such a character could reorder what a
reader sees or split a number in two. Some visible text changes with it: an emoji built with a
zero-width joiner is stored as its separate emoji and one with a presentation selector as its plain
form, while the line and paragraph separators and the braille blank (U+2800) are kept as visible
space. A name that is empty after the cleaning is refused. User first and last names are not cleaned
but refused when they hold one (`validate_name_format`).

The cleaning strips tags but leaves `&`, `<` and `>` as typed, so "R&D" is stored as "R&D" and not
as an HTML entity. The text is stored as plain text: React renders it as text nodes, the PDF
renderer escapes it, the assistant's context cleaning removes angle brackets, and no page, export
or e-mail renders it as HTML (e-mails do not carry these fields). A new place that puts this text
into HTML must escape it. An unfinished tag at the end of a text (`a <b`) is text too and stays.
Cleaning never makes a value longer, so the text always fits its column.
Text stored escaped before the sanitizer stopped escaping was decoded once by the data migration
`3d7a9e5c1f42`.
Input whose tags are nested five or more levels deep cannot be cleaned and is refused.

Text a model writes reaches the browser only through the optional assistant panel, which
renders answers with react-markdown limited to an element allowlist (`p`, `strong`, `em`,
`ul`, `ol`, `li`, `code`, `br`, and `h1` to `h6` re-rendered as semibold paragraphs, with
`unwrapDisallowed`), loads no raw-HTML plugin, and turns a source into a link only when its URL
is `https://`. The server removes invisible formatting characters from an answer, also those
written as HTML character references, before the panel or an API client gets it.

## Configuration and profiles

The app runs under one of three profiles selected by `APP_ENV`: `dev`, `test`, `prod`
(`api/config.py`). Two environments are deployed, dev and prod. `test` is the profile of the
test suite. A deploy must satisfy nine invariants that fail startup rather than boot
insecurely (`_validate_deploy_invariants`): the `SECRET_KEY` must be strong, the guard
refuses SQLite in favor of PostgreSQL, `redis_url` must carry a value,
`cloudflare_origin_secret` must be present, `CORS_ORIGINS` must include at least one
remote origin, `frontend_base_url` must not point at the service's own machine (a localhost
name, a loopback address or the unspecified one, such as `0.0.0.0`), since every activation
and reset link builds on it, a real email provider must answer, `DEBUG` must be off, and
`MIGRATION_DATABASE_URL` must carry a value even when it repeats `DATABASE_URL`. All nine
apply to every deploy, production and the Railway dev service alike.

"Deployed" is not the same as "not dev". The dev *service* has its own database and a public
URL, so it meets the same invariants. `is_deploy` decides it in three steps. `prod` always
counts, even on a laptop. `test` counts unless `TESTING` is set, which exempts the pytest suite and holds
any other `test` process to the invariants. `dev` counts only when a
`RAILWAY_ENVIRONMENT_NAME` marks it as a deploy, and again only when `TESTING` is unset. A
laptop and a CI runner carry no such marker, so the invariants never break the local
suite. The app serves the interactive API docs (`/docs`) only outside
production.

The assistant, which runs its models locally by default or at a hosted provider per role, has a
check of its own, separate from the nine invariants. `assistant_enabled` defaults to `false`, and
`_validate_assistant_deploy` refuses to start when it is `true` on a Railway environment whose
name is not `dev` or `prod` (compared stripped and case-insensitively, so an unknown or
renamed environment is refused). The `prod` profile is a deploy like the dev service and is held to
the rules that follow. On any deploy the validator also requires the three model roles to be `api`, since a local model
server is not reachable there, and refuses `ASSISTANT_RATE_LIMIT_PER_HOUR`,
`ASSISTANT_ADDRESS_TURNS_PER_HOUR` or `ASSISTANT_GLOBAL_TURNS_PER_HOUR` at `0`, which would switch
the cap off, and an address limit that is not below the global one. The model is shown each
expert's name and position in the opinions block, except for members who objected to the assistant
(`users.assistant_objection`, set through `PUT /api/v1/users/me`): their rows are left out for
everyone but themselves. The result block still includes their values in the aggregates (mean,
median, best compromise, number of experts), so with a single objector their values follow from the
aggregates and the visible rows; the prompt forbids the model to compute them. The missing row also
shows other members who objected. Tracing records a chat turn only when it certainly reads nothing
of a project: the mode is `workflow`, and neither the request nor the turn's context names a
project. For such a turn LangSmith gets the question, the history, the documents found, the model
calls and the answer, a name typed into the question included. For every other turn no run is made,
so nothing the turn reads from a project reaches LangSmith. The rule leans on the chat panel, which
keeps one conversation per project and one for the general window. A request built by hand sends
whatever its author put into it. The tracing section of
[`api/assistant/README.md`](../api/assistant/README.md#tracing) has the detail. With
`assistant_langsmith_enabled` on, a deployed service must use the EU endpoint and a named project
other than the local default, and the LangSmith library's own switches (`LANGSMITH_TRACING` and its
`LANGCHAIN_` variants) and its
`RUNS_ENDPOINTS` lists are refused there: `assistant_langsmith_enabled` is the only way to turn
tracing on. The key, https and loopback checks stay in `_validate_assistant_providers`. On a
deployed service with the assistant on the validator also pins each hosted role: the base URL host must be in
`_ASSISTANT_PROVIDER_HOSTS` (exact match without regard to case, no user, password or port other than 443) and the model
id must be in the role's reviewed set, both constants in `api/config.py`, so a changed variable
cannot send prompts and the provider key to a host or model that nobody reviewed. It also refuses
a mode outside `_ASSISTANT_DEPLOY_MODES` (`workflow` only): the tool modes wait for a review of
their controls. The
environment-name refusal, the hosted-roles rule and the tracing rules also fire when
`RAILWAY_ENVIRONMENT_NAME` is set, so a Railway process that carries `TESTING=1` and slips past
`is_deploy` is still held to them. The assistant router is registered only when the setting is on,
so a service that leaves it off answers 404 for the whole `/api/v1/assistant` prefix.

## Network and edge

The public origin is `becomify.app`, served through Cloudflare, and each deployed
environment has its own API host under it: `api.becomify.app` (production)
and `api-atelier.becomify.app` (dev), and its own frontend host, `www.becomify.app` and
`atelier.becomify.app`. A Cloudflare Transform Rule per environment injects a shared secret
header into the API and frontend hosts, and the origin then checks it (`cloudflare_origin_secret`,
a different value per environment, demanded of every deploy by
`Settings._validate_deploy_invariants`).

A deployed backend refuses with a 403 any request that does not carry the secret
(`api/middleware/origin_lock.py`). The rule applies to every path on every API host, and the
refusal is logged as `origin_refused` without the value that was sent. During a rotation the
service also accepts the previous value (`CLOUDFLARE_ORIGIN_SECRET_PREVIOUS`, see
[secrets](secrets.md)). A CORS preflight is answered by `CORSMiddleware` before the lock, so
the browser can still read a refusal.

One request needs no secret. It is `GET /api/v1/health` addressed to a platform probe's
host name, `healthcheck.railway.app` (Railway's probe of a new deploy) or `localhost` (the
image's own `HEALTHCHECK`). That route returns only a status and the version.

The frontend containers apply the same rule. Their nginx answers 403 to a request without the
`X-Origin-Verify` header (`frontend/nginx.conf`) and accepts the previous value during a rotation.
The variables are `CLOUDFLARE_ORIGIN_SECRET` and `CLOUDFLARE_ORIGIN_SECRET_PREVIOUS`, the same names
the API uses, and on Railway each frontend service references the values of the backend service of
its environment. An entrypoint script (`frontend/docker-entrypoint.d/40-origin-lock.sh`) reads them
when the container starts, so the secret is never part of the image. A value is 32 to 128 URL-safe
characters (`A-Z`, `a-z`, `0-9`, `_` and `-`) and is compared exactly, letter case included. The
script stops the container on any other value. The one exemption is `GET /healthz`, the image's
health path, and only when addressed to `healthcheck.railway.app`, Railway's probe of a new deploy.
The check is off only outside Railway, which is how local development, the compose stack and CI run
the image. A Railway deploy without the secret, or with a previous value and no current one, refuses
to start, as the API does. The frontend keys its fail-closed rule on Railway's
`RAILWAY_ENVIRONMENT_NAME`, as the API keys its deploy check on the Railway environment, so a deploy
outside Railway must set the secret or the frontend runs unlocked.

The API lock was checked from outside on 2 November 2026, on dev, test and prod, the three
environments then in service. One `GET /api/v1/health` without the secret, sent to the Railway address behind the API host and
naming that host, got a 403 on each, and the same path through Cloudflare got a 200. The check
covers those three API hosts.

Two Better Stack chart alerts watch for refused requests in the logs, one per backend log source,
because one alert cannot read both. "Prod: requests refused at the origin" sits on the dashboard
"BeCoMe backend alerts" (source `become-backend-prod`), and "Dev: requests refused at the origin"
on "BeCoMe dev backend alerts" (source `become-backend`). Each counts the records with
`event="origin_refused"`, which `api/middleware/origin_lock.py` writes with
`ip="unverified-origin"` and a `reason` of `missing_header` or `secret_mismatch`, through the
`event` label the sources already extract. The label has existed since the extraction was set up
on 10 November 2026. The counts it feeds outlive the raw records, which Better Stack keeps for
3 days, and from 10 to 23 November they were zero on both sources. An incident opens when 3 or
more refusals fall in a 5-minute window and that stays true for 10 minutes, so it comes at least
10 minutes after the failure starts, and only when there are at least 3 refusals in every 5
minutes, about one every 100 seconds. It emails the team and resolves once the 5-minute count stays
under 3 for 10 minutes. A stray direct hit or a short scanner burst does not hold for 10 minutes.
A broken or missing Transform Rule refuses every request, so traffic of that rate or more keeps
the count above the threshold. Below that rate, the API uptime monitor described further down
still catches the same failure as a 403. The refusal record comes from the origin lock itself, so a refused health check
writes one even though the health route adds no access log line. A `reason` of `secret_mismatch`
points at the rule and the variables disagreeing, and `missing_header` at traffic that skipped
Cloudflare or a rule that no longer covers the host, with `path` showing what was asked for. These
alerts read the backend logs only: a refusal by the frontend's nginx is not in Better Stack, and
on prod the `www.becomify.app` uptime monitor catches a frontend host the rule misses. Tested on
23 November 2026 on dev: with the threshold lowered to one record in one minute and no hold, three
direct requests without the header opened an incident in about two minutes, and the alert's
usual settings were then restored. The prod alert has the same settings and was not fired.

The dev environment also sits behind Cloudflare Access on both hosts. One Access application,
"BeCoMe dev", covers `atelier.becomify.app` (the frontend) and `api-atelier.becomify.app` (the
API). Its "Owner only" policy allows the owner's email addresses through a one-time PIN. A second
policy of type Service Auth admits one Access service token, which only the Better Stack monitor
of the dev API uses. The policy belongs to the same application, so that token passes Access on
both dev hosts, not only on the health route, and its blast radius is the dev environment. The
ACME challenge path described below needs no token, because its own application lets everyone
through. Any other request without an Access
session gets a 302 to the Access login on every path of both hosts, `/api/v1/health` included,
except CORS preflights, which pass to the origin (next paragraph) and the ACME challenge path
described below. `api.becomify.app` and `www.becomify.app` stay public, and the origin lock still
applies behind Access. Checked from outside on 23 November 2026, and the ACME challenge
exception on 24 November 2026.

The application has `eager_redirect_cookie_setting` on. At login Access walks the browser
through every hostname of the application and sets its session cookie on each, so the SPA's
credentialed `fetch` calls to the API host carry an Access cookie without a top-level visit to
it. A browser whose Access session predates this setup keeps a valid cookie for the frontend
only, so a reload logs nobody in and API calls fail with a CORS error until the user logs out of
Access (`https://atelier.becomify.app/cdn-cgi/access/logout`) and logs in again. When the 24-hour
session expires, a reload sends the user through the login, which sets the cookie on both hosts
again. `options_preflight_bypass` is on as well: browsers send no cookies on a CORS preflight, so
Access cannot authenticate one, and it lets OPTIONS requests through to the origin, where
`CORSMiddleware` answers them. A service token in the browser is no option, because its secret
would ship in the JavaScript that every signed-in user of the frontend downloads, as a credential
tied to no person. A policy keyed on the Origin or Referer header would not protect anything
either, since any client outside a browser sets those headers freely (and Access has no such
selector).

Cloudflare runs SSL mode Full (strict) for the whole zone, so it verifies the certificate each
Railway origin presents and answers 526 when one is expired or does not match the host. Railway
issues and renews those certificates (Let's Encrypt, about 90 days) through HTTP-01 challenges
that arrive through Cloudflare. Access would answer a challenge on a dev host with a 302 to its
login, and the certificate would expire unrenewed (the `atelier.becomify.app` one did on 29
October 2026). A second Access application, "BeCoMe dev ACME challenge", therefore covers
`/.well-known/acme-challenge/` on both dev hosts with one Bypass policy for everyone. The more
specific path wins over "BeCoMe dev", so only that path is open and the rest of dev stays behind
Access.

The weekly workflow `.github/workflows/origin-certificates.yml` connects to each origin with the
public host name as SNI, verifies the chain and the host name, and fails when that check fails or
fewer than 21 days of validity are left, so a failed renewal shows up before Cloudflare starts
answering 526. It reads the list of public hosts and their Railway targets from the repository
secret `ORIGIN_CERT_TARGETS`. The list is secret because a target reaches the origin without
passing Cloudflare, and the workflow masks it and prints only the host, the days left, the
issuer and, on a failure, the OpenSSL verify code ([secrets](secrets.md#ci-secrets)).

For a verified request the client IP comes from `CF-Connecting-IP`
(`api/utils/client_ip.py`). The transport peer is not trusted, because uvicorn runs with
`--proxy-headers --forwarded-allow-ips='*'`, which makes `request.client.host` only as
trustworthy as whatever wrote `X-Forwarded-For`. Without the secret a deployed service could
trust neither `CF-Connecting-IP` nor the peer and would key every request under one constant,
collapsing all callers into a single bucket.

CORS carries explicit allowed origins and `allow_credentials=True` (required for the cookie
session). It permits the `X-CSRF-Token` header on the way in and exposes it on the way out,
since the SPA reads the CSRF token off the response.

Both tiers send security response headers: the API from middleware
(`api/middleware/security_headers.py`), the SPA from nginx (`frontend/nginx.conf`). Their
Content-Security-Policies match except where the SPA genuinely needs more. Its `connect-src`
names the API origin, which is cross-origin on the deploys, plus the Sentry ingest hosts the
browser SDK reports to. Its `img-src` names that same API origin, because the API serves
profile photos and `<img>` tags render them, which is an image load rather than something
`connect-src` covers. The Docker build bakes that origin into the policy from the same
`VITE_API_URL` build argument the bundle uses, so the served policy cannot drift from the
URL the app actually calls. Its `script-src` and `frame-src` name
`https://challenges.cloudflare.com`, because the bot check's widget loads its script from
there and runs its challenge in an iframe served by it. Without both, no token is ever
minted and all four auth forms stay unsubmittable. `tests/integration/test_frontend_csp.py`
asserts those directives against the config: a CSP that under-permits fails silently, since
the browser drops the request before it reaches the origin and nothing appears in the logs.
Its `script-src` also allows exactly one inline script, by its sha256 hash and never with
`'unsafe-inline'`: the pre-paint script in `frontend/index.html`, which sets the theme class
and a language flag on `<html>` before first paint. It reads two `localStorage` keys
(`become-theme`, `become-language`), the language that the build wrote on the page and the browser's
language list, and takes no input from the URL. It also keeps the last click on a button that comes before the app, in memory only, and the app
then makes that click again. Changing one byte of it changes the hash, and the same test fails until `nginx.conf`
carries the new one.

The build prerenders the public pages, and nginx sends their HTML with `expires -1`, which gives
`Cache-Control: no-cache`, rather than an `add_header Cache-Control`: a location that sets any
`add_header` of its own stops inheriting the server-level security headers, and the HTML must keep
them. The not-found page and the app shell for the routes behind a login are served the same way,
from locations with no `add_header`, and every unknown path answers a real 404.
`scripts/ci/check-prerender.sh --docker` fetches pages from the built image and checks the
CSP header on each. The prerender fails the build on a `<script>` in the rendered HTML, and
`check-prerender.sh` also checks that every inline script of every built page has its hash in the
policy.

A public page exists in English and in Czech, and nginx picks the file by the cookie `become_language`, then
by `Accept-Language`. Both inputs only choose between two file names written in `nginx.conf`, so no
value of theirs reaches a path or an answer. `Vary` names them. It comes from a variable at the server
level for the reason above. The cookie holds `en` or `cs` and nothing about the person. A script writes it, so it
is not `HttpOnly`. It has `SameSite=Lax`, `Secure` on HTTPS and no `Domain`, and it ends with the browser session. Cloudflare does not
cache the HTML (`cf-cache-status: DYNAMIC`). A cache rule that did would have to switch `Vary` on as
well, because Cloudflare leaves it out of the cache key otherwise.

Both tiers send `X-XSS-Protection: 0` on purpose: the legacy auditor it enables is
unreliable, browsers have dropped it, and its blocking mode has itself leaked cross-origin
information. The CSP is what constrains injection.

The correlation ID does not travel on trust either. The API echoes an inbound `X-Request-ID`
on the response and writes it to every log record of the request, so it reuses one only when
it looks like an ID, meaning a short and conservative alphabet, and substitutes a fresh UUID
otherwise (`api/middleware/request_logging.py`).

## Logging, observability, and privacy

The deployed profiles emit structured JSON. Each request carries an `X-Request-ID`, and a
context filter binds that request id and the acting user id onto every `api.*` log record
through contextvars (`api/observability/logging_context.py`), so a service or security log line traces
back to a request without threading identifiers by hand. Personal data stays out of the
logs: what goes into the record is a truncated keyed digest (`email_hash`), never the
address itself. The key matters, because anyone holding the logs can reproduce a plain
SHA-256 of an address, so they could confirm whether a given person has an account by
hashing a guess. The tag is an HMAC keyed with `LOG_HASH_KEY` (falling back to
`SECRET_KEY`), which makes it meaningless outside the application while still correlating
repeated attempts on one account. Rotating the fallback re-tags every later record, so set
`LOG_HASH_KEY` explicitly where that correlation has to survive a rotation.

The rule for any new log record: identifiers, keyed tags, and counts, never the values
themselves. Allowed are `user_id`, `project_id`, `invitation_id`, `jti`, `sid`, `ip`,
`status_code`, `duration_ms`, `row_count`, and the `reason` for refusing a request. The
assistant's `assistant_turn` record also lists the sources a turn used, by number, title,
section heading and layer; it never holds a source's excerpt, address or file path, or the
question. The object storage failure records (`s3_upload_failed`, `s3_open_failed`,
`s3_delete_failed`, `s3_list_failed` and the `s3_open_miss` record) carry the gateway's error code
as `s3_error_code` and the HTTP status as `s3_http_status` when the gateway answered, never the
gateway's message. A batch deletion that the gateway accepted while single keys failed carries the
first error code and two counts, and no status. Never
logged, at any level: passwords and password hashes, raw JWTs, the CSRF cookie or header
value, the email API key or bucket credentials, the `Authorization` header, any request or
response body, raw email addresses, activation or reset tokens and the URLs carrying them,
and free-text user content such as a project description.

The client `ip` is logged on purpose. Every API request except the health check and CORS
preflights writes it to its access record (`api/middleware/request_logging.py`), and the auth,
CSRF and rate-limit events carry it too.
The value comes from `get_client_ip`, so a request without the origin secret logs the
`unverified-origin` constant instead of an address. The privacy notice discloses this.
Sentry events hold no client address. The backend leaves it out, including the `ip` field of
the log records the SDK turns into breadcrumbs and event extras (`api/observability/sentry_filter.py`,
below). The browser SDK runs with `userInfo` off (`reportingOptions` in
`frontend/src/lib/sentry.ts`), which tells Sentry not to infer the address of the sender.
Sentry would still look up the city of that address, so the browser's events carry an empty
`user.geo`, which stops the lookup.

The breadcrumbs of the browser's events leave out what people wrote (`scrubBreadcrumb` and
`reportingOptions` in the same file). For a click or a key press Sentry gets the tag, `id`,
`class` and `type` of the element, and every other attribute the SDK quotes, such as
`aria-label` or `title`, arrives as `[redacted]`. From the console it gets the text of the
app's own log lines with the fields `status` and `requestId`, and the class of an error that
is logged on its own. An earlier report is named by its id. Addresses stay without their
tokens: the app puts no text of a person into them.

The message of an error is rebuilt from the texts that `frontend/src/lib/error-text.ts` lists:
what the browsers, the libraries and the app itself write, without the value they put beside
it. A failed `JSON.parse` arrives as `Unexpected token [...] is not valid JSON`, a refused
request as its status, and a message with no known text as `[redacted]`. The class of the
error, its causes and its stack stay. Chromium copies the message into the stack, so after a
message of several lines, or of a class not named an error, only the files of this site count
as frames. The extra data the SDK puts beside an error is dropped (`scrubEvent`).

Retention depends on the provider, not on this code. Better Stack keeps log records for 3
days, a setting on each of the two backend sources. The backend also writes those records to
stdout, and Railway makes that copy available for 7 days on the Hobby plan. It publishes no
fixed date for deleting that copy. Sentry keeps crash reports and performance
traces for 30 days, which comes with the free Developer plan. A plan change moves
Railway's period or Sentry's. All three were checked on 2 November 2026, Railway's against its
documentation and the age of the records `railway logs` returned. The privacy notice states the
same periods, and `frontend/tests/pages/Privacy.test.tsx` pins its wording to them. Nothing pins
this page or [`data-location.md`](data-location.md), so a change of period means editing all
three.

Two specific traps are worth naming. First, the digest that `api/auth/login_throttle.py` and
`api/auth/email_throttle.py` share (`api/auth/identifier_digest.py`), like the one in
`api/assistant/rate_limit.py`, is a **plain, unkeyed** SHA-256 of the identifier. It exists to
key the store, not to reach a log. Writing it out would rebuild
exactly the oracle the key in `hash_email` prevents, so no record in those modules names the
account. That covers the traceback too: redis-py writes the text of a failed pipeline command, key
included, into the error's message. A log traceback prints only the class of the error, and the
error tracker's event holds no message of a Redis error, so for both the cut is a second layer.
`api/observability/redis_error_text.py` still cuts the error back to the server's reason before the three
throttles and the revocation store log it. The `RevocationStoreError` the store raises has a fixed
message and keeps the Redis error as its cause. A connection error keeps the address of
the store. The two in `api/auth/` name the flow (`key_prefix`, `op`), and the assistant's names
only its event. The address-scoped event belongs at the call site in `api/routes/auth.py`, which
has the keyed tag. Second, `api/observability/logging_config.py` pins `sqlalchemy.engine` at WARNING, and that
logger must stay above DEBUG on any deployed service: its DEBUG level prints bound query
parameters, which on this schema means bcrypt hashes, addresses, names, and reset-token hashes
shipped to the log drain in the clear. That pin matters because the dev deploy now runs at
`LOG_LEVEL=DEBUG` against a real database.

The login lockout, the current-password lockout and the email cap all fail open, and that is
now alerted rather than silent. A Redis outage lifts the per-account login lockout, the
per-account current-password lockout and the per-address email cap while the request still
succeeds, so each failure path logs `throttle_store_unavailable` naming the
operation and the flow. Those records go out at **ERROR**, and that level is the alert. The app
initializes Sentry with a `LoggingIntegration` whose `event_level` is ERROR (`api/main.py`),
so ERROR is what turns a record into an issue, and an issue is the only thing that pages. At
WARNING these records were a breadcrumb on some later event, which meant the brute-force
lockout could stay off for the length of an outage with nothing raised anywhere, since the
request it happened during returns normally, so there is no other symptom to notice. The
accepted risk is unchanged. What changed is that it now announces itself. The assistant's
hourly cap does not fail open: on a Redis error the turn is refused with `503` and the body of
an unreachable model server, and nothing is counted in memory (a read timeout after Redis ran
the count can leave at most one message counted until the window closes), since a per-process
count that
starts at zero would give a user who had spent the hour in Redis a second budget. The record
`assistant_throttle_unavailable` goes out at ERROR. Where the assistant runs
in production, the alert rule below fires for it as for the other throttles; on the dev
service the record is for whoever reads its log.

The level alone is not the whole alert, because the Sentry project's only other rule fires on
*high priority* issues and Sentry does not necessarily rank a logged error that high. A
dedicated rule, **"Fail-open throttle: store unavailable"** on the `python-fastapi` project
(the name stays from when the throttles only failed open), matches any event whose message
contains `throttle store unavailable`. For the assistant's cap it now fires when a turn is
refused, not when a fallback count starts. It notifies on a new
issue, a regression, **or** five events in an hour. That last condition is what covers a
second outage weeks later: by then the issue is neither new nor a regression, and a rule
without it would stay silent exactly when the lockout is off again.

The revocation store fails *closed* instead. A decode-path error surfaces as a plain 401,
while a failed session write on login, refresh, or logout surfaces as a 503 through
`revocation_store_unavailable_handler`, so a Redis outage is visible to the caller either
way. The store's own record, `revocation_store_unavailable`, is at WARNING, because the
request already fails and the caller already knows. A request that ends in the 503 also gets the
handler's `revocation_store_request_failed` record at ERROR.

Every 401 for a request's access token writes a `token_rejected` record that names the reason. A
request with no token (`missing_token`), an expired token (`expired`) and one that is no token or
has unusable claims (`malformed`) stay at DEBUG: visitors and active sessions cause the first two
all day, and a string that is no token says nothing about the application. A signed token with
unusable claims, such as one issued in the future, lands under `malformed` too. A token that is not
signed with the application's key and algorithm (`bad_signature`) is a WARNING. After a change of
`SECRET_KEY` every open session that sends a request causes at least one; otherwise the token was
made elsewhere. Anyone can send such a token without signing in, and the request limits count per
address and path, so they do not cap these records: one record alone is no alarm. The caller gets
the same answer in each case. A refresh token that fails these checks writes the same record. A
token that validates for a user who no longer exists (`user_not_found`) is a WARNING with the user
id, because deleting an account invalidates its tokens.

Unhandled errors hit a catch-all `500` handler and, when `SENTRY_DSN` carries a value,
Sentry. The handler's `unhandled_exception` record carries `exception_type`, the class of the
exception, and `root_cause_type`, the class of the first exception its traceback prints.

Better Stack watches the deployed services from outside and from the logs. Besides the
monitor on `https://www.becomify.app/`, two uptime monitors call `/api/v1/health` through
Cloudflare on each API host: `api.becomify.app` (prod) and
`api-atelier.becomify.app` (dev). Each runs every 3 minutes from four regions, follows no
redirects, and opens an incident and emails the team on any status other than 200. The dev API
monitor passes Access with a service token held in its request headers in Better Stack. A 302
there means the token expired or was revoked, the Service Auth policy changed, or the monitor's
headers are wrong, see [secrets](secrets.md#access-service-token). The API monitors
exist because of the origin check: with a wrong `CLOUDFLARE_ORIGIN_SECRET` on the backend every
API request answers 403 while the frontend stays up. There is one rule per environment and it
covers the frontend host too, so a broken Transform Rule takes the frontend down as well, since
its nginx checks the same header, and the monitor on `https://www.becomify.app/` catches that.
The origin lock
lets the health route through without the secret
only for the platform probe's host names (`healthcheck.railway.app` and `localhost`), so a check
addressed to an API host passes the origin check like any other request. A crashed backend is
caught the same way. The health route is in
`_SKIP_PATHS` of `api/middleware/request_logging.py`, so a check that passes adds no log line,
while a refused one is still recorded as `origin_refused`. The two origin-refusal alerts above
complement these uptime monitors: they read the refusals themselves, not the status a visitor
sees.

The two backend log sources (`become-backend`, `become-backend-prod`)
extract four values from every record: the `event` field; `req_kind`, which sorts a request-log
completion line into `heavy` (`POST /api/v1/calculate`, opinion writes, which recalculate, and the
result export), `assistant`, `crud` (any other `/api/` path) or `other`; `status_class` (`2xx` to
`5xx`); and `duration_ms` as a histogram. The extraction applies only to records ingested after it
was created. The dashboard "BeCoMe backend alerts" charts these values, and the alert rules read
them. The abuse, 5xx and latency rules exist on prod only and notify the team by email.

Two rules watch for abuse and errors. The first counts `login_failure` and `access_denied` events
apart and opens an incident of its own for either one that reaches 10 within five minutes.
It does not count `project_not_found`, because a stale link to a deleted project is ordinary traffic.
The logs of the three sources then in service for 7 to 10 November 2026 held no `login_failure` or
`access_denied` at all. The login lockout trips at 10 failures per account in 15 minutes, so ten
in five minutes is one account running into its lockout, or several accounts at once. The second
fires on any 5xx response within five minutes, counted by `status_class`.

Two rules watch latency. CRUD p95 above 500 ms over an hour fires when at least 20 such requests
fall in that hour. Calculation p95 above 2 s over an hour fires when at least 5
`calculation_completed` or `recalculation_completed` events do; it reads their own
`duration_ms`, the time of the work itself and not of the request.

The minimum counts are there because at current traffic a p95 over two or three requests is
noise. Dev has the same extraction and dashboard but only the origin-refusal alert, on its own
dashboard "BeCoMe dev backend alerts", and none of the rules above: its traffic is probes and
testing, not users.

Sustained CPU above 70 % is not alerted. CPU is a Railway metric that Better Stack does not
receive, so that trigger stays unwatched until it is decided where metrics live.

What Sentry receives of a request, and the frame locals of a traceback, are limited by separate
settings, and the product needs both. Two layers keep request data out, and each is tested without
the other (`tests/unit/api/test_sentry_collection.py`). The first is the SDK's own `data_collection`
option (sentry-sdk 3.1.0), which `data_collection()` in `api/observability/sentry_filter.py` builds and
`api/main.py` passes to `sentry_sdk.init`. The SDK's defaults for it collect widely: the user, the
query string, request bodies, model and GraphQL data, the parameters of a query and frame locals. So
every key is set on purpose. `user_info` is off, which leaves the client address off events and
spans. Cookies and the query string are off, and `http_bodies` is empty. The header allowlist names
`host`, `accept`, `content-type` and `content-length`. `gen_ai`, `mcp`, `graphql` and `queues` are
off, so no prompt, completion or message body is collected. `database_query_data` is off, so the
breadcrumb of a query carries no bound parameter. `stack_frame_variables` is off, and
`frame_context_lines` stays at 5, the source lines around each frame, of the app and of the
libraries, as sentry-sdk 2 sent them by default. The SDK matches an allowlisted header name as a
substring, so `accept-encoding` passes, and it replaces the value of any other header with
`[Filtered]` and keeps the name. That is why the second layer applies the exact allowlist again. The
settings `send_default_pii` and `include_local_variables` of sentry-sdk 2 no longer exist, and
`user_info` and `stack_frame_variables` replace them. Frame locals matter because the auth handlers
bind the parsed request body to a local, so with locals enabled a fault anywhere under `register`,
`change-password`, or `reset-password` would ship `repr()` of that model to the tracker, meaning the
plaintext passwords, or a reset token that is still redeemable. The frames of Starlette and FastAPI
also hold the whole request, headers included, in their locals. Sentry's own scrubber does not catch
this, because it matches local *names* against a denylist and the leaking local goes by `data`. No
hook looks into frame variables, so frame locals are the one kind of request data that only the SDK
setting keeps out. As a second line of defence, the credential fields in `api/schemas/auth.py` carry
`repr=False`, so those values stay out of any `repr()` regardless of who calls it. The second layer
is three hooks in `api/observability/sentry_filter.py`: one for events, one for spans and one for the breadcrumbs
of library log records. `before_send` is `filter_event`. It drops the repeats of a
failed start or stop, described below, and runs `scrub_request_data` on every other event, which
includes the events of the logging integration and of the SDK's unraisable-exception hook. That
function
keeps the headers `host`, `accept`, `content-type` and `content-length` only, and removes the
cookies, the request body, the environment block, the query string, and the client address on the
user. It also removes the `ip` field from the data of log breadcrumbs and from the extras of an
error event, because the SDK copies the extra fields of a log record there. In the breadcrumb of an
outgoing request it cuts the credentials, the query string and the fragment off the address (`url`
in the crumbs of the httpx and httpx2 integrations, `url.full` in those of the stdlib and boto3
ones) and drops `http.query`, `http.fragment`, `url.query` and `url.fragment`, because the SDK
appends the fragment to that address whatever `data_collection` says. An address it cannot parse is
dropped. The SDK masks credentials as `[Filtered]:[Filtered]@`, which does not parse with a host
name or an IPv4 address, so such an address is dropped. With an IPv6 literal, whether it parses depends
on the Python patch release: where it does, the address is kept without the credentials, and where
it does not, the address is dropped. Since sentry-sdk 3 there
are no transactions: a sampled request is a segment span, and `before_send_span` runs `scrub_span`
on every span. It keeps the `http.request.header.*` attributes of the same four headers and drops
the others, the request body, the user agent (which no `data_collection` key covers), the client
address, every `user.*` attribute, the query attributes `http.query` and `url.query`, and
`url.fragment`. It cuts the credentials, the query string and the fragment off `url.full`. Spans
also carry the process command line, the database and storage host names and the storage object key,
which holds a user id. None of them is a request value, and the logging rules allow ids. The SDK
sends the original span, with every attribute, when this hook raises, so the function never raises.
`max_request_body_size="never"` is a third guard behind the empty `http_bodies`. The Redis
integration is disabled (`disabled_integrations`), since it records the first argument of each
command, which for the throttles and the revocation store is a key built from a digest or an id.
`LangchainIntegration`, `LanggraphIntegration` and `OpenAIIntegration` are disabled there too, since
each enables itself when its package is installed, with the assistant extra, and reports a failed
model call with the exception's message, which can hold a question or the model's text. Since
sentry-sdk 3 the SDK no longer switches `OpenAIIntegration` off while `LangchainIntegration` is on,
so all three are listed. A failure of the assistant reaches Sentry through its log record, which
names the exception type only. The app passes `LoggingIntegration(level=None, event_level=ERROR,
breadcrumb_level=INFO)`. An ERROR record becomes an issue and an INFO record becomes a breadcrumb.
The request lines of the HTTP clients stay out of those breadcrumbs: `httpx`, `httpx2`, `urllib3`
and `botocore` are pinned at WARNING in `api/observability/logging_config.py`, because `httpx2` logs every request
at INFO with its full URL and `urllib3` a redirect with its target and the new location. The
WARNING records of `urllib3.connectionpool` and `urllib3.connection` carry a request target too,
and the SDK's logging integration ignores both loggers by default. A test notices if it stops.
No record is sent as a Sentry log, because such a log would carry the message and the extra fields
of the record past both hooks. Turning the logs on would need the reduction below in
`before_send_log` too. `attach_stacktrace` is off, as it was by default in sentry-sdk 2.
Version 3 would attach the current stack to a message without an exception, and the issue of such an
ERROR record, which is grouped by its message, would change. The SDK's dedupe integration drops the
ERROR record of the handler for an exception that `UnhandledErrorMiddleware` has already reported,
so that exception is one issue, marked unhandled. The database engine is created with
`hide_parameters=True` (`api/db/engine.py`), so SQLAlchemy leaves the bound values out of the
parameter block of its exception messages and of the SQL echo. PostgreSQL's own error text can still
quote a value, in a `DETAIL` line or in the message of a type error, so `api/db/error_text.py`
reduces it before it reaches Sentry or a log handler. A database error reaches Sentry and the logs
as its exception type, the first line of its message cut at the first quote mark, the SQLSTATE and
the constraint, table and column names; the `DETAIL`, `HINT` and `CONTEXT` lines and the SQL
statement are dropped. The Sentry filter does this for every exception of an event's chain. The JSON
and text log formatters, the Better Stack handler and Python's last-resort handler do it for the
traceback of a log record. A traceback in a log record prints every other exception by its class
name alone, because the message of any exception can hold what a user wrote. The frames and the
chain of causes and contexts stay. `SafeTextFormatter` and the JSON formatter rebuild the traceback
each time they format a record, so a handler that ran earlier with a plain formatter cannot leave
the standard library's text for them to reuse. A class whose message is built from type names, code
places, counts and the names an operator chose can mark itself with `keeps_its_message` and then
prints the first line of that message. `AssistantTurnFailedError` does, so a stream that fails after
it started still shows the failed type and place. So do `SetupError`, `MissingFileError` and
`CollectionUnavailableError`, which tell an operator what to put right. The error tracker's event carries no exception message other than two kinds. One is
a database error's reduced text, which an unpaired entry from a SQLAlchemy or driver module also
keeps. The other is the first line of a marked class. The Sentry filter sets the `value` of every
entry of `exception.values` to an empty string, and the `type`, `module`, `mechanism` and frames
stay. A database error keeps its reduced text, and an exception of a class marked
`keeps_its_message` keeps the first line of its message when the filter can pair the event's entry
with the exception. An entry it cannot pair is blanked, except one that names a SQLAlchemy or driver
module, which keeps the first line of its message cut at the first quote mark. An exception of any
other kind reported without a traceback reaches the tracker as its type alone, with no frames. A
failed connection has no SQLSTATE, and its first line breaks off at the host name, so it also
carries one fixed reason label, `(connection failure: <label>)`, and the Sentry event gets the tag
`db.connection_failure` with the same label. The labels are `authentication`, `unknown_database`,
`too_many_connections`, `unavailable`, `ssl`, `refused`, `timeout`, `dns`, `unreachable`, `closed`
and `other`. The host, address, port, user and database name never appear.

The formatters and the Sentry filter act on a logged traceback only, and a traceback prints the
class name only, as above. The message and the arguments of a log record are literal text and
fields: a caught exception reaches a log call only as `exc_info`, as its type name, or as the place
it was raised (`raised_at`), apart from two listed functions that read a role tag (`role_of`) or an
S3 error code and status (`_gateway_error_fields`) off it.
`tests/unit/api/test_exception_text_in_logs.py` walks `api/` and fails on an exception variable in a
log call outside these forms. It fails on the same in `print`, `warnings.warn` and these Sentry
calls, matched by method name on any receiver: `capture_message`, `capture_event`,
`set_context`, `set_extra`, `set_tag`, `set_tags`, `set_user` and `add_breadcrumb`. It also fails
on the `traceback` functions `format_exc`, `print_exc`, `format_exception`,
`format_exception_only`, `print_exception` and `print_last`, on a `TracebackException` built by
its constructor or by `from_exception`, and on `sys.exc_info()`,
`sys.exception()`, `sys.last_value` and `sys.last_exc`, wherever they are called or referenced,
except `exc_info=sys.exc_info()` and `exc_info=sys.exception()` on a logger call. A plain
assignment to or a delete of `sys.last_value` and `sys.last_exc` is not a read, while `+=` is, and a
parameter hides a name imported from `sys` or `traceback` but never a module or a sink. `exc_info`
is allowed on logger calls only. A call that builds another exception from the text of a caught one
fails too, because that message can reach a caller; the one intended case, the calculation route
that returns the core's own sentence, is listed in the test with its reason. The rule does not
follow a value derived from an exception, such as `message = str(error)`, or an exception kept in a
container or an attribute. The docstring of the test module lists everything else it does not
follow.

Four hooks of the interpreter and the event loop print the message on their own, past the
formatters, to stderr, which Railway keeps: the loop's default handler, which puts the `repr()` of
its context into a log message (for a task nobody awaited, that `repr()` holds
`exception=<Type('message')>`), `threading.excepthook`, `sys.unraisablehook` and `sys.excepthook`.
`api/observability/error_hooks.py` takes their place. `api/main.py` calls `install_process_hooks` once, before it
imports the modules that read the settings and open the rate limiter's storage, so the three hooks
of the interpreter cover every thread and every unraisable exception from the import to the exit of
the process. The lifespan sets the handler of the server's event loop at startup and puts the
previous one back at shutdown, even if another step of the shutdown raises. The background loop that
the vector store's connection pool runs its queries on gets the same handler from `make_engine` in
`api/assistant/rag/store.py`. The loop handler logs the exception type and `exc_info` when the
context
holds an exception, and otherwise a warning with only the context's key names (`context_keys`). The
thread and unraisable hooks log a literal message with the exception type and `exc_info`. All log on
the `api.runtime` logger. None logs the asyncio context's message, task or future, or the unraisable
object, and none calls the handler it replaced, since those end in the defaults that print the
message. The thread hook never reads the thread, but the record is created in the failing thread, so
the drain's standard thread-name field (Better Stack's `runtime.thread_name`) carries that thread's
name, as it does for every other record from that thread. Thread names are set by code.

The interpreter empties every module before it deletes the last objects. By then logging and Sentry
have shut down, so a finaliser that raises that late gets a hook of its own, `exit_unraisable_hook`,
which prints one line with the exception type, the file and the line. Sentry does not receive it.

The vector store's shared loop keeps its handler for the life of the process: the lifespan
restores only the server loop. Five operator scripts in `scripts/assistant/`,
`ingest.py`, `eval_retrieval.py`, `captions.py`, `grade_answers.py` and `seed_eval_fixtures.py`, do not call
`setup_logging`, which would ship an operator's run to the drain. They call `install_process_hooks`
alone, once their imports are done. A record then goes through the last-resort handler with its reducing formatter and filter, and an
exception that ends the script, a thread or a finaliser of it is printed as a record too. The
operator sees the type, the frames
with their source lines and the masked first line of a database error. A
`SetupError`, which most checks of a setting, a file or an argument raise, keeps its message: it
names settings, files, modes, counts and arguments, and no content of a file. What the scripts print
on success goes to stdout and
does not change.

A library's own log call follows none of the rules for `api.*`. It can format the exception it caught,
a request target or the `repr()` of a task into the message, and then no formatter finds an
exception to reduce. So `reduce_foreign_record` (`api/observability/foreign_records.py`) rewrites the record of
every logger outside `api`. The level, the logger, the traceback of `exc_info` and the first line of
the message template stay, followed by the module and line that logged it, as in
`error connecting in %r: %s [pool:680] (OperationalError)`. The type of an exception among the
arguments stays, as there. The arguments and the extra fields go, except `request_id` and `user_id`. A message without arguments may be built text and cannot be told from a constant, so
it becomes `Library message withheld [module:line]`. The function is a filter on every handler
`setup_logging` attaches (the console, the log file and the Better Stack handler) and on the
last-resort handler, which writes for every logger without one. That handler also sits on the root
logger, so that `logging.basicConfig` in a library puts no unfiltered one there, unless it is called
with `force=True`, which no library in use does. For Sentry, `before_send` applies it
to the event of a library's record and `before_breadcrumb` (`filter_breadcrumb`) to its breadcrumb.
A library nobody has listed is reduced. `READABLE_LOGGERS` in the same module lists the exceptions,
each with its reason: `uvicorn.error`, whose records explain a service that never came up, except
those about a client's connection, which hold the target of the request, and
`sqlalchemy.engine`, the SQL echo of a local debug run. asyncio reports a lost task through the
logger `asyncio`, so this also covers an event loop that a library creates with the default handler.

A start or a stop that fails takes another path. Starlette formats the traceback of whatever leaves
the lifespan into a string, and uvicorn logs that string as a message, which no formatter can
reduce. So the lifespan in `api/main.py` logs the failure itself, as `app_startup_failed` or
`app_shutdown_failed` with the exception type and `exc_info`, and raises `LifespanFailedError` with a
fixed message in its place. That traceback and message are what uvicorn's record carries, and
uvicorn exits as it does for any failed start or stop. An interrupt, and a cancellation that arrives
while the app serves, pass through as the same exception, without the one it was raised over. When
an exception ends the server, the lifespan is cancelled while that exception is being handled, and
the traceback would print both. An interrupt also loses its text. A cancellation that ends the start
or the stop is logged as the failure.

The hook in the place of `sys.excepthook` logs the exception that ends the process, as
`process_exception` with the exception type and `exc_info`. Until `setup_logging` has run, the
last-resort handler prints the record of each hook, with the reducing formatter. Two kinds of
exception are printed and not logged. An error in the settings
keeps its message, because an operator needs the name of the setting and the rule it broke;
`Settings` sets `hide_input_in_errors`, so pydantic leaves the rejected value out, and the checks in
`api/config.py` quote no value but the profile and the name of the Railway environment. The settings
are read before Sentry is set up, so such an error reaches stderr only. An interrupt
prints its traceback with the text of every exception reduced.

The hook covers a server with one worker, which is what every deployed service runs. With
`UVICORN_WORKERS` above one, each worker is a child process of `multiprocessing`, which prints the
exception that ends it by itself.

Before the lifespan starts and after it ends, the server's event loop has its default handler. That
one writes a record of the logger `asyncio`, reduced like any library's. The `warnings` module and
the `handleError` method of `logging` still write to stderr, and so does uvicorn's own
startup output.

Sentry still receives the failure. Under sentry-sdk 3.1.0 `ExcepthookIntegration`,
`ThreadingIntegration` and `UnraisablehookIntegration` are on, and `AsyncioIntegration` is not.
Each captures the exception before the hook above runs, and the dedupe integration drops the event
of the log record, so a lost thread, an unraisable exception and the end of the process are one
event each, with an exception value that the filter empties. Before Sentry is set up, while the
application is imported, such a failure reaches stderr only. The SDK's debug output is off whatever
`SENTRY_DEBUG` says, because it prints the text of an exception it drops as a repeat. For a
failed start or stop the event is that of the lifespan's own record. `filter_event` drops the three
that repeat it (the stand-in exception, uvicorn's record of its traceback and uvicorn's line that it
is exiting) and the traceback of a lifespan cancelled because an exception ended the server.
`tests/unit/api/test_error_hooks.py` runs the loop, thread and unraisable paths with a marker text
and looks for it in the output of both formatters, in the serialized envelopes and on stderr.
`tests/unit/api/test_process_end.py` does the same for the start, the stop and the end of the
process, and for a thread and a finaliser before, inside and after the lifespan, with the
application under uvicorn in a process of its own.

The browser SDK needs its own guard, since the reset link carries its token in the query
string: `reportingOptions` in `frontend/src/lib/sentry.ts`, which `startSentry()` in the same file
passes to the SDK, holds `beforeSend` and `beforeBreadcrumb` hooks that redact `token`,
`access_token`, and `refresh_token` from event URLs and from navigation and fetch breadcrumbs.
The SDK loads after the first page. `frontend/src/lib/error-reporting.ts` keeps the errors from
before that in memory and sends them only through the SDK that `startSentry()` returns, so the
hooks see every one.

Those hooks were inert until a 2026 fix. `frontend/Dockerfile` declared only `ARG
VITE_API_URL`, so `VITE_SENTRY_DSN` never reached the Vite build even though every
frontend service set it. The `if (import.meta.env.VITE_SENTRY_DSN)` guard in `main.tsx`
folded to `false` and the bundler tree-shook the whole `Sentry.init` call out of every
deployed bundle. No environment ever reported a browser error. The scrubbers now run because
the SDK actually initializes, so read them as live code rather than as documentation of an
intent.

## Secrets

Configuration comes from environment variables. `.gitignore` covers the local `.env`, which
never reaches a commit, and deployment secrets live in Railway variables rather than in the
image. CI runs `detect-secrets` against a committed baseline, and the same check runs
locally before a push, so a credential added to the tree is caught before it leaves the
machine.

Rotating the `become_app` database password without downtime uses a second credential so
there is never a window where the application cannot connect:

1. Create a replacement login with the same grants: `CREATE ROLE become_app_v2 LOGIN ...`,
then apply the `scripts/db/roles.sql` grants to it.
Set the password as a SCRAM verifier in a session with statement logging switched off, as in
[`secrets.md`](secrets.md#postgres-roles).
2. Point the environment's `DATABASE_URL` at `become_app_v2` in Railway and redeploy.
3. Confirm the new container started and that `pg_stat_activity` shows connections from the new role.
4. Drop the old role: `DROP ROLE become_app;`. Rename `become_app_v2` back during a later
quiet window if you want the canonical name restored.

`SECRET_KEY` has no such window. The application reads one key, so rotating it means
setting the new value and redeploying. Every existing session ends at that moment, which is
the point when a leak is suspected. The inventory of every secret, with its source and
rotation steps, is in [`secrets.md`](secrets.md).

## Dependencies and code scanning

What watches the dependencies and the code, as read from `.github/` and the GitHub API on 11
November 2026, with the exact-pins row added on 23 November 2026, the pip-audit row updated on
24 November 2026 and the CodeQL and Semgrep rows updated on 23 December 2026. Some of it blocks a
merge and some only reports, so the last column says which.

| Check | What it covers | Where it runs | Blocks a merge |
|-------|----------------|---------------|----------------|
| Bandit | `src` and `api`, medium severity and above | `Quality / Lint Python` in `ci.yml` | Yes |
| detect-secrets | Tracked files against `.secrets.baseline`, except migrations, translation files and the two lock files | `Quality / Lint Python` in `ci.yml` | Yes |
| Exact pins | The dependency arrays of `pyproject.toml` (project, optional, dependency groups and the `[tool.uv]` lists, not the build backend in `[build-system]`; any `[tool.uv.sources]` entry is refused) and the two `package.json` files must each name one exact version, with no range, tag or URL, so a refresh cannot widen what is installed | `Quality / Lint Python` in `ci.yml` | Yes |
| pip-audit | An export of every locked extra | `Dependencies / Audit` in `ci.yml` | Yes |
| npm audit | The production dependencies of `frontend`, moderate severity and above | `Dependencies / Audit` in `ci.yml` | Yes |
| Trivy | Fixable high and critical vulnerabilities in the operating system and language packages of the built API and web images, reported to code scanning | `image-scan.yml`, on pull requests into `dev` that change a Dockerfile, a lock file or the workflow, and weekly | No. A pull request shows the alerts it adds, and the weekly run fails while any is open |
| CodeQL | Python, JavaScript/TypeScript and Actions, extended query suite | GitHub default setup, on pull requests and weekly | On an alert of High or above, or at error level |
| SonarCloud | Code quality and security issues | `Quality / SonarCloud` in `ci.yml`, on pull requests and pushes to `prod` | Not on the quality gate |
| Semgrep | The diff on a pull request, the whole tree on the weekly and manual runs | `semgrep.yml`, on pull requests into `dev` and `prod` | On a new code finding of high or critical severity with high confidence, or a malicious dependency. Other findings only report |
| Dependabot version updates | uv (the application and the scanner tooling in `scripts/dast`), npm (`frontend`, `.railway`) and GitHub Actions, monthly, and the base images (Python of the API, Node and nginx of the frontend), weekly, all with a 7-day cooldown | `.github/dependabot.yml` | No |
| Dependabot alerts and security updates | Known advisories in the dependency graph | GitHub repository settings | No |
| Secret scanning with push protection | Provider credential patterns | GitHub repository settings | Refuses the push instead |

pip-audit can skip an advisory that does not reach the code here and has no fixed release yet. An
exception names that one advisory by its id with `--ignore-vuln` in the audit step, a comment above
the step gives the reason, and the task tracker holds an item for its removal.
`tests/unit/scripts/ci/test_audit_exceptions.py` ties each exception to the pinned version it was
accepted for, so an update of the package fails the test until someone reviews the exception.

`ci.yml` runs on every pull request into `dev` and `prod` and on every push to them. On both
branches the required check `Check` demands that every job pass or skip, the SonarCloud job
included. `PR / Merge guard` and `SAST / Semgrep` are required by name as well, and `prod` also
requires `PR / Promotion chain`. On a promotion the Semgrep check covers the Dependabot changes that
it skips on `dev`. No branch requires the SonarCloud quality gate.

Two policies on the Semgrep platform decide which findings fail `SAST / Semgrep`. One blocks a pull
request whose diff adds a code finding of high or critical severity with high confidence. The
other blocks a malicious dependency. The scan only reports every other finding, and policies block
diff scans only, so the weekly and manual runs do not fail on a finding. The summary comment says
when the scan blocks and shows the severity and confidence of each listed finding. The severity
there is the rule's own label, and `ERROR` is what the platform calls high. Semgrep's GitHub App
marks a blocking finding with a comment on its line, which quotes the message of the rule. The scan
compares a promotion pull request with `prod`, so its diff holds everything since the last
promotion, and a rule newer than the merged code can match there first and stop it.

The check also passes without a scan. The workflow skips Dependabot and fork pull requests, and a
skipped job counts as passed. `semgrep ci` also turns its own errors into a success. An error that
stops the run before the report is written, an unreachable platform or a rejected token among them,
makes the summary comment say that the scan produced no result. An error that the report records
shows in the comment, as a partly scanned file or as another scan error.

To let a false positive through, triage the finding as ignored on the Semgrep platform, with the
reason, and run the failed workflow again. That needs no push, and the triage also covers the same
finding on other branches. A reply to the app's comment does not triage anything, because Semgrep
does not accept that in a public repository. Only the repository owner accepts a real finding.

The ruleset `dev code scanning` covers `dev` and `prod` and has no bypass actors. It refuses a merge
when CodeQL reports a security alert of High or above, or an alert at error level.

The summary comment on a pull request counts Semgrep's findings and CodeQL's alerts apart, each by
severity. For CodeQL it counts the alerts that the pull request adds, not the ones already known on
its base branch or on `dev`, fixed ones included. It also gives the blocking items and the warnings
of each dynamic scan, totals only. The scans run in separate workflows, so the comment waits up to
four minutes until CodeQL has reported all three languages for the head commit, and then up to 15
minutes more for the dynamic scans. A pull request into `prod` has no dynamic scan. If a report or a
total is missing, a CodeQL analysis failed or GitHub cannot be read, the comment says so instead of
showing 0. The comment also names the head commit it was written for, so one left from an earlier
push can be told apart. It is written once per run of the Semgrep workflow. When only the dynamic
scan or CodeQL is run again, run that workflow again too to refresh it.

Some things are not covered. `dependabot.yml` has a weekly `docker` entry for each image, and
a pinned tag picks up a patch only through its pull request, so a Node or Python fix can lag by
up to about two weeks (the weekly run plus the 7-day cooldown) unless it is merged by hand
sooner. The frontend image pins the Node build stage to an exact tag and the nginx stage to the
digest of its `alpine` tag. Node runs only in the build stage, not in the served image. The API
image pins `python` to an exact release, and CI tests on the same one. Both images upgrade their
distribution packages when they are built, so a build that does not reuse a cached upgrade layer
takes Alpine's security fixes before the base image is refreshed, and the API runtime stage
removes the base image's `pip`, which nothing there runs. The image scan builds both images afresh
and reports only fixable findings, so what it still shows is a fix the upgrade cannot take, such
as a vulnerable language package. It does not inspect the image Railway deployed, which may have
been built from cached layers.
Dependabot ignores major versions of TypeScript, minor and major versions of SQLAlchemy, major
versions of the `node` image (the build stays on 22, the version CI uses) and new minor and major
versions of the `python` image, for the reasons in the comments beside those entries. Dependabot and
fork pull requests get no repository secrets and a read-only token, so Semgrep skips them,
SonarCloud has no token for them, and the image scan runs on them without uploading to code
scanning.

Dynamic scanning runs as `dast.yml`: on pull requests into `dev` from this repository, weekly, and
by hand. The job starts the API and the frontend image on the runner and never touches a deployed
host. Schemathesis and the ZAP API scan test the API; the ZAP baseline scan tests the frontend
image. A run fails on a server error (the Content-Type variant included), on authentication that is
not enforced, on one user's object returned to another user, on a ZAP alert of Medium risk or
higher, and on a scan that did not finish. The API runs in the test profile, with the rate limiter
off and the schema made by `create_all`, so rate limits are out of its reach. The API scan ignores
ZAP's card-number rule (10062): random UUIDs trip it and the API holds no payment data. The public
log, the step summary and the summary comment carry totals per tool only, and the full reports go to
a private repository with `DAST_REPORTS_TOKEN`. That token exists as an Actions secret and as a
Dependabot secret. Without the Dependabot copy, a Dependabot pull request gets a warning that its
reports were not stored. Several runs can end at the same time, so a run tries up to ten times to
store its reports. A pull request or a manual run that could not store them says so in a warning and
keeps the verdict of its scans. The weekly run fails, because nobody reads a green one and a broken
token would go unnoticed.

A manual run with `control` set starts an app with one planted fault,
`GET /api/v1/dast-control/fault`. It passes only when Schemathesis and the ZAP API scan both
finished and each reports a blocking finding on that route. A finding on another route does not
count.

A warning does not block. The kinds that stay, and why:

- Schemathesis, "Schema-valid request rejected": the API refuses a request for a rule it checks in
  code and the OpenAPI document does not state. These include the kinds of character a password
  needs and a name may have, the full length of an email address, the order of the bounds of a
  scale or an opinion, the limit of 1e15 on an opinion's values, and a link that is unknown or
  expired.
- Schemathesis, "Schema-violating request accepted": the API reads `false` and `true` for a number
  as 0 and 1, and `0` for a boolean as false.
- ZAP's informational alerts.
- ZAP's "Unexpected Content-Type was returned" on the export (rule 100001). The script behind it
  accepts JSON, YAML, XML, plain text and an octet stream, and does not read the schema, so the
  declared `application/pdf` and `text/csv` do not change its answer.

ZAP's informational alert for a client error answer is not counted, because the scanner sends
invalid input on purpose and a 4xx is the right answer. It shares the rule id 100000 with the
server error alert, so `rules-api.conf` ignores the rule and `BY_DESIGN` in `gate.py` narrows that
to the client alert. The server error alert is still counted.

A new refusal is declared on its route with `refusals(...)` from `api/openapi_responses.py`.
The API integration tests compare the answers of the app's routes with the OpenAPI document
(`tests/guards/api_answer_guard.py`). They fail on an undeclared status or content type and, for a
refusal, on an undeclared body shape or `code`. The `detail` texts are not compared.

A finding that is already known and tracked can be let through by its fingerprint, which
`gate.json` in the private report gives. The secret `DAST_OPEN_FINGERPRINTS` lists them, one per
line, and a line that begins with `#` is a comment. Dependabot pull requests read only Dependabot
secrets, so the list has to exist twice, as an Actions secret and as a Dependabot secret. A listed
finding no longer blocks. A scan that did not finish blocks whatever the list says.

GitHub private vulnerability reporting is on. `.github/SECURITY.md` describes how to report.

## GDPR: export and erasure

The API serves both data-subject rights. Export (Article 20) returns the personal dataset as
JSON from `GET /users/me/export`: the profile, owned projects and their results,
memberships, opinions, and received invitations. The export leaves out invitations the user
sent. `DELETE /users/me` performs erasure (Article 17). The request carries the current
password, which is checked before anything else, with the same rate limit value as a password
change and the same per-account counter of wrong passwords. It also carries a disposition for
every project the user still admins, either transferring it to another member or deleting it,
and the account is removed only once every owned project has one. That keeps one person's
erasure from silently taking a whole panel's opinions with it.

All database work of an erasure is one transaction (`api/services/account_deletion_service.py`).
It locks every project the account touches and then the account's row, and checks the
dispositions under those locks, so a refusal there changes nothing in the database, whatever other
requests did meanwhile. The user's opinions in projects they do not own go with the account through
the foreign-key cascade, and each of those projects gets its result recalculated, or removed when
no opinion is left. The transfers, the project deletions, the account and those results are
committed together.

Stored files go before the account, so that a process that stops between the two leaves no photo
of a person who no longer exists. The dispositions are first checked without locks, and a request
refused there touches nothing. Then everything stored under the account's prefix in object storage
is removed, then the database transaction runs, then the photo whose key the account held is
removed, which covers an upload that committed meanwhile, and last the account's tokens are
revoked. A deletion refused by the transaction, for a project that changed after the first check,
leaves the projects and the account as they were, without the photo. When the commit raises, because
the connection dropped before the database answered, the account's row is read back. If it is gone,
the deletion went through and the request goes on as usual. If it is there, the caller gets a `500`,
and the projects and the account stay as after a refusal. If the database cannot answer that either,
the caller gets a `500`, `account_deletion_unconfirmed` is logged and the cached account is dropped,
so that the access tokens of an account that is gone are refused. A storage failure is logged and
does not stop the deletion. `scripts/remove_unused_photos.py`, run by an operator, then finds and
removes what stayed.

When an admin removes a member from a project, `remove_member`
(`api/services/project_membership_service.py`) deletes the membership and that member's
opinion, and recalculates the project result, all in one transaction. Without that, the
opinion row would outlive the membership: it carries the person's name, stated position,
and (for the admin) email, it reaches every remaining member and every export, and
`RequireProjectAccess` would no longer let the person concerned withdraw it themselves.

## Accepted risks

Seven properties are known, deliberate, and reviewed. This section records them so a future
audit does not re-litigate them.

**Inviting by email discloses whether an address has an account.** Inviting an address that
has no account answers `404`, which is inherent to the flow: an invitation cannot be created
for a user row that does not exist. The bit disclosed is one the caller already supplied,
and the caller is an authenticated project admin rather than an anonymous prober.
Registration used to disclose the same bit through a `409`. Deferred activation closed it
(see "Registration and email verification" above).

**A stranger's signup still puts an activation link in your inbox, and it looks like any
other.** Pre-registering somebody else's address is not something an unauthenticated
endpoint can prevent, and the mail it triggers comes from us, to you, worded exactly as your
own would be. What it no longer does is anything: following it requires the password behind
the submission, which the stranger chose and you do not know, so the link is inert in your
hands and unreachable in theirs (see "Registration and email verification" above). The
residue is one unexplained email, plus a pending unverified account holding your address.
Registering normally, or completing a password reset, takes the address over for login and
kills every outstanding link, though not the display name it was pre-registered under. See
the next entry. Nothing about it is worth acting on, but a support question about "why did I
get this" is a legitimate one and the answer is here.

**Reclaiming a pre-registered account through a resend or a reset keeps the name it was pre-
registered under.** `create_resend_url` takes `first_name`/`last_name` from the account row,
and a completed password reset never touches them either. Both confirm the address and let
the new owner set the account's password, but neither writes a name. If a stranger pre-
registered the address under a name of their choosing, that name is what `GET /auth/me`
returns afterwards, and what surfaces in project member lists and invitations, until the
account holder does one of two things: register the address again (which does write the
submitter's own names, the same as a free address) or edit the profile once signed in. Only
re-registering closes this in the same step that reclaims the credentials. A resend or a
reset does not.

**`POST /auth/register` still has a timing signal, of one bit and only once.** A submission whose email is
suppressed by the per-address budget skips an awaited round trip to the mail provider, so it
comes back measurably sooner than one that sends. A first probe can therefore learn that
mail was recently triggered for that address. It is weak and self- consuming: the probe is
itself a submission, so it spends from the same budget and changes the answer the next probe
gets, and it reports on recent activity rather than on whether an account exists: every
branch spends a slot, so no sequence of probes separates a free address from a taken one.
`POST /auth/resend-verification` has the narrower version of the same property: it awaits a
send only when the address has a pending signup, so a first probe against a clean budget
distinguishes that case. Closing either means making the send fire-and-forget, which is the
same queue change `forgot-password` needs for the identical property.

**A stranger who knows a pending address can use up its daily activation mail.** The budget is
per address and shared by every send the flow can trigger, which is what stops an inbox
being flooded. The cost is that anyone who knows an address with a signup already pending
can spend the day's five unauthenticated `resend-verification` calls against it, after which
the account holder's own resend, and their own re-registration, mail nothing while still
answering the usual `202`. Checking the password first cannot close it, because the check
would itself become the oracle the uniform response exists to remove. It opens nothing
further: any link mailed before the drain still works, and `forgot-password` draws on a
separate budget and now confirms the address on success, so a password reset gets the holder
in regardless. Support's answer to "I asked for the email again and nothing came" is to use
forgot password.

**A Redis outage lifts the per-account current-password lockout.** `RedisLoginThrottle`
answers "not locked" on a `RedisError`, as it does for login, so while the store is unreachable
`PUT /users/me/password` and `DELETE /users/me` are bounded only by their per-address rate
limit. Failing closed would refuse every password change and every
account deletion for the length of the outage, to the account's owner as much as to anyone
else. Each such failure logs `throttle_store_unavailable` at ERROR with the key prefix
`reconfirm`, so the outage pages like the others.

**A Redis outage lifts the per-address email caps.** `RedisEmailSendThrottle` answers `True`
on a `RedisError` (`api/auth/email_throttle.py`), so while the store is unreachable neither
the 60-second cooldown nor the five-a-day total applies to `forgot-password`, `register`, or
`resend-verification`, and someone rotating source addresses can put more mail in one inbox
than the cap allows. The fail-open predates deferred activation, and it exists for recovery:
a store hiccup must never be able to swallow a password-reset email. Deferred activation
widened its reach, since registration and resend now draw on the same throttle, so an outage
now lifts the cap on activation mail as well. Failing closed is the worse trade. These
endpoints answer the same `202` whether or not mail went out, so a closed throttle would
stop every signup and every reset silently for the duration. The acknowledgement would look
normal, nothing would arrive, and nothing would raise an error to alert on. The flood it
would prevent stays bounded meanwhile: the per-IP limiter survives a store outage by falling
back to slowapi's in-memory storage, which caps each source at `LIMIT_FALLBACK`, 60 requests
a minute per path and instance (looser than the 3 and 5 a minute those routes normally carry, so the
outage does widen this too), and `rate_limit_store_down` in the log says so. Redis is a hard
requirement in every deployed profile, so an
outage here is short and is already paging someone. Handing the fallback to
`InMemoryEmailSendThrottle` instead came up and lost: it keeps a dict entry per address it
has seen and never evicts one, which would open a memory-growth path during exactly the
outage it was meant to cover.

## Database

How the PostgreSQL databases stay locked down. This layer sits under the application and has
its own runbooks.

### Roles and least privilege

Every environment's database answers to two roles, never one:

- **`become_app`** is the application runtime role behind `DATABASE_URL`. It is a plain login
role: `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, and `NOBYPASSRLS`. Its rights stop at
`SELECT/INSERT/UPDATE/DELETE` on the application tables plus `USAGE`/`SELECT` on their
sequences. It cannot run DDL, create objects in `public`, or read another role's data.
- **`postgres`** is the Railway-provisioned superuser, which only Alembic uses, and only for
schema changes through `MIGRATION_DATABASE_URL`. Railway hands out exactly one superuser, so
there is no separate `migrator` role. Keeping migrations on a distinct URL is what isolates
DDL from the runtime token, without the overhead of in-session `SET ROLE`.

`scripts/db/roles.sql` is the idempotent source of truth for this setup. Run it against an
environment as `postgres` to reconcile the grants, the default privileges that hand every
future Alembic-created table to `become_app`, the `REVOKE CREATE ON SCHEMA public FROM
PUBLIC` lockdown, a pinned `search_path` (`pg_catalog, public`, which closes CVE-2018-1058
for the exposed role), and the role-level
`statement_timeout`/`idle_in_transaction_session_timeout`/ `lock_timeout`. Passwords stay
out of the file: they live in Railway variables.

`api/db/engine.py` hardens the connection itself. It tags each connection with an
`application_name` and repeats the per-session statement and idle-in-transaction timeouts
client-side through libpq `options`, so a single runaway query cannot monopolize the database.
The TLS mode comes from `database_sslmode` in the same module, and `migrations/env.py` uses it
for the Alembic connection too, so the pre-deploy migration follows the same rule as the backend:

- On a deployed service or any process on Railway the mode is never weaker than `require`. An
  `sslmode` of `verify-ca` or `verify-full` in the URL is kept. Any other value, an empty or a
  repeated one included, becomes `require`.
- Elsewhere an `sslmode` in the URL is obeyed as written, `disable` included, so a laptop can
  connect with `verify-full` and an `sslrootcert` set in the URL alone. A repeated `sslmode`
  becomes `require`.
- With no `sslmode` in the URL, a laptop run outside tests requires TLS unless its database is
  on a loopback host or a Unix socket, where it uses `prefer`, so a local server without TLS
  still connects. A test run uses `prefer`, since the PostgreSQL containers of CI serve no TLS.

The mode is always passed to the driver, `prefer` included, because an explicit `sslmode`
keyword wins over `PGSSLMODE` and a service file. For that reason a migration or the app run
through the SSH tunnel described below sets `sslmode=verify-full` and `sslrootcert` in its own URL, since the
`PGSSLMODE` the tunnel exports does not reach it. The migrations also take the connect timeout
and the TCP keepalives, but not the session timeouts, which would cut a long data migration
short. The PostgreSQL in `docker/docker-compose.yml` has TLS on with the Debian image's
self-signed certificate, because the compose `api` and `migrate` services reach it as `db` and
therefore require TLS.

On Railway the backend stays on `require`, and its URLs set no `verify-full`. The databases run
Railway's `postgres-ssl` image, whose `init-ssl.sh` signs the server certificate with a root CA
that it generates itself on its own volume, not with a public CA. The image regenerates the
certificate, with a new root, on boot when the certificate is missing, close to expiry or lacks
`DNS:localhost`, and after a backup restore. A pinned root (`sslrootcert` with `verify-full`)
would break silently at the next regeneration, and the backend could no longer reach the
application database or the assistant's corpus database. The backend reaches both by their
private-network names (see Network exposure below), so for its connections the residual risk is
an active man-in-the-middle inside the project's private network. This was weighed again on
2026-11-24, with the same result: verification for the backend moves to the next hosting, whose
URLs can then set `sslmode=verify-full` with an `sslrootcert`, which the rule above keeps.

A dump and a corpus ingest do verify. They go through an SSH tunnel (`scripts/db/tunnel.sh`) and
connect with `sslmode=verify-full` against the database's own root CA, which each run fetches
fresh over `railway ssh`, so a regenerated root costs nothing. That works because the server
certificate always carries `DNS:localhost`, and the tunnel is addressed by that name. No public
proxy is opened. The residual risk is on the maintainer's machine: the tunnel lands on the
container's loopback, where Postgres trusts every connection, so while it is open any process on
that machine can connect without a password. It is open only for the run and closed on exit.

### Network exposure

The production database answers only on Railway's private network
(`*.railway.internal`). Its public TCP proxy is gone, so a leaked password is no longer
the sole barrier between the internet and the data. The same holds for dev: no database keeps
or opens a public TCP proxy any more, and hands-on access goes through the SSH tunnel of
`scripts/db/tunnel.sh`. The tunnel is authenticated by the maintainer's registered SSH key,
which stands in for an IP allowlist that Railway's platform does not offer.

Redis follows the same rule in both environments. The backends reach it through
`REDIS_URL` on the private network, and the public TCP proxy that each Redis service used to
carry was removed on 2026-09-12, after a check that no service referenced it. The exposure
mattered more than a cache would suggest. Redis holds the login, current-password and
email-send throttles, the rate limiter's counters and the token revocation list, so while
the proxy was open its password alone stood between the internet and lifting those throttles
or reviving a revoked session.

### Audit logging

Railway's managed Postgres permits `ALTER SYSTEM`, so each database turns on connection
auditing directly and reloads without a restart:

```sql
ALTER SYSTEM SET log_connections = 'on';
ALTER SYSTEM SET log_disconnections = 'on';
ALTER SYSTEM SET log_statement = 'ddl';
ALTER SYSTEM SET log_min_duration_statement = '5000';
SELECT pg_reload_conf();
```

Postgres then records connections and disconnections, logs every DDL statement, since only
Alembic should ever originate a schema change and anything else here is a red flag, and
captures statements slower than five seconds. The output flows into the Railway service
logs. Finer read/write auditing would need the `pgaudit` extension, but that requires
`shared_preload_libraries`, which Railway's image does not expose. `log_statement = 'ddl'`
remains the workable substitute.

### Backups

The Postgres volumes have no backup schedule on Railway, so nothing backs them up
automatically. Take manual dumps with `scripts/db/backup.sh`, which opens an SSH tunnel,
runs `pg_dump` through it with the server certificate verified, and closes the tunnel again:

```bash
./scripts/db/backup.sh prod      # writes backups/prod-<timestamp>.dump
```

Run it before risky migrations and on a regular cadence. The dumps contain user data, so
they stay out of the repo: `.gitignore` covers `backups/`.

**The tunnel is not a public proxy, but it is open to this machine.** Nothing is exposed to the
internet, and the connection is encrypted and checked against the database's own root CA. The
tunnel lands on the container's loopback, where Postgres trusts every connection, so while it is
up any local process can connect as any role without a password. The script closes the tunnel when
it ends, fails or is stopped with Ctrl+C. Run it attended rather than from a cron, and if it
ever exits abnormally, find what still listens on the port it printed
(`lsof -nP -iTCP:<port> -sTCP:LISTEN`, usually an `ssh` started by `railway connect`) and stop
it. It needs a
local `pg_dump` at least as new as the server (`brew install libpq`), run on the host rather than
in a container.

Restore into any database with:

```bash
pg_restore --no-owner --no-privileges -d <target-url> backups/<dump>
```

## Data integrity and migrations

Deleting a user must not silently destroy other people's work. Most child rows clear
themselves through `ON DELETE CASCADE` (memberships, opinions, sent and received
invitations, reset tokens, activation tokens). A project a user **admins** is shared work,
so `projects.admin_id` uses `ON DELETE RESTRICT`: the database refuses to orphan or silently
erase a shared project, which is why the erasure endpoint requires an explicit disposition
for each one (see [GDPR](#gdpr-export-and-erasure)). Every project has exactly one ADMIN
membership, and `projects.admin_id` is that member. A partial unique index on
`project_members` (`uq_project_members_one_admin`) allows one ADMIN row per project, and a
deferred composite foreign key from `projects (id, admin_id, admin_role)` to
`project_members (project_id, user_id, role)`, with `admin_role` pinned to `ADMIN` by a
CHECK, requires that row to exist and to belong to `admin_id`. The check runs at commit, so
a transfer demotes the old admin and promotes the new one in one transaction, and a project
is created together with its membership; a commit that leaves a project with no admin, two
admins or an admin other than `admin_id` is refused. Schema changes ship as reversible
Alembic migrations run through the migration-only superuser URL, keeping DDL off the runtime
role.
