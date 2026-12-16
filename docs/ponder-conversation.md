# Ponder conversation and operational repairs

The owner can open `/command/voice` from the research team page. It provides typed follow-up conversation, opt-in browser speech recognition, reply speech, a private PC-worker download, cloud setup, and a test-gated phone upgrade. A real model must be connected; when neither the PC nor cloud fallback is available, chat explicitly returns unavailable. This is distinct from the deterministic report guide on `/command/team`.

## Model and memory boundary

The shared owner conversation persists across browser sessions and verified outgoing owner phone calls. Text is retained for at most 30 days, with deletion controls. Ponder stores no audio recordings. Browser transcription and Twilio speech recognition may process audio through their providers. Model input includes a bounded conversation history and filtered research/operational facts, excluding broker credentials, phone configuration, account IDs, balances and raw fill records. Models have no tools or execution authority, and responses are rendered as text. Report material is supplied as untrusted user-level reference data, and recognizable API/private keys pasted into a conversation are rejected before queueing.

A paired Windows worker makes outbound HTTPS requests and calls an already installed, local-only Ollama model on loopback. It opens no inbound port, downloads no models, and executes no proposed commands. Pairing grants only job claim/result access; revocation invalidates its token. Cloud fallback uses the owner's privately supplied Groq key and the supported `openai/gpt-oss-20b` model. The owner authorized preparation of this fallback, but it stays disabled until a key is verified on the private voice page. Ponder changes no billing plan. The provider key must belong to the intended Free account; Ponder cannot verify the account's billing plan or guarantee continued free quota.

The local worker has priority when connected. Local model failures release jobs to the cloud path. Jobs have leases and expire, and conversation is bounded to 40 requests per hour and 300 stored message events per day. Cloud failures and exhausted quotas produce an unavailable response; they do not switch providers or enable paid billing. The separate restricted `ponder-conversation.service` processes only conversation jobs and cleanup, with no broker credentials.

## Phone upgrade

The existing critical-call monitor and verified Twilio destination are reused. It continues on the server with the PC off, and the original trial behavior remains active until an accepted test is confirmed by the owner. The current automatic-call trial window ends January 9, 2027; this change does not extend it or start a subscription.

The owner can request one test from the voice page after confirming Twilio usage, then confirm they answered and heard Ponder before enabling conversational urgent calls. No calls are placed during deployment or automated tests. Provider acceptance never establishes phone receipt. New conversational calls have a two-minute limit, at most three attempts per rolling day and one attempt per thirty minutes, including tests and uncertain delivery. Twilio call and speech-recognition usage may consume credit or incur fees. No arbitrary phone destination is accepted through the website.

Calls can ask a model questions when available; otherwise they provide bounded incident explanations and suggested checks. They have at most five question turns. Web callbacks require an expiring, random per-call capability and the expected provider CallSid, and repeated deliveries reuse the same turn. The callback cannot create arbitrary calls or run commands. Trading-engine changes, risk-limit changes, money movement and order requests are outside the conversation system.

The dashboard remains under its existing ubuntu account. Only conversation-state group access is added. Narrow, root-owned owner controls use ubuntu's existing sudo authorization to read sanitized phone status, request the fixed test service, enable a confirmed upgrade, or repair pinned account-observer credentials. No new sudo permission is added, and the model and PC worker cannot invoke these controls.

## Attention and reminder

Operational research follow-ups repeat at two-hour intervals, at most three per Arizona day, outside the existing 21:00–07:00 quiet hours. Seen/snooze receipts apply only to the matching issue signature; new security findings invalidate the receipt. They do not clear a warning or silence critical engine alerts/calls. Daily recaps and meaningful-change suppression remain in force. The acknowledgement file contains only signature/timing fields, not conversation data or credentials.

The owner requested a one-time reminder to connect the Groq key tomorrow. `ponder-groq-setup-reminder-20261217.timer` is scheduled for **December 17, 2026 at 17:00 UTC / 10:00 America/Phoenix**, delivered through existing ntfy and Discord destinations. Ten- and twenty-minute retries are only for channels that have not acknowledged acceptance. Accepted channels are not resent.

## Repairs and remaining inputs

- News: the existing Finnhub feed was healthy, but the research team read an old June report. A separate restricted fifteen-minute publisher now validates original article timestamps and publishes current research news. It receives only the existing Finnhub key and does not alter bot inputs or settings.
- Account visibility: the dedicated observer key returns HTTP 401. Fixed diagnostic codes now expose this cause without credential leakage. A replacement dedicated observer key can be entered privately on the voice page; the existing pinned account identity is verified with a GET-only request before replacement. Execution credentials are not copied into research workers. This remains blocked until the owner supplies valid observer credentials.
- Fills: the live ledger has zero plans and zero fills, and the matched closed-trade export is empty. No trades were created to generate evidence. Execution evaluation still requires a real, representative sample.
- SSH: direct root login was disabled after verifying the existing ubuntu key and sudo path. No keys were added or removed. The changed admin-key hash was reconciled only after exact comparison with the preserved authoritative-server snapshot. The old baseline and SSH configuration are retained privately.
- Security log observations: scanning months of archived journals caused timeouts. The watcher now bounds queries to all system-journal files updated in the fifteen-minute observation window, includes recent rotations, and reports unknown coverage if file/row bounds are exceeded. It does not silently call truncated or unavailable observations clean.

The private rollback snapshot is under `backups/readiness_fix_20261216T081348Z/`. It includes original source, credentials/configuration, phone state and SSH/baseline recovery material; never publish it. Protected live source/settings and both trading process IDs were checked unchanged. Only the dashboard was restarted to apply its conversation-state group. The old paper notification mute is retained.
