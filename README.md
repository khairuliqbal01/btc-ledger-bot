# btc-ledger-bot

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/khairuliqbal01/btc-ledger-bot/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/khairuliqbal01/btc-ledger-bot/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A paper-trading bot for the make.fun BTC Ledger bounty. It starts with
1 BTC of paper money and trades ETH, SOL and RAY quoted in BTC on
15-minute candles, paying a 0.3% fee per trade, scored on final BTC
times (1 − worst drawdown). Nothing trades for real.

The bot is patient by design: it sits in BTC until one asset shows
risk-adjusted momentum (slow momentum minus a volatility penalty,
gated by an EMA trend filter) strong enough to clear the fee hurdle
for several consecutive candles, then rotates fully into that asset.
Exits come from a trailing stop, a hard stop, a persistent trend
break, a portfolio drawdown guard, or a switch to a much stronger
asset. If no signal fires late in the window, one limited rotation
into the strongest asset guarantees a filled trade.

`main.py` is the whole entry: Python 3.13, standard library only,
deterministic integer ledger arithmetic that mirrors the market
rules (fills at the next candle's open, 0.3% fee, orders of 20–100%
of total holdings). See `STRATEGY.md` for the full decision logic
and how its parameters were chosen.

## Run it

The bot speaks the line protocol on stdin/stdout: one JSON candle
per line in, one JSON decision per line out.

```sh
python3 main.py
```
