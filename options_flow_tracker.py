"""
options_flow_tracker.py
Research-only options flow ingestion layer.

Expected optional CSV:
    data/options_flow.csv

Flexible columns:
symbol
premium
sentiment
call_put_ratio
size
expiration
"""

import csv
import os

DEFAULT_FILE='data/options_flow.csv'


def get_options_flow_signal(symbol,path=DEFAULT_FILE):
    symbol=symbol.upper().strip()

    bullish=0
    bearish=0
    premium=0

    if os.path.exists(path):
        with open(path,'r',newline='') as f:
            for row in csv.DictReader(f):
                if (row.get('symbol') or '').upper()!=symbol:
                    continue

                s=(row.get('sentiment') or 'neutral').lower()

                try:
                    premium+=float(str(row.get('premium',0)).replace('$','').replace(',',''))
                except:
                    pass

                if 'bull' in s:
                    bullish+=1
                elif 'bear' in s:
                    bearish+=1

    signal='neutral'
    if bullish>bearish:
        signal='bullish'
    elif bearish>bullish:
        signal='bearish'

    confidence=min(5,abs(bullish-bearish))

    return {
      'symbol':symbol,
      'options_flow':signal,
      'bullish_flows':bullish,
      'bearish_flows':bearish,
      'premium':round(premium,2),
      'confidence':confidence,
      'research_only':True
    }
