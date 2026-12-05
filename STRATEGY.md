# STRATEGY.md — BTC Ledger trend keeper

## What the bot does

A lockstep trend follower for the make.fun `btc-ledger/v1` harness. It starts
with 1 BTC of paper money and trades ETH, SOL and RAY quoted in BTC on
15-minute candles. It reads one JSON candle line per line on stdin and answers
each line with exactly one JSON decision (`hold`, or `buy`/`sell` with a `pct`
of total holdings), then exits on EOF. Every trade pays a 0.3% fee and fills at
the asset's next candle open.

## Why this shape

The score is **final BTC × (1 − worst drawdown)**. A bot that gains 5% while
suffering a 10% drawdown scores ≈ 0.9975 — worse than never trading (1.0).
So the strategy is built around two ideas:

1. **Trade rarely, only on confirmed trend.** Alt/BTC ratios chop sideways
   most of the time; each round trip costs ~0.6% in fees plus the gap to the
   next open. Only a real multi-hour trend clears that bar.
2. **Cut losers fast and cap portfolio drawdown.** The score's drawdown term
   punishes every dip from the equity peak, so exits are mechanical and the
   bot stops opening new trades while the portfolio is under water.

## Entry (buy 25% of total holdings)

Per asset, all of the following must hold, using only closes already seen:

- At least 36 closes of history (9h warm-up; before that the bot holds).
- Fast SMA (12 closes, 3h) above slow SMA (36 closes, 9h) **by at least
  0.5%**, and the fast SMA is rising versus 6 closes ago — the trend is up
  and strengthening. The separation requirement is what keeps the bot out
  of sideways chop, where the two averages hover together.
- Momentum: close at least **1.5% above** the slow SMA — the move is big
  enough to beat the fee, not noise.
- Not overbought: close at most **3.0% above** the fast SMA — never chase a
  vertical spike; a spike usually mean-reverts into the next open.
- No position and no pending order in this asset; cooldown expired.
- Portfolio drawdown below **2.0%** from peak equity (drawdown brake).
- Not in the final 12 candles of the window — a trade opened there has no
  time to work before the end liquidation.

Size is fixed at 25% of total holdings, so at most three positions can be
open and the bot is never all-in on one asset. A buy the engine would reject
(spend above the BTC balance minus pending buys) is not issued.

## Exit (sell 100% — always closes the whole position)

Any one of these closes the position:

- **Trend break:** fast SMA crosses below slow SMA, or momentum falls back
  to the slow SMA (close at or below it) — the trend's edge is gone, so the
  bot banks the move instead of waiting for it to turn negative.
- **Trailing stop:** close 2.5% below the highest close since entry.
- **Hard stop:** close 3.0% below the fill price.
- **Time stop:** held 96 closes (24h) with momentum at or below zero.
- **Portfolio brake:** portfolio drawdown at or above **4.0%** — the asset's
  position is exited on its own line (each line can only decide its own
  asset, so a broad sell-off unwinds asset by asset as their lines arrive).

After an exit the asset cools down for 4 candles (8 after a stop-loss exit)
before it may be bought again, to stop whipsaw re-entries from eating fees.

## End of window

The bot does not force-exit near the close. The harness liquidates any
position still held at the latest close with the same 0.3% fee a manual sell
would pay, so holding to the end costs no extra fee and avoids gap risk
between the last close and a next open that never comes (an order decided
on the last step does not fill). Positions are therefore exited only on
signal; whatever is still open is left to the harness's closing sale.

## Ledger: how the bot tracks itself

The bot mirrors the engine's accounting in exact integer arithmetic (pBTC
for BTC, 10^-12 units for quantities, `floor` everywhere, fee 9970/10000):

- A pending buy/sell fills at the asset's next observed open — the only
  moment the bot learns that open. Fills are applied lazily per asset when
  its next line arrives.
- Total holdings E = BTC balance + positions at latest closes, no fee.
- Equity peak and current drawdown are updated on every line; they drive
  the two drawdown brakes.
- **Assumption:** if an asset has no candle at the next step, its pending
  order is assumed to fill at that asset's next available open (the rules
  say such an order "does not fill" at the missing step, without saying it
  is cancelled). Missing candles are rare (over 2% of steps the window is
  not graded at all), and the bot never issues a second order for an asset
  while one is pending, so the exposure is minimal.

## What it does NOT do

- No lookahead: every signal uses closes up to and including the current
  line only.
- No randomness, no clock, no network, no files: two runs on the same
  candles produce byte-identical answers (the harness runs each entry
  twice and requires this).
- No volume signal: the recordings carry no volume (always `"0"`).
- No martingale, no averaging down, no leverage. Losers are cut, never fed.

## Parameters

All constants live at the top of `main.py` and are round, principled
numbers — none was fitted to any dataset (no candles were available while
building; the final window is recorded after entries close). The intent is a
robust trend rule, not a curve-fit: fast/slow 12/36, entry +1.5% with 0.5%
trend separation and 3-close confirmation, exit at momentum 0, overbought
+3.0%, trailing −2.5%, hard stop −3.0%, time stop 96 closes, cooldowns 4/8,
brakes 2.0%/4.0%, buy size 25%, no buys in the last 12 candles. Local
replay testing on synthetic candles (from-spec engine, 288 steps x 3
assets) gave, for the final configuration: trend + reversal final 1.009
BTC / score 1.000 / DD 0.9%; crash + recovery final 1.267 / score 1.264 /
DD 0.2%; flat 1.000 exactly with zero trades; sideways chop is the weak
regime (final 0.979 / score 0.957 / DD 2.3% — a few false entries in pure
noise, each costing roughly the round-trip fee). A 10-variant sweep over 5
seeds per scenario moved the mean score by under 0.005, so the parameters
were kept at the principled values rather than tuned to the synthetic
data; the honest expectation is a score near 1.0 in chop and well above it
if the final 72h window trends.

## Failure behaviour

- One output line per input line, nothing else on stdout, ever.
- A malformed line (bad JSON, unknown asset, non-positive price) is
  answered with `hold` so the run stays alive; exiting early fails the run.
- Any unexpected error on one line is answered with `hold` and the loop
  continues. Nothing is ever written to stderr in normal operation.
