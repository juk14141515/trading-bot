(() => {
  "use strict";
  const byId = (id) => document.getElementById(id);
  const dollars = (value) => value == null ? "Unavailable" : new Intl.NumberFormat("en-US", {style: "currency", currency: "USD"}).format(Number(value));
  let busy = false;
  function messageRow(text) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 6;
    cell.textContent = text;
    row.append(cell);
    return row;
  }
  function render(payload) {
    const account = payload.account || {};
    const lab = payload.lab || {};
    byId("connection").textContent = `Account: ${account.status || "unavailable"} · Trading execution disabled`;
    byId("equity").textContent = dollars(account.account?.equity);
    byId("cash").textContent = dollars(account.account?.cash);
    byId("account-mode").textContent = account.identity_verified ? `${account.mode} · identity verified` : "Account identity unverified";
    byId("position-count").textContent = account.positions_known ? String(account.positions.length) : "Unknown";
    const positions = byId("positions");
    positions.replaceChildren();
    if (!account.positions_known) positions.append(messageRow("Current positions unavailable; not assumed empty."));
    else if (!account.positions.length) positions.append(messageRow("No open positions reported for the verified account."));
    else for (const item of account.positions) {
      const row = document.createElement("tr");
      for (const value of [item.symbol, item.asset_class, item.side, item.qty, dollars(item.market_value), dollars(item.unrealized_pl)]) {
        const cell = document.createElement("td"); cell.textContent = value ?? "Unavailable"; row.append(cell);
      }
      positions.append(row);
    }
    byId("orders").textContent = account.orders_known ? `${account.open_orders.length} open orders reported.` : "Open orders unavailable; not assumed empty.";
    byId("lab-status").textContent = `${lab.status || "Unavailable"}${lab.stale ? " · no recent completed run" : ""}`;
    byId("studies").replaceChildren();
    for (const study of lab.studies || []) {
      const section = document.createElement("div"); section.className = "study";
      const heading = document.createElement("h3"); heading.textContent = study.symbol || "Dataset needs review";
      const detail = document.createElement("p");
      detail.textContent = `${study.status} · Candidate: ${study.selected_for_review?.id || "none qualified"} · ${study.learning_notes?.length || 0} simulated loss notes. No strategy changed.`;
      section.append(heading, detail); byId("studies").append(section);
      const performance = study.performance_summary;
      if (performance?.status === "MODELED_NOT_BROKER_FILLS") {
        const row = document.createElement("p");
        row.textContent = `Latest evaluated segment: ${dollars(performance.net_pnl)} net on ${dollars(performance.initial_simulated_cash)} per-symbol test cash; ${performance.wins} wins / ${performance.losses} losses / ${performance.break_even} flat. Win rate ${performance.win_rate_pct == null ? "unavailable" : Number(performance.win_rate_pct).toFixed(1) + "%"}. Includes modeled costs; not account P/L.`;
        section.append(row);
      }
      if (study.learning_record) {
        const row = document.createElement("p");
        row.textContent = `Learning ledger: ${study.learning_record.status}; ${study.learning_record.new_observations} newly recorded outcomes, ${study.learning_record.total_unique_observations ?? "unknown"} unique outcomes across the lab. Cached replays are not new learning. No automatic strategy changes.`;
        section.append(row);
        for (const condition of (study.learning_record.conditions || []).filter(item => item.symbol === study.symbol)) {
          const evidence = document.createElement("p");
          evidence.textContent = `${condition.condition}: ${condition.modeled_trades} observations, ${condition.losses} modeled losses. ${condition.sample_status}. Association is not causation; test proposed changes on new, disjoint data.`;
          section.append(evidence);
        }
        for (const loss of study.learning_record.recent_losses || []) {
          const row = document.createElement("p");
          row.textContent = `Recorded research loss ${loss.exit_at}: ${dollars(loss.net_modeled_pnl)} in ${loss.condition}, ${loss.candidate}. Retained from the existing ledger; not a live fill or proof of causation.`;
          section.append(row);
        }
      }
      for (const [name, week] of Object.entries(study.recent_week || {})) {
        const row = document.createElement("p");
        row.textContent = week.status === "COMPLETED"
          ? `${week.start} to ${week.end_exclusive} (end exclusive), ${name === "whole_share_500" ? "$500 whole-share test" : "$500 fractional research comparator"}: ${week.closed_trades} modeled trades, ${dollars(week.net_pnl)} net. Flat-start, per-symbol research proxy; not a running-bot replay. ${week.affordability_skips} affordability skips.`
          : `Recent-week comparison: ${week.status || "unavailable"}. No performance assumed.`;
        section.append(row);
      }

      const evidence = document.createElement("details");
      const summary = document.createElement("summary"); summary.textContent = "Evidence, assumptions & loss notes";
      const context = document.createElement("p");
      context.textContent = `Source: ${study.source?.provider || "unknown"} / ${study.source?.feed || "unknown"}. Holdout: ${study.split?.holdout_start || "unknown"} to ${study.split?.holdout_end || "unknown"}. Model uses ${study.assumptions?.fee_bps_per_side ?? "unknown"} bps fees and ${study.assumptions?.slippage_bps_per_side ?? "unknown"} bps slippage per side. These are assumptions, not broker fills.`;
      evidence.append(summary, context);
      if (study.holdout) {
        const metrics = document.createElement("p");
        metrics.textContent = `Simulated holdout return: ${Number(study.holdout.simulated_return_pct).toFixed(2)}% · Sampled drawdown: ${Number(study.holdout.sampled_max_drawdown_pct).toFixed(2)}% · ${study.holdout.closed_trades} modeled trades. Not current-account P/L.`;
        evidence.append(metrics);
      }
      const notes = document.createElement("ul");
      for (const note of (study.learning_notes || []).slice(0, 10)) {
        const entry = document.createElement("li");
        entry.textContent = `${note.recorded_at}: modeled loss in ${note.evidence?.entry_condition || "unknown condition"}. ${note.next_experiment || "Review on new data."}`;
        notes.append(entry);
      }
      evidence.append(notes);
      const limitations = document.createElement("p"); limitations.textContent = (study.limitations || []).join(" ");
      evidence.append(limitations); section.append(evidence);
    }
    const datasets = byId("datasets"); datasets.replaceChildren();
    for (const item of lab.gathered_data || []) {
      const element = document.createElement("li");
      element.textContent = `${item.file} · ${item.rows ?? "unknown"} observations · ${item.ohlc_ready ? "OHLC columns present" : "legacy research, not completed OHLC bars"}`;
      datasets.append(element);
    }
    if (!datasets.children.length) { const element = document.createElement("li"); element.textContent = "No gathered-data inventory loaded yet."; datasets.append(element); }
    const latest = payload.jobs?.[0];
    byId("job-status").textContent = latest ? `Latest research request: ${latest.state}${latest.worker_review_required ? " · worker may be interrupted; review required" : ""}.` : "No research request yet.";
    byId("run-lab").disabled = Boolean(payload.jobs?.some((job) => ["requested", "running"].includes(job.state)));
    byId("source-times").textContent = `Account collection: ${account.collected_at || "unavailable"} · Research observation: ${lab.observed_at || "unavailable"}`;
  }
  async function refresh() {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const response = await fetch("/command/transition/api/state", {cache: "no-store", credentials: "same-origin"});
      if (!response.ok) throw new Error(response.status === 401 ? "Sign in required" : "Current collection unavailable");
      render(await response.json());
    } catch (error) {
      byId("connection").textContent = `${error.message}. Displayed values may be old; execution remains disabled.`;
    } finally { busy = false; }
  }
  byId("run-lab").addEventListener("click", async () => {
    byId("run-lab").disabled = true;
    try {
      const response = await fetch("/command/transition/api/research/run", {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": document.body.dataset.csrf},
        body: JSON.stringify({request_id: crypto.randomUUID()})
      });
      if (!response.ok) throw new Error("Research request not accepted; check session or pending run");
      byId("job-status").textContent = "Research queued; awaiting the separate worker. No trading changes.";
      await refresh();
    } catch (error) { byId("job-status").textContent = error.message; byId("run-lab").disabled = false; }
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  setInterval(refresh, 15000);
  refresh();
})();
