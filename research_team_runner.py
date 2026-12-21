"""Entry point copied into the independent worker installation (stdlib only)."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_team.worker import main
if __name__=='__main__':main()
