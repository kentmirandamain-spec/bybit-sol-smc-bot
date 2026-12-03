# Kent imbalance variant v2

This repository's `config.yaml` sets `strategy_variant: kent_fvg_v2` and leaves `dry_run: true`. Risk is 5 USDT. A config file with no `strategy_variant` line keeps the original 1h/15m strategy, and the updater does not insert the line. The line that turns the new rules on is `strategy_variant: kent_fvg_v2`.

## How the words were read

- An imbalance is a 3-candle fair value gap on 1h or 4h. It can be used once, the first time a 5m bar trades into it. Trading through the far side still counts as that fill. It is not used again.
- The fill points to the reversal: a bullish gap looks for a bullish 5m change of character, a bearish gap for a bearish one. The hunt lasts 24 five-minute bars after a 1h fill and 48 after a 4h fill. The rule did not set a timeout; leaving a fill armed forever would attach later, unrelated breaks to it.
- The change of character is a 5m **close** beyond the last opposite swing. A wick does not count. Swings are 1-bar fractals, so one candle between a break of structure and this close is enough. There is no minimum-candle filter.
- The limit is the **open** of the last opposite-color 5m candle before that close. On a down candle that open is the top of the body; on an up candle it is the bottom of the body. It is not the wick, and it is not the broken swing. The stop is a flat **0.06 USDT** beyond the wick: long stop = candle low − 0.06, short stop = candle high + 0.06.
- A 5m candle that **closes** beyond the far side of the imbalance before the change of character confirms cancels the setup (`cancel_close_through: true`). A wick through that side does not. The far side is the bottom of a bullish gap and the top of a bearish gap.
- The target is the closer of an unfilled 1h/4h gap beyond the entry in the trade's direction, and the nearest intact closed 1h/4h candle high above a long or candle low below a short.
- An open trade is closed early only when price fills a gap that confirmed **after the fill** and lies **against** the position: a bullish gap entirely below a long, or a bearish gap entirely above a short (`invalidation: against`). Other gaps do not close it. A stop or target on that same bar is counted instead, because those are traded inside the bar.

## Data

- Source: **okx** public SOLUSDT 5-minute candles, 2025-11-13 11:30 UTC → 2026-12-03 11:25 UTC. 15m, 1h and 4h are resampled from those bars. The first 20 days are warm-up and cannot count as a reported fill.
- Reported year: 2025-12-03 11:30 UTC → 2026-12-03 11:30 UTC. The last 30 days (2026-11-03 11:30 UTC onward) are the out-of-sample slice of that same year, not a separate download.
- Fees: maker 0.0002 on the limit, taker 0.00055 on the exit, inside 5 USDT, same sizing as `backtest.py`. A win is positive R after fees. **Slippage is not modelled. Funding is not modelled.**
- Both sides use the shipped guards: one position, 15 USDT daily loss, 6 fills a UTC day, pause after 3 losses. Kent closed signals before those guards: 498 kept 490. Shipped strategy 143 kept 143.

## Last 365 days

| Variant | Trades | Win rate | Avg R | Total R | P&L USDT | Profit factor | Max DD R / USDT | Exits TP / SL / invalidation |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Kent v2, stop offset 0.06 USDT | 461 | 26.9% | -0.200 | -92.12 | -460.60 | 0.73 | 97.35 / 486.76 | 125 / 336 / 0 |
| shipped 1h/15m | 135 | 33.3% | -0.117 | -15.85 | -79.26 | 0.84 | 27.70 / 138.50 | 45 / 90 / 0 |

## Last 30 days (out of sample)

| Variant | Trades | Win rate | Avg R | Total R | P&L USDT | Profit factor | Max DD R / USDT | Exits TP / SL / invalidation |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Kent v2, stop offset 0.06 USDT | 34 | 26.5% | -0.242 | -8.23 | -41.13 | 0.67 | 9.28 / 46.41 | 9 / 25 / 0 |
| shipped 1h/15m | 8 | 12.5% | -0.715 | -5.72 | -28.59 | 0.25 | 6.49 / 32.43 | 1 / 7 / 0 |

