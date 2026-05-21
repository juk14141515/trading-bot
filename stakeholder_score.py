def calculate_stakeholder_score(insider_buy=False, insider_sell=False, institutional_change_pct=0, politician_count=0, options_flow='neutral'):
    score=0

    if insider_buy:
        score+=12
    if insider_sell:
        score-=10

    score += max(-8,min(8,institutional_change_pct*2))

    score += min(6, politician_count*2)

    flow=str(options_flow).lower()
    if flow=='bullish':
        score+=5
    elif flow=='bearish':
        score-=5

    return max(-20,min(35,round(score,2)))


def combine_with_trade_score(base_score, stakeholder_score, stakeholder_weight=0.15):
    stakeholder_score_normalized=max(0,min(100,50+(stakeholder_score*2)))
    final=(base_score*(1-stakeholder_weight))+(stakeholder_score_normalized*stakeholder_weight)
    return round(final,2)
