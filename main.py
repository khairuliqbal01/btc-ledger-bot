# BTC Ledger bot: risk-adjusted momentum rotation among ETH, SOL and RAY quoted in BTC.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in on stdin per 15-minute
# candle ({"asset":"ETH","t":...,"open":"...","high":"...","low":"...","close":"...",
# "volume":"0"}, prices in pBTC per whole unit), exactly one JSON decision line out per
# candle: {"action":"hold"} or {"action":"buy","pct":N} or {"action":"sell","pct":N}
# with N a whole number 20..100 of total holdings. Orders fill at the next candle's
# open with a 0.3% fee; score is final BTC times (1 - worst drawdown).
#
# Strategy in one paragraph: hold BTC (cash) by default. Track each asset's closes in
# BTC terms; score an asset by its slow momentum minus a volatility penalty, gated by
# price above its slow EMA. Buy the strongest asset at full size only when its score
# clears a hurdle well above the 0.6% round-trip fee for several consecutive candles.
# While holding, exit on a trailing stop, a hard stop, a persistent trend break, a
# portfolio drawdown guard, or a switch to a much stronger asset. If no signal has
# fired by late in the window, take one limited rotation into the strongest asset so
# the entry always has a filled trade. Everything is deterministic: integer ledger
# arithmetic mirrors the market rules, no clocks, no randomness, no network.

import json
import math
import sys

STEP_MS = 15 * 60_000
ASSETS = ("ETH", "SOL", "RAY")
START_PBTC = 10 ** 12
HOLD = {"action": "hold"}

