# News desk, movers and a consistent dashboard

The primary navigation has six destinations: Home, Trading, Markets, News,
Research and Assistant. Paper and system utilities remain available under Tools.
Market views share links to discovery, current movers and decision/candle review;
research links group team actions, learning and study details. Existing URLs and
trading controls remain usable. The learning page puts specialist detail behind
expandable sections rather than repeating the entire source catalog.

Home reads bounded published account, engine and research observations. It makes
no broker requests, preserves original observation timestamps and marks stale
inputs. All authenticated command pages share the same navigation, colors,
spacing, responsive layout and focus treatment. The old overview's paper-first
broker collection is no longer the default landing page.

The dashboard's single synchronous request worker previously allowed slow broker
reads to stall unrelated pages and assets. A narrow service drop-in uses one
Gunicorn process with four request threads. The live-page poll prevents overlap,
sets a deadline and skips background tabs. The old global broker-backed status
chip is skipped where the new lightweight observation header is present. No
live-engine service, trading setting, risk limit or broker-held order is changed.

## News coverage

The registry contains 40 feeds across 23 publisher groups: 18 newsroom feeds and
22 official-release feeds, including two UN channels. Additions cover BBC, CNBC,
Al Jazeera, France 24, Deutsche Welle, The Guardian, TechCrunch, Ars Technica,
The Verge, Defense News, NPR and UN reporting. Channels from the same publisher
are not independent corroboration; syndicated reports can cross publishers.
Headlines and links are kept, not full articles or video recordings.

News targets five-minute checks; official releases target fifteen minutes. Six
feeds at most are attempted per one-minute timer run, with six-second request
timeouts, conditional requests, compressed responses, bounded decompression and
a 32 MB/day response-payload ceiling. Rotation, provider publication delays,
access restrictions and that budget can delay updates. This is polling, not a
guaranteed real-time newswire. Refusals and rate limits have cooldowns, and stale
checks cease counting as validated. Original publication times remain distinct
from collection times. Topic labels use transparent headline heuristics and are
not verified event classifications, sentiment or trade directions. Category
headlines are retained so a busy world feed does not displace every other topic.

The private `/command/news` page has topic filters, source states and links to
Al Jazeera English, France 24 English and DW English live pages. Video plays
on each broadcaster's site and is not processed as a Ponder trading input.
Availability may vary by region. New sources remain research context and do not
change live technical scores, news scores, regime gates or order decisions.

## Intraday movers

The read-only mover worker uses existing market-data credentials to GET Alpaca's
mover screener and IEX snapshots for the screenshot watch plus SPY and QQQ. It
refreshes every five minutes under its own small resource limits. IEX coverage,
quotes and timestamps can differ from Robinhood. Rankings may contain warrants
or very low-priced securities and do not establish live eligibility. The symbol
ANT remains unverified and is not automatically attributed or added.

Movers link to existing decision/candle views; they do not alter scanner entry
selection. Daily percentage gains are backward-looking observations, not proof
of undervaluation, an actionable setup or missed executable profit.

## Validation and recovery

Private source, installed-service and news-state snapshots preserve recovery.
GET-only browser checks cover desktop and mobile navigation, live status display,
news filters, source links and overflow. No browser trading controls are clicked.
Unit tests cover auth, escaping, stale observations, original news timestamps,
compression limits, topic merging and absent market data. Measured page timings
are single-run diagnostics, not a service-level guarantee or proof of remaining
hosting bandwidth.
