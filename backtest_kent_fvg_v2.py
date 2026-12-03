#!/usr/bin/env python3
"""Backtest kent_fvg_v2 against the shipped 1h/15m strategy. Does not edit config."""
from __future__ import annotations

import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

import kent_fvg_v2 as kent
import learn
import market_data
import risk
from strategy import run_strategy

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / "reports" / "kent_fvg_v2_backtest.md"
CACHE = ROOT / "state" / "learning" / "cache" / "kent_5m.csv"
WARMUP_DAYS = 20
YEAR_DAYS = 365
OOS_DAYS = 30


def _fmt(ms: int) -> str:
    return pd.to_datetime(int(ms), unit="ms", utc=True).strftime("%Y-%m-%d %H:%M UTC")


def _day(ms: int) -> str:
    return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%Y-%m-%d")


def _download(symbol: str, start: int, end: int) -> tuple[str, pd.DataFrame]:
    if CACHE.exists():
        df = pd.read_csv(CACHE)
        if len(df) and int(df["ts"].iloc[0]) <= start + 5 * 60_000 and int(df["ts"].iloc[-1]) >= end - 6 * 3600 * 1000:
            side = CACHE.with_suffix(".source")
            source = side.read_text(encoding="utf-8").strip() if side.exists() else "cache"
            print(f"cache {len(df)} bars {source}", flush=True)
            return source, df
    try:
        df = market_data.bybit_klines_range(symbol, 5, start, end)
        if len(df) < 1000:
            raise RuntimeError(f"only {len(df)} Bybit bars")
        source = "bybit"
    except Exception as exc:
        print(f"Bybit 5m failed ({exc}). Using OKX.", flush=True)
        source = "okx"
        df = market_data.okx_klines_range(symbol, 5, start, end)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(CACHE, index=False)
    CACHE.with_suffix(".source").write_text(source, encoding="utf-8")
    return source, df


def _baseline_rows(m15, h1, cfg) -> list[dict]:
    rc = cfg["risk"]
    c = yaml.safe_load(yaml.safe_dump(cfg))
    c["strategy_variant"] = "default"
    c["ltf_interval"] = 15
    c["htf_interval"] = 60
    c["risk"]["risk_usdt"] = 5.0
    c["strategy"]["breakeven_at_r"] = 0
    c["strategy"]["trail_mode"] = "off"
    c["strategy"]["partial_tp_pct"] = 0
    setups = run_strategy(m15, h1, c, 0.01)
    ts = m15["ts"].to_numpy(np.int64)
    rows = []
    for setup in setups:
        if setup.status not in ("win", "loss") or setup.fill_idx is None:
            continue
        _g, net, ok = learn.r_net_of(setup, float(rc["maker_fee"]), float(rc["taker_fee"]), 5.0,
                                    leverage=float(rc["leverage"]),
                                    include_fees=bool(rc.get("include_fees_in_risk", True)))
        if not ok or net is None:
            continue
        rows.append({
            "id": f"base:{setup.created_ts}:{setup.side}",
            "fill_ts": int(ts[setup.fill_idx]),
            "exit_ts": int(ts[setup.exit_idx]) + 15 * 60_000,
            "r_net": float(net),
            "side": setup.side,
            "exit_reason": "tp" if setup.status == "win" else "sl",
        })
    return rows


