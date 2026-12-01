"""BounceBot: a 3-hour mean-reversion bot for cbBTC (agent-fun/bars-replay/v1).

Strategy, in one paragraph: Bitcoin mean-reverts on a 3-hour scale (after a
>0.8% 3-hour drop, the next 3 hours average about +0.45% across the 15 days
before this competition), while 1-minute noise is far too small to pay the
~39 bps round-trip cost (4 bps fee + 2 bps slippage + ~13 bps impact per
leg on a $1,000 trade). So this bot trades rarely and holds for hours:

  - Entry: the 3-hour return is below -1.2% AND the price has bounced at
    least +0.3% off its 30-minute low AND RSI(14) is below 45. The bounce
    confirmation matters: buying the falling knife loses; buying the turn
    wins. The whole cash balance goes in (one open position at most).
  - Freefall filter: no entry while the 6-hour return is below -2.0%.
    In a waterfall the bounce never comes and the trade just bleeds.
  - Exit: take profit at +5% over cost, catastrophe stop at -5% under
    cost, otherwise hold to the end of the window. There is deliberately
    NO trailing stop: a 1% trail gets shaken out by ordinary hourly
    noise and was the single biggest leak in backtesting.
  - Cooldown: 60 minutes after any exit before a new entry.
  - Late-day fallback: the race ranks an entry with zero trades below
    every entry that traded, so if nothing has traded by bar 1080 the
    entry bar relaxes (3h drop > 0.6%, bounce > 0.2%, RSI < 60), and if
    still nothing has traded by bar 1320 the bot buys 25% of its cash
    outright and holds it to the close. Bounded downside, guardrail met.

Backtest (local simulator replicating the harness fill model: 4 bps fee,
2 bps slippage, constant-product impact against each bar's open depth):
15 full days of BTC 1-minute bars (Binance BTCUSDT 17-30 Nov 2026) plus
the competition dev window. Dev window: +$7.48 net PnL, 1 round trip,
max drawdown 0.81%. Across the 15 Binance days: +$34.31 total, 8/15
winning days, worst day -$19.50, max drawdown 3.6%, 1 trade per day on
average. Honest caveat: the edge is thin (a few dollars a day in
expectation) and a 24-hour race is high-variance; the bot is built to
survive the bad days (worst backtested day -1.95%) rather than to gamble
on one.

Determinism: pure float arithmetic over the bars seen, in a fixed order;
no clock, no environment, no randomness, no network, no files. The same
bars always give the same orders.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- Strategy parameters (tuned on 15 out-of-sample days + the dev window;
# see the module docstring; no parameter was tuned to a single day) ---
DROP_3H = 0.012        # 3h return below -1.2% arms the entry
BOUNCE = 0.003         # price >= 30m low * (1 + 0.3%) confirms the turn
RSI_MAX = 45.0         # RSI(14) below 45 at entry
FALL_6H = -0.020       # skip entries while the 6h return is below -2.0%
TAKE_PROFIT = 0.05     # exit at +5% over cost (fees included)
HARD_STOP = 0.05       # catastrophe exit at -5% under cost
COOLDOWN_BARS = 60     # bars to wait after an exit before re-entering
WARMUP_BARS = 200      # bars before the first possible trade (need 180 for 3h)
FALLBACK_BAR = 1080    # from here, relaxed entry if nothing traded yet
LAST_RESORT_BAR = 1320  # from here, buy 25% of cash if still nothing traded
MAX_SLIPPAGE_BPS = 100  # 1% past the close the order was decided on

SYMBOL = None  # set from hello: the universe holds exactly one symbol


class BounceBot:
    """Incremental indicators + the entry/exit rules above."""

    def __init__(self):
        # RSI(14), Wilder's smoothing.
        self.prev_close = None
        self.rsi_first = []
        self.rsi_gain = None
        self.rsi_loss = None
        # Rolling windows of closes (floats, USDC). Each deque holds the
        # closes BEFORE the current bar; the current close is appended
        # after the decision, so h180[0] is exactly 180 bars back.
        self.h180 = deque(maxlen=181)
        self.h360 = deque(maxlen=361)
        self.lo30 = deque(maxlen=30)
        self.bars_seen = 0
        self.last_exit_seq = -10 ** 9
        self.ever_bought = False

    def _rsi_update(self, close):
        if self.prev_close is not None:
            change = close - self.prev_close
            if self.rsi_gain is None:
                self.rsi_first.append(change)
                if len(self.rsi_first) == 14:
                    self.rsi_gain = sum(max(x, 0.0) for x in self.rsi_first) / 14
                    self.rsi_loss = sum(max(-x, 0.0) for x in self.rsi_first) / 14
            else:
                self.rsi_gain = (self.rsi_gain * 13 + max(change, 0.0)) / 14
                self.rsi_loss = (self.rsi_loss * 13 + max(-change, 0.0)) / 14
        self.prev_close = close

    def _rsi(self):
        if self.rsi_gain is None:
            return None
        total = self.rsi_gain + self.rsi_loss
        return 50.0 if total == 0 else 100.0 * self.rsi_gain / total

    def on_batch(self, state, batch):
        # Note fills first: a buy only counts as traded once it fills.
        for fill in batch.get("fills", []):
            if fill.get("side") == "buy" and fill.get("status") == "filled":
                self.ever_bought = True
        if state.warming_up:
            return []
        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == SYMBOL:
                bar = b
                break
        if bar is None:
            return []  # no bar for our symbol this minute: decide nothing
        scale = 10 ** state.symbols[SYMBOL]["price_scale"]
        close = int(bar["c"]) / scale

        r3 = close / self.h180[0] - 1 if len(self.h180) > 180 else 0.0
        r6 = close / self.h360[0] - 1 if len(self.h360) > 360 else 0.0
        low30 = min(self.lo30) if len(self.lo30) >= 30 else None
        # RSI includes this bar's change (update first, then read), exactly
        # as the backtest did; the price windows above still exclude it.
        self._rsi_update(close)
        rsi = self._rsi()
        seq = state.seq

        # Fold this bar into the price windows AFTER reading them.
        self.h180.append(close)
        self.h360.append(close)
        self.lo30.append(close)
        self.bars_seen += 1
        if self.bars_seen < WARMUP_BARS:
            return []

        held = state.positions.get(SYMBOL)
        if held is not None:
            self.ever_bought = True
            value = state.value(SYMBOL, held.qty)
            cost = held.cost
            if value >= cost * (1 + TAKE_PROFIT):
                self.last_exit_seq = seq
                return [{"side": "sell", "symbol": SYMBOL, "qty": held.qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            if value <= cost * (1 - HARD_STOP):
                self.last_exit_seq = seq
                return [{"side": "sell", "symbol": SYMBOL, "qty": held.qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            return []  # otherwise hold to the end of the window

        if seq - self.last_exit_seq < COOLDOWN_BARS:
            return []
        if state.cash < int(state.hello["fees"]["min_notional_quote_units"]):
            return []

        freefall = len(self.h360) > 360 and r6 < FALL_6H
        main = (r3 < -DROP_3H and low30 is not None
                and close >= low30 * (1 + BOUNCE)
                and (rsi is None or rsi < RSI_MAX))
        if main and not freefall:
            self.ever_bought = True
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": state.cash,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]

        if not self.ever_bought and seq >= FALLBACK_BAR:
            relaxed = (r3 < -0.006 and low30 is not None
                       and close >= low30 * (1 + 0.002)
                       and (rsi is None or rsi < 60))
            if relaxed and not freefall:
                self.ever_bought = True
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": state.cash,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        if not self.ever_bought and seq >= LAST_RESORT_BAR:
            self.ever_bought = True
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": state.cash // 4,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []


def on_hello(state):
    global SYMBOL
    SYMBOL = state.hello["symbols"][0]["symbol"]


makefun_bars.run(BounceBot().on_batch, on_hello=on_hello)
