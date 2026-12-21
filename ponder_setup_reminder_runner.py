import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_notifications.groq_setup_reminder import run
if __name__=='__main__':run()
