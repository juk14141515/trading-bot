# Central Review Bin

The Review Bin lives at the top of the existing Learning page. `/command/inbox`
redirects there; navigation links are available under Research and Tools. It
collects published live safety holds, research-role failures/missing inputs,
strategy follow-ups, company/history gaps, news-source failures, security checks
and paper/shadow opportunity flags. It does not create another trading control.

Stable source/entity IDs deduplicate recurring flags. Active critical items are prioritized before paging, totals cover the entire bin, and older pages remain accessible. The SQLite history retains
source evidence changes and owner notes. Mark Reviewed acknowledges an item;
Needs a fix records follow-up; Snooze hides it from the default bin for four
hours; Recheck source requests follow-up at the next scheduled collection.
Live protection and alerting continue independently of these workflow states.

Only fresh, structurally valid source evidence can clear a condition. Missing,
stale, malformed or incomplete sources leave earlier conditions unknown rather
than resolved. The collector heartbeat is stored separately from owner actions,
so acknowledging an old issue cannot make its evidence look fresh.

Assistant review assigns an item to the assistant queue. It does not launch an
unattended coding agent or grant trading authority. The owner can ask their
assistant to work through the review bin; its current items and evidence are
available in the private API and local journal. The existing Ponder conversation
context receives a bounded, filtered summary, without keys or owner notes.

Workflow changes require an authenticated owner session, exact same-origin
validation, a per-session CSRF token, bounded JSON and an allowlisted action.
There is no buy, sell, resume, clear-engine-review or command-execution action.
The collector has no network and cannot read broker credentials or write live
settings. It is scheduled during weekdays, nights and weekends.
