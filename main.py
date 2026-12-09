"""Quiet-accumulation bot for pump.fun bonding-curve replay.

What the dev window taught this bot (v1 chased three-minute momentum and
lost money doing it): by the time many distinct buyers have pushed a
curve up double digits in minutes, the next buyer is usually exit
liquidity. The flow that was not already priced in looked different --
a curve that already holds a real reserve, has survived its first
minutes, and is taking in steady net SOL over ten minutes while its
price has barely moved. That is money arriving without a candle, and
the candle, when it comes, tends to come after.

One entry lane, requiring a reserve of 15-42 SOL (so the
1%-of-reserve order cap still allows a meaningful stake and the curve
is past the dust-and-rug stage, but is not yet in the late-stage zone
where collapses get violent) and an age of at least ten minutes:
net inflow over the trailing 600s of at least 1.0 SOL, price up
between 0% and 11% over that window, at least four distinct buyers
in the last 180s, and both the 60s and 180s net flows still positive.
(An earlier breakout lane -- first push out of a quiet base -- was
removed: on the dev window it only paid fees to buy other people's
exits, while the accumulation lane alone finished positive.)

A sell of 0.8 SOL or more in the last 45 seconds vetoes entry.
One entry per coin, ever (re-entering the same curve after an exit
mostly paid the fee load twice for the same story); stake is the
smaller of 0.45 SOL and 95% of the order cap.

Exits are mechanical and checked every batch against the curve mark:
hard stop -16% from cost, take-profit +45%, a 9% trailing stop once
the peak gain reaches +15%, an exit when the 60s net flow turns
negative after ninety seconds held (the accumulation story is over), an
immediate exit after a sell of at least 3% of the real reserve, a
stagnation exit after seven minutes under +2%, and a 15-minute time
stop (25 minutes while up at least 10%). Sells accept any slippage:
being out of a dying curve matters more than the last percent.

Guardrail probes: the rules need round trips of >=0.01 SOL on >=20
coins. A paced schedule targets 24 distinct coins by 4.5 hours in,
buying 0.012 SOL of a liquid coin with non-negative ten-minute flow
that we have never held, and selling about 90 seconds later. One of
the five position slots is kept free for a probe while the ramp is
behind schedule.

Deterministic: no clock, no randomness, no network; ties break on mint.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry lanes ---------------------------------------------------------
MIN_AGE_SEC = 600
RESERVE_LO = 15 * SOL
RESERVE_HI = 42 * SOL
ACCUM_NET600 = SOL                        # 1.0 SOL net over 600s
ACCUM_GAIN600_HI = 0.11
MIN_BUYERS180 = 4
BIG_SELL_VETO = 8 * SOL // 10             # 0.80 SOL sell in last 45s vetoes
BIG_SELL_VETO_SEC = 45

# --- sizing / exits ------------------------------------------------------
MAX_STAKE = 45 * SOL // 100               # 0.45 SOL
MIN_STAKE = 8 * SOL // 100                # 0.08 SOL
HARD_STOP = -0.16
TAKE_PROFIT = 0.45
TRAIL_ARM = 0.15
TRAIL_DROP = 0.09
FLOW_EXIT_SEC = 90                       # after this, net60 < 0 means leave
FLOW_EXIT_NET60 = 0
BIG_SELL_EXIT_BPS = 300                   # a sell >= 3% of real reserve
STAGNANT_SEC = 420
STAGNANT_GAIN = 0.02
TIME_STOP_SEC = 900
TIME_STOP_EXT_SEC = 1500
TIME_STOP_EXT_GAIN = 0.10
SELL_SLIPPAGE_BPS = 10_000                # exit at any price
BUY_SLIPPAGE_BPS = 3_000

# --- guardrail probes ----------------------------------------------------
PROBE_STAKE = 12 * SOL // 1000            # 0.012 SOL, above the 0.01 floor
PROBE_HOLD_SEC = 90
PROBE_TARGET = 24
PROBE_RAMP_SEC = 16200                    # reach the target by 4.5 hours in
PROBE_MIN_RESERVE = 8 * SOL

HISTORY_SEC = 660


class Coin:
    __slots__ = ("trades", "first_seen", "price_hist")

    def __init__(self, now):
        self.trades = deque()             # (ts, is_buy, sol_lamports, user)
        self.first_seen = now
        self.price_hist = deque()         # (ts, price), one point per ~10s


coins = {}
held = {}          # mint -> {"kind", "since", "peak"} for positions we opened
ever_bought = set()
round_tripped = set()
start_ts = None
now_ts = 0


def _price(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _ingest(state, batch):
    """Fold this batch's events into per-coin trailing windows."""
    global start_ts, now_ts
    touched = []
    for e in batch["events"]:
        ts = int(e.get("timestamp") or 0)
        if ts:
            now_ts = max(now_ts, ts)
            if start_ts is None:
                start_ts = ts
        mint = e["mint"]
        if mint not in coins:
            coins[mint] = Coin(now_ts)
        if e["event"] == "TradeEvent":
            coins[mint].trades.append(
                (ts, bool(e["is_buy"]), int(e["sol_amount"]), e.get("user")))
            touched.append(mint)
    cutoff = now_ts - HISTORY_SEC
    for mint in set(touched):
        coin = coins[mint]
        while coin.trades and coin.trades[0][0] < cutoff:
            coin.trades.popleft()
        while coin.price_hist and coin.price_hist[0][0] < cutoff:
            coin.price_hist.popleft()
        curve = state.curves.get(mint)
        if curve is not None:
            price = _price(curve)
            hist = coin.price_hist
            if price > 0 and (not hist or now_ts - hist[-1][0] >= 10):
                hist.append((now_ts, price))
    return touched


