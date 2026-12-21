# Ponder research team

The team is visible at `/command/team`, with authenticated GET-only status at
`/api/research/team`. Sixteen named analytical workers have separate assignments,
cadences, durable leases, evidence-linked notes and a shared experiment ledger.
They are deterministic, reproducible Python workers, not independent LLM agents.
No paid model calls, subscriptions, model downloads or GPU jobs were added.

| Role | Cadence | Output |
| --- | --- | --- |
| Data steward | 15 minutes | Input identity, coverage, freshness and quality gaps |
| Market analyst | 15 minutes | Completed-session momentum, breadth and volatility |
| Setup scout | 15 minutes | Explicit daily breakout/pullback watch hypotheses |
| Edge researcher | Hourly | Family/regime analysis including negative groups |
| Strategy optimizer | Six hours | Training-selected score filters and cost sensitivity |
| Independent validator | Hourly | Purged review, sample size and dependence challenges |
| Trader intelligence | 30 minutes | Public filer discovery, disclosures and share changes |
| Bot observer | Five minutes | Existing health and account-observer report checks |
| Financial planning analyst | Hourly | Liquidity context and missing planning inputs |
| Portfolio risk analyst | 15 minutes | Exposure/concentration when verified holdings exist |
| Execution quality analyst | 30 minutes | Existing closed-fill export and slippage evidence |
| News/catalyst analyst | 30 minutes | Existing headline provenance and actual age |
| Security analyst | 30 minutes | Existing security-watch report and offline boundaries |
| QA/regression tester | Hourly | Seven isolated contracts with no network/trades |
| Engineering analyst | 15 minutes | Reproducible issues and repair proposals |
| Research lead | 15 minutes | Prioritized research and engineering follow-up |

## Continuous operation

`ponder-research-team.timer` dispatches every five minutes, including overnight
and weekends. Due roles are processed through SQLite transactions and 120-second
leases. Failed/expired research tasks retry up to three times. Unchanged inputs
reuse analysis without claiming new evidence. The feed polls every five seconds
and uses conditional HTTP requests; the workers are not intentionally busy-looped.

The engine runs from `/opt/ponder-research-team` in a stdlib-only venv under the
dedicated `ponder-team` account. It has no network namespace access, no broker
credentials and no writable trading/configuration paths. Its limits are 128 MB,
20% CPU, eight tasks/processes and a 110-second service timeout. Analysis results
live under `/var/lib/ponder-research-team` and `/srv/ponder-research-team`.

`ponder-team-observer` copies a strict allowlist of existing health, security,
account and news reports once per minute. It has no network or credential access.
It does not import the trading engine or initiate broker requests. An initially
proposed live-proxy credential mount was rejected by automatic approval review;
the deployed unit explicitly omits it and its mount allowlist was verified.

The independent SEC collector runs every 30 minutes with at most 12 requests/run,
at least 0.6 seconds between requests, fixed SEC hosts, size limits and one-hour
error backoff. Submissions refresh at most every six hours per filer. Daily filing
indexes expand a bounded rotating discovery registry; four seed filers are Berkshire
Hathaway, Bridgewater, Renaissance Technologies and Pershing Square. Identity is
confirmed from SEC submissions, not presumed returns. The private SEC user-agent
uses the existing Git contact; it is not stored in Git or distributed to the PC.

The only network-enabled new role service is the public SEC collector, under a
separate `ponder-sec` account with the team's private results/observations masked. It receives
no trading-account reports, login session, live proxy secret or broker credentials.
Its requests target public SEC URLs constructed from filing identifiers.

## Evidence and limits

Score-filter choices use training data only. Five exchange sessions before the
review boundary are purged. Already inspected review data is labeled retrospective;
five-session clusters reduce event-count inflation but do not establish independence.
Rows must have the complete five-session horizon, not only an early bracket exit,
and future entry timestamps are excluded. This avoids counting early losers before
the rest of their cohort has matured.
No family, optimizer proposal or trader is automatically promoted to live use.

Experiment definitions record parameters, code identity, data assumptions and
registration time. Only matching matured events entering after registration count
in the forward ledger; changed data assumptions do not silently carry across.
Older incomplete definitions remain visible for review without new forward imports.

Financial planning does not establish suitability from a trading balance. Cash,
positions and allocation metrics are withheld if the existing account observer is
unavailable/unverified; an engine-health equity reference is labeled as such.
Time horizon, emergency reserves, income needs and loss capacity remain owner inputs.
The execution role distinguishes a missing report from a verified empty closed-fill
export and never fabricates slippage/fee measurements.

News uses headline publication times, not a rewritten report timestamp. The initial
run found old headlines and excluded them from current catalysts. Security-watch
flags (including SSH policy/key inventory) are issues for verification, not proof
of compromise. Offline regression checks are not a full penetration test.

Engineering records proposals and automatically recovers its own task leases. It
does not generate arbitrary production patches, change SSH/firewall policy, or
modify live execution. There is no background LLM coding agent configured.

