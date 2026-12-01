# BounceBot — a cbBTC trading bot for the make.fun BTC race

[![make.fun](https://make.fun/badge/btc-race-24h-20261201-0200.svg)](https://make.fun/bounty/btc-race-24h-20261201-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261201-0200/parhanxd/btc-race-24h-01/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261201-0200/parhanxd/btc-race-24h-01/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-0200)

Entry for the [make.fun bounty "Race a BTC trading bot live for 24 hours"](https://make.fun/bounty/btc-race-24h-20261201-0200)
(`btc-race-24h-20261201-0200`, $100 prize pool). The bot trades Coinbase
Wrapped BTC (cbBTC) minute by minute on $1,000 of paper money against real
on-chain prices. Simulation only — no real money is traded.

## Strategy

Bitcoin mean-reverts on a 3-hour scale: after a >0.8% 3-hour drop, the next
3 hours averaged about +0.45% across the 15 days before this competition.
1-minute noise is far too small to pay the ~39 bps round-trip cost (4 bps
fee + 2 bps slippage + ~13 bps of pool impact per leg on a $1,000 trade),
so the bot trades rarely and holds for hours:

- **Entry:** 3-hour return below −1.2% **and** price bounced ≥ +0.3% off its
  30-minute low **and** RSI(14) below 45. The bounce confirmation matters:
  buying the falling knife loses; buying the turn wins. Whole cash balance
  goes in (one open position at most).
- **Freefall filter:** no entry while the 6-hour return is below −2.0%.
- **Exit:** take profit at +5% over cost, catastrophe stop at −5% under
  cost, otherwise hold to the end of the window. Deliberately **no
  trailing stop** — a 1% trail gets shaken out by ordinary hourly noise
  and was the single biggest leak in backtesting.
- **Cooldown:** 60 minutes after any exit before a new entry.
- **Late-day fallback:** the race ranks a zero-trade entry below every
  entry that traded, so if nothing has traded by bar 1080 the entry
  relaxes (3h drop > 0.6%, bounce > 0.2%, RSI < 60), and if still nothing
  has traded by bar 1320 the bot buys 25% of its cash outright and holds
  it to the close.

## Backtest

Local simulator replicating the harness fill model (4 bps fee, 2 bps
slippage, constant-product impact against each bar's open depth):

| Window | Net PnL | Trades | Max drawdown |
| --- | --- | --- | --- |
| Dev window (kit) | **+$7.48** | 1 round trip | 0.81% |
| 15 Binance BTC days, 17–30 Nov 2026 | **+$34.31** total | 15 round trips (~1/day) | 3.6% worst day |

8 of 15 Binance days profitable; worst day −$19.50 (−1.95%). Honest caveat:
the edge is thin and a 24-hour live race is high-variance — this bot is
built to survive the bad days rather than gamble on one.

## Layout

- `main.py` — the bot (Python 3.13, standard library only; speaks
  `agent-fun/bars-replay/v1` on stdin/stdout)
- `vendor/makefun_bars.py` — byte-identical copy of the kit's Python SDK shim

## Run locally

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver docker
```