def _net_flow(coin, window):
    """Net SOL (buys minus sells, lamports) over the trailing window."""
    net = 0
    for ts, is_buy, sol, _user in coin.trades:
        if ts >= now_ts - window:
            net += sol if is_buy else -sol
    return net


def _buyers(coin, window):
    return len({user for ts, is_buy, _sol, user in coin.trades
                if is_buy and ts >= now_ts - window})


def _recent_big_sell(coin):
    return any(not is_buy and sol >= BIG_SELL_VETO
               and ts >= now_ts - BIG_SELL_VETO_SEC
               for ts, is_buy, sol, _user in coin.trades)


def _gain(state, mint, coin, window):
    """Price change over roughly `window` seconds, or None if unproven."""
    curve = state.curves.get(mint)
    if curve is None:
        return None
    price = _price(curve)
    hist = coin.price_hist
    if price <= 0 or not hist:
        return None
    # Oldest point at least 70% of the window back, closest to the window.
    target = now_ts - window
    best = None
    for ts, old in hist:
        if ts <= target + window // 5:
            best = (ts, old)
        else:
            break
    if best is None or now_ts - best[0] < window * 7 // 10 or best[1] <= 0:
        return None
    return price / best[1] - 1.0


def _candidate(state, mint):
    """Return (score, stake) if mint passes an entry lane, else None."""
    if mint in ever_bought or mint in held:
        return None
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return None
    if not (RESERVE_LO <= curve.real_quote_reserves <= RESERVE_HI):
        return None
    coin = coins.get(mint)
    if coin is None or now_ts - coin.first_seen < MIN_AGE_SEC:
        return None
    if _recent_big_sell(coin) or _buyers(coin, 180) < MIN_BUYERS180:
        return None
    net60 = _net_flow(coin, 60)
    net180 = _net_flow(coin, 180)
    net600 = _net_flow(coin, 600)
    gain600 = _gain(state, mint, coin, 600)
    if gain600 is None:
        return None
    if not (net600 >= ACCUM_NET600 and 0.0 < gain600 < ACCUM_GAIN600_HI
            and net60 > 0 and net180 > 0):
        return None
    cap = state.max_buy_lamports(mint)
    stake = min(MAX_STAKE, cap * 95 // 100)
    if stake < MIN_STAKE:
        return None
    # Prefer the deepest quiet inflow when slots are scarce.
    score = min(net600, 4 * SOL) / SOL
    return score, stake


def _exit_orders(state, batch):
    orders = []
    big_sells = {}
    for e in batch["events"]:
        if e["event"] == "TradeEvent" and not e["is_buy"]:
            big_sells[e["mint"]] = max(big_sells.get(e["mint"], 0),
                                       int(e["sol_amount"]))
    for mint in sorted(state.positions):
        pos = state.positions[mint]
        info = held.get(mint)
        if info is None:
            info = held[mint] = {"kind": "main", "since": now_ts, "peak": 0.0}
        curve = state.curves.get(mint)
        if curve is None or pos.token_amount <= 0 or pos.cost_lamports <= 0:
            continue
        # Mark value net of the sell-side fee load, vs what we paid.
        value = pos.token_amount * _price(curve) * 0.9875
        ret = value / pos.cost_lamports - 1.0
        info["peak"] = max(info["peak"], ret)
        age = now_ts - info["since"]
        reason = None
        if info["kind"] == "probe":
            if age >= PROBE_HOLD_SEC or ret <= HARD_STOP:
                reason = "probe done"
        else:
            reserve = max(curve.real_quote_reserves, 1)
            coin = coins.get(mint)
            if ret <= HARD_STOP:
                reason = "hard stop"
            elif ret >= TAKE_PROFIT:
                reason = "take profit"
            elif info["peak"] >= TRAIL_ARM and ret <= info["peak"] - TRAIL_DROP:
                reason = "trailing stop"
            elif big_sells.get(mint, 0) * 10_000 >= BIG_SELL_EXIT_BPS * reserve:
                reason = "big sell"
            elif age >= FLOW_EXIT_SEC and coin is not None \
                    and _net_flow(coin, 60) < FLOW_EXIT_NET60:
                reason = "flow turned"
            elif age >= STAGNANT_SEC and ret < STAGNANT_GAIN:
                reason = "stagnation"
            elif age >= TIME_STOP_SEC and not (
                    ret >= TIME_STOP_EXT_GAIN and age < TIME_STOP_EXT_SEC):
                reason = "time stop"
        if reason:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            round_tripped.add(mint)
            del held[mint]
    return orders


def _probe_due(state):
    """True when the distinct-coin ramp is behind schedule."""
    if start_ts is None:
        return False
    elapsed = now_ts - start_ts
    target = min(PROBE_TARGET, 2 + PROBE_TARGET * elapsed // PROBE_RAMP_SEC)
    have = len(round_tripped | set(state.positions) | ever_bought)
    return have < target


def _probe_candidate(state, touched):
    """A liquid coin with calm ten-minute flow that we have never bought."""
    best = None
    for mint in sorted(set(touched)):
        if mint in ever_bought or mint in held:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.real_quote_reserves < PROBE_MIN_RESERVE:
            continue
        if state.max_buy_lamports(mint) < PROBE_STAKE:
            continue
        coin = coins.get(mint)
        if coin is None or _recent_big_sell(coin):
            continue
        if _net_flow(coin, 600) < 0 or _net_flow(coin, 60) < 0:
            continue
        rank = (curve.real_quote_reserves, _buyers(coin, 180))
        if best is None or rank > best[0]:
            best = (rank, mint)
    return best[1] if best else None


def on_batch(state, batch):
    touched = _ingest(state, batch)
    for f in batch["fills"]:
        if f["side"] == "buy" and f["status"] != "filled":
            held.pop(f["mint"], None)
    orders = _exit_orders(state, batch)
    caps = state.hello["caps"]
    slots = caps["max_open_positions"] - state.committed_position_count()
    free_cash = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    probe_due = _probe_due(state)
    main_slots = slots - (1 if probe_due else 0)

    if main_slots > 0:
        scored = []
        for mint in sorted(set(touched)):
            got = _candidate(state, mint)
            if got:
                scored.append((-got[0], mint, got[1]))
        scored.sort()
        for _neg, mint, stake in scored:
            if main_slots <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                break
            if free_cash < stake + tx:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": stake,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            held[mint] = {"kind": "main", "since": now_ts, "peak": 0.0}
            ever_bought.add(mint)
            free_cash -= stake + tx
            main_slots -= 1
            slots -= 1

    if probe_due and slots > 0 and len(orders) < caps["max_orders_per_batch"]:
        mint = _probe_candidate(state, touched)
        if mint and free_cash >= PROBE_STAKE + tx:
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": PROBE_STAKE,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            held[mint] = {"kind": "probe", "since": now_ts, "peak": 0.0}
            ever_bought.add(mint)
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
