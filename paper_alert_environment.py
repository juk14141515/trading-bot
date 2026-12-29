"""Build a paper-process-only dotenv view without notification destinations.

The original shared .env is never changed. systemd also unsets these variables
after EnvironmentFile processing, so dotenv fallback cannot restore paper alerts.
"""
import re

DESTINATIONS={'NTFY_TOPIC','DISCORD_WEBHOOK_URL'}


def filtered(text):
    lines=[]
    assignment=re.compile(r'^\s*(?:export\s+)?[\"\']?([A-Za-z_][A-Za-z0-9_]*)[\"\']?\s*=')
    for line in text.splitlines(keepends=True):
        match=assignment.match(line)
        if match and match.group(1) in DESTINATIONS:
            value=line[match.end():].strip()
            if value.startswith(('"',"'")) and (len(value)<2 or not value.endswith(value[0])):
                raise ValueError('Multiline notification values require explicit review')
            continue
        lines.append(line)
    return ''.join(lines)
