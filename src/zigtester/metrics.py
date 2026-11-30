"""性能指标提取 — 从 stdout 解析指标、检查阈值、计算分位数。"""

from __future__ import annotations

import re
from typing import Any

from .config import MetricDef, Threshold


# kisscore test_bench.py + zigoutbounds test_engine.py 的 bench 指标提取正则。
# 单档用 re.search 对全 stdout 取首匹配;多档(并发扫描)按行提取存 {key}_c{N}。
_BENCH_PATTERNS: list[tuple[str, str]] = [
    (r"吞吐:\s*([0-9.]+)\s*req/s", "throughput_reqs_per_sec"),
    (r"传输:\s*([0-9.]+)\s*MB/s", "transfer_mb_per_sec"),
    (r"p50:\s*([0-9.]+)\s*ms", "latency_p50_ms"),
    (r"p95:\s*([0-9.]+)\s*ms", "latency_p95_ms"),
    (r"p99:\s*([0-9.]+)\s*ms", "latency_p99_ms"),
    (r"p50:\s+([0-9.]+)(?!\s*ms)", "latency_p50_raw"),
    (r"p95:\s+([0-9.]+)(?!\s*ms)", "latency_p95_raw"),
    (r"p99:\s+([0-9.]+)(?!\s*ms)", "latency_p99_raw"),
    (r"错误:\s*([0-9]+)", "error_count"),
    # kisscore 并发扫描机器行逐档 CPU%（--sweep-concurrency，#88 诊断"各协议 CPU
    # 是否相同"；matrix 行格式不含 "CPU:" 不会误命中，单档套件不打印该字段）
    (r"CPU:\s*([0-9.]+)%", "cpu_pct"),
    (r"成功:\s*([0-9]+)", "success_count"),
    (r"总计:\s*([0-9]+)", "total_requests"),
    # zigoutbounds test_engine.py bench 输出（KEY=VALUE 格式）:
    (r"LATENCY_MIN_MS=([0-9.]+)", "latency_min_ms"),
    (r"AVG_MS=([0-9.]+)", "latency_avg_ms"),
    (r"P50_MS=([0-9.]+)", "latency_p50_ms"),
    (r"P99_MS=([0-9.]+)", "latency_p99_ms"),
    (r"THROUGHPUT_MBPS=([0-9.]+)", "throughput_mbps"),
    (r"REQ_S=([0-9.]+)", "req_s"),
    (r"FAILED=([0-9]+)", "failed"),
    # 基线可归因化（Phase 18B）：吞吐对天花板比值（同一负载口径下可比——绝对值
    # 随机器负载漂 ±30%，比值 39-41% 实锚稳定）+ 驱动侧 1 分钟负载指纹（历史
    # 对比时归因「机器满载」vs「真回归」）
    (r"RATIO_CEIL=([0-9.]+)", "ratio_to_ceiling"),
    (r"LOAD1=([0-9.]+)", "load_avg_1m"),
    # bench_long（长时持续压测，test_engine.py --long）单行 KEY=VALUE:
    # 资源指标(rss_growth/fd_growth)由框架 ResourceMonitor 注入,脚本不输出
    (r"DURATION_S=([0-9.]+)", "duration_s"),
    (r"OK_REQ=([0-9]+)", "success_count"),
    (r"ERRORS=([0-9]+)", "error_count"),
    (r"ERROR_RATE=([0-9.]+)", "error_rate"),
    # 长时压测中文格式（kisscore test_stress.py，经此不依赖 yaml custom 也能入库）:
    (r"总请求数:\s*([0-9]+)", "total_requests"),
    (r"错误数:\s*([0-9]+)", "error_count"),
    (r"失败:\s*([0-9]+)", "error_count"),
    (r"错误率:\s*([0-9.]+)", "error_rate"),
    (r"p99_ms:\s*([0-9.]+)", "latency_p99_ms"),
    (r"并发连接:\s*([0-9]+)", "concurrency"),
    (r"吞吐:\s*([0-9.]+)\s*conn/s", "conn_per_sec"),
]


def _bench_from_text(text: str) -> dict[str, float]:
    """在给定文本(整段 stdout 或单行)内提取全部 bench 指标(每 key 首匹配)。"""
    d: dict[str, float] = {}
    for pat, key in _BENCH_PATTERNS:
        m = re.search(pat, text)
        if m:
            try:
                d[key] = float(m.group(1))
            except ValueError:
                pass
    return d


