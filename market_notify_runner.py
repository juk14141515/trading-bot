"""Owner alert transport only; no broker credentials or trading access."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_notifications.market import run

if __name__=='__main__':
    run(Path('/run/ponder-market-notify'),Path('/var/lib/ponder-market-notify'),Path('/srv/ponder-market-notify'))
