#!/usr/bin/env python3
"""trend.py — zigtester 历史跨日趋势汇总（Phase 18E 基建）。

读 ~/.zigtester/history.db（SQLite，history.py 唯一写方；本脚本只读），
按项目 × 套件 × 日期汇总：运行数 / 通过率 / 耗时中位数，bench 套件的数值
指标（metrics_json 顶层数值键）另出逐日中位数长表 + 对前一日的 Δ%。
日期口径 = 北京时间（与 history.py 一致）。

用法：
  uv run python tools/trend.py                    # 全项目全套件，近 7 天
  uv run python tools/trend.py --project kiss-outbounds --days 14
  uv run python tools/trend.py --suite prod-bench
  uv run python tools/trend.py --db /path/history.db
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 北京时间（history.py 同口径）
_CST = timezone(timedelta(hours=8))
_DB_PATH = Path.home() / ".zigtester" / "history.db"


def _day(ts: str) -> str:
    """ISO 8601 时间戳 → 北京时间 YYYY-MM-DD。"""
    t = ts.replace("Z", "+00:00")
    return datetime.fromisoformat(t).astimezone(_CST).strftime("%Y-%m-%d")


def _numeric_metrics(blob: str | None) -> dict[str, float]:
    """metrics_json 顶层数值键（bool 剔除；嵌套结构不展开）。"""
    if not blob:
        return {}
    try:
        raw = json.loads(blob)
    except json.JSONDecodeError:
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def main() -> None:
    ap = argparse.ArgumentParser(description="zigtester 历史跨日趋势")
    ap.add_argument("--db", type=Path, default=_DB_PATH, help="history.db 路径")
    ap.add_argument("--project", default=None, help="项目名（默认全部）")
    ap.add_argument("--suite", default=None, help="套件名（默认全部）")
    ap.add_argument("--days", type=int, default=7, help="回看天数（北京时间，默认 7）")
    args = ap.parse_args()

    if not args.db.exists():
        raise SystemExit(f"no history db: {args.db}")
    db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row

    sql = (
        "SELECT r.suite, r.level, r.timestamp, r.status, r.duration_ms, r.metrics_json, p.name "
        "FROM runs r JOIN projects p ON p.id = r.project_id WHERE 1=1"
    )
    params: list[object] = []
    if args.project:
        sql += " AND p.name = ?"
        params.append(args.project)
    if args.suite:
        sql += " AND r.suite = ?"
        params.append(args.suite)
    cutoff = (datetime.now(_CST) - timedelta(days=args.days - 1)).strftime("%Y-%m-%dT00:00:00")
    sql += " AND r.timestamp >= ? ORDER BY r.timestamp"
    params.append(cutoff)
    rows = db.execute(sql, params).fetchall()
    if not rows:
        raise SystemExit("no records in window")

    # (project, suite, day) → 聚合
    agg: dict[tuple[str, str, str], list[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        agg[(r["name"], r["suite"], _day(r["timestamp"]))].append(r)

    print(f"window: last {args.days}d (CST) | db: {args.db}")
    print("\n== 套件 × 日期 ==")
    print("project          suite           day         runs  pass    p50dur")
    cur_key = None
    for (proj, suite, day), rs in sorted(agg.items()):
        if (proj, suite) != cur_key:
            cur_key = (proj, suite)
            print("-" * 62)
        passed = sum(1 for r in rs if r["status"] == "PASS")
        durs = sorted(r["duration_ms"] or 0 for r in rs)
        p50 = durs[len(durs) // 2] / 1000
        print(f"{proj:<16} {suite:<15} {day}  {len(rs):>4}  {passed:>3}/{len(rs):<3}  {p50:>6.1f}s")

    # bench 指标逐日中位数长表（跳过恒定/无趋势价值键：失败计数、parser 噪声）
    _NON_TREND = frozenset({
        "exit_code", "cached_run", "line_count",
        "tests_passed", "tests_failed", "tests_total", "tests_skipped",
    })
    metric_day: dict[tuple[str, str, str, str], float] = {}
    for (proj, suite, day), rs in agg.items():
        per_key: dict[str, list[float]] = defaultdict(list)
        for r in rs:
            for k, v in _numeric_metrics(r["metrics_json"]).items():
                if not k.startswith("failed") and k not in _NON_TREND:
                    per_key[k].append(v)
        for k, vs in per_key.items():
            metric_day[(proj, suite, day, k)] = statistics.median(vs)

    if metric_day:
        print("\n== bench 指标逐日中位数（Δ% 对同键前一日）==")
        print("project          suite           metric                        day         median        delta")
        cur_key = None
        prev: dict[str, float] = {}
        for (proj, suite, day, key), med in sorted(metric_day.items()):
            if (proj, suite) != cur_key:
                cur_key = (proj, suite)
                prev = {}
            line = f"{proj:<16} {suite:<15} {key:<29} {day}  {med:>12.4g}"
            if key in prev and prev[key]:
                line += f"  {100 * (med - prev[key]) / prev[key]:+.1f}%"
            prev[key] = med
            print(line)


if __name__ == "__main__":
    main()
