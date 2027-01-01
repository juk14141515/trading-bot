"""Existing credential-isolated news publisher, with local pure term helpers."""
import sys,os,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_news_refresh import refresh_multiple
if __name__=='__main__':
    value=refresh_multiple(Path('/srv/ponder-research-news/latest.json'),os.environ.get('FINNHUB_API_KEY'))
    print(json.dumps({'status':value['status'],'accepted_headlines':len(value['news']),'news_schema':value['news_schema']}))
