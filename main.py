# BTC Ledger bot v2: diversified risk-adjusted momentum across ETH, SOL and RAY quoted in BTC.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in on stdin per 15-minute
# candle ({"asset":"ETH","t":...,"open":"...","high":"...","low":"...","close":"...",
# "volume":"0"}, prices in pBTC per whole unit), exactly one JSON decision line out per
# candle: {"action":"hold"} or {"action":"buy","pct":N} or {"action":"sell","pct":N}
# with N a whole number 20..100 of total holdings. Orders fill at the next candle's
# open with a 0.3% fee; score is final BTC times (1 - worst drawdown).
#
# Strategy in one paragraph: hold BTC (cash) by default. Score each asset by its
# 48-candle momentum minus a volatility penalty, gated by price above its 48-candle
# EMA. Buy 33% of holdings in every asset whose score clears a 3% hurdle for three
# consecutive candles, so the book diversifies across the three alts instead of
# betting everything on one rotation. Exit a position on a 2.5% trailing stop, a 2%
# hard stop, a trend break, or a portfolio drawdown guard that measures drawdown
# from the equity at the start of the current episode (the peak resets whenever a
# position closes, so the guard can never instantly re-fire on a fresh position).
# If nothing has traded by step 225, take one 33% rotation into the strongest asset
# so the entry always has a filled trade. Everything is deterministic: integer
# ledger arithmetic mirrors the market rules, no clocks, no randomness, no network.
#
# v2 changes over v1 (from the practice-board iteration review): multi-position
# diversification replaces the single 100% rotation; the drawdown guard's peak now
# resets on every position close, not only on guard-triggered closes (a trailing-stop
# exit at deep drawdown previously left a stale peak that shot the next position on
# its fill candle); the stale pending-switch mechanism is gone entirely, since each
# asset now enters and exits on its own confirmed signal.

import json
import math
import sys

STEP_MS = 15 * 60_000
ASSETS = ("ETH", "SOL", "RAY")
START_PBTC = 10 ** 12
HOLD = {"action": "hold"}

# Parameters chosen from a stable plateau: walk-forward day folds on the practice
# window plus 126 synthetic stress windows (flat, alt-up, alt-down, crash-recover,
# pump-dump, chop, trend-chop, gap-down, single-asset pump), validated on fresh
# synthetic seeds not used for selection. See STRATEGY.md.
WARMUP = 26            # candles before signals count
MOM_FAST = 16          # 4h momentum lookback (must be positive to enter)
MOM_SLOW = 48          # 12h momentum lookback (the ranking score)
VOL_N = 48             # realised-volatility lookback
VOL_PEN = 0.5          # volatility penalty weight on the momentum score
EMA_N = 48             # trend EMA length
HURDLE = 0.03          # risk-adjusted momentum needed to enter (fee round trip is 0.006)
CONFIRM_N = 3          # consecutive qualifying candles before entry
TRAIL = 0.025          # trailing stop from the position's peak close
HARD_STOP = 0.02       # stop from the fill price
DD_BUDGET = 0.06       # per-episode portfolio drawdown guard: exit all and cool down
COOLDOWN = 32          # candles with entries blocked after the drawdown guard fires
REENTRY_GAP = 8        # candles to wait after an asset's exit before re-entering it
SIZE = 33              # position size per asset, % of total holdings
FORCE_STEP = 225       # eligibility rotation if nothing has traded by here


def value(qty, price):
    return qty * price // 10 ** 12


def after_fee(x):
    return x * 9970 // 10000


