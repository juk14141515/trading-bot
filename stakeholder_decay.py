"""
stakeholder_decay.py
Research-only signal decay helpers for stakeholder intelligence.

Purpose:
Older stakeholder signals should fade instead of staying bullish forever.
"""

from datetime import datetime


def days_old(date_text):
    if not date_text:
        return None
    try:
        d=datetime.fromisoformat(str(date_text).split('T')[0]).date()
        return (datetime.utcnow().date()-d).days
    except Exception:
        return None


def decay_multiplier(age_days, half_life_days=45, floor=0.15):
    if age_days is None:
        return 1.0
    try:
        age_days=max(0,float(age_days))
        half_life_days=max(1,float(half_life_days))
        value=0.5 ** (age_days / half_life_days)
        return round(max(floor,value),4)
    except Exception:
        return 1.0


def apply_decay(score, age_days=None, half_life_days=45):
    try:
        return round(float(score)*decay_multiplier(age_days,half_life_days),2)
    except Exception:
        return 0
