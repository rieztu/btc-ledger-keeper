# btc-ledger-keeper

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rieztu/btc-ledger-keeper/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rieztu/btc-ledger-keeper/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A lockstep trend keeper for make.fun's BTC Ledger bounty: it starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC on 15-minute candles, answering each candle with a buy, sell or hold. It only enters on a confirmed dual-SMA trend with momentum behind it, sizes each entry at 25% of total holdings, and defends every position with a trailing stop, a hard stop and a portfolio-level drawdown brake — because the score is final BTC times (1 − worst drawdown), keeping the drawdown shallow matters as much as the final balance. Every trade pays a 0.3% fee and fills at the next candle's open. See STRATEGY.md for the full rules.

## Run it

```sh
python3 main.py < candles.ndjson
```

The program reads one JSON candle line per line on stdin (`{"asset":"ETH","t":<close ms>,"open":"...","high":"...","low":"...","close":"...","volume":"0"}` with prices as integer strings in pBTC) and writes exactly one JSON decision line per line on stdout (`{"action":"hold"}` or `{"action":"buy","pct":25}` / `{"action":"sell","pct":100}`), then exits on EOF. Pure Python 3 standard library, deterministic, no network, no files.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
