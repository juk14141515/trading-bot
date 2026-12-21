"""Audit a frozen source/data snapshot. Writes only a separate review report."""
import argparse
import json
from pathlib import Path
from gate_audit.analysis import audit


def main():
    parser=argparse.ArgumentParser();parser.add_argument('snapshot',type=Path);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();value=audit(args.snapshot)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(value,indent=2,allow_nan=False));args.output.chmod(0o600)
    print(json.dumps({'report':str(args.output),'samples':value['sample_counts'],'comparisons':value['comparisons'],
                      'scanner':value['scanner_funnel'],'outcome_changes':value['gap_priority_reference']['changed_outcomes']}))


if __name__=='__main__':main()