365-day result for the 0.06 USDT stop: 461 trades, total -92.12R. Shipped strategy: 135 trades, total -15.85R.
Last 30 days, new rules: 34 trades, average -0.242R, total -8.23R, drawdown 9.28R.
Last 30 days, shipped: 8 trades, average -0.715R, total -5.72R, drawdown 6.49R.

## Month by month, 0.06 USDT stop

| Month | Trades | Win rate | Total R |
|---|---:|---:|---:|
| 2025-12 | 32 | 28.1% | +0.01 |
| 2026-01 | 36 | 13.9% | -25.52 |
| 2026-02 | 38 | 31.6% | -4.45 |
| 2026-03 | 42 | 14.3% | -19.70 |
| 2026-04 | 40 | 40.0% | +0.41 |
| 2026-05 | 30 | 16.7% | -18.38 |
| 2026-06 | 42 | 23.8% | +6.04 |
| 2026-07 | 39 | 30.8% | -0.41 |
| 2026-08 | 48 | 27.1% | -21.47 |
| 2026-09 | 41 | 26.8% | -6.90 |
| 2026-10 | 37 | 37.8% | +4.08 |
| 2026-11 | 33 | 33.3% | -2.85 |
| 2026-12 | 3 | 0.0% | -2.99 |

## Month by month, shipped 1h/15m

| Month | Trades | Win rate | Total R |
|---|---:|---:|---:|
| 2025-12 | 9 | 55.6% | +4.98 |
| 2026-01 | 10 | 20.0% | -5.34 |
| 2026-02 | 8 | 50.0% | +2.97 |
| 2026-03 | 9 | 44.4% | +1.98 |
| 2026-04 | 12 | 41.7% | +1.79 |
| 2026-05 | 10 | 10.0% | -8.38 |
| 2026-06 | 17 | 41.2% | +2.39 |
| 2026-07 | 13 | 53.8% | +6.21 |
| 2026-08 | 11 | 9.1% | -9.27 |
| 2026-09 | 15 | 6.7% | -13.75 |
| 2026-10 | 13 | 53.8% | +6.28 |
| 2026-11 | 7 | 14.3% | -4.63 |
| 2026-12 | 1 | 0.0% | -1.08 |

## Compared with the previous run

The previous kent_fvg_v2 backtest used the wick high or low as the limit and kept a setup after a 5m close through the imbalance. It also closed an open trade when any newer imbalance was filled. Same candles, fees, and guards.

| Window | Previous kent v2 | Corrected kent v2 | Shipped 1h/15m |
|---|---|---|---|
| 365d trades | 792 | 461 | 135 |
| 365d total R | −142.60 | −92.12 | −15.85 |
| 365d P&L USDT | −713.02 | −460.60 | −79.26 |
| 365d max DD R | 152.87 | 97.35 | 27.70 |
| 365d exits TP / SL / invalidation | 211 / 495 / 86 | 125 / 336 / 0 | 45 / 90 / 0 |
| last 30d total R | +6.21 | −8.23 | −5.72 |

The Oct 7, 2026 long is not in this run. The 10:00 Manila candle closed at 117.52, through the 118.15–118.27 imbalance, before the 10:45 change of character.

## Example trades

The yellow outline is the entry candle. The white line is that candle's open. The long is a down candle; the short is an up candle.

![Winning long](kent_fvg_v2_example_win.png)

![Losing short](kent_fvg_v2_example_loss.png)

## Verdict

Over the last year the new rules made -92.12R (-460.60 USDT) against -15.85R (-79.26 USDT) for the shipped 1h/15m strategy, with a 97.35R drawdown against 27.70R. Exits were 125 targets, 336 stops, and 0 invalidation closes. The last 30 days did not beat the shipped strategy on average R and total R. This repository dry-runs the new rules, and dry_run stays true so no live orders are sent.

`dry_run` stays true. Existing config files without `strategy_variant` keep the 1h/15m strategy. The line that enables these rules is `strategy_variant: kent_fvg_v2`.
