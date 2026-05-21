from stakeholder_decay import apply_decay


def build_conviction(stakeholder_score=0,setup_score=0,adaptive_bonus=0,signal_age_days=None):
    stakeholder=apply_decay(stakeholder_score,signal_age_days)

    score=(setup_score*0.60)+(stakeholder*0.25)+(adaptive_bonus*0.15)

    verdict='WATCH'

    if score>=82:
        verdict='HIGH CONVICTION'
    elif score>=72:
        verdict='STRONG'
    elif score>=62:
        verdict='MODERATE'

    return {
      'conviction_score':round(score,2),
      'stakeholder_component':stakeholder,
      'setup_component':setup_score,
      'adaptive_component':adaptive_bonus,
      'verdict':verdict,
      'research_only':True
    }
