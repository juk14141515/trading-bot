import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from gate_audit.forward import capture
if __name__=='__main__':
    capture(Path('/run/ponder-gate-forward'),Path('/var/lib/ponder-gate-forward'),Path('/srv/ponder-gate-audit'))
