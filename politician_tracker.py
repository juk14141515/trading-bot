from datetime import datetime,timedelta
import csv,os

DEFAULT='data/politician_trades.csv'

def get_politician_signal(symbol,lookback_days=120,path=DEFAULT):
    symbol=symbol.upper()
    cutoff=datetime.utcnow().date()-timedelta(days=lookback_days)
    count=0
    names=[]

    if os.path.exists(path):
        with open(path) as f:
            for row in csv.DictReader(f):
                s=(row.get('symbol') or row.get('ticker') or '').upper()
                if s!=symbol:
                    continue
                try:
                    d=datetime.fromisoformat((row.get('date') or row.get('filing_date')).split('T')[0]).date()
                    if d<cutoff:
                        continue
                except:
                    pass
                count+=1
                names.append(row.get('name','unknown'))

    return {
      'symbol':symbol,
      'politician_count':count,
      'politician_names':names[:5],
      'confidence':min(5,count),
      'research_only':True
    }
