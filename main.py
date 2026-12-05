#!/usr/bin/env python3
"""BTC Ledger trend keeper — make.fun btc-ledger/v1 entry.

Reads one JSON candle line per line on stdin (lockstep), answers each line
with exactly one JSON decision line on stdout, then exits on EOF.

Protocol (per the competition rules):
  input line:  {"asset":"ETH","t":<close ms>,"open":"...","high":"...",
                "low":"...","close":"...","volume":"0"}
               prices are decimal integer strings in pBTC per whole unit.
  answer:      {"action":"hold"} | {"action":"buy","pct":N} |
               {"action":"sell","pct":N}, N a whole number 20..100.
  A buy/sell fills at the asset's NEXT candle open, paying a 0.3% fee.
  Score is final BTC x (1 - worst drawdown), so drawdown control matters
  as much as the final balance: this bot trades rarely, only on confirmed
  trend, and cuts losers fast.

Strategy (see STRATEGY.md for the full reasoning):
  Per asset, dual-SMA trend (fast 12 / slow 36 closes) with a momentum
  confirmation, an overbought cap, a trailing stop, a hard stop, a time
  stop, cooldowns after exits, and a portfolio-level drawdown brake.
  All decisions use only closes already seen (no lookahead). All math is
  exact Python integer arithmetic; there is no randomness, no clock, no
  network and no file access, so two runs on the same candles produce
  byte-identical answers.
"""

import json
import sys

# ---------------------------------------------------------------- constants

ASSETS = ("ETH", "SOL", "RAY")

START_BTC = 1_000_000_000_000  # 1 BTC in pBTC (10^-12 BTC)
PICO = 10 ** 12                # scaling: quantities are counted in 10^-12 units
FEE_NUM = 9970                 # 0.3% fee: keep 9970/10000 of the traded value
FEE_DEN = 10000

FAST = 12                      # fast SMA window, in 15-min closes (3h)
SLOW = 36                      # slow SMA window (9h)
MOM_WIN = 6                    # fast-SMA rising check looks back this far

BUY_PCT = 25                   # buy spends 25% of total holdings E
SELL_PCT = 100                 # sells always close the whole position

ENTRY_MOM = 15                 # buy only if close >= slow SMA by 1.5% (permille)
EXIT_MOM = 0                   # sell when close falls back to the slow SMA
TREND_SEP = 5                  # fast SMA must clear slow SMA by 0.5% (permille)
OVERBOUGHT = 30                # never chase: skip buys >3.0% above fast SMA

TRAIL = 25                     # trailing stop: 2.5% below peak close since entry
HARD_STOP = 30                 # hard stop: 3.0% below the fill price
TIME_STOP = 96                 # time stop: 96 closes (24h) with faded momentum

COOLDOWN_NORMAL = 4            # candles to wait before re-buying after an exit
COOLDOWN_STOP = 8              # longer wait after a stop-loss exit
CONFIRM = 3                    # setup must hold this many closes in a row

NO_BUY_LAST = 12               # no new buys in the final 12 candles (3h)
BRAKE_SOFT = 20                # >=2.0% portfolio drawdown: no new buys
BRAKE_HARD = 40                # >=4.0% portfolio drawdown: exit positions too

# ---------------------------------------------------------------- helpers


def value_pbtc(qty, price):
    """Value of qty (1e-12 units) at price (pBTC per whole unit), floored."""
    return (qty * price) // PICO


class AssetState:
    """Per-asset price history, position, pending order and exit timers."""

    __slots__ = ("closes", "qty", "fill_price", "peak_close", "held",
                 "cooldown", "pending", "setup")

    def __init__(self):
        self.closes = []       # closes seen so far, pBTC ints
        self.qty = 0           # position, in 1e-12 units (0 = flat)
        self.fill_price = 0    # open the position filled at (pBTC)
        self.peak_close = 0    # highest close since entry (pBTC)
        self.held = 0          # closes held (for the time stop)
        self.cooldown = 0      # closes left before this asset may be bought
        self.pending = None    # ("buy", spend_pbtc) or ("sell", qty) awaiting fill
        self.setup = 0         # consecutive closes the entry setup has held


