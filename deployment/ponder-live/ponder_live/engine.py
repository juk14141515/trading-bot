import json, logging, os, time, uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, ROUND_DOWN
from zoneinfo import ZoneInfo

from .broker import BrokerError, UncertainOrder
from .config import LIMITS
from .control import RUNNING, REVIEW, PAUSED
from .signals import load_candidates
from .tuning import apply_overrides
from .sizing import plan_entry, NoSize, ramp_scale
from .util import age_seconds, parse_ts, atomic_write_json
from . import health as H

log = logging.getLogger('ponder_live')
STOP_TYPES = ('stop', 'stop_limit', 'trailing_stop')
NY = ZoneInfo('America/New_York')


class Engine:
    def __init__(self, broker, control, intents, risk, signal_path, limits=LIMITS, now_fn=None, evidence=None, notifier=None, fills=None):
        self.b, self.c, self.i, self.r = broker, control, intents, risk
        self.fills = fills
        self.ev = evidence
        self.notifier = notifier
        self.health = None
        self.green_streak = 0
        self.last_cycle_ok = time.time()
        self.data_dir = os.path.dirname(os.path.abspath(control.path))
        if notifier:
            def _changed(state, reason, actor):
                self.notifier.send(f'Ponder Live: {state}', f'{reason} (by {actor})', urgent=(state == REVIEW))
            control.on_change = _changed
        self.signal_path, self.L = signal_path, limits
        self.base_L = limits
        self.now = now_fn or (lambda: datetime.now(timezone.utc))
        self.read_failures = 0
        self.cooldown = {}
        self.last = {}

    # ---------- snapshot & checks
    def snapshot(self):
        acct, clock = self.b.account(), self.b.clock()
        pos, orders = self.b.positions(), self.b.open_orders()
        orders = self.linked_exits(pos, orders)
        sig = '|'.join(sorted(f"{p['symbol']}:{p['qty']}" for p in pos)) + '#' + str(len(orders))
        flows0 = D(str(self.r.s.get('flows', '0')))
        risk = self.r.update(acct['equity'], acct['cash'], sig, self.now().astimezone(NY).date().isoformat())
        dflow = D(str(self.r.s.get('flows', '0'))) - flows0
        if dflow and self.notifier:
            self.notifier.send('Ponder Live: cash change detected', f"{'Deposit' if dflow > 0 else 'Withdrawal'} of ${abs(dflow):.2f} detected. Sizing now uses equity ${acct['equity']}; loss limits adjusted so this is not counted as profit or loss.")
        return {'account': acct, 'clock': clock, 'positions': pos, 'orders': orders, 'risk': risk}

    def linked_exits(self, positions, orders):
        """Recover held bracket legs through their durable, fully filled parent.

        Held legs can be absent from open-orders responses. Never infer ownership
        from symbol alone, and never count canceled/expired historical stops.
        """
        reader = getattr(self.b, 'order_by_id', None)
        if not callable(reader):
            return orders
        result = {o['id']: dict(o) for o in orders}
        active = {'new', 'accepted', 'partially_filled', 'held'}
        for position in positions:
            symbol = position['symbol']
            parent_id = self.i.latest_entry(symbol)
            if not parent_id:
                continue
            parent = reader(parent_id)
            if (parent.get('id') != parent_id or parent.get('symbol') != symbol
                    or parent.get('side') != 'buy' or parent.get('order_class') != 'bracket'
                    or parent.get('status') != 'filled'):
                continue
            if D(str(parent.get('qty', 0))) != D(str(parent.get('filled_qty', 0))):
                raise ValueError('inconsistent filled bracket parent')
            legs = parent.get('legs') or []
            if not isinstance(legs, list) or len(legs) > 2:
                raise ValueError('invalid bracket exits')
            for leg in legs:
                if (leg.get('symbol') != symbol or leg.get('side') != 'sell'
                        or leg.get('type') not in ('limit', 'stop', 'stop_limit')
                        or leg.get('status') not in active):
                    continue
                if leg.get('type') in ('stop', 'stop_limit'):
                    price = D(str(leg.get('stop_price', 0)))
                    if not price.is_finite() or price <= 0:
                        raise ValueError('invalid bracket stop price')
                identity = leg.get('id')
                if not identity or identity == parent_id:
                    raise ValueError('invalid bracket child identity')
                linked = dict(leg, parent_order_id=parent_id)
                if identity in result:
                    # The separately fetched open-order state wins over parent
                    # detail, but the verified relationship survives missing IDs.
                    linked.update(result[identity])
                    linked['parent_order_id'] = parent_id
                result[identity] = linked
        return list(result.values())

    def _owned(self, o, known):
        return (str(o.get('client_order_id', '')).startswith('pl-') or o.get('parent_order_id') in known
                or o.get('id') in known)

    def coverage(self, symbol, orders):
        return sum(max(D('0'), D(str(o['qty'])) - D(str(o.get('filled_qty', 0)))) for o in orders
                   if o['symbol'] == symbol and o['side'] == 'sell' and o.get('type') in STOP_TYPES
                   and o.get('status') not in ('canceled', 'expired', 'rejected', 'filled', 'done_for_day', 'pending_cancel', 'replaced'))

    def checks(self, snap):
        a, now, L = snap['account'], self.now(), self.L
        known = self.i.known_broker_ids()
        out = []
        def add(name, ok, detail, blocking=True):
            out.append({'name': name, 'ok': bool(ok), 'detail': detail, 'blocking': blocking})
        add('Account active and unrestricted',
            a.get('status') == 'ACTIVE' and a.get('trading_blocked') is False and a.get('account_blocked') is False,
            f"status={a.get('status')}")
        add('USD account', a.get('currency') == 'USD', str(a.get('currency')))
        add('Equity positive', D(str(a['equity'])) > 0, f"equity ${D(str(a['equity'])):.2f}")
        try:
            fresh = abs(age_seconds(snap['clock']['timestamp'], now)) <= L['clock_max_age_s']
        except Exception:
            fresh = False
        add('Broker clock fresh', fresh, 'ok' if fresh else 'stale or unreadable')
        k = snap['risk']
        add('Daily loss limit', k['day_loss_pct'] < L['daily_loss_halt_pct'],
            f"{k['day_loss_pct']*100:.2f}% of {L['daily_loss_halt_pct']*100:.0f}% limit")
        add('Weekly loss limit', k['week_loss_pct'] < L['weekly_loss_halt_pct'],
            f"{k['week_loss_pct']*100:.2f}% of {L['weekly_loss_halt_pct']*100:.0f}% limit")
        add('Drawdown limit', k['drawdown_pct'] < L['drawdown_halt_pct'],
            f"{k['drawdown_pct']*100:.2f}% of {L['drawdown_halt_pct']*100:.0f}% limit")
        un = self.i.unresolved()
        add('No uncertain orders', not un, 'none' if not un else f'{len(un)} unresolved')
        foreign = [o for o in snap['orders'] if not self._owned(o, known)]
        add('All open orders recognised', not foreign,
            'none foreign' if not foreign else 'foreign: ' + ','.join(sorted({o['symbol'] for o in foreign})))
        bad = []
        for p in snap['positions']:
            q = D(str(p['qty']))
            if q <= 0 or q != q.to_integral_value():
                bad.append(p['symbol'] + ' (short/fractional)')
            elif self.coverage(p['symbol'], snap['orders']) != q:
                bad.append(p['symbol'] + ' (stop coverage)')
        add('Every position has exact stop protection', not bad, 'ok' if not bad else ', '.join(bad))
        add('Strategy feed readable', self._feed_ok(), 'fresh' if self._feed_ok() else 'stale or missing (entries wait)', blocking=False)
        return out

    def _feed_ok(self):
        try:
            load_candidates(self.signal_path, self.L)
            return True
        except Exception:
            return False

    def all_ok(self, checks):
        return all(c['ok'] for c in checks if c['blocking'])

    # ---------- reconcile + protect
    def resolve_intents(self, snap, final=False):
        syms = {p['symbol'] for p in snap['positions']} | {o['symbol'] for o in snap['orders']}
        for cid, sym, status in self.i.unresolved():
            try:
                o = self.b.order_by_client_id(cid)
                self.i.update(cid, 'SUBMITTED', o.get('id'), 'found at broker')
            except BrokerError as e:
                if final and str(e) == 'not found' and sym not in syms:
                    self.i.update(cid, 'NOT_PLACED', None, 'absent at broker, operator cleared')
        for cid, sym, bid in self.i.active():
            try:
                o = self.b.order_by_client_id(cid)
            except BrokerError:
                continue
            st = o.get('status')
            if st == 'filled':
                self.i.update(cid, 'FILLED', o.get('id'))
            elif st in ('canceled', 'expired', 'rejected', 'done_for_day'):
                self.i.update(cid, 'REJECTED' if D(str(o.get('filled_qty', 0))) == 0 else 'PARTIAL', o.get('id'), st)

    def protect(self, snap):
        """Runs in EVERY state (even paused): never leaves a position without a stop."""
        placed = []
        known = self.i.known_broker_ids()
        for p in snap['positions']:
            sym, q = p['symbol'], D(str(p['qty']))
            if q <= 0 or q != q.to_integral_value():
                self.c.require_review(f'{sym}: short or fractional position needs manual handling')
                continue
            cov = self.coverage(sym, snap['orders'])
            others = [o for o in snap['orders'] if o['symbol'] == sym and o['side'] == 'sell'
                      and o.get('type') not in STOP_TYPES
                      and not (o.get('type') == 'limit' and (o.get('parent_order_id') in known or o.get('order_class') in ('bracket', 'oco')
                                                              or str(o.get('client_order_id', '')).startswith('pl-')))]
            if cov > q or others:
                self.c.require_review(f'{sym}: conflicting exit orders')
                continue
            if cov < q:
                missing_qty = q - cov
                if missing_qty != missing_qty.to_integral_value():
                    self.c.require_review(f'{sym}: fractional stop shortfall needs manual handling')
                    continue
                available = p.get('qty_available')
                if available is not None and D(str(available)) < missing_qty:
                    reason = f'{sym}: shares reserved by existing exits; reconcile linked stop before another sell'
                    if self.c.read().get('reason') != reason:
                        self.c.require_review(reason)
                    continue
                missing = int(missing_qty)
                entry, cur = D(str(p['avg_entry_price'])), D(str(p.get('current_price', p['avg_entry_price'])))
                stop = min(entry * (1 - self.L['stop_loss_pct']), cur * D('0.99')).quantize(D('0.01'), ROUND_DOWN)
                cid = f'pl-stop-{sym}-{uuid.uuid4().hex[:10]}'
                self.i.create(cid, sym, missing, 'sell')
                try:
                    o = self.b.submit_order({'symbol': sym, 'qty': str(missing), 'side': 'sell', 'type': 'stop',
                                             'stop_price': str(stop), 'time_in_force': 'gtc', 'client_order_id': cid})
                    self.i.update(cid, 'SUBMITTED', o.get('id'), 'protective stop')
                    placed.append(sym)
                    self.c.require_review(f'{sym}: position had missing stop; protective stop placed') \
                        if self.c.state == RUNNING else None
                except UncertainOrder:
                    self.i.update(cid, 'UNCERTAIN', None, 'protective stop uncertain')
                    self.c.require_review(f'{sym}: protective stop uncertain')
                except BrokerError as e:
                    self.i.update(cid, 'REJECTED', None, str(e))
                    self.c.require_review(f'{sym}: protective stop failed: {e}')
        return placed

    # ---------- entries
    def _entry_window(self, clock):
        now = self.now()
        if clock.get('is_open') is not True:
            return 'market closed'
        t = now.astimezone(NY)
        if t.hour * 60 + t.minute < 9 * 60 + 30 + self.L['no_entry_first_min']:
            return 'waiting out the opening minutes'
        if (parse_ts(clock['next_close']) - now).total_seconds() < self.L['no_entry_last_min'] * 60:
            return 'too close to the close'
        return None

    def maybe_enter(self, snap, checks):
        L = self.L
        if self.c.state != RUNNING:
            return 'not running'
        if not self.all_ok(checks):
            return 'checks failing'
        why = self._entry_window(snap['clock'])
        if why:
            return why
        if self.i.count_today() >= L['max_trades_per_day']:
            return 'daily trade limit reached'
        if any(o['side'] == 'buy' for o in snap['orders']):
            return 'a buy order is still outstanding'
        lim = L
        h = self.health
        if h and h.get('spy_change') is not None and D(str(h['spy_change'])) <= L['spy_stress_block_pct']:
            return f"market stress: SPY {h['spy_change']:+.2f}% today, no new entries"
        if h and h['level'] == H.YELLOW:
            lim = dict(L, min_final_score=L['min_final_score'] + L['yellow_bump'], min_entry_score=L['min_entry_score'] + L['yellow_bump'])
        if self.ev is not None:
            rules = self.ev.rules()
            if rules['block']:
                self.ev.log({'event': 'entries_blocked', 'why': rules['block']})
                return 'research gate: ' + rules['block']
            lim = dict(lim, min_final_score=lim['min_final_score'] + rules['bump'], min_entry_score=lim['min_entry_score'] + rules['bump'])
        try:
            cands = load_candidates(self.signal_path, lim)
        except Exception as e:
            return f'no usable signal: {e}'
        if self.ev is not None:
            ranked = []
            for cnd in cands:
                a = self.ev.assess(cnd['symbol'])
                self.ev.log({'event': 'assessed', 'symbol': cnd['symbol'], 'score': cnd['score'], 'rank_adj': a['rank_adj'],
                             'veto': a['veto'], 'notes': a['notes'], 'regime': rules['regime'].get('label'), 'min_scores': [lim['min_final_score'], lim['min_entry_score']]})
                if not a['veto']:
                    ranked.append((cnd['score'] + a['rank_adj'], cnd))
            cands = [c for _, c in sorted(ranked, key=lambda t: -t[0])]
        held = {p['symbol'] for p in snap['positions']}
        gross = sum(abs(D(str(p['market_value']))) for p in snap['positions'])
        a, now = snap['account'], self.now()
        for cnd in cands:
            sym = cnd['symbol']
            if sym in held or self.cooldown.get(sym, now) > now:
                continue
            try:
                asset = self.b.asset(sym)
                if not (asset.get('tradable') and asset.get('status') == 'active'):
                    continue
                tr = self.b.latest_trade(sym)
                if abs(age_seconds(tr['t'], now)) > L['trade_max_age_s']:
                    continue
                scale, why = ramp_scale(self.fills.trades(), a['equity']) if self.fills else (D(1), 'ramp off (no fills ledger)')
                self.ramp = {'scale': str(scale), 'why': why}
                L2 = dict(L, risk_per_trade_pct=L['risk_per_trade_pct'] * scale, max_position_pct=L['max_position_pct'] * scale)
                plan = plan_entry(sym, cnd['price'], tr['p'], a['equity'], a['cash'], a.get('buying_power', a['cash']),
                                  gross, len(held), L2)
            except (BrokerError, NoSize, KeyError, ValueError) as e:
                log.info('skip %s: %s', sym, e)
                continue
            plan['score'], plan['entry_score'] = cnd.get('score'), cnd.get('entry_score')
            return self._submit(plan)
        return 'no candidate passed all gates'

    def _submit(self, plan):
        cid = f"pl-{plan['symbol']}-{uuid.uuid4().hex[:10]}"
        self.i.create(cid, plan['symbol'], plan['qty'])        # durable BEFORE the order leaves
        if self.fills:
            try:
                self.fills.record_plan(cid, plan['symbol'], plan['price'], plan['stop'], plan['take'], plan['qty'], plan.get('score'), plan.get('entry_score'))
            except Exception:
                log.exception('plan record failed')           # logging must never block or change trading
        if self.c.state != RUNNING:                             # last-moment pause check
            self.i.update(cid, 'NOT_PLACED', None, 'paused before submit')
            return 'paused before submit'
        payload = {'symbol': plan['symbol'], 'qty': str(plan['qty']), 'side': 'buy', 'type': 'market',
                   'time_in_force': 'gtc', 'order_class': 'bracket', 'client_order_id': cid,
                   'take_profit': {'limit_price': str(plan['take'])}, 'stop_loss': {'stop_price': str(plan['stop'])}}
        try:
            o = self.b.submit_order(payload)
            self.i.update(cid, 'SUBMITTED', o.get('id'), 'entry submitted')
            msg = f"submitted {plan['qty']} {plan['symbol']} @~${plan['price']} stop ${plan['stop']} target ${plan['take']} (max planned loss ${plan['planned_loss']:.2f})"
            if self.notifier:
                self.notifier.send('Ponder Live: entry', msg)
            return msg
        except UncertainOrder:
            self.i.update(cid, 'UNCERTAIN', None, 'outcome unknown')
            self.c.require_review(f"{plan['symbol']}: order outcome uncertain")
            return 'uncertain order; review required'
        except BrokerError as e:
            self.i.update(cid, 'REJECTED', None, str(e))
            self.cooldown[plan['symbol']] = self.now() + timedelta(minutes=30)
            return f'broker rejected: {e}'

    # ---------- main cycle
    def cycle(self):
        try:
            self.L = apply_overrides(self.base_L, os.path.join(self.data_dir, 'score_floor.json'))
        except Exception:
            self.L = self.base_L
        try:
            snap = self.snapshot()
            self.read_failures = 0
        except Exception as e:
            self.read_failures += 1
            self.last = {'error': f'broker read failed ({self.read_failures})'}
            if self.read_failures >= self.L['max_read_failures'] and self.c.state == RUNNING:
                self.c.pause('repeated broker read failures')
            return self.last
        try:
            self.resolve_intents(snap)
            snap = self.snapshot() if self.protect(snap) else snap
            k = snap['risk']
            if self.c.state == RUNNING:
                if k['drawdown_pct'] >= self.L['drawdown_halt_pct']:
                    self.c.require_review('drawdown limit reached')
                elif k['day_loss_pct'] >= self.L['daily_loss_halt_pct']:
                    self.c.pause('daily loss limit reached')
                elif k['week_loss_pct'] >= self.L['weekly_loss_halt_pct']:
                    self.c.pause('weekly loss limit reached')
            checks = self.checks(snap)
            if self.c.state == RUNNING and any(not c['ok'] for c in checks if c['blocking']):
                bad = [c['name'] for c in checks if c['blocking'] and not c['ok']]
                if any(n in ('No uncertain orders', 'All open orders recognised',
                             'Every position has exact stop protection') for n in bad):
                    self.c.require_review('failed: ' + ', '.join(bad))
                elif any(n in ('Daily loss limit', 'Weekly loss limit', 'Drawdown limit') for n in bad):
                    self.c.pause('failed: ' + ', '.join(bad))          # loss halts never self-resume
                else:
                    self.c.pause('failed: ' + ', '.join(bad), auto=True)
            self._health_step(snap, checks)
            if self.fills:
                self.fills.sync(self.b)
            action = self.maybe_enter(snap, checks)
            self.last = {'at': self.now().isoformat(), 'action': action, 'checks': checks, 'snap': snap}
        except Exception as e:                                   # any bug => review, not trading
            log.exception('cycle failure')
            self.c.require_review(f'internal error: {type(e).__name__}')
            self.last = {'error': 'internal error'}
        return self.last

    # ---------- health, market stress, autonomy
    def _health_step(self, snap, checks):
        try:
            spy = self.b.snapshot('SPY')
        except Exception:
            spy = None
        since = (self.now() - timedelta(hours=2)).isoformat()
        prot = next((c['ok'] for c in checks if c['name'].startswith('Every position')), True)
        feed = next((c['ok'] for c in checks if c['name'] == 'Strategy feed readable'), True)
        rs = self.ev.regime()['score'] if self.ev else 55.0
        h = H.compute(snap, spy, rs, feed, self.i.recent_rejects(since), self.L,
                      cycle_age_s=time.time() - self.last_cycle_ok, positions_ok=prot)
        prev = self.health['level'] if self.health else None
        self.health = h
        self.last_cycle_ok = time.time()
        try:
            atomic_write_json(os.path.join(self.data_dir, 'health.json'),
                              dict(h, at=time.time(), state=self.c.state, positions=len(snap['positions']),
                                   protected=prot, equity=str(snap['account']['equity'])))
        except OSError:
            pass
        if prev and prev != h['level'] and self.notifier:
            self.notifier.send(f"Ponder Live health {h['level']}", f"score {h['score']}; hard: {', '.join(h['hard']) or 'none'}", urgent=h['level'] == H.RED)
        st = self.c.state
        if st == RUNNING and h['level'] == H.RED:
            why = ', '.join(h['hard']) or f"score {h['score']}"
            self.c.pause(f'health RED ({why}); protective stops stay active', auto=True)
            self.green_streak = 0
            return
        if h['level'] == H.GREEN and all(c['ok'] for c in checks if c['blocking']):
            self.green_streak += 1
        else:
            self.green_streak = 0
        if st == PAUSED and self.green_streak >= self.L['auto_resume_green_cycles']:
            if self.c.auto_resume(self.L['auto_resume_max_age_h']):
                self.green_streak = 0

    # ---------- operator actions
    def can_start(self):
        snap = self.snapshot()
        self.resolve_intents(snap)
        snap = self.snapshot()
        checks = self.checks(snap)
        return self.all_ok(checks), checks, snap

    def start(self, actor='operator'):
        ok, checks, _ = self.can_start()
        self.c.start(ok, actor)
        return checks

    def clear_review(self, actor='operator'):
        snap = self.snapshot()
        self.resolve_intents(snap, final=True)
        checks = self.checks(self.snapshot())
        self.c.clear_review(self.all_ok(checks), actor)
        return checks

    def close_all(self, actor='operator'):
        """Separate, confirmed action. Pauses first so nothing re-enters."""
        self.c.pause('close-all requested', actor)
        res = self.b.close_all_positions()
        return res
