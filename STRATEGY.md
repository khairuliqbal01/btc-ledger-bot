# Strategy: risk-adjusted momentum rotation with drawdown control

## What the bot decides

The bot holds either BTC (cash) or one full position in ETH, SOL or
RAY, all quoted in BTC. It never shorts and never splits a position:
with a 20% minimum order and a 0.3% fee per side, partial rotations
mostly pay fees without changing the outcome, while the score —
final BTC × (1 − worst drawdown) — rewards full participation in a
real trend and punishes churn in a flat market.

## Signals (per asset, from BTC-quoted closes)

- **Slow momentum**: return over the last 48 candles (12 hours).
- **Fast momentum**: return over the last 16 candles (4 hours).
- **Realised volatility**: standard deviation of log returns over
  the last 48 candles.
- **Risk-adjusted score**: slow momentum minus 0.7 × volatility ×
  √48. This ranks a steady climber (the ETH profile in the practice
  window) above a jumpier asset with the same raw return (the RAY
  profile), because the score's drawdown multiplier punishes the
  second.
- **Trend gate**: the close must sit above its 48-candle EMA.

## Entry

Buy 100% of holdings in the strongest asset only when all of these
hold on that asset's own line: it has the best risk-adjusted score,
its trend gate passes, its score clears a 3.5% hurdle (the round
trip costs 0.6%, so the hurdle demands measured edge well above
fees), fast momentum is positive, and the asset has qualified for
3 consecutive candles. The confirmation streak is what keeps the
bot out of one-candle noise on flat days.

## Exit

While holding, the bot sells 100% when any of these fires:

- **Trailing stop**: close falls 4% below the position's peak close.
- **Hard stop**: close falls 3.5% below the fill price.
- **Trend break**: 4 consecutive candles below the EMA with
  negative slow momentum.
- **Drawdown guard**: portfolio equity falls 8% from its peak;
  exit and double the entry hurdle for the next 48 candles, keeping
  the score multiplier above roughly 0.92.
- **Switch**: another asset's score beats the held asset's by 2.5%
  with its own confirmation streak; sell, then buy the stronger
  asset once the sale has filled.

After any exit the bot waits 16 candles before re-entering, so a
stop-out cannot immediately buy back into the same chop.

## Eligibility guarantee

An entry with no filled trade takes no prize. If nothing has traded
by step 225 of 288, the bot rotates into the strongest asset by
score regardless of the hurdle. The worst case costs the 0.6%
round trip plus whatever the stops allow — far cheaper than
forfeiting eligibility.

## Ledger bookkeeping

The bot mirrors the market exactly in integer pBTC: orders decided
on a candle fill at the next candle's open (an order whose asset
has no next candle is dropped), buys spend floor(E × pct / 100)
with the fee inside the fill, sells are sized off the latest close,
and total holdings E is the BTC balance plus positions at their
latest closes. Deterministic: no clock, no randomness, no network.

## How the parameters were chosen

Parameters were selected from a stable plateau, not a peak: a grid
over hurdle, trailing stop, momentum length, volatility penalty,
confirmation length and the forced-entry step was scored on the
practice window's walk-forward folds (flat days 1–2 versus the
trending day 3) and on synthetic stress windows (flat, alt crash,
single-asset pump, chop, BTC-crash/alt-up, alt downtrend). The
chosen set beat the hold baseline (score 1.0, prize-ineligible)
and the kit momentum baseline on the practice window while keeping
worst-case synthetic drawdowns inside the 8% budget and trading in
every window. The final window is three unknown days; the design
bet is that patient, volatility-penalised momentum with hard
drawdown control generalises better than a practice-fitted peak.
