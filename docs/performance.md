# 性能与内存：可复现基线与结论

测试日期：2026-12-28（Asia/Shanghai）。基线是旧版仓库提交
`b394cdacca07526a36a36373cb11bec603b74651`（v0.2.0 代码），新版是当前工作树。
所有数字均由本仓库 `benchmarks/` 下的脚本实测，原始结果在
`benchmarks/results/python.json` 与 `benchmarks/results/node.json`。

环境：Windows，Python 3.14.2，PySide6 6.11.1，Pillow 12.2.0，
Node v24.14.1，DSH 0.4.0-rc.1，Qt 离屏平台。测试宠物包为仓库自带的
`dpsk-girl`（v2，11 行）和 `yuexinmiao`。基线与新版各跑 3 轮（延迟每次
25 个采样）取中位数；Node 通道吞吐各跑 5 轮取中位数。

## 结论摘要

| 指标 | 旧版 | 新版 | 改善 |
| --- | ---: | ---: | ---: |
| 插件事件 → 桌宠状态回调延迟 p50 | 151.06 ms | 0.824 ms | **约 183×** |
| 同延迟 p95 | 279.91 ms | 1.015 ms | **约 276×** |
| 桥接 `send()` 吞吐（300 个事件） | 1,611 次/秒 | 65,083 次/秒 | **约 40×** |
| 插件空闲定时器回调频率 | 3.2333 次/秒 | 0.0167 次/秒 | **约 194× 更少** |
| 启动后进程工作集（含 Qt 固定基线） | 76.80 MB | 62.10 MB | **−19.1%** |
| 启动峰值工作集 | 102.27 MB | 75.66 MB | **−26.0%** |
| 扫描宠物目录新增内存 | 21.00 MB | 0.49 MB | **−97.7%（约 43×）** |
| 扫描宠物目录耗时 | 104.36 ms | 6.19 ms | **约 16.9×** |
| 完整“扫描→加载→显示”耗时 | 120.32 ms | 71.26 ms | **约 1.7×** |
| 气泡单行截断（40 字符） | 0.0765 ms/次 | 0.0105 ms/次 | **约 7.3×** |
| 每条事件的主机侧同步磁盘写入 | 每次 1 次 temp+rename | 0 | — |

**必须说清楚的两点：**

1. 用户感知的“状态变化多快能触发桌宠”这条关键延迟路径，实测 p50 提升约
   **183×**、p95 约 **276×**；插件空闲轮询开销降低约 **194×**。这两项达到了
   “100 倍”的目标。
2. **总内存不可能降到原来的 1/100。** Python + PySide6/Qt 进程即使不加载
   任何宠物也有约 45 MB 固定工作集，而本项目原有总内存不到 80 MB；把
   77 MB 降到 0.77 MB 在这个运行时里物理上不成立。实际做到的是总工作集
   −19.1%、峰值 −26.0%、扫描阶段 −97.7%，并且每条事件的磁盘 I/O 降为 0。
   同样，原始桥接发送吞吐是约 40×，不是 100×；渲染 FPS 仍由用户设定的
   单帧时长和 Qt 合成器决定，没有把它虚报成 100×。

## 1. 事件送达延迟（端到端，含真实轮询/日志）

脚本：`benchmarks/listener_latency.py`，旧版用 UDP + 300ms 文件/UDP 轮询，
新版用 TCP selector 线程；两者都把 `state_changed` 回调作为到达点。旧版
真实执行了它原本的同步日志写入，新版调试日志默认关闭。每个样本发送前随机
等待 0–300ms，以均匀采样旧版 300ms 轮询相位，避免只测最坏边界。

```powershell
python benchmarks/listener_latency.py --root ..\dsh-co-pet-baseline --transport udp --trials 25
python benchmarks/listener_latency.py --root . --transport tcp --trials 25
```

| 版本 | p50 | p95 | 平均 | 最大 |
| --- | ---: | ---: | ---: | ---: |
| 旧版 UDP 轮询 | 151.06 ms | 279.91 ms | 157.61 ms | 286.99 ms |
| 新版 TCP 事件驱动 | 0.824 ms | 1.015 ms | 0.811 ms | 1.069 ms |

旧版的延迟主要来自 300ms 轮询和逐事件同步写日志；新版的延迟来自本地 TCP
唤醒 + 一次内存回调，不再依赖轮询周期。

## 2. 桥接发送吞吐

脚本：`benchmarks/channel_bench.mjs`。旧版每次 `send()` 做 UDP 发送 +
临时状态文件同步写 + rename；新版在已连接的本机 TCP 长连接上发送，并等待
对端收齐所有换行分帧后再停表（即新版还包含了接收端计数的时间）。

```powershell
node benchmarks/channel_bench.mjs --root ..\dsh-co-pet-baseline --events 300 --runs 5
node benchmarks/channel_bench.mjs --root . --events 300 --runs 5
```

| 版本 | 300 事件中位耗时 | 每秒事件 | 每事件 |
| --- | ---: | ---: | ---: |
| 旧版 UDP + 原子状态文件 | 186.24 ms | 1,611 | 620.8 µs |
| 新版本机 TCP | 4.61 ms | 65,083 | 15.4 µs |

