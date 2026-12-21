"""Prepare a source-only portable worker, with no data, secrets or network credentials."""
import pathlib
import zipfile

ROOT=pathlib.Path(__file__).resolve().parents[1]


def build(destination):
    paths=[ROOT/'research_team_runner.py',ROOT/'deployment/windows/Start-Research-Team.ps1']
    paths+=list((ROOT/'research_team').glob('*.py'))+[ROOT/'research_team/config.json']
    with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            name=path.name if path.parent!=ROOT/'research_team' else 'research_team/'+path.name
            archive.write(path,name)
        archive.writestr('README.txt','Portable research-only team. Supply a reviewed inputs snapshot; no broker credentials. Run Start-Research-Team.ps1. Results stay local and do not automatically synchronize to the server. This package is not installed on the disconnected PC. No model/GPU software is installed. Do not run the SEC collector on the PC with the same state as the server.\n')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('destination',type=pathlib.Path);args=parser.parse_args();build(args.destination)
