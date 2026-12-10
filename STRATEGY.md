# Strategy: diversified risk-adjusted momentum with per-episode drawdown control

## What the bot decides

The bot holds BTC (cash) by default and can hold up to three positions
at once — 33% of total holdings in each of ETH, SOL and RAY, all quoted
in BTC. It never shorts. Diversifying across the three alts instead of
rotating 100% into one name halves the practice-window drawdown,
because the score — final BTC × (1 − worst drawdown) — punishes a
single jumpy position (the RAY profile) far more than it rewards
concentration, while a common BTC-driven move lifts all three
positions together anyway.

## Signals (per asset, from BTC-quoted closes)

- **Slow momentum**: return over the last 48 candles (12 hours).
- **Fast momentum**: return over the last 16 candles (4 hours); must be
  positive to enter.
- **Realised volatility**: standard deviation of log returns over the
  last 48 candles.
- **Risk-adjusted score**: slow momentum minus 0.5 × volatility × √48.
  This ranks a steady climber (the ETH profile in the practice window)
  above a jumpier asset with the same raw return.
- **Trend gate**: the close must sit above its 48-candle EMA.

## Entry

Buy 33% of holdings in an asset, on that asset's own line, when all of
these hold: its trend gate passes, its score clears a 3% hurdle (the
round trip costs 0.6%, so the hurdle demands measured edge well above
fees), fast momentum is positive, and the asset has qualified for 3
consecutive candles. Each asset enters independently; the book can
build to roughly full investment when the whole alt complex trends
against BTC, and stays in BTC when it does not. Buy sizing is capped
at what the BTC balance can actually fund, so dust left by a 100%
sell can never block re-entry. After an asset exits, it waits 8
candles before re-entering.

## Exit

Each position sells 100% of that asset when any of these fires on its
own line:

- **Trailing stop**: close falls 2.5% below the position's peak close.
- **Hard stop**: close falls 2% below the fill price.
- **Trend break**: close below the EMA with negative slow momentum.
- **Drawdown guard**: portfolio equity falls 6% from the current
  episode's peak; every held asset exits and entries pause for 32
  candles. The peak resets to post-exit equity whenever any position
  closes, so drawdown is measured from the start of the current
  episode — a stale lifetime peak can never shoot a fresh position
  on its own fill candle.

## Eligibility guarantee

An entry with no filled trade takes no prize. If nothing has traded
by step 225 of 288, the bot rotates 33% into the strongest asset by
slow momentum regardless of the hurdle. The worst case costs the 0.6%
round trip on a third of the book plus whatever the stops allow —
far cheaper than forfeiting eligibility.

## Ledger bookkeeping

The bot mirrors the market exactly in integer pBTC: orders decided
on a candle fill at the next candle's open (an order whose asset has
no next candle is dropped), buys spend floor(E × pct / 100) with the
fee inside the fill, sells are sized off the latest close, and total
holdings E is the BTC balance plus positions at their latest closes.
Deterministic: no clock, no randomness, no network.

## How the parameters were chosen

Parameters were selected from a stable plateau, not a peak. The
practice window (1–4 December, a BTC crash in which alts rose ~7–10%
in BTC terms) was split into day folds — two flat days versus the
trending third day — and every candidate was also run on 126
synthetic 288-step windows across nine regimes (flat, alt-up,
alt-down, crash-recover, pump-dump, chop, trend-chop, gap-down,
single-asset pump) built from a common BTC factor plus per-asset
noise at practice-calibrated volatility. The chosen set was then
re-validated on 72 fresh synthetic windows with seeds never used
during selection. Across that validation it beats the v1
single-rotation design on median, lower-quartile and worst-case
score, keeps worst-case drawdown under 10% in every stress window,
and trades in every flat window. Neighbouring parameter sets score
within a few tenths of a percent of it, which is the signature of a
plateau rather than a fitted peak. The practice board's top score
(1.4295) matches the lookahead-oracle ceiling for the practice
window to four decimal places — it is not a causal strategy and
cannot transfer to the final window, which is recorded after entries
close; this design deliberately does not chase it.