# Parameters chosen from a stable plateau of walk-forward folds on the practice
# window plus synthetic stress windows (flat, crash, pump, chop), not from a
# single backtest peak. See STRATEGY.md.
WARMUP = 26            # candles before signals count
MOM_FAST = 16          # 4h momentum lookback
MOM_SLOW = 48          # 12h momentum lookback
VOL_N = 48             # realised-volatility lookback
VOL_PEN = 0.7          # volatility penalty weight on the momentum score
EMA_SLOW_N = 48        # trend EMA length
HURDLE = 0.035         # risk-adjusted momentum needed to enter (fee round trip is 0.006)
MOM_FAST_MIN = 0.002   # fast momentum must also be positive
CONFIRM_N = 3          # consecutive qualifying candles before entry
TRAIL = 0.04           # trailing stop from the position's peak close
HARD_STOP = 0.035      # stop from the fill price
TREND_BREAK_N = 4      # consecutive trend-break candles before exit
SWITCH_MARGIN = 0.025  # score gap that justifies rotating to another asset
DD_BUDGET = 0.08       # portfolio drawdown guard: exit and cool down
COOLDOWN = 48          # candles of higher hurdle after the drawdown guard fires
COOLDOWN_MULT = 2.0
REENTRY_GAP = 16       # candles to wait after any exit before re-entering
SIZE = 100             # full rotation when a strong trend is confirmed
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
        self.ema_slow = {}
        self.step = -1
        self.cur_t = None
        self.held = None
        self.entry_px = 0.0
        self.peak_px = 0.0
        self.entry_step = -1
        self.exit_step = -10 ** 9
        self.eq_peak = 1.0
        self.cooldown_until = -1
        self.pending_switch = None
        self.switch_step = -10 ** 9
        self.traded = False
        self.entry_streak = {a: 0 for a in ASSETS}
        self.trend_break_streak = 0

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
                    self.held = asset
                    self.entry_px = open_px / 1e12
                    self.peak_px = open_px / 1e12
                    self.entry_step = self.step
                    self.traded = True
            else:
                proceeds = after_fee(value(p["amount"], open_px))
                self.qty[asset] -= p["amount"]
                self.btc += proceeds
                # A 100% sell can leave a few 1e-12 units of dust from flooring;
                # treat the position as closed so the bot does not sell dust again.
                if self.held == asset and (self.qty[asset] <= 0 or p.get("pct") == 100):
                    self.held = None
                self.traded = True
                if p.get("reason") == "ddguard":
                    # Start a fresh drawdown episode from post-exit equity, so
                    # the guard cannot instantly re-fire on the next position.
                    self.eq_peak = self.equity() / 1e12
        self.pending = keep

    def features(self, a):
        h = self.closes[a]
        if len(h) < WARMUP or a not in self.ema_slow:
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
            "trend": h[-1] > self.ema_slow[a],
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
        # (99% in that case) instead of asking for 100% and being rejected.
        pct = min(SIZE, avail * 100 // e)
        if pct < 20:
            return HOLD
        spend = e * pct // 100
        if spend > avail or spend <= 0:
            return HOLD
        self.pending.append({"asset": a, "side": "buy", "amount": spend, "t": t})
        return {"action": "buy", "pct": pct}

    def place_sell(self, a, t, reason=""):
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
        self.pending.append({"asset": a, "side": "sell", "amount": q, "t": t, "pct": 100, "reason": reason})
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
        step = self.step

        self.process_fills(asset, t, open_px)
        px = close_px / 1e12
        self.closes[asset].append(px)
        self.latest[asset] = close_px
        k = 2 / (EMA_SLOW_N + 1)
        if asset in self.ema_slow:
            self.ema_slow[asset] += k * (px - self.ema_slow[asset])
        else:
            self.ema_slow[asset] = px

        eq = self.equity() / 1e12
        if eq > self.eq_peak:
            self.eq_peak = eq
        eq_dd = 1.0 - eq / self.eq_peak if self.eq_peak > 0 else 0.0

        fa = self.features(asset)
        if fa and fa["trend"] and fa["score"] > HURDLE and fa["mom_fast"] > MOM_FAST_MIN:
            self.entry_streak[asset] += 1
        else:
            self.entry_streak[asset] = 0

        # Exits, decided on the held asset's own line.
        if self.held == asset:
            if px > self.peak_px:
                self.peak_px = px
            if fa and (not fa["trend"]) and fa["mom_slow"] < 0:
                self.trend_break_streak += 1
            else:
                self.trend_break_streak = 0
            exit_now = False
            reason = ""
            if px <= self.peak_px * (1 - TRAIL):
                exit_now, reason = True, "trail"
            elif px <= self.entry_px * (1 - HARD_STOP):
                exit_now, reason = True, "hard"
            elif self.trend_break_streak >= TREND_BREAK_N:
                exit_now, reason = True, "trend"
            elif eq_dd >= DD_BUDGET:
                exit_now, reason = True, "ddguard"
            if not exit_now and fa:
                for b in ASSETS:
                    if b == asset:
                        continue
                    fb = self.features(b)
                    if (
                        fb
                        and fb["trend"]
                        and fb["score"] > fa["score"] + SWITCH_MARGIN
                        and fb["score"] > HURDLE
                        and self.entry_streak[b] >= CONFIRM_N
                    ):
                        exit_now, reason = True, "switch"
                        self.pending_switch = b
                        self.switch_step = step
                        break
            if exit_now:
                self.exit_step = step
                if reason == "ddguard":
                    self.cooldown_until = step + COOLDOWN
                if reason != "switch":
                    self.pending_switch = None
                    self.switch_step = -10 ** 9
                return self.place_sell(asset, t, reason)
            return HOLD

        # Entries, only while flat with no order in flight.
        if self.held is not None or self.pending:
            return HOLD
        if fa is None:
            return HOLD

        if self.pending_switch is not None:
            # A switch target expires quickly and must still qualify on its
            # own line; a stale target never bypasses the entry checks.
            if step > self.switch_step + 8:
                self.pending_switch = None
            elif asset == self.pending_switch:
                target = self.pending_switch
                self.pending_switch = None
                if (
                    fa
                    and fa["trend"]
                    and fa["score"] > HURDLE
                    and self.entry_streak[target] >= CONFIRM_N
                ):
                    return self.place_buy(asset, t)
                return HOLD
            else:
                return HOLD

        best, bestf = None, None
        for b in ASSETS:
            fb = self.features(b)
            if fb and (bestf is None or fb["score"] > bestf["score"]):
                best, bestf = b, fb
        if best != asset or bestf is None:
            return HOLD

        if not self.traded and step >= FORCE_STEP:
            return self.place_buy(asset, t)
        if step < self.exit_step + REENTRY_GAP:
            return HOLD
        hurdle = HURDLE * (COOLDOWN_MULT if step < self.cooldown_until else 1.0)
        if (
            bestf["trend"]
            and bestf["score"] > hurdle
            and bestf["mom_fast"] > MOM_FAST_MIN
            and self.entry_streak[asset] >= CONFIRM_N
        ):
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
