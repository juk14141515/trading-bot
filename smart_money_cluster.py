from collections import Counter

def build_cluster(insider=None,institutional=None,politician=None,options=None):
    insider=insider or {}
    institutional=institutional or {}
    politician=politician or {}
    options=options or {}

    bullish=[]

    if insider.get('insider_buy'):
        bullish.append('insider')

    if institutional.get('institutional_change_pct',0)>3:
        bullish.append('institutional')

    if politician.get('politician_count',0)>=2:
        bullish.append('politician')

    if options.get('options_flow')=='bullish':
        bullish.append('options')

    conviction='LOW'
    if len(bullish)>=4:
        conviction='EXTREME'
    elif len(bullish)>=3:
        conviction='HIGH'
    elif len(bullish)>=2:
        conviction='MODERATE'

    return {'agreement_count':len(bullish),'bullish_sources':bullish,'cluster_conviction':conviction,'research_only':True}
