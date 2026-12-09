"""Extend existing research-only UTC scheduling through the winter close."""
import re


def patch_cron(source):
    output = []
    counts = {'intraday': 0, 'after-close': 0}
    schedules = {
        'intraday': (('*/10', '13-19', '*', '*', '1-5'), ('*/10', '13-21', '*', '*', '1-5')),
        'after-close': (('35', '20', '*', '*', '1-5'), ('35', '21', '*', '*', '1-5')),
    }
    for line in source.splitlines(keepends=True):
        if line.lstrip().startswith(('CRON_TZ=', 'TZ=')):
            raise ValueError('Timezone override requires separate review')
        if line.lstrip().startswith('#') or 'research_scheduler.py' not in line:
            output.append(line)
            continue
        modes = [mode for mode in schedules if re.search(r'--mode(?:=|\s+)' + re.escape(mode) + r'(?:\s|$)', line)]
        if not modes:
            output.append(line)
            continue
        if len(modes) != 1:
            raise ValueError('Ambiguous scheduler mode')
        mode = modes[0]
        match = re.match(r'^\s*(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(\s+.*)$', line.rstrip('\r\n'))
        if match is None:
            raise ValueError('Unrecognized scheduler registration')
        old, new = schedules[mode]
        if tuple(match.groups()[:5]) not in (old, new):
            raise ValueError('Schedule has changed; review required')
        counts[mode] += 1
        ending = '\r\n' if line.endswith('\r\n') else '\n' if line.endswith('\n') else ''
        output.append(' '.join(new) + match.group(6) + ending)
    if counts != {'intraday': 1, 'after-close': 1}:
        raise ValueError('Expected one intraday and one after-close registration')
    return ''.join(output)
