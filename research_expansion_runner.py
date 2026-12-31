"""Isolated research entry point; no trading-engine import."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from strategy_expansion import run,packed
if __name__=='__main__':
    value=run();print(packed({k:value[k] for k in ('status','coverage','new_observations','execution_enabled')}))
