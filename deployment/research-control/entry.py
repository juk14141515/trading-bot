import sys
import runpy
sys.path.insert(0, "/opt/ponder-research-control")
runpy.run_module("remote_gateway", run_name="__main__")
