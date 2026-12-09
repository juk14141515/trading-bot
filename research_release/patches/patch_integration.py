import ast


def patch_worker(source):
    tree = ast.parse(source)
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'run_once']
    if len(calls) != 1 or 'from .research import run_once' not in source:
        raise ValueError('Research worker changed; fresh review required')
    call = calls[0]
    if call.lineno != call.end_lineno:
        raise ValueError('Unexpected worker call formatting')
    lines = source.splitlines(keepends=True)
    line = lines[call.lineno - 1]
    lines[call.lineno - 1] = line[:call.col_offset] + 'run_learning_study' + line[call.col_offset + len('run_once'):]
    candidates = [node for node in ast.walk(tree) if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == 'report' for target in node.targets) and isinstance(node.value, ast.Dict)]
    if len(candidates) != 1:
        raise ValueError('Expected one initial lab report')
    lines.insert(candidates[0].end_lineno, "    report['learning_sources'] = learning_sources(project)\n")
    result = ''.join(lines).replace('from .research import run_once', 'from .learning_record import run_learning_study, learning_sources', 1)
    compile(result, 'lab_worker.py', 'exec')
    return result


def patch_javascript(source):
    marker = '      section.append(heading, detail); byId("studies").append(section);'
    if source.count(marker) != 1:
        raise ValueError('Study UI changed; fresh review required')
    addition = '''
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
'''
    return source.replace(marker, marker + addition)
