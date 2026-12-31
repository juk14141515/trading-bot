"""Predeclared research variants. No fitted thresholds or live execution routes."""
FAMILIES={
 'etf_setups': [('trend','trend'),('pullback','pullback'),('breakout','breakout'),('relative_strength','relative_strength')],
 'earnings_reaction_setups':[('reported_trend','trend'),('reported_gap','gap_follow'),('reported_pullback','pullback'),('reported_breakout','breakout')],
 'gap_setups':[('follow_through','gap_follow'),('reclaim','gap_reclaim'),('fade_recovery','gap_recovery'),('volume_confirmation','gap_volume')],
 'daytrade_setups':[('opening_range','opening_range'),('vwap_reclaim','vwap_reclaim'),('minute_breakout','minute_breakout'),('momentum_volume','minute_momentum')],
 'smallcap_setups':[('trend','trend'),('pullback','pullback'),('breakout','breakout'),('volume_expansion','volume_expansion')],
 'largecap_pullback_setups':[('ma20_reclaim','ma20_reclaim'),('trend_pullback','pullback'),('relative_strength','relative_strength'),('volume_recovery','volume_recovery')],
 'ipo_setups':[('early_trend','early_trend'),('base_breakout','breakout'),('pullback','pullback'),('volume_expansion','volume_expansion')],
 'shadow_setups':[('sampled_control','sampled_control'),('broad_trend','trend'),('broad_pullback','pullback'),('broad_breakout','breakout')],
 'near_miss_signals':[('observed_score_skip','skip_score'),('observed_price_skip','skip_price'),('observed_liquidity_skip','skip_volume'),('observed_drift_skip','skip_drift')],
}
COMMON_FIELDS=['symbol','family','variant','definition_id','registered_at','observed_at','reference_session','source_price_observed_at',
 'features','instrument','company','news','market_regime','scanner_observation','trading_observation','price_band','planned_entry',
 'cost_assumptions','horizons','data_gaps','source_hashes','execution_enabled']
ROLE_FIELDS={
 'data_steward':['coverage','data_gaps','source_hashes'], 'market_analyst':['features','market_regime','coverage'],
 'setup_scout':['family','variant','features','news'], 'edge_researcher':['definition_id','matured_outcomes','cost_assumptions'],
 'optimizer':['baseline_comparison','cost_assumptions','horizons'], 'validator':['registered_at','observed_at','source_hashes','data_gaps'],
 'trader_intelligence':['news','company','instrument'], 'bot_observer':['trading_observation','scanner_observation'],
 'financial_planning':['price_band','company','coverage'], 'portfolio_risk':['instrument','company','trading_observation'],
 'execution_quality':['planned_entry','cost_assumptions','data_gaps'], 'catalyst_analyst':['news','company','source_hashes'],
 'security_analyst':['source_hashes','data_gaps'], 'qa_tester':['definition_id','registered_at','data_gaps'],
 'engineering':['coverage','data_gaps'], 'research_lead':['coverage','baseline_comparison','matured_outcomes']}

def definitions():
    specs=[]
    for family,variants in FAMILIES.items():
        for name,predicate in variants:
            specs.append({'schema':1,'family':family,'variant':name,'predicate':predicate,
              'mode':'intraday' if family=='daytrade_setups' else 'daily',
              'minimum_bars':30 if family=='daytrade_setups' else 6 if name=='early_trend' else 51,
              'stop_pct':.02 if family=='daytrade_setups' else .06,'target_pct':.04 if family=='daytrade_setups' else .12,
              'horizons':[30,60] if family=='daytrade_setups' else [1,5,21,63],
              'horizon_unit':'regular_session_minutes' if family=='daytrade_setups' else 'exchange_sessions',
              'round_trip_costs_pct':[.10,.25,.50],
              'entry_model':'next_complete_minute_open' if family=='daytrade_setups' else 'next_regular_session_open_after_observation',
              'requires':(['verified_etf_flag'] if family=='etf_setups' else ['reported_earnings_actuals'] if family=='earnings_reaction_setups'
                          else ['verified_market_cap_usd'] if family in ('smallcap_setups','largecap_pullback_setups')
                          else ['vendor_ipo_date'] if family=='ipo_setups' else ['actual_scanner_skip'] if family=='near_miss_signals' else []),
              'market_cap_bands_usd':{'smallcap':[300000000,2000000000],'largecap_minimum':10000000000},
              'maximum_ipo_age_days':365,'reported_earnings_max_age_days':3,
              'daily_publication_buffer_seconds':7200,'minute_publication_buffer_seconds':60,
              'execution_enabled':False,'automatic_promotion':False})
    return specs
