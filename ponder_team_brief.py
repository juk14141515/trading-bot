"""Plain-language, evidence-linked explanations shared by the UI and owner alerts."""
import time

LABELS = {'completed': 'Report ready', 'needs_review': 'Review needed', 'blocked': 'Missing input',
          'failed': 'Task failed', 'running': 'Working', 'queued': 'Scheduled'}
GROUPS = {
    'bot_observer': 'Operations', 'security_analyst': 'Operations', 'qa_tester': 'Operations', 'engineering': 'Operations',
    'market_analyst': 'Intelligence', 'setup_scout': 'Intelligence', 'trader_intelligence': 'Intelligence', 'catalyst_analyst': 'Intelligence',
    'financial_planning': 'Finance', 'portfolio_risk': 'Finance', 'execution_quality': 'Finance',
}
GUIDANCE = {
    'data_steward': ('Understand data limits', 'Market coverage and single-exchange volume limit the conclusions.', 'Review coverage before comparing strategies; do not interpret missing coverage as a market-wide signal.'),
    'validator': ('New evidence required', 'Historical results have already been examined and are not independent forward validation.', 'Let the frozen experiments collect new matured observations, then review costs, sample size and concentration.'),
    'financial_planning': ('Planning inputs missing', 'The planning role needs verified account data and your financial goals.', 'Restore the existing account observer, then supply your horizon, cash reserve needs and loss capacity before using planning conclusions.'),
    'portfolio_risk': ('Account details unavailable', 'The role cannot verify current holdings or account exposure from its available report.', 'Investigate the existing account observer; verify its account identity and fresh balances before assessing exposure.'),
    'execution_quality': ('Execution sample incomplete', 'The research export does not establish a complete record of live execution.', 'Check existing order/fill records and export coverage. Do not place a trade just to create a test sample.'),
    'catalyst_analyst': ('Fresh news unavailable', 'This role has no accepted current headlines in its report.', 'Investigate the existing news publisher and original article timestamps before using catalyst conclusions.'),
    'security_analyst': ('Security checks need verification', 'The security watcher reported checks that need investigation.', 'Verify effective SSH policy, authorized-key changes and security-log access. Preserve access and compare with the known baseline before changing anything.'),
    'bot_observer': ('Account visibility needs attention', 'Engine health and account-observer availability are separate checks.', 'Review the existing account-observer failure. Keep the engine health and protection checks visible while restoring research visibility.'),
    'engineering': ('Repair proposals ready', 'Engineering has collected issues for review; it has not changed production code.', 'Prioritize account visibility and security checks, reproduce each issue, then test a scoped repair before deployment.'),
}


