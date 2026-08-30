#!/usr/bin/env python3
"""Fast Phase-6 historical research with selective 1m intrabar resolution.

The regular Freqtrade backtester can replay a 1m detail timeframe for every active
trade. That is intentionally general, but expensive for Raeved's independent-signal
research. This tool keeps signal generation on 5m (+ completed 15m/1h context),
replays each signal with the frozen 1-ATR stop / 2R target, and consults 1m candles
*only* when a 5m candle touched both stop and target.

It is a research engine, not an execution simulator. It uses the analyzed signal
close as entry, ignores the signal candle's own high/low (the signal only exists at
its close), allows overlapping same-pair signals, and excludes a trade when stop and
target are still both touched inside the same 1m candle.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence


VARIANTS = (
    "V1",
    "V2",
    "V2_M15",
    "V2_M15_H1",
)


@dataclass(frozen=True)
class PathResolution:
    state: str
    r_multiple: float | None
    exit_time: datetime | None
    exit_price: float | None
    five_minute_bars: int
    used_1m_detail: bool
    detail_1m_bars: int
    reason: str


def _touches(side: str, high: float, low: float, stop: float, target: float) -> tuple[bool, bool]:
    if side == "LONG":
        return low <= stop, high >= target
    if side == "SHORT":
        return high >= stop, low <= target
    raise ValueError(f"Unsupported side: {side}")


def resolve_trade_path(
    five_minute_rows: Sequence[Mapping[str, object]],
    *,
    start_index: int,
    side: str,
    stop: float,
    target: float,
    detail_provider: Callable[[datetime, datetime], Iterable[Mapping[str, object]]],
) -> PathResolution:
    """Resolve one independent signal, using 1m only for ambiguous 5m bars.

    ``start_index`` is the first 5m candle *after* the signal candle. This avoids
    using the signal candle's high/low after an entry that is only known at close.
    """
    checked = 0
    for row in five_minute_rows[start_index:]:
        checked += 1
        high = float(row["high"])
        low = float(row["low"])
        candle_time = row["date"]
        if not isinstance(candle_time, datetime):
            raise TypeError("5m row date must be datetime")

        stop_hit, target_hit = _touches(side, high, low, stop, target)
        if not stop_hit and not target_hit:
            continue
        if stop_hit and not target_hit:
            return PathResolution(
                state="loss",
                r_multiple=-1.0,
                exit_time=candle_time,
                exit_price=stop,
                five_minute_bars=checked,
                used_1m_detail=False,
                detail_1m_bars=0,
                reason="5m_stop_only",
            )
        if target_hit and not stop_hit:
            return PathResolution(
                state="win",
                r_multiple=2.0,
                exit_time=candle_time,
                exit_price=target,
                five_minute_bars=checked,
                used_1m_detail=False,
                detail_1m_bars=0,
                reason="5m_target_only",
            )

        # Both stop and target occurred somewhere inside this 5m candle. Inspect
        # only this five-minute interval rather than replaying all 1m candles.
        detail_count = 0
        detail_rows = detail_provider(candle_time, candle_time + timedelta(minutes=5))
        saw_detail = False
        for detail in detail_rows:
            saw_detail = True
            detail_count += 1
            detail_time = detail["date"]
            if not isinstance(detail_time, datetime):
                raise TypeError("1m row date must be datetime")
            detail_stop, detail_target = _touches(
                side,
                float(detail["high"]),
                float(detail["low"]),
                stop,
                target,
            )
            if detail_stop and detail_target:
                return PathResolution(
                    state="ambiguous",
                    r_multiple=None,
                    exit_time=detail_time,
                    exit_price=None,
                    five_minute_bars=checked,
                    used_1m_detail=True,
                    detail_1m_bars=detail_count,
                    reason="both_touched_same_1m_candle",
                )
            if detail_stop:
                return PathResolution(
                    state="loss",
                    r_multiple=-1.0,
                    exit_time=detail_time,
                    exit_price=stop,
                    five_minute_bars=checked,
                    used_1m_detail=True,
                    detail_1m_bars=detail_count,
                    reason="1m_resolved_stop_first",
                )
            if detail_target:
                return PathResolution(
                    state="win",
                    r_multiple=2.0,
                    exit_time=detail_time,
                    exit_price=target,
                    five_minute_bars=checked,
                    used_1m_detail=True,
                    detail_1m_bars=detail_count,
                    reason="1m_resolved_target_first",
                )

        return PathResolution(
            state="ambiguous",
            r_multiple=None,
            exit_time=candle_time,
            exit_price=None,
            five_minute_bars=checked,
            used_1m_detail=True,
            detail_1m_bars=detail_count,
            reason=(
                "missing_1m_detail_for_ambiguous_5m"
                if not saw_detail
                else "1m_detail_inconsistent_with_5m_extrema"
            ),
        )

    return PathResolution(
        state="open",
        r_multiple=None,
        exit_time=None,
        exit_price=None,
        five_minute_bars=checked,
        used_1m_detail=False,
        detail_1m_bars=0,
        reason="timerange_ended_before_stop_or_target",
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timerange", required=True, help="Freqtrade timerange, e.g. 20260301-20260829")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--strategy-path", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--fee", type=float, default=0.001, help="Per-side fee rate used for approximate net-R")
    return parser.parse_args()


def _resolved_datadir(root: Path) -> Path:
    # Freqtrade stores exchange data below <datadir>/<exchange>. The CLI runner
    # passes the parent directory, so prefer its Binance child when present.
    binance = root / "binance"
    return binance if binance.is_dir() else root


def _safe_float(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _approx_net_r(*, side: str, entry: float, exit_price: float, atr: float, fee: float) -> float:
    gross_move = (exit_price - entry) if side == "LONG" else (entry - exit_price)
    fee_cost = fee * entry + fee * exit_price
    return (gross_move - fee_cost) / atr


def _summarize(records: list[dict[str, object]], variant: str) -> dict[str, object]:
    subset = [row for row in records if bool(row[f"is_{variant.lower()}"])]
    scored = [row for row in subset if row["state"] in {"win", "loss"}]
    wins = [row for row in scored if row["state"] == "win"]
    losses = [row for row in scored if row["state"] == "loss"]
    ambiguous = [row for row in subset if row["state"] == "ambiguous"]
    open_rows = [row for row in subset if row["state"] == "open"]
    used_detail = [row for row in subset if bool(row["used_1m_detail"])]
    resolved_detail = [row for row in scored if bool(row["used_1m_detail"])]

    gross_rs = [float(row["r_multiple"]) for row in scored]
    net_rs = [float(row["net_r_approx"]) for row in scored]
    gross_win_sum = sum(r for r in gross_rs if r > 0)
    gross_loss_sum = -sum(r for r in gross_rs if r < 0)
    net_win_sum = sum(r for r in net_rs if r > 0)
    net_loss_sum = -sum(r for r in net_rs if r < 0)

    return {
        "variant": variant,
        "signals": len(subset),
        "scored": len(scored),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": (100.0 * len(wins) / len(scored)) if scored else None,
        "expectancy_gross_r": (sum(gross_rs) / len(gross_rs)) if gross_rs else None,
        "expectancy_net_r_approx": (sum(net_rs) / len(net_rs)) if net_rs else None,
        "profit_factor_gross": (gross_win_sum / gross_loss_sum) if gross_loss_sum else None,
        "profit_factor_net_approx": (net_win_sum / net_loss_sum) if net_loss_sum else None,
        "ambiguous_unscored": len(ambiguous),
        "open_at_end": len(open_rows),
        "signals_needing_1m": len(used_detail),
        "signals_resolved_by_1m": len(resolved_detail),
        "pct_signals_needing_1m": (100.0 * len(used_detail) / len(subset)) if subset else 0.0,
    }


def _fmt(value: object, decimals: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{decimals}f}"
    return str(value)


def _print_summary(summaries: list[dict[str, object]]) -> None:
    columns = (
        ("variant", 12),
        ("signals", 8),
        ("scored", 7),
        ("win_rate_pct", 8),
        ("expectancy_gross_r", 10),
        ("expectancy_net_r_approx", 10),
        ("profit_factor_gross", 8),
        ("signals_needing_1m", 9),
        ("pct_signals_needing_1m", 8),
        ("ambiguous_unscored", 9),
        ("open_at_end", 6),
    )
    print("\nSelective-detail summary")
    print(" ".join(name[:width].ljust(width) for name, width in columns))
    print(" ".join("-" * width for _, width in columns))
    for summary in summaries:
        values: list[str] = []
        for name, width in columns:
            value = summary[name]
            if name in {"win_rate_pct", "pct_signals_needing_1m"}:
                text = _fmt(value, 2)
            else:
                text = _fmt(value, 3)
            values.append(text[:width].ljust(width))
        print(" ".join(values))


def main() -> int:
    args = _parse_args()
    started = time.perf_counter()

    # Imports are intentionally lazy so the pure path resolver can be unit-tested
    # in Raeved's lighter application environment. The native runner activates
    # Freqtrade's venv before executing this script.
    import pandas as pd
    from freqtrade.configuration import TimeRange
    from freqtrade.data.history import load_pair_history
    from freqtrade.enums import CandleType
    from freqtrade.strategy import merge_informative_pair

    strategy_path = args.strategy_path.resolve()
    sys.path.insert(0, str(strategy_path))
    from RaevedTechnicalObserver import RaevedTechnicalObserver

    with args.config.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    pairs = list(config["exchange"]["pair_whitelist"])
    timerange = TimeRange.parse_timerange(args.timerange)
    datadir = _resolved_datadir(args.data_dir.resolve())

    observer = object.__new__(RaevedTechnicalObserver)
    records: list[dict[str, object]] = []

    print(f"Selective 1m detail research: {args.timerange}")
    print(f"Pairs: {len(pairs)} | data: {datadir}")
    print("Entry model: analyzed 5m signal close; exits begin on the next 5m candle")

    for pair_number, pair in enumerate(pairs, start=1):
        pair_started = time.perf_counter()
        five = load_pair_history(
            pair,
            "5m",
            datadir,
            timerange=timerange,
            startup_candles=100,
            candle_type=CandleType.FUTURES,
        )
        fifteen = load_pair_history(
            pair,
            "15m",
            datadir,
            timerange=timerange,
            startup_candles=100,
            candle_type=CandleType.FUTURES,
        )
        hourly = load_pair_history(
            pair,
            "1h",
            datadir,
            timerange=timerange,
            startup_candles=100,
            candle_type=CandleType.FUTURES,
        )
        one = load_pair_history(
            pair,
            "1m",
            datadir,
            timerange=timerange,
            startup_candles=0,
            candle_type=CandleType.FUTURES,
        )
        if five.empty or fifteen.empty or hourly.empty:
            print(f"[{pair_number:02d}/{len(pairs)}] {pair}: skipped (missing 5m/15m/1h data)")
            continue

        context_15 = RaevedTechnicalObserver._populate_context(fifteen.copy())
        context_1h = RaevedTechnicalObserver._populate_context(hourly.copy())
        analyzed = merge_informative_pair(five.copy(), context_15, "5m", "15m", ffill=True)
        analyzed = merge_informative_pair(analyzed, context_1h, "5m", "1h", ffill=True)
        analyzed = RaevedTechnicalObserver.populate_indicators(observer, analyzed, {"pair": pair})
        analyzed = RaevedTechnicalObserver.populate_entry_trend(observer, analyzed, {"pair": pair})

        if timerange.startdt is not None:
            analyzed = analyzed[analyzed["date"] >= timerange.startdt]
        if timerange.stopdt is not None:
            analyzed = analyzed[analyzed["date"] < timerange.stopdt]
        analyzed = analyzed.reset_index(drop=True)
        if analyzed.empty:
            print(f"[{pair_number:02d}/{len(pairs)}] {pair}: skipped (no 5m rows in timerange)")
            continue

        five_rows = analyzed[["date", "high", "low"]].to_dict("records")
        one = one.sort_values("date").reset_index(drop=True)
        one_dates = one["date"] if not one.empty else pd.Series(dtype="datetime64[ns, UTC]")

        def detail_provider(start: datetime, end: datetime) -> Iterable[Mapping[str, object]]:
            if one.empty:
                return ()
            left = int(one_dates.searchsorted(start, side="left"))
            right = int(one_dates.searchsorted(end, side="left"))
            if right <= left:
                return ()
            return one.iloc[left:right][["date", "high", "low"]].to_dict("records")

        enter_long = analyzed.get("enter_long", pd.Series(0, index=analyzed.index)).fillna(0).astype(int) == 1
        enter_short = analyzed.get("enter_short", pd.Series(0, index=analyzed.index)).fillna(0).astype(int) == 1
        signal_mask = enter_long | enter_short
        signal_indices = list(analyzed.index[signal_mask])

        for index in signal_indices:
            row = analyzed.loc[index]
            side = "LONG" if bool(enter_long.loc[index]) else "SHORT"
            entry = _safe_float(row.get("close"))
            atr = _safe_float(row.get("atr"))
            if entry is None or atr is None or entry <= 0 or atr <= 0:
                continue

            signal_class = str(row.get("raeved_signal_class", "unknown"))
            rsi = _safe_float(row.get("rsi"))
            ema_distance = _safe_float(row.get("ema_distance_atr"))
            context15 = str(row.get("raeved_context_side_15m", "NONE"))
            context1h = str(row.get("raeved_context_side_1h", "NONE"))

            is_v2 = bool(
                side == "SHORT"
                and signal_class == "trend_continuation"
                and rsi is not None
                and 44.0 <= rsi <= 48.0
                and ema_distance is not None
                and ema_distance <= 0.58
            )
            is_v2_m15 = bool(is_v2 and context15 == "SHORT")
            is_v2_m15_h1 = bool(is_v2_m15 and context1h == "SHORT")

            stop = entry - atr if side == "LONG" else entry + atr
            target = entry + 2.0 * atr if side == "LONG" else entry - 2.0 * atr
            resolution = resolve_trade_path(
                five_rows,
                start_index=index + 1,
                side=side,
                stop=stop,
                target=target,
                detail_provider=detail_provider,
            )
            net_r = None
            if resolution.exit_price is not None:
                net_r = _approx_net_r(
                    side=side,
                    entry=entry,
                    exit_price=resolution.exit_price,
                    atr=atr,
                    fee=args.fee,
                )

            signal_time = row["date"]
            records.append(
                {
                    "pair": pair,
                    "signal_time": signal_time.isoformat(),
                    "entry_time": (signal_time + timedelta(minutes=5)).isoformat(),
                    "side": side,
                    "signal_class": signal_class,
                    "entry": entry,
                    "atr": atr,
                    "stop": stop,
                    "target": target,
                    "rsi": rsi,
                    "ema_distance_atr": ema_distance,
                    "context_15m": context15,
                    "context_1h": context1h,
                    "is_v1": True,
                    "is_v2": is_v2,
                    "is_v2_m15": is_v2_m15,
                    "is_v2_m15_h1": is_v2_m15_h1,
                    "state": resolution.state,
                    "r_multiple": resolution.r_multiple,
                    "net_r_approx": net_r,
                    "exit_time": resolution.exit_time.isoformat() if resolution.exit_time else None,
                    "exit_price": resolution.exit_price,
                    "five_minute_bars": resolution.five_minute_bars,
                    "used_1m_detail": resolution.used_1m_detail,
                    "detail_1m_bars": resolution.detail_1m_bars,
                    "resolution_reason": resolution.reason,
                }
            )

        pair_elapsed = time.perf_counter() - pair_started
        print(
            f"[{pair_number:02d}/{len(pairs)}] {pair}: "
            f"{len(signal_indices)} V1 signals, {pair_elapsed:.1f}s"
        )

    summaries = [_summarize(records, variant) for variant in VARIANTS]
    elapsed = time.perf_counter() - started
    _print_summary(summaries)
    print(f"\nRuntime: {elapsed:.1f}s")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = f"selective-detail-{args.timerange}-{stamp}"
    csv_path = args.output_dir / f"{base}.csv"
    json_path = args.output_dir / f"{base}.json"

    if records:
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(records[0].keys()))
            writer.writeheader()
            writer.writerows(records)
    else:
        csv_path.write_text("", encoding="utf-8")

    json_path.write_text(
        json.dumps(
            {
                "timerange": args.timerange,
                "entry_model": "analyzed_5m_signal_close",
                "stop_atr_multiple": 1.0,
                "target_r": 2.0,
                "fee_rate_per_side": args.fee,
                "runtime_seconds": elapsed,
                "records": len(records),
                "summaries": summaries,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Records: {csv_path}")
    print(f"Summary: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
