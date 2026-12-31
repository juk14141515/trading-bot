# Broad-market collector timeout repair

Once the universe reached about 13,000 listings, every 100-symbol refresh also
parsed every full per-symbol OHLCV/graph file to rebuild the rankings. This took
roughly 20–40 CPU seconds per successful pass under the existing low-priority
20% CPU limit. Repeated four-minute service timeouts created a real publication
gap and the existing stale-data notifications. The report also carried the run's
start time instead of its successful publication time.

The collector now maintains a compact SQLite projection of each raw report,
excluding only OHLCV and graph arrays. It checks device, inode, nanosecond mtime
and size on each source file; replacement or modification invalidates the cached
projection. Rankings, horizons, freshness limits, price dates and original
`fetched_at` values retain their existing definitions. Future/stale observations
remain excluded. Corrupt source files are isolated rather than terminating the
whole batch; symlinks are not followed.

A bounded bootstrap reads at most 500 full files per refresh and discloses
`summary_index_pending` if initialization/recovery is incomplete. Publication does
not substitute stale indexed data for a changed file. Deployment warms the index
from existing local caches privately before installation, so normal coverage does
not need to restart from zero. The index is disposable; the raw histories remain
authoritative and preserved.

`analysis_started_at` records the original processing cutoff. `updated_at` now
records successful publication after aggregation. Indexing does not change price
observation times, reconstruct missing sessions, advance outcome maturity or
make old prices fresh. Alert thresholds and live trading/risk settings are not
relaxed. CPU/memory limits and request/page bounds remain unchanged. The research timer waits one minute after completion, preventing immediate back-to-back retries when a batch takes longer than one minute.

Deployment validation retained 13,180 observed listings and 12,658 scored histories, with zero pending index entries. The first repaired publications completed in about 19–27 seconds; the existing stale-alert condition was inactive and live health/protection remained green. These timings describe the observed runs, not a guarantee about future provider latency.
