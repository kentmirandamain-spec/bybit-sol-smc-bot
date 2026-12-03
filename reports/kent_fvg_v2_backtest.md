# Kent imbalance variant v2

This repository's `config.yaml` sets `strategy_variant: kent_fvg_v2` and leaves `dry_run: true`. Risk is 5 USDT. A config file with no `strategy_variant` line keeps the original 1h/15m strategy, and the updater does not insert the line. The line that turns the new rules on is `strategy_variant: kent_fvg_v2`.

## How the words were read

- An imbalance is a 3-candle fair value gap on 1h or 4h. It can be used once, the first time a 5m bar trades into it. Trading through the far side still counts as that fill. It is not used again.
- The fill points to the reversal: a bullish gap looks for a bullish 5m change of character, a bearish gap for a bearish one. The hunt lasts 24 five-minute bars after a 1h fill and 48 after a 4h fill. The rule did not set a timeout; leaving a fill armed forever would attach later, unrelated breaks to it.
- The change of character is a 5m **close** beyond the last opposite swing. A wick does not count. Swings are 1-bar fractals, so one candle between a break of structure and this close is enough. There is no minimum-candle filter.
- The limit is the near edge of the last opposite-color 5m candle before that close. The stop is a flat **0.06 USDT** beyond that candle: long stop = candle low − 0.06, short stop = candle high + 0.06. `kent_fvg_v2.buffer` is that number and defaults to 0.06.
- The target is the closer of an unfilled 1h/4h gap beyond the entry in the trade's direction, and the nearest intact closed 1h/4h candle high above a long or candle low below a short. Intact means no later 5m bar has traded through that high or low.
- A fill of an imbalance that confirmed after the one that armed the setup cancels a working limit. If the position is already open, that fill closes the trade at the 5m close. If that same bar also hits the stop or the target, the stop or target is counted instead, because those are traded inside the bar and the new fill is only acted on at the close.

## Data

- Source: **okx** public SOLUSDT 5-minute candles, 2025-11-13 11:30 UTC → 2026-12-03 11:25 UTC. 15m, 1h and 4h are resampled from those bars. The first 20 days are warm-up and cannot count as a reported fill.
- Reported year: 2025-12-03 11:30 UTC → 2026-12-03 11:30 UTC. The last 30 days (2026-11-03 11:30 UTC onward) are the out-of-sample slice of that same year, not a separate download.
- Fees: maker 0.0002 on the limit, taker 0.00055 on the exit, inside 5 USDT, same sizing as `backtest.py`. A win is positive R after fees. **Slippage is not modelled. Funding is not modelled.**
- Both sides use the shipped guards: one position, 15 USDT daily loss, 6 fills a UTC day, pause after 3 losses. Kent closed signals before those guards: 872 kept 839. Shipped strategy 143 kept 143.

## Last 365 days

| Variant | Trades | Win rate | Avg R | Total R | P&L USDT | Profit factor | Max DD R / USDT | Exits TP / SL / invalidation |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Kent v2, stop offset 0.06 USDT | 792 | 36.0% | -0.180 | -142.60 | -713.02 | 0.71 | 152.87 / 764.36 | 211 / 495 / 86 |
| shipped 1h/15m | 135 | 33.3% | -0.117 | -15.85 | -79.26 | 0.84 | 27.70 / 138.50 | 45 / 90 / 0 |

## Last 30 days (out of sample)

| Variant | Trades | Win rate | Avg R | Total R | P&L USDT | Profit factor | Max DD R / USDT | Exits TP / SL / invalidation |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Kent v2, stop offset 0.06 USDT | 61 | 44.3% | +0.102 | +6.21 | +31.04 | 1.19 | 6.51 / 32.56 | 22 / 33 / 6 |
| shipped 1h/15m | 8 | 12.5% | -0.715 | -5.72 | -28.59 | 0.25 | 6.49 / 32.43 | 1 / 7 / 0 |

365-day result for the 0.06 USDT stop: 792 trades, total -142.60R. Shipped strategy: 135 trades, total -15.85R.
Last 30 days, new rules: 61 trades, average +0.102R, total +6.21R, drawdown 6.51R.
Last 30 days, shipped: 8 trades, average -0.715R, total -5.72R, drawdown 6.49R.

## Month by month, 0.06 USDT stop

| Month | Trades | Win rate | Total R |
|---|---:|---:|---:|
| 2025-12 | 58 | 39.7% | +0.35 |
| 2026-01 | 66 | 34.8% | -20.45 |
| 2026-02 | 67 | 40.3% | +4.93 |
| 2026-03 | 73 | 23.3% | -38.57 |
| 2026-04 | 62 | 41.9% | -11.39 |
| 2026-05 | 59 | 33.9% | -16.81 |
| 2026-06 | 69 | 29.0% | -6.37 |
| 2026-07 | 67 | 34.3% | -16.68 |
| 2026-08 | 74 | 33.8% | -25.68 |
| 2026-09 | 63 | 34.9% | -11.49 |
| 2026-10 | 70 | 42.9% | -8.05 |
| 2026-11 | 57 | 45.6% | +8.26 |
| 2026-12 | 7 | 42.9% | -0.65 |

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

## Verdict

Over the last year the new rules lost 142.60R (−713 USDT at 5 USDT per R), against 15.85R (−79 USDT) for the shipped 1h/15m strategy, and the drawdown was 152.87R against 27.70R. Most exits were stops (495) rather than targets (211); 86 open trades were closed because a newer imbalance filled. The last 30 days went the other way (+6.21R versus −5.72R), which is one month and does not undo the year. This repository dry-runs the new rules anyway, and `dry_run: true` means no live orders are sent.

`dry_run` stays true. Existing config files without `strategy_variant` keep the 1h/15m strategy. The line that enables these rules is `strategy_variant: kent_fvg_v2`.
