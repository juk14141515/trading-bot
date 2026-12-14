"""Moderate live limits for the $500 account. Values are Decimal and deliberately hard-coded:
changing limits requires editing this file and restarting, never a web request."""
from decimal import Decimal as D

LIVE_HOST = 'https://api.alpaca.markets'
DATA_HOST = 'https://data.alpaca.markets'

LIMITS = {
    'max_position_pct': D('0.30'),      # one position <= 30% of equity
    'max_gross_pct': D('0.60'),         # all positions <= 60% of equity
    'max_positions': 3,
    'risk_per_trade_pct': D('0.015'),   # planned loss at stop <= 1.5% of equity ($7.50 on $500): lets stocks up to ~$125 fit whole-share sizing
    'daily_loss_halt_pct': D('0.03'),   # pause new entries at -3% on the day
    'drawdown_halt_pct': D('0.15'),     # review required at -15% from high water
    'stop_loss_pct': D('0.06'),
    'take_profit_pct': D('0.12'),
    'max_trades_per_day': 3,
    'min_order_dollars': D('25'),
    'min_final_score': 68,
    'min_entry_score': 70,
    'max_price_drift': D('0.005'),      # live price vs signal price
    'signal_max_age_s': 900,
    'trade_max_age_s': 60,
    'clock_max_age_s': 30,
    'no_entry_first_min': 10,
    'no_entry_last_min': 15,
    'cycle_seconds': 20,
    'max_read_failures': 5,
    'weekly_loss_halt_pct': D('0.06'),
    'health_yellow_below': 75,           # YELLOW: entries need +3 on both scores
    'health_red_below': 55,              # RED: automatic pause
    'yellow_bump': 3,
    'auto_resume_green_cycles': 30,      # ~10 minutes of continuous GREEN
    'auto_resume_max_age_h': 24,         # auto-pauses older than this need a human
    'spy_stress_block_pct': D('-1.5'),   # SPY down this much today: no new entries
    'spy_stress_pause_pct': D('-2.5'),   # SPY down this much: automatic pause
}
