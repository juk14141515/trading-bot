# Ponder dashboard review — 2026-12-30

The owner requested a consistent site, fewer confusing destinations, expanded
news and a mover watch. Current-run Playwright screenshots cover the authenticated
mobile flow; desktop reflow and page-error checks cover the same routes. Screenshots
with account information are retained in the private recovery snapshot, not Git.

1. **Home — replaced.** The previous overview mixed paper-account collection with
   operational information and remained in a loading state during the initial
   capture. The replacement shows published live equity, engine observation and
   discovery coverage, with four clear next-step links. Stale data stays labeled.
2. **Trading — controls preserved.** Current state, protection and actions remain
   visible. The single synchronous dashboard worker and repeated broker-backed
   polls could block other pages. The dashboard now uses four request threads;
   the live poll cannot overlap and runs only in visible tabs every fifteen seconds.
   Live-engine policy and broker orders were not changed.
3. **Markets — grouped.** Discovery, intraday movers and decision/candle review
   share subnavigation. The mover page distinguishes broad screener rankings from
   the screenshot watch. Missing or stale quote/history evidence remains explicit.
4. **News — added.** Topic filters and external official live-channel links are
   separate from source-health detail. Publication times and collection times have
   different meanings. New feeds provide read-only research context, not new
   live-score weights.
5. **Research — simplified.** Team actions, learning and studies share one main
   destination. Dense score definitions, historical tables and experiment proposals
   are expandable. The full source catalog lives on News instead of being repeated.
6. **Assistant and Tools — preserved.** Voice/credential setup and paper/compute/
   security utilities retain their routes and controls under the common shell.
   This review did not exercise calls, credential changes or trading actions.

The nine-route responsive browser pass found no page errors or horizontal overflow
on phone and desktop widths, and sent no mutating requests. Follow-up checks fixed
a sanitized mover-directory read permission and aligned the shared research header.
Focus outlines, semantic navigation labels, original observation times and reduced-
motion handling are included. This is not a full screen-reader or WCAG compliance
audit. Screenshots cannot establish broker lifecycle safety or profitable strategies.

Performance remains host-dependent: direct warm checks for News and Movers were
about 0.9–1.3 seconds and the lightweight health endpoint about 0.6 seconds in one
run. Earlier Home/live browser requests remained much slower under contention;
these are not equivalent measurements or evidence that every delay is resolved.
Host samples showed roughly 48–61% CPU steal and active swap/IO waits. The code
changes reduce unnecessary broker work and request queuing; they cannot remove
hypervisor contention. Recheck at normal load before choosing hosting or heavier
GPU/worker changes. No paid service or server upgrade was ordered.