class MetricExtractor:
    """从命令 stdout 提取性能指标。"""

    # 内置解析器映射
    BUILTIN = {"zig_test", "line_count", "test_protocols", "bench"}

    def __init__(self, parser_name: str, custom_patterns: list[MetricDef] | None = None):
        self.parser_name = parser_name
        self.custom_patterns = custom_patterns or []

    def extract(self, stdout: str, exit_code: int) -> dict[str, float]:
        """从 stdout 提取指标字典。"""
        base = self._parse_builtin(stdout, exit_code)
        custom = self._parse_custom(stdout)
        base.update(custom)
        return base

    def _parse_builtin(self, stdout: str, exit_code: int) -> dict[str, float]:
        """使用内置解析器。"""
        # zt-12（2026-10-21）：`parser: custom` 不是内置解析器——custom 是叠加层
        # （任何 parser 都会叠加自定义正则，见 extract）。此前 getattr 命名空间把
        # `_parse_custom` 也当内置基底调用（它不吃 exit_code）→ `parser: custom`
        # 一用即 TypeError 崩整 run（runner.py 调用点无 try）。custom 模式 = 无
        # 内置基底，指标全部来自自定义正则。
        if self.parser_name == "custom":
            return {}
        parser = getattr(self, f"_parse_{self.parser_name}", None)
        if parser is None:
            # 未知解析器 → 退化为 line_count
            return self._parse_line_count(stdout, exit_code)
        return parser(stdout, exit_code)

    def _parse_custom(self, stdout: str) -> dict[str, float]:
        """用正则提取自定义指标。"""
        result: dict[str, float] = {}
        for mdef in self.custom_patterns:
            match = re.search(mdef.pattern, stdout)
            if match:
                try:
                    result[mdef.name] = float(match.group(1))
                except (ValueError, IndexError):
                    pass
        return result

    # ── 内置解析器 ─────────────────────────────────────────

    @staticmethod
    def _parse_zig_test(stdout: str, exit_code: int) -> dict[str, float]:
        """解析 zig build test 输出。

        支持格式:
          - "X/Y passed; Z skipped" (旧版 Zig 输出)
          - "All X tests passed." (Zig 单文件测试)
          - "X passed; Y skipped; Z failed." (Zig 0.14+)
          - Zig 0.16 --listen=- TAP 协议 (无 test count 文本行)
          - Zig 0.16 `--summary all` run 行 (多 test step):
            "N pass (N total)" / "N pass, K skip (T total)" /
            失败变体 "N pass, M fail (T total)"

        当无 test count 文本行时由 exit_code 驱动判断:
          exit_code=0 → 视为通过 (tests_total=1, tests_passed=1)
          exit_code≠0 → 视为失败 (tests_total=1, tests_failed=1)
        避免 fallthrough 正则误匹配日志中的随机数字。
        """
        result: dict[str, float] = {
            "exit_code": float(exit_code),
            "tests_passed": 0.0,
            "tests_total": 0.0,
            "tests_skipped": 0.0,
            "tests_failed": 0.0,
        }

        # 构建失败检测：zig build test 编译错误时 stdout 含 "error: N compilation
        # errors"。多 test step（如 zo = 主测试 + pool 附加 2 测试）下编译失败的
        # step 无计数行，其余成功 step 仍跑完输出 pass 行 → parser 会报 "N/N
        # passed" 掩盖构建失败，message 矛盾（"exit=1; 2/2 passed"）且污染 flaky。
        # 单独标 build_failure=1 供 history 区分「测试断言失败」与「构建失败」
        # （2026-09-02 实证：zo/zigtun all-tests 反复快速 FAIL 实为源码编译错误
        # 中间态，zigtester 仓库外 git 编译一触发即 FAIL）。
        build_failure = (
            exit_code != 0
            and re.search(r"error:[ \t]+\d+[ \t]+compilation errors", stdout) is not None
        )

        # ① 失败 run 行优先（zig 0.16 --summary all 断言失败格式，2026-09-02
        #    实测 pool.zig "1 pass, 1 fail (2 total)"）。多 test step 下必须优先
        #    于 pass-only 行，否则主 step 断言失败时会被 pool 等成功 step 的
        #    "N pass (N total)" 掩盖成"全部通过"。
        m = re.search(
            r"(\d+)[ \t]+pass(?:,[ \t]*(\d+)[ \t]+skip)?,[ \t]*(\d+)[ \t]+fail"
            r"[ \t]+\((\d+)[ \t]+total\)",
            stdout,
        )
        if m:
            result["tests_passed"] = float(m.group(1))
            result["tests_skipped"] = float(m.group(2) or 0)
            result["tests_failed"] = float(m.group(3))
            result["tests_total"] = float(m.group(4))
        # ② "123/125 passed; 2 skipped"
        elif m := re.search(
            r"(\d+)/(\d+)[ \t]+passed[ \t]*;[ \t]*(\d+)[ \t]+skipped", stdout
        ):
            passed = int(m.group(1))
            total = int(m.group(2))
            skipped = int(m.group(3))
            result["tests_passed"] = float(passed)
            result["tests_total"] = float(total)
            result["tests_skipped"] = float(skipped)
            result["tests_failed"] = float(total - passed - skipped)
        # ③ "All X tests passed."
        elif m := re.search(r"All[ \t]+(\d+)[ \t]+tests?[ \t]+passed", stdout):
            total = int(m.group(1))
            result["tests_passed"] = float(total)
            result["tests_total"] = float(total)
        # ④ "93 pass, 1 skip (94 total)" — Zig 0.16 --listen=- 带 skip 变体
        #    （如 zigdns 93/94 passed 1 skipped）
        elif m := re.search(
            r"(\d+)[ \t]+pass,[ \t]+(\d+)[ \t]+skip[ \t]+\((\d+)[ \t]+total\)",
            stdout,
        ):
            passed = int(m.group(1))
            skipped = int(m.group(2))
            total = int(m.group(3))
            result["tests_passed"] = float(passed)
            result["tests_skipped"] = float(skipped)
            result["tests_total"] = float(total)
            result["tests_failed"] = float(total - passed - skipped)
        # ⑤ "202 pass (202 total)" — Zig 0.16 --listen=- 输出格式
        #    （如 "run test kisscore-tests 202 pass (202 total) 56ms MaxRSS:11M"）。
        #    0.16 的 listen 模式其实有 count 行，此前 fallthrough 到 exit_code
        #    驱动会误报 1/1（2026-08-18 实测 zig build test 202 测试误记 1）。
        elif m := re.search(r"(\d+)[ \t]+pass[ \t]+\((\d+)[ \t]+total\)", stdout):
            result["tests_passed"] = float(m.group(1))
            result["tests_total"] = float(m.group(2))
        # ⑥ "X passed; Y skipped; Z failed." (Zig 0.14+ 格式)
        elif m := re.search(
            r"(\d+)[ \t]+passed[ \t]*;[ \t]*(\d+)[ \t]+skipped[ \t]*;[ \t]*(\d+)"
            r"[ \t]+failed",
            stdout,
        ):
            p = int(m.group(1))
            s = int(m.group(2))
            f = int(m.group(3))
            result["tests_passed"] = float(p)
            result["tests_skipped"] = float(s)
            result["tests_failed"] = float(f)
            result["tests_total"] = float(p + f + s)
        # ⑦ "X passed; Y failed; Z skipped" (备用)
        #    使用 stricter 正则：仅匹配测试汇总行，而非日志中的随机数字
        #    测试汇总行特征：以数字开头，"passed"/"failed"/"skipped" 是行中的主要词汇
        elif m_p := re.search(r"^(\d+)[ \t]+passed", stdout, re.MULTILINE):
            p = int(m_p.group(1))
            m_f = re.search(r"^(\d+)[ \t]+failed", stdout, re.MULTILINE)
            m_s = re.search(r"^(\d+)[ \t]+skipped", stdout, re.MULTILINE)
            f = int(m_f.group(1)) if m_f else 0
            s = int(m_s.group(1)) if m_s else 0
            result["tests_passed"] = float(p)
            result["tests_failed"] = float(f)
            result["tests_skipped"] = float(s)
            result["tests_total"] = float(p + f + s)
        # ⑦.5 缓存命中无计数行（Zig 0.17 cached 态连 run 行都不输出，如
        #    "+- compile test safe native cached 45ms"；2026-11-25 kisstun
        #    实锚——此前 fallthrough 记 1/1，计数失真）。记 cached_run=1，
        #    计数保持 0（真实语义=本次未重跑，代码未变上次已绿）；判定
        #    仍走 exit_code（cached+exit0 = PASS）。走到此分支即说明 ①-⑦
        #    全 miss（stdout 无任何计数行），只差区分「cached 未跑」与「真 1/1」。
        elif exit_code == 0 and re.search(
            r"(?:compile|run)[ \t]+test[^\n]*\bcached\b", stdout
        ):
            result["cached_run"] = 1.0
        # ⑧ 无任何 test count 文本行 → 由 exit_code 驱动
        #    用于 Zig 0.16 --listen=- TAP 协议等不输出传统测试汇总的格式
        elif exit_code != 0:
            result["tests_total"] = 1.0
            result["tests_failed"] = 1.0
        else:
            result["tests_total"] = 1.0
            result["tests_passed"] = 1.0

        if build_failure:
            result["build_failure"] = 1.0
        return result

    @staticmethod
    def _parse_line_count(stdout: str, exit_code: int) -> dict[str, float]:
        """exit 0 → PASS，输出行数作为指标。"""
        lines = [l for l in stdout.splitlines() if l.strip()]
        return {
            "exit_code": float(exit_code),
            "line_count": float(len(lines)),
        }

    @staticmethod
    def _parse_test_protocols(stdout: str, exit_code: int) -> dict[str, float]:
        """解析 kisscore test_protocols.py 输出。

        格式: "总计 X | 通过 Y | 失败 Z | 跳过 W"
        """
        result: dict[str, float] = {
            "exit_code": float(exit_code),
            "tests_total": 0.0,
            "tests_passed": 0.0,
            "tests_failed": 0.0,
            "tests_skipped": 0.0,
            "tests_errors": 0.0,
        }
        m = re.search(
            r"总计\s+(\d+)\s*\|\s*通过\s+(\d+)\s*\|\s*失败\s+(\d+)\s*\|\s*跳过\s+(\d+)",
            stdout,
        )
        if m:
            result["tests_total"] = float(m.group(1))
            result["tests_passed"] = float(m.group(2))
            result["tests_failed"] = float(m.group(3))
            result["tests_skipped"] = float(m.group(4))
        return result

    @staticmethod
    def _parse_bench(stdout: str, exit_code: int) -> dict[str, float]:
        """解析 kisscore test_bench.py / zigoutbounds test_engine.py 输出，提取吞吐/延迟。

        格式样例:
          吞吐: 520.3 req/s
          p50: 12.5ms
          p99: 85.2ms
          传输: 45.6 MB/s

        多档并发扫描（test_engine.py --concurrency-sweep 输出多行
        `MODE=bench-tcp CONCURRENCY=N`）→ 每档存 `{key}_c{N}`，裸 key 保留
        首档作默认（兼容 message/history 显示）。
        """
        result: dict[str, float] = {
            "exit_code": float(exit_code),
        }
        # 多档并发扫描：收集全部 MODE=... CONCURRENCY=N 机器行及其档位。
        # 兼容 zigoutbounds bench-tcp（MODE=bench-tcp）与 kisscore 协议扫描
        # （MODE=socks5/socks4/http/direct，#88）。多协议时按协议命名空间
        # 隔离键 {key}_{mode}_c{N}（+ 各协议裸 {key}_{mode} 保留首档）；
        # 单协议保持向后兼容键 {key}_c{N}（zigoutbounds 历史/阈值不受影响）。
        sweep: list[tuple[str, int, str]] = []
        for line in stdout.splitlines():
            m = re.search(r"MODE=([\w-]+) CONCURRENCY=(\d+)", line)
            if m:
                sweep.append((m.group(1), int(m.group(2)), line))
        modes = {mode for mode, _, _ in sweep}
        multi_mode = len(modes) > 1
        # 多档判定：任一模式出现 ≥2 个不同档位
        has_sweep = any(
            len({c for md, c, _ in sweep if md == mode}) >= 2 for mode in modes
        )
        if has_sweep and sweep:
            for mode, c, line in sweep:
                for k, v in _bench_from_text(line).items():
                    result[f"{k}_{mode}_c{c}" if multi_mode else f"{k}_c{c}"] = v
            # 裸 key 保留各模式最小并发档（首档）作默认
            for mode in modes:
                rows = [(c, line) for md, c, line in sweep if md == mode]
                first = min(rows, key=lambda x: x[0])
                parsed = _bench_from_text(first[1])
                if multi_mode:
                    for k, v in parsed.items():
                        result[f"{k}_{mode}"] = v
                else:
                    result.update(parsed)
            return result
        # 单档：re.search 对全 stdout 取首匹配（bench-tcp 行在 bench-udp 前 = TCP 数据）。
        # ⚠️ 依赖 test_engine.py 打印顺序（tcp 先于 udp）——若重排打印顺序会静默把
        # UDP 数据记为 TCP，污染 history/阈值回归（2026-08-28 review 警示）。
        result.update(_bench_from_text(stdout))
        return result

    # ── 阈值检查 ───────────────────────────────────────────

    @staticmethod
    def check_thresholds(
        metrics: dict[str, float], thresholds: dict[str, Threshold]
    ) -> list[str]:
        """检查指标是否满足阈值，返回违规描述列表。"""
        violations: list[str] = []
        for name, th in thresholds.items():
            val = metrics.get(name)
            if val is None:
                continue
            if th.min is not None and val < th.min:
                violations.append(
                    f"{name}={val} < min={th.min}"
                )
            if th.max is not None and val > th.max:
                violations.append(
                    f"{name}={val} > max={th.max}"
                )
        return violations

    # ── 分位数计算 ─────────────────────────────────────────

    @staticmethod
    def calc_percentile(values: list[float], p: float) -> float:
        """计算百分位数（线性插值）。

        Args:
            values: 数值列表
            p: 百分位 (0-100)

        Returns:
            百分位数值
        """
        if not values:
            return 0.0
        sorted_vals = sorted(values)
        n = len(sorted_vals)
        idx = (p / 100.0) * (n - 1)
        lo = int(idx)
        hi = min(lo + 1, n - 1)
        frac = idx - lo
        return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])
