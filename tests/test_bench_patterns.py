"""_bench_from_text KEY=VALUE 模式表回归：生态 bench 记录格式的入库面。

基线可归因化（Phase 18B）新增 RATIO_CEIL/LOAD1——绝对吞吐随机器负载漂 ±30%，
ceil 比值（RATIO_CEIL）+ 负载指纹（LOAD1）是历史对比的稳定口径。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from zigtester.metrics import _bench_from_text


def test_throughput_row_with_attribution():
    line = ("MODE=kissi-s5h1 CONCURRENCY=8 THROUGHPUT_MBPS=7391.6 "
            "RATIO_CEIL=0.412 LOAD1=1.85 FAILED=0")
    d = _bench_from_text(line)
    assert d["throughput_mbps"] == 7391.6
    assert d["failed"] == 0.0
    assert d["ratio_to_ceiling"] == 0.412
    assert d["load_avg_1m"] == 1.85


def test_row_without_attribution_keys_still_parses():
    line = "MODE=ceil CONCURRENCY=8 THROUGHPUT_MBPS=16500.0 FAILED=0"
    d = _bench_from_text(line)
    assert d["throughput_mbps"] == 16500.0
    assert "ratio_to_ceiling" not in d
    assert "load_avg_1m" not in d


def test_latency_row_untouched():
    line = ("MODE=lat-s5h1 CONCURRENCY=1 LATENCY_MIN_MS=0.09 AVG_MS=0.18 "
            "P50_MS=0.16 P99_MS=0.27 FAILED=0")
    d = _bench_from_text(line)
    assert d["latency_p50_ms"] == 0.16
    assert d["latency_p99_ms"] == 0.27
