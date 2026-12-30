# Dashboard speed improvements

Private performance snapshots preserve source, installed service settings, the
unchanged live-engine PID/source hash, and comparable authenticated HTTP timings.
No broker order, live risk limit, execution rule or protection service is modified.

## Avoid broker work on local pages

The Research, Compute, System and Settings workspace APIs explicitly request local
observations. They never collect paper balances or open orders, and do not inherit
old paper values as if they were current. Paper and the legacy overview retain
broker-backed reads. Read-only paper collection is single-flight: duplicate
requests receive 503/Retry-After rather than occupying every dashboard request
thread. Local observations use a separate lock, so a slow paper request cannot
queue them behind its broker calls. Actions still obtain fresh action snapshots.
Hardware polling runs only on workspaces displaying hardware. Command pages no
longer build an unrelated legacy paper-switching card in every template context.

## Transfer and browser caching

HTML references to first-party code assets receive file-version query strings.
Only known static endpoints and a restricted list of public code/image/font
extensions can receive public cache headers; JSON, account reports, forms, voice
responses and all API/session endpoints remain uncached. Changed files acquire a
new URL. Version-matching assets are immutable; unversioned assets revalidate.
CSS/JavaScript support gzip, variant ETags and bounded in-memory compression
caching. Private HTML/JSON are not compressed by this change.

Public assets do not read or refresh the owner's session, emit a session cookie,
or vary by Cookie. Authentication and session expiry for business pages/actions
remain enforced. No session key permissions or credential access is relaxed.

## Prefer interactive work to batch research

Install the reusable `50-interactive-priority.conf` drop-in only on these analytical
units: `ponder-market-watch`, `ponder-valuation`, `ponder-replay@daily`,
`ponder-research-team`, `ponder-strategy-lab`, and `ponder-learning`. It sets CPUWeight=10, IOWeight=10 and Nice=15; existing
CPU/memory ceilings and timers remain. Existing live, broker observer, watchdog,
news, notification, voice and security services are excluded. Runtime weights are
also applied to already-running batch units without restarting them.

Heavy historical/simulation scheduler subprocesses use nice 10 and idle I/O where
those OS utilities are available. Market-intelligence/feed-refresh jobs keep their
existing priority. Jobs continue; this does not shorten data-finality buffers or
change experiment rules. Restore the preserved drop-ins/runtime weights to undo
these scheduling preferences.

Host CPU steal and swap/IO waits can still cause variable response times. Timing
comparisons must use the same authenticated routes; browser startup/screenshots
consume resources and are not equivalent to HTTP request durations. No hosting
upgrade or paid service is ordered.

## Deployment check — 2026-12-30

In the matched authenticated local probe, the Research workspace API changed from
5.011 seconds (paper broker collection) to 0.379 seconds (local observations).
Post-change main-page requests were approximately 0.020–0.116 seconds in that run.
A measured JavaScript response transferred 4,771 bytes instead of 12,716, with
immutable versioned caching, no session cookie and no Cookie variance. The private
session endpoint retained no-store and no compression. These are spot measurements,
not an Internet/mobile latency guarantee; before/after files are preserved privately.

The live close digest is scheduled at 21:10 UTC, which was 14:10 Arizona on this
winter date. Trading uses the broker exchange clock; a notification time is not a
trading cutoff. A separate weekday research recap is 16:15 Arizona. Neither trading
hours nor notification schedules were changed by this performance work.
