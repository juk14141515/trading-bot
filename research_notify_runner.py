"""The notifier can send owner updates; it cannot run research or trade."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_notifications.worker import run

if __name__ == '__main__':
    run(Path('/run/ponder-research-notify/team.json'), Path('/var/lib/ponder-research-notify'),
        Path('/srv/ponder-research-notify'),market_report_path=Path('/run/ponder-research-notify/market.json'))