## 3. 空闲定时器/轮询回调

脚本：`benchmarks/idle_timers.mjs` 在真实 `plugin.apply()` 上打桩 `setInterval`，
只记录真正安装的周期定时器，不真正等待。

| 版本 | 周期定时器 | 回调/秒 |
| --- | --- | ---: |
| 旧版 | 5s tick + 1s agents + 30s heartbeat + 500ms 命令文件 | 3.2333 |
| 新版 | 仅 60s 极端空闲兜底 | 0.0167 |

旧版另外每 5s 原子写一次 debug 快照，命令文件的发现/执行依赖轮询；新版这些
全删除，CPU 空闲唤醒源只剩一个 60s 防御性检查。

## 4. 启动内存与耗时

脚本：`benchmarks/memory_probe.py` 在独立进程中用
`GetProcessMemoryInfo` 读取工作集。包含 Python + Qt 固定基线；分别记录扫描、
加载、创建 Widget、显示之后的数值，便于区分固定成本与优化收益。

```powershell
python benchmarks/memory_probe.py --root ..\dsh-co-pet-baseline --variant old
python benchmarks/memory_probe.py --root . --variant new
```

| 指标 | 旧版 | 新版 |
| --- | ---: | ---: |
| Qt 初始化后工作集 | 44.50 MB | 45.67 MB |
| 扫描宠物后工作集 | 65.60 MB | 46.16 MB |
| 扫描阶段增量 | 21.00 MB | 0.49 MB |
| 加载完成工作集 | 65.60 MB（扫描时已加载） | 60.13 MB |
| 显示后工作集 | 76.80 MB | 62.10 MB |
| 进程峰值工作集 | 102.27 MB | 75.66 MB |
| 提交（commit） | 55.94 MB | 41.37 MB |
| 扫描耗时 | 104.36 ms | 6.19 ms |
| 加载耗时 | 扫描内完成 | 59.34 ms |
| 创建 Widget + 显示 | 15.72 ms | 6.21 ms |
| 启动总耗时 | 120.32 ms | 71.26 ms |

原因：旧版 `scan_pets()` 把所有宠物的每一帧解码为 PIL Image（同时计入所有
宠物像素），`PetWidget` 再为当前宠物建一整套未缩放的 QPixmap；新版扫描只读
图片头，只有当前宠物被 Qt 直接解码为一张 RGBA QImage，绘制时按源矩形取帧。
新版的峰值变低是因为不再同时保留“两套宠物 PIL 帧 + 一套 QPixmap”。

## 5. 气泡文本截断（次要热路径）

脚本：`benchmarks/elide_bench.py`。旧版逐字符构造字符串并调用
`horizontalAdvance`，新版直接调用 Qt 原生 `QFontMetrics.elidedText`。

| 文本长度 | 旧版 | 新版 | 改善 |
| --- | ---: | ---: | ---: |
| 40 字符（正常标题长度） | 0.0765 ms | 0.0105 ms | 7.3× |
| 400 字符 | 0.1028 ms | 0.0712 ms | 1.4× |

说明：旧算法在文本达到气泡宽度后就会停止逐字累加，所以 400 字符的差距没有
  夸张的二次方级增长；这里只报告真实测到的 7.3×/1.4×，不把它当作主要卖点。

## 6. 正确性验证

- Python 核心/协议/界面测试：13 + 6 + 19 = **38 个 unittest**；另有旧版
  `test_bubble.py`、`test_bubble_model.py`、`test_style.py` 中保留的气泡与
  样式断言（脚本方式运行）全部通过。
- Node：状态机 57 项、可见性 10 项、本机 TCP 通道 7 项，共 **74 项全部通过**。
- DSH 0.4.0-rc.1 本机：`plugin_manager.install_bundle` 成功应用
  `dsh-pet-bridge@0.3.0`；Client 插槽 `sidebar.footer.action` 中
  `dsh-pet-toggle` 为 active；在真实 DSH 窗口点击该按钮后
  `dsh-pet-visibility.json` 从 `enabled:false` 变为 `true`，再次点击恢复
  `false`（测试后已恢复用户原状态）。插件 HTTP 路由受 DSH 同源鉴权保护，
  未从命令行绕过鉴权；路由行为另由单元测试与真实 cordis 冒烟覆盖。

## 7. 如何复现

```powershell
# 1) 取旧版作为对照（不污染当前分支）
git worktree add ..\dsh-co-pet-baseline b394cdacca07526a36a36373cb11bec603b74651

# 2) Python 侧三轮基准，结果写入 benchmarks/results/python.json
python benchmarks\run_python_bench.py --baseline ..\dsh-co-pet-baseline --runs 3 --trials 25

# 3) Node 侧基准，结果写入 benchmarks/results/node.json
powershell -ExecutionPolicy Bypass -File benchmarks\run_node_bench.ps1 -Baseline ..\dsh-co-pet-baseline
```

> 基准默认使用离屏 Qt（`QT_QPA_PLATFORM=offscreen`）以便在 CI/无桌面环境
> 复现；真实 Windows 桌面上的绝对内存和耗时会有差异，但优化方向与量级由
> 上述对照测试支持。首次运行前请确认已安装 `pet/requirements.txt`。
