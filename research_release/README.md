# Reviewed research and account-observation bundle

This additive recovery/review bundle captures current research-learning and notification components. It does not replace the repository's older bot, dashboard, risk settings or execution code, and it is not a complete synchronization of a production server.

No credentials, account identifiers/balances, private configuration, research datasets, logs, database snapshots or runtime state are included. Existing repository history has not been certified secret-free by this change.

## Safety boundaries

- Account observation uses explicit fixed paper/live GET endpoints, separate credential names and account-identity pins. It has no order submission or cancellation methods.
- Observation is not activation. A deposit, successful login, valid keys or a green account snapshot is not permission for live execution.
- Research signals and modeled results are not broker fills, reconciled account returns or proof of profitability. There is no autonomous promotion of a candidate into trading.
- The staged service-health entry interlock is NOT installed or enabled by this bundle. Watchdog holds, release verification and separately approved financial/activation limits remain launch gates.
- Do not copy, run or import the repository's legacy bot to validate this bundle. Do not pull the older repository over an authoritative newer deployment.

## Components

`stage/ponder_transition/` contains the isolated Flask observation/research workspace, next-available-bar historical simulations, a persistent request queue and the append-only learning extension. It is intended to be registered within an existing authenticated Flask host, not exposed as an unauthenticated standalone financial dashboard.

`stage/secure_live_credentials.py` is an interactive server-side hidden-input helper. It verifies account identity with GET, writes a private observer credential file and pins the profile. It starts no service and enables no execution. Never paste keys into chat, Git, command arguments or public issues. Application-side GET-only behavior does not imply broker keys have broker-enforced read-only permissions.

`watchdog/` contains independent operational observation, create-only entry holds and ntfy/Discord delivery. Each notification channel has its own acknowledgement, pending/cooldown and recovery state. Discord requires a returned message ID; HTTP failures never count as success. Provider acceptance is not proof of phone receipt. No notification or watchdog can guarantee real-time loss prevention.

`units/` are review templates, not installed/enabled services. The account observer receives a separate private environment file; the research worker is network-isolated and may write only research state. Unit paths and filesystem ownership must match a reviewed target installation.

`patches/` and `host_patch.py` are narrow source transformations for reviewed host versions. They are not auto-run installers and must reject unexpected source structures. Preserve backups and review diffs before applying anything.

## Research updates and learning

Completed OHLC datasets must carry provenance, session/availability timestamps and bounded validated prices. No dataset or populated profile is shipped. The expected runtime `transition_state/lab` configuration is intentionally untracked and must be initialized privately for the reviewed host.

The first dataset uses chronological training/validation/holdout splits. Identical cached studies do not count as new learning. Strictly appended completed bars are evaluated on disjoint dates with the prior candidate frozen. Changed historical data, conflicting outcomes or a changed research policy require separate review instead of rewriting evidence.

Learning tables retain both modeled wins and losses by symbol, strategy, condition and dated entry/exit. Small samples remain insufficient evidence. Condition-filter ideas are hypotheses, not causal explanations, and do not change trading rules automatically. Exceeding an evidence-count heuristic is not statistical proof.

Forward segments start with fresh modeled cash and use modeled terminal liquidation; they do not simulate a continuously carried production portfolio. Current daily-bar research omits full scanner/news selection, actual protective orders, queue/cancel races, intrabar loss paths, dividends/corporate-action review and real fills. Separate per-symbol model accounts must not be added together as one portfolio return.

The worker does not fetch new market data. A separate reviewed data import and an explicit research request are needed; repeated requests on unchanged data are cached replay. References to legacy shadow/learning source files retain their source timestamps and do not convert their historical future-return fields into attainable returns.

## Isolated validation

Use Python 3.10+ in a disposable environment, install `requirements-tests.txt`, then from this directory run:

```
python -m unittest discover -s tests -p "test_*.py"
```

Tests use synthetic fixtures and mocked transports. They must not read real keys, import bot.py, submit/cancel orders or enable services. Dependency names are listed for the test environment; production dependency locking and vulnerability review remain a separate release task.

The fixtures under `tests/fixtures/` are earlier source shapes solely for testing narrow transformations. They are not deployment targets. The JavaScript contains no unsafe HTML injection for research values; source text is rendered with textContent.

## Deployment and rollback

This review bundle does not install, restart, enable or activate anything. Registering into a different host requires reviewing that host's authentication, CSRF, source paths and compatibility URLs; the complete host integration is intentionally outside this additive change.

Before an approved release, back up source and private runtime data with SQLite-consistent snapshots, preserve ownership/permissions, pin reviewed source versions and validate under the actual service identity. Release observation/research separately from execution. A rollback must preserve newer evidence rather than blindly replacing a later database with an older snapshot. Never remove protective holds as part of a UI, research or notification rollback.
