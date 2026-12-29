# Decision and candle review

`/command/review` is an authenticated, read-only review page. It displays completed
daily OHLC candles, 20/50/200-bar moving averages, fitted historical trend lines,
observed recent price extremes, current scanner decisions and source background.
Its 30/90/180-session windows and decision filter work on desktop and mobile.
These are daily charts, not streaming intraday quotes or future price targets.
Incomplete exchange-session coverage withholds trend overlays rather than
quietly compressing missing sessions into a moving-average claim.

Recorded broker fills supply buy/sell markers. Plans supply recorded scores,
expected entry, stop and target when available. A matching pre-trade scanner
observation can be displayed when its recorded chronology, reference session and
scores match. Reconstructed prior-session trend context and current news are
labeled separately: neither is asserted to be the bot's original rationale.
Unavailable historical narrative or news input receipts are not manufactured.

The live fill database is opened in SQLite read-only mode. FIFO matches are
reconstructions of recorded terminal-order fills, excluding fees and full prior
inventory reconciliation. A truncated, undated or unmatched history withholds
outcome classification. Missing ledger data is not shown as zero performance.
An empty readable ledger draws no synthetic buy or sell markers.

## Passive opportunities and maturity

The scanner appends immutable first-observed decision snapshots under the private,
ignored `research_review` directory. Content deduplication avoids repeatedly
counting an unchanged scanner state as a new opportunity. A source-report time
does not backdate the observer's actual first-seen time. This adds no broker
client, order endpoint, execution permission or gate override.

A hypothetical opportunity starts at a strictly future regular-session open.
Its daily proxy requires five complete exchange sessions and the same publication
buffer used by the maturity calendar. The historical-price observation time must
also be late enough. An early stop/target touch does not make an unfinished
horizon mature. Missing horizon bars withhold the result. The fixed model uses
a 6% stop, 12% target, conservative stop-first ordering when daily touches conflict
and a 0.10% round-trip cost assumption. It does not reproduce broker fills,
intraday timing, overnight protection or portfolio constraints.

Historical `shadow_setups` examples are separate from prospective observations
and actual fills. Only outcomes accepted by the existing maturity schema can be
classified. Legacy rows with missing attestation remain explicitly withheld.
This page exposes that data-quality gap; it does not repair it by assigning
retrospective win/loss labels or relaxing the trading gate.

## Operations and validation

The read-only broad collector prioritizes the current live shortlist as well as
advancing its full-universe cursor. When a symbol's new OHLC cache is unavailable,
the review reader can use the existing curated daily cache with its source label.
Price adjustments or feed differences can make a plotted candle differ from a
recorded fill; source and observation dates stay visible.

The dashboard refreshes review data periodically. All work runs on the server;
the page does not require the Windows PC or GPU to be online. Suitable batch
analytics can be moved later, but a GPU does not remove provider coverage or rate
limits. Scanner notes link into the review page and remain downloadable as an
Obsidian-compatible private ZIP, without claiming a connection to a Windows vault.

Validation includes 12 focused review tests and 69 related tests in total.
Calendar/price maturity, strict future-entry chronology, deduplication, read-only
fill reconstruction, missing-data states, source filtering and authentication are
covered. The actual deployed browser passed candles, overlays, filters, mobile
layout and stale-response race checks. Synthetic buy/sell markers were tested
only in an isolated renderer fixture; no synthetic account data is stored or
published as real activity. Browser checks issued no mutating requests. Private
source/service/database snapshots support recovery. Live engine code, sizing and
risk settings are unchanged, and fractional development remains paused.