class Bot:
    def __init__(self):
        self.btc = START_PBTC
        self.qty = {a: 0 for a in ASSETS}
        self.latest = {}
        self.pending = []  # dicts: asset, side, amount (spend or qty), t
        self.closes = {a: [] for a in ASSETS}
        self.ema = {}
        self.step = -1
        self.cur_t = None
        self.held = {a: False for a in ASSETS}
        self.entry_px = {a: 0.0 for a in ASSETS}
        self.peak_px = {a: 0.0 for a in ASSETS}
        self.exit_step = {a: -10 ** 9 for a in ASSETS}
        self.eq_peak = 1.0
        self.cooldown_until = -1
        self.traded = False
        self.entry_streak = {a: 0 for a in ASSETS}

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q and a in self.latest:
                e += value(q, self.latest[a])
        return e

    def process_fills(self, asset, t, open_px):
        """Apply this asset's pending order if it fills at this candle's open."""
        keep = []
        for p in self.pending:
            if p["asset"] != asset:
                keep.append(p)
                continue
            if t != p["t"] + STEP_MS:
                continue  # no candle at the next step: rejected, dropped
            if p["side"] == "buy":
                q = after_fee(p["amount"]) * 10 ** 12 // open_px
                if q > 0:
                    self.btc -= p["amount"]
                    self.qty[asset] += q
                    self.held[asset] = True
                    self.entry_px[asset] = open_px / 1e12
                    self.peak_px[asset] = open_px / 1e12
                    self.traded = True
            else:
                proceeds = after_fee(value(p["amount"], open_px))
                self.qty[asset] -= p["amount"]
                self.btc += proceeds
                # A 100% sell can leave a few 1e-12 units of dust from flooring;
                # treat the position as closed so the bot does not sell dust again.
                if p.get("pct") == 100 or self.qty[asset] <= 0:
                    self.held[asset] = False
                    self.exit_step[asset] = self.step
                    # Start a fresh drawdown episode from post-exit equity on
                    # EVERY close, whatever the exit reason: a stale lifetime
                    # peak would make the guard shoot the next position on its
                    # own fill candle and burn a round-trip fee per cycle.
                    self.eq_peak = self.equity() / 1e12
                self.traded = True
        self.pending = keep

    def features(self, a):
        h = self.closes[a]
        if len(h) < WARMUP or a not in self.ema:
            return None
        def mom(n):
            return h[-1] / h[-1 - n] - 1.0 if len(h) > n else 0.0
        rets = [math.log(h[i] / h[i - 1]) for i in range(max(1, len(h) - VOL_N), len(h))]
        if len(rets) > 2:
            mean = sum(rets) / len(rets)
            vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
        else:
            vol = 0.0
        m_slow = mom(MOM_SLOW)
        score = m_slow - VOL_PEN * vol * math.sqrt(MOM_SLOW)
        return {
            "mom_fast": mom(MOM_FAST),
            "mom_slow": m_slow,
            "vol": vol,
            "score": score,
            "trend": h[-1] > self.ema[a],
            "px": h[-1],
        }

    def place_buy(self, a, t):
        e = self.equity()
        if e <= 0:
            return HOLD
        pend_spend = sum(p["amount"] for p in self.pending if p["side"] == "buy")
        avail = self.btc - pend_spend
        if avail <= 0:
            return HOLD
        # A 100% sell can leave dust worth a pBTC or more, making E exceed the
        # BTC balance; size the buy to what the balance can actually fund
        # instead of asking for more than the balance and being rejected.
        pct = min(SIZE, avail * 100 // e)
        if pct < 20:
            return HOLD
        spend = e * pct // 100
        if spend > avail or spend <= 0:
            return HOLD
        self.pending.append({"asset": a, "side": "buy", "amount": spend, "t": t})
        return {"action": "buy", "pct": pct}

    def place_sell(self, a, t):
        e = self.equity()
        want = e * 100 // 100
        q = want * 10 ** 12 // self.latest[a]
        held_qty = self.qty[a] - sum(
            p["amount"] for p in self.pending if p["side"] == "sell" and p["asset"] == a
        )
        if q >= held_qty:
            q = held_qty
        if q <= 0:
            return HOLD
        self.pending.append({"asset": a, "side": "sell", "amount": q, "t": t, "pct": 100})
        return {"action": "sell", "pct": 100}

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        open_s, close_s = c.get("open"), c.get("close")
        if asset not in ASSETS or type(t) is not int:
            return HOLD
        if not (isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()):
            return HOLD
        if not (isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()):
            return HOLD
        if len(open_s) > 20 or len(close_s) > 20:
            return HOLD
        open_px, close_px = int(open_s), int(close_s)
        if open_px <= 0 or close_px <= 0:
            return HOLD

        if self.cur_t != t:
            self.cur_t = t
            self.step += 1
            # An order whose fill step has passed without its asset's line was
            # rejected by the server (no candle at the next step); drop it so
            # its spend stops reserving the BTC balance.
            self.pending = [p for p in self.pending if p["t"] + STEP_MS >= t]
        step = self.step

        self.process_fills(asset, t, open_px)
        px = close_px / 1e12
        self.closes[asset].append(px)
        self.latest[asset] = close_px
        k = 2 / (EMA_N + 1)
        if asset in self.ema:
            self.ema[asset] += k * (px - self.ema[asset])
        else:
            self.ema[asset] = px

        # The server fills every order of a step at the next step's opens
        # before that step's first line, but this bot only learns each open
        # on that asset's own line. While a fill due this step is still
        # unprocessed (its asset's line comes later this step), equity()
        # is stale: a buy sized from it could be rejected by the server
        # while the bot books it as filled, leaving a ghost position.
        # Defer buy decisions and the drawdown guard until the next step;
        # trailing/hard/trend exits use this asset's own price and sell
        # the whole position either way, so they stay exact.
        defer = any(p["t"] + STEP_MS == t for p in self.pending)

        eq = self.equity() / 1e12
        if not defer and eq > self.eq_peak:
            self.eq_peak = eq
        eq_dd = 1.0 - eq / self.eq_peak if self.eq_peak > 0 else 0.0

        fa = self.features(asset)
        if fa is None:
            return HOLD
        qualifies = fa["trend"] and fa["score"] > HURDLE and fa["mom_fast"] > 0
        self.entry_streak[asset] = self.entry_streak[asset] + 1 if qualifies else 0

        # Exits, decided on the held asset's own line.
        if self.held[asset]:
            if px > self.peak_px[asset]:
                self.peak_px[asset] = px
            exit_now = False
            if px <= self.peak_px[asset] * (1 - TRAIL):
                exit_now = True
            elif px <= self.entry_px[asset] * (1 - HARD_STOP):
                exit_now = True
            elif eq_dd >= DD_BUDGET and not defer:
                exit_now = True
                self.cooldown_until = step + COOLDOWN
            elif not fa["trend"] and fa["mom_slow"] < 0:
                exit_now = True
            if exit_now:
                return self.place_sell(asset, t)
            return HOLD

        # Entries for this asset, only with no order of its own in flight.
        if any(p["asset"] == asset for p in self.pending):
            return HOLD
        if defer:
            return HOLD

        if not self.traded and step >= FORCE_STEP:
            # Eligibility: rotate into the strongest asset by slow momentum.
            best, best_mom = None, None
            for b in ASSETS:
                fb = self.features(b)
                if fb and (best_mom is None or fb["mom_slow"] > best_mom):
                    best, best_mom = b, fb["mom_slow"]
            if best == asset:
                return self.place_buy(asset, t)
            return HOLD

        if step < self.exit_step[asset] + REENTRY_GAP:
            return HOLD
        if step < self.cooldown_until:
            return HOLD
        if qualifies and self.entry_streak[asset] >= CONFIRM_N:
            return self.place_buy(asset, t)
        return HOLD


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
