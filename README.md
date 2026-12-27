# Meridian Perp Balance

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/giiordi/predicted-perps-week-01/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/giiordi/predicted-perps-week-01/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

A long-biased, tiny-slice crypto perpetuals bot racing live (paper) on
[predicted.gg](https://predicted.gg) for make.fun's
[predicted-perps-week-01](https://make.fun/bounty/predicted-perps-week-01)
— seven days, ranked by annualized MPPM at gamma = 10.

## Strategy

Gamma 10 charges roughly `(gamma/2) * sigma^2` for variance, so size is
the enemy and steadiness is the edge. The entrant's directional call is
long, so the bot is long-only:

- **Universe:** BTC, ETH and SOL perpetuals
  (`<BASE>-PERP.HYPERLIQUID`, `asset_class: "crypto"`). Spot symbols are
  refused in code, keeping `out_of_class_fills == 0`.
- **Tiny slices:** target long weights of 2.5% / 2.0% / 1.5% of equity
  (6% gross, hard cap 10%), each leg entered in equal slices to average
  the entry price. One order never exceeds 3% of equity — far under the
  venue's 25% cap and nowhere near liquidation territory.
- **No shorts:** sells only reduce an existing long (flatten/rebalance).
- **Volatility throttle:** recent large moves scale exposure down to a
  quarter, because variance is what gamma 10 punishes.
- **Drawdown brake:** a 2% equity slip from peak flattens everything.
- **Tagging:** every race order carries
  `client_order_id = mf1.<commit8>.<n>` with a monotonic counter.

`main.py` is the sandbox entrypoint: it copies `PREDICTED.json` (the
bind-by-receipt file linking this repo to the fresh predicted.gg agent)
to `/output/PREDICTED.json`, byte-identical on every run. `bind.py`
places the far-below-touch resting bind order and writes that file.
`bot.py` is the live trader; it runs outside the sandbox on the
entrant's own machine.

## Run it

```sh
python3 -m unittest -v                       # offline tests
COMMIT8=<first8-of-submitted-commit> python3 bot.py          # dry run
CT_API_KEY=<agent-key> COMMIT8=<first8> python3 bot.py --live --rounds 2
```

The API key comes from the environment only and is never committed.

## License

MIT — see [LICENSE](LICENSE).

Referral: v0wjehd6