SEC 13F disclosures can arrive up to 45 days after quarter-end and omit parts of a
manager's portfolio. They do not verify returns, current trades or "winners."
All followed managers remain performance-unverified. Discovery is broad and bounded,
not exhaustive coverage of all traders. Official references:
[13F FAQ](https://www.sec.gov/rules-regulations/staff-guidance/frequently-asked-questions-about-form-13f),
[API access](https://www.sec.gov/search-filings/edgar-application-programming-interfaces),
[fair-access guidance](https://www.sec.gov/about/webmaster-frequently-asked-questions).

## PC environment

The authenticated team page offers a source-only worker ZIP and a private input
snapshot ZIP. Extract the worker, create an `inputs` folder, and extract the input
snapshot into it. Run `Start-Research-Team.ps1` to create a local stdlib venv and
run the workers every five minutes. Results stay in `team-state` and `team-report`.
No Windows startup task, GPU runtime, remote access, credentials or dependency
download is installed. PC results do not automatically synchronize to the server.
The current PC is disconnected, so Windows installation/execution is unverified.

The optional `-LocalModel 'YOUR_INSTALLED_LOCAL_MODEL'` mode gives each role a
separate advisory prompt against an existing loopback-only Ollama installation.
First configure `~/.ollama/server.json` with `"disable_ollama_cloud": true` and
restart that runtime in local-only mode. The adapter refuses cloud-named/remote
models, redirects and missing local-only configuration before sending role data.
It never downloads a model, uses a paid API or adds tool/shell access. Model outputs
are bounded, labeled unverified, and kept out of the measured/frozen evidence ledger.
Proposed code is inert text, not automatically applied. Server units do not enable
this mode. Local inference and Windows behavior still require validation on the PC.
See [Ollama chat API](https://docs.ollama.com/api/chat) and
[local-only configuration](https://github.com/ollama/ollama/blob/main/docs/faq.mdx).

## Recovery and deployment

The private pre-team snapshot is under
`backups/research_team_before_20261215T090837Z/`. It preserves source/Git/dashboard
files and protected live-source/settings hashes. Never publish that archive.

Versioned units are in `deployment/systemd/ponder-{research-team,research-sec,team-observer}.{service,timer}`.
For an intentional rollback, stop/disable **only these three new timers**, preserve
their research state, restore the dashboard app/modules from the snapshot if
removing the page, and gracefully reload the dashboard. Do not restart trading
services, remove entry holds, undo the paper-alert mute or restore old live settings.

After any source update, install only the reviewed worker package/units, rebuild
the portable ZIP with `scripts/package_research_team_pc.py`, verify service results,
and reload only the dashboard for web changes. Do not install a generic shell worker
or add live credentials to this environment.
# Owner messages

The separate `ponder-research-notify.timer` checks team reports each minute. It uses only the owner's existing ntfy topic and Discord webhook, copied privately into `/etc/ponder-research-notify/destinations.env`. Neither research workers nor the Windows download receive notification credentials. Live and paper notification services are unchanged; the paper notification mute remains in force.

The default is meaningful status/security/QA changes and forward-research milestones, grouped at most once an hour, plus one weekday 16:15 recap in America/Phoenix. Noninitial messages wait during 21:00–07:00 quiet hours. Initial activation establishes a baseline, so existing blockers do not repeatedly trigger alerts. Timestamp-only changes, heartbeat ages and routine task counts are ignored. This is research-team reporting, not a replacement for existing urgent live-engine alerts.

Receipts are durable per channel. Failed or unconfirmed sends retry at ten-minute intervals, at most three attempts; an already accepted channel is not resent. Network interruptions after server acceptance can still cause a duplicate on a later retry. Exhausted delivery failures remain visible on the dashboard; the system does not claim phone receipt. Service state is private under `/var/lib/ponder-research-notify`; a bounded, destination-free delivery summary is published under `/srv/ponder-research-notify` for the authenticated team page and already paired Dot monitor. Dot reads that page; this does not install a native Dot push integration.

## Visual command and report guide

`/command/team` shows an animated research hub, last observed engine health, all sixteen specialists and prioritized next steps grouped by underlying cause. Animation represents the published research network; it does not simulate thinking or make historical observations live. Reduced-motion preferences disable rotation. Stale reports lose the healthy engine label. Unknown account holdings remain unknown, rather than being described as an empty account.

The Ask Ponder panel uses deterministic explanations from the same evidence as the dashboard and alerts. Questions stay in browser memory and disappear on reload; no new chat server, paid model or command executor is connected. It supports specialist selection and questions about status, blockers, security and next steps, with an explicit fallback for unsupported questions. Optional browser speech reads the latest answer only after a click; microphone access is not enabled. The panel cannot implement fixes, start trading or change settings.

Owner messages now prioritize plain-language causes and next steps, include security, count all role states, and preserve the dashboard link within the message limit. A missing research input is explicitly distinguished from an engine-health fault. Existing deduplication, quiet hours, delivery history and the paper-alert mute are retained.
