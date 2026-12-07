# 插件与配置格式

> 自 `CLAUDE.md` 迁出（2026-12-03），内容不变。完整 JSON Schema 见 `schemas/zigtester.schema.json`。

## 配置文件格式

完整 JSON Schema 见 `schemas/zigtester.schema.json`。示例配置见各兄弟项目的 `zigtester.yaml`：

- `../zigfoundation/zigtester.yaml` — 单层级（unit）
- `../kiss-core/zigtester.yaml` — 三层级（unit + functional + performance）+ `plugins: [local-echo]`
- `../zigoutbounds/zigtester.yaml` — 三层级（unit + functional + performance）+ `plugins: [local-echo, sing-box]`（长时套件 `bench-long-*` 位于 performance 层，经 `per_suite_only` 隔离）

## plugins 字段

项目可在 `zigtester.yaml` 中声明所需的测试依赖插件，zigtester 在测试前自动启动、测试后自动停止：

```yaml
plugins:
  - local-echo                # 字符串格式（使用默认配置）
  - name: sing-box            # 字典格式（可覆盖插件默认配置）
    config:
      ss_port: 18388
```

插件配置通过 `PLUGIN_<KEY>` 环境变量注入进程。插件定义位于 `zigtester/plugins/<name>/plugin.yaml`。

## 可插拔设计

### 输出解析器扩展

通过 `parser` 字段和 `metrics` 正则模式扩展，无需修改 zigtester 源码：

```yaml
levels:
  performance:
    - name: "my-benchmark"
      command: "./run_benchmark.sh"
      parser: custom                    # 自定义解析器
      metrics:
        - name: my_metric
          pattern: "MY_SCORE: ([0-9.]+)"  # 正则捕获组
      thresholds:
        my_metric:
          min: 1000
```

### 测试依赖插件

通过 `plugins/<name>/plugin.yaml` 定义可复用的测试依赖（echo server、sing-box 等），含构建命令、启动/停止生命周期、就绪检测：

```yaml
# plugins/local-echo/plugin.yaml（统一 Go 程序）
name: local-echo
build:
  command: "go build -o local-echo ."
lifecycle:
  start:
    command: "exec ./local-echo --tcp-port 13333 --dns-port 5533 --h2-port 13335
              --h3-port 13336 --http-port 18080 --tls-port 18443
              --real-dns-port 15353 --bench-port 13337 --stream-port 13338
              --cert certs/localhost.crt --key certs/localhost.key"
    timeout: 10
    ready_on:
      type: tcp
      port: 13333
  stop:
    timeout: 5
    kill: ["local-echo"]
```

local-echo 端口契约（各项目测试脚本共享，禁止项目脚本自行启停 echo server）：

> **⚠️ 端口唯一真相源 = `plugins/*/plugin.yaml` config 段**。下表是文档快照，
> 仅供速查；实际生效值以 plugin.yaml 为准——跨项目测试脚本一律经
> `plugins/plugin_ports.py`（`echo_tcp_port()` / `singbox_port()` / `xray_port()` 等）
> 派生，禁止各自硬编码。改端口只改 plugin.yaml config 段一处即可全生态生效。

| 端口 | 协议 | 用途 |
|------|------|------|
| 13333 | TCP+UDP | 协议自适应 echo（SOCKS5/CONNECT/HTTP）+ UDP raw echo |
| 5533 | UDP | DNS echo（FakeIP 模式）；非测试域经独立上游 socket 转发到 `--upstream-dns`（缺省 8.8.8.8；空 = 只答测试域） |
| 15353 | UDP | DNS echo（real-map 模式，kiss-core 矩阵） |
| 13335 / 13336 | TCP / UDP | H2 / H3 echo（请求体回显） |
| 18080 / 18443 | TCP | 额外 HTTP / TLS 回显（kiss-core 矩阵 curl 目标） |
| 13337 | TCP | bench 纯字节 echo（短连接压测，10ms idle 主动关） |
| 13338 | TCP | stream 纯字节 echo（长连接压测，无 idle——N:1 轮转空隙会误杀长连接） |
