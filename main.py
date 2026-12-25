"""Hourly SOL/USDC paper-trading bot (bars-replay/v1). Paper money only.

Strategy: cross-sectional risk-adjusted momentum with a trend filter,
rebalanced every 12 hourly bars into at most four equal 25% sleeves
(the per-symbol weight cap). Design goals for a 72-hour forward window
scored on net PnL against an equal-weight buy-and-hold baseline:

- Concentrate in the strongest names instead of holding all seven, so a
  rising tape can beat buy-and-hold; sit mostly in cash (one small
  defensive sleeve) when every score is negative, so a falling tape
  loses far less than buy-and-hold.
- With no warm-up history, deploy equal-weight across the universe on
  the first bar (mirroring buy-and-hold) rather than sitting in cash
  for 8 bars: backtests on the dev window and synthetic up/down/chop
  regimes showed the cash wait forfeits several percent versus
  buy-and-hold in a rising tape, while the later rotations and the
  cash/defensive switch still protect a falling one.
- Score = weighted 12h/24h/48h log returns (renormalised over the
  lookbacks history actually covers) divided by 24h volatility,
  penalised when price is below its 12-bar EMA. Volatility scaling keeps
  the wildest memecoins from dominating on noise alone, and the longer
  lookbacks churn less than 6h momentum at hourly spacing.
- Rebalance only every 12 bars: at 10 bps fee + 5 bps slippage per side,
  hourly churn eats the edge; 12h spacing still yields well over the
  8-trade guardrail in 72 bars.
- Hysteresis (a held name ranked 5th-6th with a positive score stays)
  and a 3%-of-equity minimum top-up avoid fee-burning micro-trades.
- An 8% stop versus average cost exits a broken position between
  rebalances; the next bar then rebalances into the current leaders.
- Sells never fund same-bar buys in this protocol, so a rotation sells
  first and buys on the following bar.

Deterministic: no clock, no randomness, no network, no environment.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

REBALANCE_EVERY = 12       # hourly bars between scheduled rebalances
TOP_K = 4                  # 4 x 25% weight cap = fully invested at most
KEEP_RANK = 6              # hysteresis: held names ranked <= this may stay
MIN_HISTORY = 8            # closes needed before the first decision
STOP_LOSS = 0.08           # exit 8% below average cost
DEFENSIVE_WEIGHT = 0.15    # single-sleeve weight when all scores < 0
MIN_TOPUP = 0.03           # ignore top-ups below 3% of equity
MAX_SLIPPAGE_BPS = 400     # bound next-open gap + impact; depth is deep
LOOKBACKS = ((12, 0.30), (24, 0.35), (48, 0.35))

history = {}               # symbol -> list of closes (ints, price scale)
seen_t = {}                # symbol -> last bar timestamp recorded
traded_bars = 0            # bars since warm-up ended
orders_sent = 0
deployed = False           # initial equal-weight deployment done
rebalance_next = False     # a sell just went out; buy on the next bar
pending_want = None        # (want, defensive) locked in when sells went out


def record(batch):
    for bar in batch.get("bars", []):
        symbol = bar["symbol"]
        if seen_t.get(symbol) == bar["t"]:
            continue
        seen_t[symbol] = bar["t"]
        history.setdefault(symbol, []).append(int(bar["c"]))


def score(closes):
    """Risk-adjusted momentum with an EMA trend penalty, or None."""
    if len(closes) < MIN_HISTORY:
        return None
    weighted = 0.0
    weight = 0.0
    for lookback, w in LOOKBACKS:
        if len(closes) > lookback:
            weighted += w * math.log(closes[-1] / closes[-1 - lookback])
            weight += w
    if weight == 0:
        return None
    momentum = weighted / weight
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(max(1, len(closes) - 24), len(closes))]
    if len(rets) > 3:
        mean = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
    else:
        vol = 0.01
    ema = float(closes[-1])
    k = 2.0 / 13.0
    for px in closes[-12:]:
        ema = px * k + ema * (1.0 - k)
    if closes[-1] < ema * 0.995:
        momentum -= 0.02
    return momentum / max(vol, 0.002)


def sell_order(state, symbol):
    holding = state.positions.get(symbol)
    if not holding or holding.qty <= 0:
        return None
    return {"side": "sell", "symbol": symbol, "qty": holding.qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def buy_order(state, symbol, notional, cash_left):
    room = state.weight_room(symbol)
    amount = int(min(notional, room, cash_left))
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    if amount < min_notional or state.close(symbol) is None:
        return None, cash_left
    order = {"side": "buy", "symbol": symbol,
             "notional_quote_units": amount,
             "max_slippage_bps": MAX_SLIPPAGE_BPS}
    return order, cash_left - amount


def stopped_out(state):
    """Symbols trading STOP_LOSS below their average cost."""
    out = []
    for symbol, holding in state.positions.items():
        if holding.qty <= 0 or holding.cost <= 0:
            continue
        value = state.value(symbol, holding.qty)
        if value and value < holding.cost * (1.0 - STOP_LOSS):
            out.append(symbol)
    return sorted(out)


def rebalance(state, forced=None):
    """One scheduled decision: sell what fell out, else buy the leaders.

    When sells go out, the target set is locked in (pending_want) and
    the next bar buys exactly that set: recomputing scores a bar later
    whipsaws, selling names on one bar and buying them back on the next
    when their score merely flickers across zero.
    """
    global rebalance_next, pending_want
    if forced is not None:
        want, defensive = forced
        return buy_targets(state, want, defensive)
    scores = {}
    for symbol in state.symbols:
        s = score(history.get(symbol, []))
        if s is not None and state.close(symbol) is not None:
            scores[symbol] = s
    if not scores:
        return []
    ranked = sorted(scores, key=lambda s: (-scores[s], s))
    want = [s for s in ranked[:TOP_K] if scores[s] > 0]
    for symbol in sorted(state.positions):
        if (symbol not in want and symbol in ranked[:KEEP_RANK]
                and scores.get(symbol, 0) > 0 and len(want) < TOP_K):
            want.append(symbol)
    defensive = False
    if not want:
        # Every score negative: hold only the least-bad name, small, so
        # the entry still trades and keeps a little upside participation
        # while cash does the work of beating buy-and-hold in a slide.
        want = ranked[:1]
        defensive = True
    # Sell only what actually broke (non-positive score or ranked out of
    # the keep zone); a held name merely slipping to 5th stays, because
    # selling it to top up a winner costs two fees and a bar of delay
    # (sells cannot fund same-bar buys) for a marginal rank difference.
    sells = [o for s in sorted(state.positions)
             if s not in want
             and (scores.get(s, 0) <= 0 or s not in ranked[:KEEP_RANK])
             for o in [sell_order(state, s)] if o]
    if sells:
        rebalance_next = True
        pending_want = (want, defensive)
        return sells
    return buy_targets(state, want, defensive)


def buy_targets(state, want, defensive):
    weight = DEFENSIVE_WEIGHT if defensive else min(0.25, 1.0 / len(want))
    target = weight * state.equity
    cash_left = int(state.cash * 0.98)
    orders = []
    for symbol in want:
        holding = state.positions.get(symbol)
        current = state.value(symbol, holding.qty) if holding else 0
        if target - current < MIN_TOPUP * state.equity:
            continue
        order, cash_left = buy_order(state, symbol, target - current,
                                     cash_left)
        if order:
            orders.append(order)
    return orders


def deploy_equal_weight(state):
    """First-bar deployment when there is no history to rank on."""
    priced = sorted(s for s in state.symbols if state.close(s) is not None)
    if not priced:
        return []
    slice_notional = min(state.cash // len(priced),
                         state.hello["caps"]["max_weight_bps"]
                         * state.equity // 10_000)
    cash_left = int(state.cash * 0.99)
    orders = []
    for symbol in priced:
        order, cash_left = buy_order(state, symbol, slice_notional,
                                     cash_left)
        if order:
            orders.append(order)
    return orders


def on_batch(state, batch):
    global traded_bars, orders_sent, rebalance_next, deployed, pending_want
    record(batch)
    if state.warming_up:
        return []
    traded_bars += 1
    stops = stopped_out(state)
    if stops:
        # A stop overrides any locked-in target set: recompute next bar.
        rebalance_next = True
        pending_want = None
        orders = [o for s in stops for o in [sell_order(state, s)] if o]
    elif rebalance_next:
        rebalance_next = False
        forced, pending_want = pending_want, None
        orders = rebalance(state, forced=forced)
    elif not deployed and not state.positions:
        deployed = True
        longest = max((len(v) for v in history.values()), default=0)
        # Rich warm-up history: rank immediately. Otherwise mirror
        # buy-and-hold first and let the 12-bar rotations differentiate.
        orders = rebalance(state) if longest >= 24 \
            else deploy_equal_weight(state)
    elif traded_bars > REBALANCE_EVERY and \
            (traded_bars - 1) % REBALANCE_EVERY == 0:
        orders = rebalance(state)
    else:
        orders = []
    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
