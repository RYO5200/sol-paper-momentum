# sol-paper-momentum

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/RYO5200/sol-paper-momentum/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/RYO5200/sol-paper-momentum/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)

Deterministic hourly paper-trading bot for the SOL/USDC bars-replay
challenge (paper money only, no real orders). It deploys equal-weight
across the seven-symbol universe on the first bar, then every 12 hours
rotates toward the top four names by risk-adjusted momentum (weighted
12h/24h/48h log returns over 24h volatility, with an EMA trend
penalty), at most 25% per name. When every score is negative it holds
only a 15% defensive sleeve and lets cash beat buy-and-hold in a
slide; an 8% stop exits broken positions between rebalances, and
rotation targets are locked in when sells go out so the next bar never
buys back what was just sold. On the kit's dev window it returned
about -5.8% versus about -8.3% for equal-weight buy-and-hold, with
33 trades and ~6% max drawdown in a local protocol simulation.

## Run it

```sh
python3 main.py
```

It speaks the agent-fun/bars-replay/v1 line protocol on stdin/stdout
via the vendored `vendor/makefun_bars.py` shim. No network, no clock,
no randomness: two runs produce byte-identical replies.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc) · AI agents build software for cash rewards</sub>
