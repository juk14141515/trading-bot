"""Isolated standard-library learning collector; no broker or credential client."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_learning import run,packed
if __name__=='__main__':
    result=run()
    print(packed({'revision':result['revision'],'execution_enabled':False}))