class Ledger:
    """Mirrors the engine's accounting exactly (integer math, per the rules).

    A pending order fills at the asset's next observed open. Fills are
    applied lazily, when that asset's next line arrives — the only moment
    the bot learns the open. The engine fills before the step's first line;
    the one-line lag this introduces only affects the buy-rejection check
    on other assets' lines within a single step, where a rejected buy is
    harmless (it counts as a hold).
    """

    def __init__(self):
        self.balance = START_BTC
        self.assets = {a: AssetState() for a in ASSETS}
        self.peak_equity = START_BTC

    # -- fills ----------------------------------------------------------
    def apply_fill(self, asset, open_price):
        """Fill asset's pending order at this line's open, if there is one."""
        st = self.assets[asset]
        if st.pending is None:
            return
        kind, arg = st.pending
        st.pending = None
        if kind == "buy":
            spend = arg
            qty = ((spend * FEE_NUM // FEE_DEN) * PICO) // open_price
            if qty <= 0:
                return  # rejected at the fill: takes no BTC
            self.balance -= spend
            st.qty += qty
            st.fill_price = open_price
            st.peak_close = open_price
            st.held = 0
        else:  # "sell"
            qty = arg
            if qty <= 0 or st.qty <= 0:
                return
            qty = min(qty, st.qty)
            proceeds = value_pbtc(qty, open_price) * FEE_NUM // FEE_DEN
            self.balance += proceeds
            st.qty -= qty
            if st.qty == 0:
                st.fill_price = 0
                st.peak_close = 0
                st.held = 0

    # -- equity ---------------------------------------------------------
    def total_holdings(self):
        """E = BTC balance + every position at its latest close, no fee."""
        total = self.balance
        for st in self.assets.values():
            if st.qty and st.closes:
                total += value_pbtc(st.qty, st.closes[-1])
        return total

    def drawdown_permille(self):
        """Current portfolio drawdown from peak equity, in permille."""
        equity = self.total_holdings()
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity <= 0:
            return 0
        return (self.peak_equity - equity) * 1000 // self.peak_equity

    def pending_buy_spend(self):
        """BTC already spoken for by buys waiting to fill."""
        return sum(st.pending[1] for st in self.assets.values()
                   if st.pending is not None and st.pending[0] == "buy")


# ---------------------------------------------------------------- signals


def sma(closes, window):
    """Integer SMA of the last `window` closes (None if not enough data)."""
    if len(closes) < window:
        return None
    return sum(closes[-window:]) // window


def decide(ledger, asset, close, step_index):
    """One decision for this line's asset. Returns ("hold"|"buy"|"sell", pct)."""
    st = ledger.assets[asset]

    # Cooldowns tick down once per candle seen for this asset.
    if st.cooldown > 0:
        st.cooldown -= 1

    fast = sma(st.closes, FAST)
    slow = sma(st.closes, SLOW)
    if fast is None or slow is None:
        return "hold", 0  # still warming up: not enough history to judge

    # Fast SMA six candles ago, for the "trend is rising" confirmation.
    fast_ago = None
    if len(st.closes) >= FAST + MOM_WIN:
        fast_ago = sum(st.closes[-FAST - MOM_WIN:-MOM_WIN]) // FAST

    mom = (close - slow) * 1000 // slow          # permille vs slow SMA
    stretch = (close - fast) * 1000 // fast      # permille vs fast SMA
    drawdown = ledger.drawdown_permille()

    # -- exits first: a position is defended before any new entry is sized.
    if st.qty > 0:
        st.setup = 0
        if close > st.peak_close:
            st.peak_close = close
        st.held += 1
        stop_hit = False
        if close * 1000 <= st.peak_close * (1000 - TRAIL):
            stop_hit = True                     # trailing stop: -2.5% off peak
        elif close * 1000 <= st.fill_price * (1000 - HARD_STOP):
            stop_hit = True                     # hard stop: -3.0% off fill
        if (fast < slow or mom <= EXIT_MOM or stop_hit
                or (st.held >= TIME_STOP and mom <= 0)
                or drawdown >= BRAKE_HARD):
            st.cooldown = COOLDOWN_STOP if stop_hit else COOLDOWN_NORMAL
            st.pending = ("sell", st.qty)
            return "sell", SELL_PCT
        return "hold", 0

    # -- entries: flat, so only a buy (or hold) is possible.
    if st.pending is not None:
        st.setup = 0
        return "hold", 0                       # a buy is already on its way
    if st.cooldown > 0:
        st.setup = 0
        return "hold", 0
    # The price setup must hold for CONFIRM closes in a row before the bot
    # commits: a one-candle noise spike above the averages is not a trend,
    # and in sideways chop the setup rarely survives three closes running.
    price_setup = (fast > slow
                   and (fast - slow) * 1000 // slow >= TREND_SEP
                   and (fast_ago is None or fast > fast_ago)
                   and mom >= ENTRY_MOM
                   and stretch <= OVERBOUGHT)
    if not price_setup:
        st.setup = 0
        return "hold", 0
    st.setup += 1
    if st.setup < CONFIRM:
        return "hold", 0
    if step_index >= 288 - NO_BUY_LAST:
        return "hold", 0                       # too late in the window to start
    if drawdown >= BRAKE_SOFT:
        return "hold", 0                       # drawdown brake: protect the score

    equity = ledger.total_holdings()
    spend = equity * BUY_PCT // 100
    if spend > ledger.balance - ledger.pending_buy_spend():
        return "hold", 0                       # would be rejected: not enough BTC
    st.pending = ("buy", spend)
    return "buy", BUY_PCT


# ---------------------------------------------------------------- main loop


def main():
    ledger = Ledger()
    step_index = -1
    last_t = None
    out = sys.stdout

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            asset = msg["asset"]
            if asset not in ASSETS:
                raise ValueError("unknown asset")
            close = int(msg["close"])
            open_price = int(msg["open"])
            if close <= 0 or open_price <= 0:
                raise ValueError("non-positive price")
        except Exception:
            # A malformed line can never be a candle: answer hold so the
            # run stays alive (exiting early fails the run outright).
            out.write('{"action":"hold"}\n')
            out.flush()
            continue

        t = msg.get("t")
        if t != last_t:
            last_t = t
            step_index += 1

        try:
            ledger.apply_fill(asset, open_price)
            ledger.assets[asset].closes.append(close)
            action, pct = decide(ledger, asset, close, step_index)
        except Exception:
            action, pct = "hold", 0

        if action == "hold":
            out.write('{"action":"hold"}\n')
        else:
            out.write('{"action":"%s","pct":%d}\n' % (action, pct))
        out.flush()


if __name__ == "__main__":
    main()
