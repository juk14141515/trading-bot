MODULES = [
    {'id': 'watch', 'label': 'Market watch', 'description': 'Broad US equity historical trends by horizon', 'panels': []},
    {'id': 'team', 'label': 'Research Team', 'description': 'Specialists, assignments, evidence and live research activity', 'panels': []},
    {'id': 'overview', 'label': 'Overview', 'description': 'Account, operations and current activity',
     'panels': ['account', 'operations', 'alerts', 'decisions', 'activity', 'studies']},
    {'id': 'live', 'label': 'Live Trading', 'description': 'Live account, bot controls and safety checks', 'panels': []},
    {'id': 'paper', 'label': 'Paper Trading', 'description': 'Portfolio, orders and paper-bot controls',
     'panels': ['account', 'equity', 'performance', 'controls', 'positions', 'orders', 'decisions', 'commands']},
    {'id': 'research', 'label': 'Research', 'description': 'Studies, evidence and review',
     'panels': ['research_summary', 'studies', 'learning', 'research_sources']},
    {'id': 'compute', 'label': 'Compute', 'description': 'Research PC, GPU workloads and sensors',
     'panels': ['compute_status', 'sensors', 'compute_controls', 'processes', 'studies']},
    {'id': 'system', 'label': 'System', 'description': 'Services, data sources and AI context',
     'panels': ['services', 'sources', 'context', 'commands']},
    {'id': 'settings', 'label': 'Settings', 'description': 'Layouts, preferences and connection information',
     'panels': ['preferences', 'connections', 'about']},
]
MODULES.append({'id': 'transition', 'label': 'Account transition', 'description': 'Observation-only account transition and independent strategy lab', 'panels': []})
PANELS = {'account': 'Account summary', 'equity': 'Account equity', 'performance': 'Historical fill reconciliation', 'operations': 'Operations',
          'alerts': 'Attention', 'decisions': 'Strategy decisions', 'activity': 'Recent order activity',
          'controls': 'Paper controls', 'positions': 'Positions', 'orders': 'Orders', 'commands': 'Command history',
          'research_summary': 'Research status', 'studies': 'Study results', 'learning': 'Learning notes',
          'research_sources': 'Research sources', 'compute_status': 'Desktop connection', 'sensors': 'Hardware readings',
          'compute_controls': 'Research controls', 'processes': 'Reported processes', 'services': 'Service status',
          'sources': 'Data sources', 'context': 'AI context', 'preferences': 'Saved layouts',
          'connections': 'Connections', 'about': 'About Ponder'}
LEGACY = {'/': 'overview', '/profit': 'paper', '/history': 'paper', '/profit/history': 'paper',
          '/paper-switching': 'paper', '/research': 'research', '/profit-lab': 'research', '/learning': 'research',
          '/assistant': 'system', '/debug-snapshot': 'system', '/build-plan': 'system', '/settings': 'settings'}
