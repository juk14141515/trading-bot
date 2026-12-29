"""Local Markdown export for the owner's Obsidian review. No external writes."""
from datetime import datetime
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


def text(value):
    return re.sub(r'[\r\n<>\[\]`]', ' ',str(value))[:600]


def export(report,candidates,root):
    day=datetime.fromtimestamp(report['updated_at'],ZoneInfo('America/Phoenix')).date().isoformat()
    directory=root/'Daily'/day;directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    selected={r['symbol']:r for r in candidates}
    lines=['# Ponder scanner decisions', '',f'Date: {day} (Arizona)', '',
           'Scanner observations only. A candidate is not an order, fill, or recommendation to hold indefinitely.', '',
           f"Legacy symbols: {report['legacy_symbols']}; additional discovery symbols: {report['discovered_symbols']}; attempted: {report['symbols_attempted']}.",
           '', 'Existing live price, volume, entry-score and portfolio risk checks still apply. Below-$5 discovery remains research-only.',
           'Valuation and news evidence are not proven historical predictors or overrides of portfolio limits.', '']
    for row in report['decisions']:
        symbol=row['symbol']
        if not re.fullmatch(r'[A-Z]{1,5}',symbol):continue
        lines += [f"## {symbol} · {text(row['decision'])}",'',text(row['reason']),'']
        if symbol in selected:
            candidate=selected[symbol]
            lines += [f"Daily reference: ${candidate['price']}; score {candidate['final_score']}; entry score {candidate['entry_score']}; bar session {candidate['daily_bar_asof']}.",'']
        lines += [f'[Price history](https://finance.yahoo.com/quote/{symbol}/history/) · [Ponder candle review](https://dashboard.ponderinvestai.com/command/review?symbol={symbol})','']
        try:
            p=Path('/srv/ponder-valuation/symbols')/(symbol+'.json')
            if p.is_symlink() or p.stat().st_size>100000:continue
            valuation=json.loads(p.read_text())
            lines += [f"Valuation status: {text(valuation.get('valuation_label','unknown'))}. Observed at {valuation.get('observed_at','unknown')}. Not a historical publication-time record.",'']
            for article in valuation.get('news',[])[:8]:
                url=article.get('url','');parsed=urlsplit(url)
                if parsed.scheme!='https' or parsed.username or parsed.password or any(c in url for c in '\r\n()<>'):continue
                lines += [f"- [{text(article['headline'])}]({url}) · {text(article.get('source',''))} · published {article.get('published_at','unknown')}"]
            lines += ['']
        except (OSError,ValueError,TypeError):continue
    target=directory/'Scanner decisions.md';temporary=target.with_suffix('.tmp')
    temporary.write_text('\n'.join(lines));temporary.chmod(0o600);temporary.replace(target)
    readme=root/'README.md'
    readme.write_text('# Ponder research vault\n\nOpen this folder as an Obsidian vault. Daily notes use Arizona dates and explain the latest scanner refresh, including skips and research gaps. Candidate observations do not establish that an order was placed.\n')
    readme.chmod(0o600)
    return target