def brief(report, now=None):
    now = time.time() if now is None else now
    stamp = report.get('last_tick')
    fresh = type(stamp) in (int, float) and 0 <= now - stamp < 720
    raw_roles = report.get('roles', [])
    raw_roles = raw_roles if isinstance(raw_roles, list) else []
    roles = {r['id']: r for r in raw_roles[:32] if isinstance(r, dict) and isinstance(r.get('id'), str)}
    observer = roles.get('bot_observer', {})
    metrics = observer.get('metrics') or {}
    level, engine = metrics.get('health_level'), metrics.get('engine_state')
    checked = observer.get('checked_at')
    try:
        from datetime import datetime
        checked_age = now - datetime.fromisoformat(checked.replace('Z', '+00:00')).timestamp()
    except (AttributeError, TypeError, ValueError):
        checked_age = 1e9
    health_age = metrics.get('health_age_seconds')
    engine_fresh = fresh and 0 <= checked_age < 720 and type(health_age) in (int, float) and 0 <= health_age <= 120
    engine_known = engine_fresh and level in ('GREEN', 'YELLOW', 'RED') and engine in ('RUNNING', 'PAUSED', 'REVIEW', 'REVIEW_REQUIRED')
    engine_summary = f'Last engine observation: {engine} / {level}' if engine_known else 'Engine observation unavailable or stale'
    issues = []
    cards = []
    for identifier, role in roles.items():
        state = role.get('status', role.get('state', 'waiting'))
        title, why, action = GUIDANCE.get(identifier, ('Report available', role.get('headline', 'Awaiting a report'), 'Open the evidence and review its assumptions before using the result.'))
        role_metrics = role.get('metrics') or {}
        if state == 'completed':
            title, why, action = 'Report ready', role.get('headline', 'Analysis completed'), 'Read the findings and evidence. A completed analysis does not approve a trade or establish profitability.'
        if identifier=='financial_planning' and state=='needs_review' and role_metrics.get('source')=='existing_account_observer' and role_metrics.get('account_cash') is not None:
            title='Planning profile still needed'
            why='Verified account data is available; your horizon, reserve needs and loss capacity are still unknown.'
            action='Supply your investment horizon, cash reserve needs and loss capacity before using planning conclusions.'
        if identifier == 'execution_quality' and role_metrics.get('matched_closed_trades') == 0:
            why = 'The matched closed-trade export has zero rows. This does not establish that no orders or fills occurred.'
        if state == 'failed':
            title, why, action = 'Task failed', 'The specialist could not finish its assignment.', 'Inspect the task error in the activity feed, repair the isolated input or worker, then verify its next scheduled run.'
        if identifier=='bot_observer' and any('credentials were rejected' in str(item) for item in role.get('findings',[])):
            why='The broker rejected the dedicated account-observer credentials. This is separate from the live engine connection.'
            action='Open Talk to Ponder → Repair account visibility, and enter replacement dedicated observer credentials. The account identity is checked before saving; never paste keys into a conversation.'
        evidence = {'role': identifier, 'checked_at': role.get('checked_at'), 'analysis_at': role.get('analysis_at'), 'revision': role.get('revision')}
        card = {'id': identifier, 'name': role.get('name', identifier), 'group': GROUPS.get(identifier, 'Research'),
                'state': state, 'label': LABELS.get(state, 'Waiting'), 'title': title, 'why': why,
                'next_step': action, 'evidence': evidence}
        cards.append(card)
        if state in ('blocked', 'needs_review', 'failed'):
            category = 'research'
            rank = 6
            if identifier in ('financial_planning', 'portfolio_risk', 'bot_observer'):category, rank = 'account', 2
            elif identifier == 'security_analyst':category, rank = 'security', 1
            elif identifier == 'catalyst_analyst':category, rank = 'news', 3
            elif identifier == 'execution_quality':category, rank = 'execution', 4
            elif identifier == 'validator':category, rank = 'validation', 5
            if state == 'failed':rank = 0
            issues.append(dict(card, category=category, priority=rank))
    critical = engine_known and (level == 'RED' or metrics.get('protected') is False or engine != 'RUNNING')
    if critical or not engine_known:
        issues.insert(0, {'id': 'engine_health', 'name': 'Live engine', 'category': 'engine', 'priority': -1,
                         'title': 'Check live engine health' if critical else 'Verify engine visibility',
                         'why': engine_summary, 'next_step': 'Open the live dashboard and verify fresh engine and protection reports before making decisions.',
                         'evidence': {'role': 'bot_observer', 'checked_at': checked}})
    issues.sort(key=lambda i: i['priority'])
    # One action per dependency; three role warnings can have the same underlying input gap.
    actions, categories = [], set()
    for issue in issues:
        if issue['category'] not in categories:
            actions.append(issue)
            categories.add(issue['category'])
    counts = {state: sum(c['state'] == state for c in cards) for state in ('completed', 'blocked', 'needs_review', 'failed')}
    headline = 'Research visibility needs attention' if issues else 'Research reports are ready'
    if not fresh:headline = 'Team report is unavailable or stale'
    elif critical:headline = 'Live engine observation needs attention'
    return {'fresh': fresh, 'headline': headline, 'engine_summary': engine_summary,
            'engine_known': engine_known, 'engine_critical': critical, 'as_of': stamp,
            'counts': counts, 'roles': cards, 'actions': actions,
            'scope': 'Report guide: explanations from scheduled analytical workers, not a general AI chat. No trading controls.',
            'message_explanation': 'Missing input means a role cannot complete its analysis. Review needed means findings need checking. Neither label alone establishes a live-engine failure.'}


def message_brief(report, now):
    value = brief(report, now)
    counts = value['counts']
    lines = [value['engine_summary'] + '.',
             f"Research: {counts['completed']} reports ready; {counts['blocked']} missing inputs; {counts['needs_review']} need review; {counts['failed']} task failures."]
    for action in value['actions'][:4]:
        lines.append(f"{action['title']}: {action['next_step']}")
    lines.append('Research labels describe analysis readiness; see the dashboard for evidence and remaining actions.')
    return lines