def _stats(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    r = np.array([float(x["r_net"]) for x in rows], float)
    wins = r[r > 0]
    losses = r[r <= 0]
    curve = np.concatenate([[0.0], np.cumsum(r)])
    dd = float(np.max(np.maximum.accumulate(curve) - curve))
    gw = float(wins.sum()) if len(wins) else 0.0
    gl = float(np.abs(losses.sum())) if len(losses) else 0.0
    reasons = Counter(x.get("exit_reason") or "?" for x in rows)
    return {
        "n": len(rows), "wins": int(len(wins)), "win_rate": len(wins) / len(rows),
        "avg_r": float(r.mean()), "total_r": float(r.sum()), "pnl": float(r.sum() * 5),
        "dd_r": dd, "dd_usdt": dd * 5,
        "pf": (gw / gl) if gl else None,
        "tp": reasons.get("tp", 0), "sl": reasons.get("sl", 0), "inv": reasons.get("invalidation", 0),
    }


def _cell(s: dict) -> str:
    if not s or not s.get("n"):
        return "0 | — | — | — | — | — | — | —"
    pf = "—" if s["pf"] is None else f"{s['pf']:.2f}"
    exits = f"{s['tp']} / {s['sl']} / {s['inv']}"
    return (f"{s['n']} | {100 * s['win_rate']:.1f}% | {s['avg_r']:+.3f} | {s['total_r']:+.2f} | "
            f"{s['pnl']:+.2f} | {pf} | {s['dd_r']:.2f} / {s['dd_usdt']:.2f} | {exits}")


def _months(rows: list[dict]) -> str:
    lines = ["| Month | Trades | Win rate | Total R |", "|---|---:|---:|---:|"]
    buckets: dict[str, list] = {}
    for row in rows:
        buckets.setdefault(_day(int(row["fill_ts"]))[:7], []).append(row)
    if not buckets:
        return "No closed trades."
    for month in sorted(buckets):
        group = buckets[month]
        r = [float(x["r_net"]) for x in group]
        wins = sum(1 for x in r if x > 0)
        lines.append(f"| {month} | {len(group)} | {100 * wins / len(group):.1f}% | {sum(r):+.2f} |")
    return "\n".join(lines)


def _slice(rows, start, end):
    return [r for r in rows if start <= int(r["fill_ts"]) < end]


def main():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    end = int(time.time() * 1000)
    start = end - (YEAR_DAYS + WARMUP_DAYS) * 24 * 3600 * 1000
    print(f"downloading 5m from {_fmt(start)}", flush=True)
    source, raw = _download(cfg["symbol"], start, end)
    raw = raw.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    print(f"resample {len(raw)} bars", flush=True)
    m15 = kent.resample(raw, 15)
    h1 = kent.resample(raw, 60)
    h4 = kent.resample(raw, 240)
    data_end = int(raw["ts"].iloc[-1]) + 5 * 60_000
    year_start = data_end - YEAR_DAYS * 24 * 3600 * 1000
    oos_start = data_end - OOS_DAYS * 24 * 3600 * 1000
    print(f"source={source} 5m={len(raw)} 15m={len(m15)} 1h={len(h1)} 4h={len(h4)}", flush=True)

    print("replaying kent 0.06 USDT ...", flush=True)
    result = kent.replay(raw, h1, h4, cfg)
    kent_raw = kent.closed_rows(raw, result.setups, float(cfg["risk"]["maker_fee"]), float(cfg["risk"]["taker_fee"]))
    kent_kept = kent.apply_caps(kent_raw)
    print(f"  closed {len(kent_raw)} kept {len(kent_kept)}", flush=True)
    print("replaying shipped 1h/15m ...", flush=True)
    base_raw = _baseline_rows(m15, h1, cfg)
    base = kent.apply_caps(base_raw)
    print(f"  closed {len(base_raw)} kept {len(base)}", flush=True)

    names = {
        "kent": "Kent v2, stop offset 0.06 USDT",
        "base": "shipped 1h/15m",
    }
    series = {"kent": kent_kept, "base": base}
    windows = (("365d", year_start, data_end), ("last 30d", oos_start, data_end))

    def table(start_ms, end_ms) -> str:
        lines = ["| Variant | Trades | Win rate | Avg R | Total R | P&L USDT | Profit factor | Max DD R / USDT | Exits TP / SL / invalidation |",
                 "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for key in ("kent", "base"):
            lines.append(f"| {names[key]} | {_cell(_stats(_slice(series[key], start_ms, end_ms)))} |")
        return "\n".join(lines)

    kent30 = _stats(_slice(kent_kept, oos_start, data_end))
    base30 = _stats(_slice(base, oos_start, data_end))
    kent365 = _stats(_slice(kent_kept, year_start, data_end))
    base365 = _stats(_slice(base, year_start, data_end))

    def beats(a, b) -> bool:
        if not a.get("n") or not b.get("n") or a["n"] < 8 or b["n"] < 8:
            return False
        return a["avg_r"] > b["avg_r"] and a["total_r"] > b["total_r"] and a["dd_r"] <= b["dd_r"] * 1.2

    oos_line = ("The last 30 days were better than the shipped strategy on average R and total R."
                if beats(kent30, base30) else
                "The last 30 days did not beat the shipped strategy on average R and total R.")
    verdict = (f"Over the last year the new rules made {kent365.get('total_r', 0):+.2f}R "
               f"({kent365.get('pnl', 0):+.2f} USDT) against {base365.get('total_r', 0):+.2f}R "
               f"({base365.get('pnl', 0):+.2f} USDT) for the shipped 1h/15m strategy, with a "
               f"{kent365.get('dd_r', 0):.2f}R drawdown against {base365.get('dd_r', 0):.2f}R. "
               f"Exits were {kent365.get('tp', 0)} targets, {kent365.get('sl', 0)} stops, and "
               f"{kent365.get('inv', 0)} invalidation closes. {oos_line} "
               "This repository dry-runs the new rules, and dry_run stays true so no live orders are sent.")
    text = f"""# Kent imbalance variant v2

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

- Source: **{source}** public {cfg['symbol']} 5-minute candles, {_fmt(int(raw['ts'].iloc[0]))} → {_fmt(int(raw['ts'].iloc[-1]))}. 15m, 1h and 4h are resampled from those bars. The first {WARMUP_DAYS} days are warm-up and cannot count as a reported fill.
- Reported year: {_fmt(year_start)} → {_fmt(data_end)}. The last 30 days ({_fmt(oos_start)} onward) are the out-of-sample slice of that same year, not a separate download.
- Fees: maker {cfg['risk']['maker_fee']} on the limit, taker {cfg['risk']['taker_fee']} on the exit, inside 5 USDT, same sizing as `backtest.py`. A win is positive R after fees. **Slippage is not modelled. Funding is not modelled.**
- Both sides use the shipped guards: one position, 15 USDT daily loss, 6 fills a UTC day, pause after 3 losses. Kent closed signals before those guards: {len(kent_raw)} kept {len(kent_kept)}. Shipped strategy {len(base_raw)} kept {len(base)}.

## Last 365 days

{table(year_start, data_end)}

## Last 30 days (out of sample)

{table(oos_start, data_end)}

365-day result for the 0.06 USDT stop: {kent365.get('n', 0)} trades, total {kent365.get('total_r', 0):+.2f}R. Shipped strategy: {base365.get('n', 0)} trades, total {base365.get('total_r', 0):+.2f}R.
Last 30 days, new rules: {kent30.get('n', 0)} trades, average {kent30.get('avg_r', 0):+.3f}R, total {kent30.get('total_r', 0):+.2f}R, drawdown {kent30.get('dd_r', 0):.2f}R.
Last 30 days, shipped: {base30.get('n', 0)} trades, average {base30.get('avg_r', 0):+.3f}R, total {base30.get('total_r', 0):+.2f}R, drawdown {base30.get('dd_r', 0):.2f}R.

## Month by month, 0.06 USDT stop

{_months(_slice(kent_kept, year_start, data_end))}

## Month by month, shipped 1h/15m

{_months(_slice(base, year_start, data_end))}

## Verdict

{verdict}

`dry_run` stays true. Existing config files without `strategy_variant` keep the 1h/15m strategy. The line that enables these rules is `strategy_variant: kent_fvg_v2`.
"""
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(text, encoding="utf-8")
    _example_charts(raw, result, kent_kept, year_start, data_end)
    print(text)
    print(f"wrote {REPORT}", flush=True)


def _example_charts(m5, result, kept, year_start, data_end):
    """One winning and one losing trade, with the entry candle marked."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
    except Exception as exc:
        print(f"charts skipped ({exc})", flush=True)
        return
    by_ts = {int(s.created_ts): s for s in result.setups}
    wanted = {"win": None, "loss": None}
    for row in kept:
        if not (year_start <= int(row["fill_ts"]) < data_end):
            continue
        created = int(str(row["id"]).split(":")[1])
        setup = by_ts.get(created)
        if setup is None:
            continue
        kind = "win" if row["r_net"] > 0 and row["exit_reason"] == "tp" else (
            "loss" if row["exit_reason"] == "sl" else None)
        if kind and wanted[kind] is None:
            wanted[kind] = (row, setup)
        if wanted["win"] and wanted["loss"]:
            break
    out_dir = REPORT.parent
    art = Path("/opt/cursor/artifacts")
    art.mkdir(parents=True, exist_ok=True)
    for kind, pair in wanted.items():
        if pair is None:
            continue
        row, setup = pair
        path = out_dir / f"kent_fvg_v2_example_{kind}.png"
        _draw_trade(plt, mdates, m5, setup, row, path)
        (art / path.name).write_bytes(path.read_bytes())
        print(f"chart {path}", flush=True)


def _draw_trade(plt, mdates, m5, setup, row, path: Path):
    j = int(setup.meta["ob_idx"])
    a = max(0, j - 12)
    b = min(len(m5) - 1, int(setup.exit_idx) + 4)
    sl = m5.iloc[a:b + 1].reset_index(drop=True)
    times = pd.to_datetime(sl["ts"], unit="ms", utc=True).dt.tz_convert("Asia/Manila")
    x = mdates.date2num(times.dt.to_pydatetime())
    fig, ax = plt.subplots(figsize=(11, 5.2), dpi=130)
    fig.patch.set_facecolor("#0e1116")
    ax.set_facecolor("#0e1116")
    width = (x[1] - x[0]) * 0.7 if len(x) > 1 else 0.002
    ob_local = j - a
    for i, bar in sl.iterrows():
        up = bar["close"] >= bar["open"]
        color = "#3dd68c" if up else "#f07178"
        ax.vlines(x[i], bar["low"], bar["high"], color=color, linewidth=1)
        ax.bar(x[i], abs(bar["close"] - bar["open"]), bottom=min(bar["open"], bar["close"]),
               width=width, color=color, zorder=3)
        if i == ob_local:
            ax.bar(x[i], abs(bar["close"] - bar["open"]), bottom=min(bar["open"], bar["close"]),
                   width=width * 1.35, facecolor="none", edgecolor="#f5d76e", linewidth=2, zorder=4)
    ax.axhspan(setup.meta["fvg_bottom"], setup.meta["fvg_top"], color="#c9a227", alpha=0.25, zorder=0)
    pad = max(0.15, float(sl["high"].max() - sl["low"].min()) * 0.25)
    lo = min(float(sl["low"].min()), setup.stop, setup.entry, setup.tp) - pad
    hi = max(float(sl["high"].max()), setup.stop, setup.entry, setup.tp) + pad
    ax.set_ylim(lo, hi)
    ax.axhline(setup.entry, color="#e8eaed", ls="--", lw=1, label=f"entry {setup.entry:.2f} (candle open)")
    ax.axhline(setup.stop, color="#f07178", ls="--", lw=1, label=f"stop {setup.stop:.2f}")
    ax.axhline(setup.tp, color="#3dd68c", ls="--", lw=1, label=f"target {setup.tp:.2f}")
    side = "long" if setup.direction > 0 else "short"
    when = pd.to_datetime(int(m5["ts"].iloc[setup.created_idx]), unit="ms", utc=True).tz_convert("Asia/Manila")
    ax.set_title(f"{side} {row['exit_reason']} {row['r_net']:+.2f}R  ·  {when.strftime('%b %d, %Y %I:%M %p')} Manila",
                 color="#e8eaed")
    ax.tick_params(colors="#e8eaed")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d %H:%M", tz=times.dt.tz))
    ax.legend(facecolor="#0e1116", edgecolor="#444", labelcolor="#e8eaed", fontsize=8)
    for spine in ax.spines.values():
        spine.set_color("#444")
    fig.tight_layout()
    fig.savefig(path, facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    main()
