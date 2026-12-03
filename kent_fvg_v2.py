"""Kent's imbalance variant. Off unless strategy_variant is kent_fvg_v2.

The default 1h/15m strategy is untouched. This variant is dry-run only: the
bot will not place live orders with it. Risk is forced to 5 USDT.

Rules, including the choices the wording left open:

- An imbalance is a 3-candle fair value gap on 1h or 4h. It is known at the
  close of the third candle and is usable only until the first later 5m bar
  trades into it. That first trade is the fill, whether or not price goes
  through the far side. A filled gap is never used again.
- Bullish gap filled -> look for a bullish 5m change of character. Bearish
  gap filled -> bearish change of character. The hunt lasts 24 five-minute
  bars after a 1h fill and 48 after a 4h fill. Kent did not set a timeout;
  these match the earlier study so a fill does not stay armed for days.
- The change of character is a 5m CLOSE beyond the last opposite 1-bar
  fractal swing (close above a swing high for longs, below a swing low for
  shorts). A wick through that level does not count. Swings use one bar on
  each side, so a single candle between a break of structure and the change
  of character is enough. There is no minimum-candle filter.
- The limit is the open of the last opposite-color 5m candle before that
  close. On a down candle the open is the top of the body; on an up candle
  it is the bottom of the body. The wick high or low is not the limit, and
  neither is the broken swing. The order can fill only on a later bar.
- The stop is the wick extreme of that same candle plus a flat 0.06 USDT.
  Long: stop = candle low − 0.06. Short: stop = candle high + 0.06.
  ``kent_fvg_v2.buffer`` is that offset and defaults to 0.06.
- If ``cancel_close_through`` is true (the default), a 5m candle that
  CLOSES beyond the far side of the imbalance before the change of character
  confirms cancels the setup. A wick through the far side does not. The
  far side of a bullish gap is its bottom; of a bearish gap, its top.
- While a position is open, ``invalidation: against`` (the default) closes
  it only when price fills a gap that confirmed after the fill and sits
  against the trade: a bullish gap entirely below a long, or a bearish gap
  entirely above a short. Other gaps do not close the trade.
- The target is the closer of: the near edge of an unfilled 1h/4h gap beyond
  the entry in the trade direction, and the nearest intact closed 1h/4h
  candle high above a long (or candle low below a short). Intact means no
  later 5m bar has traded through it. The level is never a guess past those.
- While a limit is working, a fill of an imbalance that confirmed after the
  one that armed the setup cancels the limit. While a position is open, that
  same event closes the trade at the 5m close. A stop or target on that bar
  is assumed to happen first, because those are intrabar and the new fill is
  only acted on at the close.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import risk
import smc
from strategy import Setup

RISK_USDT = 5.0


@dataclass
class Imbalance:
    tf: str
    direction: int
    top: float
    bottom: float
    confirm_ts: int
    state: str = "open"


@dataclass
class CandleLevel:
    kind: str
    price: float
    confirm_ts: int
    start_idx: int


@dataclass
class ReplayResult:
    setups: list = field(default_factory=list)
    skipped_no_target: int = 0
    skipped_no_ob: int = 0
    skipped_size: int = 0
    skipped_entry: int = 0


def resample(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Clock-aligned buckets. A bucket missing a base bar is dropped."""
    if df.empty:
        return df.copy()
    work = df.sort_values("ts").drop_duplicates("ts").copy()
    width = minutes * 60_000
    bucket = (work["ts"].to_numpy(np.int64) // width) * width
    work["bucket"] = bucket
    grouped = work.groupby("bucket", sort=True)
    out = pd.DataFrame({
        "ts": grouped["ts"].min().to_numpy(),
        "open": grouped["open"].first().to_numpy(),
        "high": grouped["high"].max().to_numpy(),
        "low": grouped["low"].min().to_numpy(),
        "close": grouped["close"].last().to_numpy(),
        "volume": grouped["volume"].sum().to_numpy(),
    })
    base = int(work["ts"].diff().median()) if len(work) > 2 else width
    expected = max(1, int(round(width / base)))
    counts = grouped.size().to_numpy()
    return out[counts >= expected].reset_index(drop=True)


def find_imbalances(df: pd.DataFrame, tf: str, minutes: int) -> list[Imbalance]:
    if len(df) < 3:
        return []
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    ts = df["ts"].to_numpy(np.int64)
    width = minutes * 60_000
    out = []
    for i in range(2, len(df)):
        if low[i] > high[i - 2]:
            out.append(Imbalance(tf, +1, float(low[i]), float(high[i - 2]), int(ts[i]) + width))
        elif high[i] < low[i - 2]:
            out.append(Imbalance(tf, -1, float(low[i - 2]), float(high[i]), int(ts[i]) + width))
    return out


def zone_relation(gap: Imbalance, high: float, low: float) -> str:
    """through = far side traded, tap = traded into the gap, none = untouched."""
    if gap.direction > 0:
        if low <= gap.bottom:
            return "through"
        if low <= gap.top:
            return "tap"
        return "none"
    if high >= gap.top:
        return "through"
    if high >= gap.bottom:
        return "tap"
    return "none"


def filled(gap: Imbalance, high: float, low: float) -> bool:
    return zone_relation(gap, high, low) != "none"


def stop_offset(size: float = 0.06) -> float:
    """Flat price offset beyond the entry candle. 0.06 means 0.06 USDT."""
    return float(size)


def entry_and_stop(direction: int, open_, high, low, j: int, buffer: float) -> tuple[float, float]:
    """Limit at the body open. Stop at the wick extreme plus the flat buffer.

    A down candle's open is the top of its body, so a long buys there.
    An up candle's open is the bottom of its body, so a short sells there.
    """
    if direction > 0:
        return float(open_[j]), float(low[j]) - buffer
    return float(open_[j]), float(high[j]) + buffer


def closes_beyond(gap: Imbalance, close: float) -> bool:
    """True when the candle close is past the far side of the gap. Wicks do not count."""
    if gap.direction > 0:
        return close < gap.bottom
    return close > gap.top


def is_against(direction: int, gap: Imbalance, entry: float) -> bool:
    """A newly filled gap that is a move back against an open trade."""
    if direction > 0:
        return gap.direction > 0 and gap.top < entry
    return gap.direction < 0 and gap.bottom > entry


def last_opposing_candle(direction: int, t: int, open_: np.ndarray, close: np.ndarray,
                         lookback: int) -> int | None:
    stop_at = max(-1, t - 1 - lookback)
    for j in range(t - 1, stop_at, -1):
        if direction > 0 and close[j] < open_[j]:
            return j
        if direction < 0 and close[j] > open_[j]:
            return j
    return None


def _range_op(values: np.ndarray, how: str):
    n = len(values)
    if n == 0:
        def query(i, j):
            return np.nan
        return query
    kmax = int(np.log2(n)) + 1
    table = np.empty((kmax, n), dtype=float)
    table[0] = values
    combine = np.maximum if how == "max" else np.minimum
    for k in range(1, kmax):
        span = 1 << (k - 1)
        length = n - (1 << k) + 1
        if length <= 0:
            break
        table[k, :length] = combine(table[k - 1, :length], table[k - 1, span:span + length])
    logs = np.floor(np.log2(np.arange(1, n + 1))).astype(int)

    def query(i, j):
        if j < i:
            return np.nan
        k = int(logs[j - i])
        return float(combine(table[k, i], table[k, j - (1 << k) + 1]))
    return query


def candle_levels(df: pd.DataFrame, minutes: int, m5_close: np.ndarray) -> list[CandleLevel]:
    if df.empty:
        return []
    ts = df["ts"].to_numpy(np.int64)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    width = minutes * 60_000
    out = []
    for i in range(len(df)):
        confirm = int(ts[i]) + width
        start = int(np.searchsorted(m5_close, confirm, side="right"))
        out.append(CandleLevel("high", float(high[i]), confirm, start))
        out.append(CandleLevel("low", float(low[i]), confirm, start))
    return out


def _intact(level: CandleLevel, now_idx: int, qmax, qmin) -> bool:
    if level.start_idx > now_idx:
        return True
    if level.kind == "high":
        return qmax(level.start_idx, now_idx) < level.price
    return qmin(level.start_idx, now_idx) > level.price


def take_profit(direction: int, entry: float, now: int, now_idx: int, gaps: list[Imbalance],
                levels: list[CandleLevel], qmax, qmin, skip: Imbalance | None = None) -> float | None:
    """Closer of an unfilled gap ahead of the trade and an intact HTF candle extreme."""
    prices = []
    for gap in gaps:
        if gap is skip or gap.state != "open" or gap.confirm_ts > now:
            continue
        if direction > 0 and gap.bottom > entry:
            prices.append(gap.bottom)
        elif direction < 0 and gap.top < entry:
            prices.append(gap.top)
    for level in levels:
        if level.confirm_ts > now or not _intact(level, now_idx, qmax, qmin):
            continue
        if direction > 0 and level.kind == "high" and level.price > entry:
            prices.append(level.price)
        elif direction < 0 and level.kind == "low" and level.price < entry:
            prices.append(level.price)
    if not prices:
        return None
    return min(prices) if direction > 0 else max(prices)


def _utc_day(ms: int) -> str:
    return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%Y-%m-%d")


def apply_caps(rows: list[dict], max_daily_r: float = 3.0, max_trades_per_day: int = 6,
               max_consecutive_losses: int = 3) -> list[dict]:
    """Same guards as the shipped bot: one position, 15 USDT, 6 fills, 3-loss pause."""
    kept = []
    open_until = 0
    day_r: dict[str, float] = {}
    day_n: dict[str, int] = {}
    streak = 0
    streak_day = ""
    blocked_day = None
    ordered = sorted(rows, key=lambda r: (int(r["fill_ts"]), str(r["id"])))
    for row in ordered:
        start = int(row["fill_ts"])
        exit_ts = int(row["exit_ts"])
        if start < open_until:
            continue
        fill_day = _utc_day(start)
        if fill_day != streak_day:
            streak_day = fill_day
            streak = 0
            if blocked_day != fill_day:
                blocked_day = None
        if max_daily_r and day_r.get(fill_day, 0.0) <= -float(max_daily_r):
            continue
        if max_trades_per_day and day_n.get(fill_day, 0) >= int(max_trades_per_day):
            continue
        if blocked_day == fill_day:
            continue
        kept.append(row)
        day_n[fill_day] = day_n.get(fill_day, 0) + 1
        rnet = float(row["r_net"])
        exit_day = _utc_day(exit_ts)
        day_r[exit_day] = day_r.get(exit_day, 0.0) + rnet
        if exit_day != fill_day:
            streak = 0
            streak_day = exit_day
        if rnet > 0:
            streak = 0
        else:
            streak += 1
            if max_consecutive_losses and streak >= int(max_consecutive_losses):
                blocked_day = exit_day
                streak = 0
        open_until = exit_ts
    return kept


def _opts(cfg: dict) -> dict:
    raw = dict(cfg.get("kent_fvg_v2") or {})
    rc = cfg.get("risk") or {}
    return {
        "buffer": float(raw.get("buffer", 0.06)),
        "cancel_close_through": bool(raw.get("cancel_close_through", True)),
        "invalidation": str(raw.get("invalidation") or "against"),
        "choch_bars_1h": int(raw.get("choch_bars_1h", 24)),
        "choch_bars_4h": int(raw.get("choch_bars_4h", 48)),
        "ob_lookback": int(raw.get("ob_lookback", 20)),
        "entry_expiry_bars": int(raw.get("entry_expiry_bars", 12)),
        "maker": float(rc.get("maker_fee", 0.0002)),
        "taker": float(rc.get("taker_fee", 0.00055)),
        "leverage": float(rc.get("leverage", 5)),
    }


def _tick_toward(direction: int, price: float, tick: float = 0.01) -> float:
    steps = price / tick
    steps = math.floor(steps + 1e-9) if direction > 0 else math.ceil(steps - 1e-9)
    return round(steps * tick, 10)


def _build(gap: Imbalance, t: int, now: int, o, h, l, c, ts, gaps, levels, qmax, qmin,
           opt, result: ReplayResult) -> Setup | None:
    direction = gap.direction
    j = last_opposing_candle(direction, t, o, c, opt["ob_lookback"])
    if j is None:
        result.skipped_no_ob += 1
        return None
    entry_raw, stop_raw = entry_and_stop(direction, o, h, l, j, stop_offset(opt["buffer"]))
    entry = risk.round_price(entry_raw, 0.01)
    stop = risk.round_stop_away(entry, stop_raw, 0.01)
    close = float(c[t])
    pullback = (direction > 0 and stop < entry < close) or (direction < 0 and stop > entry > close)
    if not pullback:
        result.skipped_entry += 1
        return None
    target = take_profit(direction, entry, now, t, gaps, levels, qmax, qmin, gap)
    if target is None:
        result.skipped_no_target += 1
        return None
    tp = _tick_toward(direction, target)
    if (direction > 0 and tp <= entry) or (direction < 0 and tp >= entry):
        result.skipped_no_target += 1
        return None
    sized = risk.position_size(entry, stop, RISK_USDT, risk.InstrumentRules(), opt["leverage"], True,
                               opt["maker"], opt["taker"])
    if not sized.ok:
        result.skipped_size += 1
        return None
    return Setup(
        created_idx=t, created_ts=int(ts[t]), direction=direction, entry=entry, stop=stop, tp=tp,
        expiry_idx=t + opt["entry_expiry_bars"],
        reason=f"{'bull' if direction > 0 else 'bear'} {gap.tf} imbalance filled + 5m close beyond structure",
        meta={
            "ob_top": float(h[j]), "ob_bottom": float(l[j]),
            "fvg_top": gap.top, "fvg_bottom": gap.bottom,
            "planned_rr": round(abs(tp - entry) / abs(entry - stop), 4),
            "source_tf": gap.tf, "buffer": opt["buffer"],
            "trigger_confirm": gap.confirm_ts, "ob_idx": j, "ob_open": float(o[j]),
            "exit_reason": None,
        },
    )


def _sl_tp(st: Setup, t: int, high: np.ndarray, low: np.ndarray) -> bool:
    """Apply stop and target. Returns True when the trade is finished."""
    d = st.direction
    if st.status == "pending":
        if t > st.expiry_idx:
            st.status = "expired"
            return True
        reached_tp = (d > 0 and high[t] >= st.tp) or (d < 0 and low[t] <= st.tp)
        touched = (d > 0 and low[t] <= st.entry) or (d < 0 and high[t] >= st.entry)
        if reached_tp and not touched:
            st.status = "invalidated"
            st.meta["exit_reason"] = "missed"
            return True
        if not touched:
            return False
        st.status = "filled"
        st.fill_idx = t
        st.initial_stop = st.stop
    if st.status != "filled":
        return st.status in ("win", "loss", "invalidated", "expired")
    hit_sl = (d > 0 and low[t] <= st.stop) or (d < 0 and high[t] >= st.stop)
    hit_tp = (d > 0 and high[t] >= st.tp) or (d < 0 and low[t] <= st.tp)
    if st.fill_idx == t:
        hit_tp = False
    if hit_sl:
        st.status, st.exit_idx, st.exit_price = "loss", t, st.stop
        st.meta["exit_reason"] = "sl"
        return True
    if hit_tp:
        st.status, st.exit_idx, st.exit_price = "win", t, st.tp
        st.meta["exit_reason"] = "tp"
        return True
    return False


def selected_variant(cfg: dict | None) -> str:
    """Missing or blank strategy_variant keeps the original 1h/15m strategy."""
    if not cfg:
        return "default"
    value = cfg.get("strategy_variant")
    if value is None or str(value).strip() == "":
        return "default"
    return str(value).strip()


def replay(m5: pd.DataFrame, h1: pd.DataFrame, h4: pd.DataFrame, cfg: dict) -> ReplayResult:
    opt = _opts(cfg)
    m5 = m5.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    o = m5["open"].to_numpy(float)
    h = m5["high"].to_numpy(float)
    l = m5["low"].to_numpy(float)
    c = m5["close"].to_numpy(float)
    ts = m5["ts"].to_numpy(np.int64)
    close_ts = ts + 5 * 60_000
    qmax = _range_op(h, "max")
    qmin = _range_op(l, "min")
    choch: dict[int, list[int]] = {}
    # 1-bar fractals: a close beyond the swing is a change of character even
    # when only one candle sits between the prior break and this one.
    for br in smc.analyze(m5, 1, 1, 10_000).breaks:
        if br.kind == "CHoCH":
            choch.setdefault(br.idx, []).append(br.direction)

    gaps = find_imbalances(h1, "1h", 60) + find_imbalances(h4, "4h", 240)
    gaps.sort(key=lambda g: (g.confirm_ts, 0 if g.tf == "4h" else 1))
    levels = candle_levels(h1, 60, close_ts) + candle_levels(h4, 240, close_ts)
    result = ReplayResult()
    cursor = 0
    hunt: dict | None = None
    active: Setup | None = None

    def newer_filled(born: int) -> bool:
        for gap in gaps[:cursor]:
            if gap.confirm_ts <= born or gap.state != "open":
                continue
            if filled(gap, float(h[t]), float(l[t])):
                return True
        return False

    def against_filled(setup: Setup) -> bool:
        """A gap that confirmed after the fill, against the open trade, is being filled."""
        born = int(ts[setup.fill_idx]) + 5 * 60_000
        for gap in gaps[:cursor]:
            if gap.confirm_ts <= born or gap.state != "open":
                continue
            if not is_against(setup.direction, gap, setup.entry):
                continue
            if filled(gap, float(h[t]), float(l[t])):
                return True
        return False

    def should_invalidate(setup: Setup) -> bool:
        mode = opt["invalidation"]
        if mode == "off" or setup.status != "filled":
            return False
        if mode == "any_newer":
            return newer_filled(int(setup.meta["trigger_confirm"]))
        return against_filled(setup)

    def arm(gap: Imbalance) -> str:
        nonlocal active, hunt
        if gap.direction not in choch.get(t, []):
            return "wait"
        setup = _build(gap, t, now, o, h, l, c, ts, gaps, levels, qmax, qmin, opt, result)
        gap.state = "done"
        if setup is None:
            return "reject"
        result.setups.append(setup)
        active = setup
        hunt = None
        return "setup"

    for t in range(len(m5)):
        now = int(close_ts[t])
        while cursor < len(gaps) and gaps[cursor].confirm_ts <= now:
            cursor += 1

        if active is not None and active.created_idx < t:
            if _sl_tp(active, t, h, l):
                active = None
            elif should_invalidate(active):
                active.status = "invalidated"
                active.exit_idx = t
                active.exit_price = float(c[t])
                active.meta["exit_reason"] = "invalidation"
                active = None

        if hunt is not None:
            gap = hunt["gap"]
            timed_out = t > hunt["deadline"]
            blown = opt["cancel_close_through"] and gap.direction not in choch.get(t, []) and closes_beyond(gap, float(c[t]))
            if timed_out or blown:
                gap.state = "done"
                hunt = None
            elif arm(gap) != "wait":
                hunt = None

        if active is not None or hunt is not None:
            for gap in gaps[:cursor]:
                if gap.state == "open" and filled(gap, float(h[t]), float(l[t])):
                    gap.state = "done"
            continue

        filled_now = [g for g in gaps[:cursor] if g.state == "open" and filled(g, float(h[t]), float(l[t]))]
        for gap in filled_now:
            gap.state = "done"
        if not filled_now:
            continue
        filled_now.sort(key=lambda g: (0 if g.tf == "4h" else 1,
                                       abs((g.top if g.direction > 0 else g.bottom) - float(o[t]))))
        chosen = filled_now[0]
        chosen.state = "open"  # arm() or the hunt owns it; the rest stay consumed
        if arm(chosen) == "wait":
            if opt["cancel_close_through"] and closes_beyond(chosen, float(c[t])):
                chosen.state = "done"
            else:
                window = opt["choch_bars_4h"] if chosen.tf == "4h" else opt["choch_bars_1h"]
                chosen.state = "hunting"
                hunt = {"gap": chosen, "deadline": t + window}
    return result


def closed_rows(m5: pd.DataFrame, setups: list, maker: float = 0.0002, taker: float = 0.00055) -> list[dict]:
    ts = m5["ts"].to_numpy(np.int64)
    rules = risk.InstrumentRules()
    rows = []
    for setup in setups:
        reason = (setup.meta or {}).get("exit_reason")
        if setup.fill_idx is None or setup.exit_price is None:
            continue
        if reason not in ("tp", "sl", "invalidation"):
            continue
        stop = setup.initial_stop or setup.stop
        sized = risk.position_size(setup.entry, stop, RISK_USDT, rules, 5.0, True, maker, taker)
        if not sized.ok:
            continue
        fees = sized.qty * (setup.entry * maker + setup.exit_price * taker)
        pnl = sized.qty * (setup.exit_price - setup.entry) * setup.direction - fees
        rows.append({
            "id": f"kent:{setup.created_ts}:{setup.side}:{(setup.meta or {}).get('source_tf')}",
            "fill_ts": int(ts[setup.fill_idx]),
            "exit_ts": int(ts[setup.exit_idx]) + 5 * 60_000,
            "r_net": pnl / RISK_USDT,
            "pnl_usdt": pnl,
            "side": setup.side,
            "exit_reason": reason,
            "direction": setup.direction,
        })
    return rows
