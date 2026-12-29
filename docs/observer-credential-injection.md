# Temporary account-observer credential injection

At the owner's request, the existing working live credential is supplied only to
the GET-only account observer through systemd LoadCredential. The manager reads
the original protected JSON and exposes a private runtime credential mount; there
is no additional persistent key copy, shared dotenv update, key rotation, or key
content in code, command arguments, logs or published research reports.

The credential retains its original broker permissions. Injection does not turn
it into a broker-enforced read-only key. The observer client exposes only fixed
GET resources, rejects redirects and verifies the existing pinned account before
publishing balances, positions, orders and account history. Research workers
receive sanitized observations and do not receive the runtime credential. The
observer's namespace blocks the original key directory, live engine data directory
and old environment-file directory. Its stale environment credentials are unset.

When a runtime credential is configured, malformed, missing, oversized or symlinked
credential files fail closed rather than falling back to stale environment keys.
An explicitly supplied private-setup environment still takes precedence for its
own validation; paper profiles do not consume the live runtime credential.
Reports identify the transport source as systemd_credential without disclosing
any key, secret, original credential path or raw account identifier.

The profile's account identity pin, original key file and live engine settings
remain unchanged. Temporary injection can be removed by deleting only the
90-injected-live-credential.conf observer drop-in and daemon-reloading. Verify a
working dedicated credential before reverting to its existing environment file.
The private dedicated-credential repair form validates the account identity, saves
the replacement and removes this temporary override before restarting only the
observer, so it cannot report a saved replacement while silently using injection.
No live engine restart, review-clear, entry enablement or test trade is involved.

Validation covers credential selection, isolation, fail-closed parsing, explicit
private-setup environments, paper separation, GET-only resources and sanitized
publication. The original source, observer configuration and account report are
preserved in a private recovery snapshot.
