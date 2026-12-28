# 架构说明（v0.3.0 / DSH 0.4）

> 一句话：**插件是大脑，桌宠是脸；两者只通过一条本机 TCP 长连接对话。**
> 原先的 UDP + 状态文件 + 命令文件 + 多路定时轮询已全部移除。

## 数据流

```text
┌──────────────────────── DSH 0.4 进程 ────────────────────────┐
│  Cordis / DSH 事件                                            │
│   agent/status · agent/created · agent/disposed · agent/error│
│   agent/assistant-stream（实时 token，仅内存处理）             │
│   session/event：session/title · goal/change · tool/*        │
│                    approval/* · user/message · turn/end ...   │
│                         │                                     │
│                         ▼                                     │
│  plugin/state.js  PetBridgeState（纯逻辑，无 I/O）             │
│   运行门闩 + 展示态 + 完成去抖 + 环形诊断缓冲                  │
│                         │                                     │
│                         ▼                                     │
│  plugin/channel.js  PetChannel（node:net 客户端）             │
│   非阻塞写 / 有界队列 / 自动重连 / 换行分帧 JSON               │
│                         │ 127.0.0.1:port                     │
│                         │ ◄── {"command":"interrupt"}       │
└─────────────────────────┼─────────────────────────────────────┘
                          │ 单条 TCP 连接（有序、可靠）
                          ▼
┌─────────────────────── 桌宠进程（Python / PySide6）──────────┐
│  pet/state_listener.py  selector 线程只处理真实 socket 字节    │
│    行为信号：mode:* / trigger:*（与动画槽位解耦）               │
│                         │                                     │
│                         ▼                                     │
│  pet/animation_model.py 配置校验 + 触发映射 + ClipPlayback    │
│                         │                                     │
│                         ▼                                     │
│  pet/pet_app.py  PetWidget 绘制 / 气泡 / 拖拽 / 贴边          │
│  pet/pet_settings.py  右键设置页（外观 / 动作 / 通用）         │
└───────────────────────────────────────────────────────────────┘
```

浏览器侧还有一个独立的同源 HTTP 开关：`plugin/client.js` 在
`sidebar.footer.action` 插槽渲染按钮，调用宿主路由
`GET /pet-bridge/state` 与 `POST /pet-bridge/toggle|show|hide`。
`PetVisibility` 决定“应该让桌宠进程活着还是退出”，与动画事件流无关。

## 协议 v2

- 桌宠进程是服务端，只监听 `127.0.0.1:<port>`（默认 47890）；插件是唯一客户端。
- 两个方向都是 **UTF-8 JSON + `\n`**，单帧上限 64 KiB，带
  `{"v":2,"src":"dsh-pet-bridge"}`。
- 插件 → 桌宠：`event`、`detail`，`action` 可带 `status` 与 `kind`。
- 桌宠 → 插件：`command: "interrupt"`，插件收到后找 running 的 agent 调
  `cancel({kind:"user"}, {keepInbox:true})`。
- 断线不阻塞 DSH，**离线期间的事件不入队、不回放**（尤其旧 `pet/quit`
  不会杀死下一次手动启动的桌宠）；每次连接成功都丢弃遗留队列并发送
  `onConnect` 的当前状态快照。只有已连接但写入回压时才有界队列（128 条，
  丢最旧），等 `drain` 后继续。

### 为什么不再双通道

旧版为了“实时 + 可靠”同时使用 UDP 和状态文件：每个事件都要
`writeFileSync(tmp)` + `renameSync`，桌宠端每 300ms 轮询文件、每 500ms
轮询命令文件，并把每条收到的日志同步写盘。这条路径在 DSH 主机事件循环里
造成同步磁盘 I/O，也带来 UART 延迟、重复/乱序与残留 quit 问题。

TCP 本身同时提供有序、可靠、反压和双向命令，状态文件与命令文件在协议 v2
中都没有存在必要。桌宠启动时也不会再读到上一次退出残留的 `pet/quit`。

## DSH 0.4 接口迁移清单

| 旧实现（0.1.0-rc.6 时代） | 当前 0.4.0-rc.1 的实现 |
| --- | --- |
| `agents.roots()` 每秒轮询 | 该 API 已移除；启动时 `agents.list()` 一次 + `agent/created` / `agent/disposed` 事件维护根 id 集合 |
| `sessionTitle.get()` 每秒轮询 | `session/title` 会话事件实时驱动；启动时只读一次 running 根的标题 |
| `assistant/chunk` 持久事件提示思考 | `agent/assistant-stream` 的 `text-delta` / `reasoning-delta`，每段流只出一次动作且不逐 token 写历史/日志 |
| `goal/change.blockedReason` 假定为字符串 | 优先取对象 `.message`，同时兼容旧字符串 |
| 每秒轮询 `agents.list()`、每 500ms 读命令文件、每 5s 写 debug JSON、30s 心跳 | 全部移除；插件的 `send()` 是 O(1) 内存操作，只保留一个 60s 的极端空闲兜底 ticker |
| 浏览器端直接 `require("@deepseek-ai/dsh-client-ui-primitives")` | 禁止；只 `require("react")`，自建无障碍按钮，颜色只用 `--dsw-alias-*` |
| `engines.node` / peer 依赖旧版本 | `engines.dsh: ^0.4.0-rc.1`；无旧 peer 依赖；bundle patch + locale/icon 元数据 |
| `sidebar.footer.action` 注册 | 保持该插槽，新增忙碌态、失败反馈、折叠栏圆形按钮 |

标题跟随规则保持不变：有 running 顶层会话时只跟随 running 顶层；否则跟随
最近有实际活动的顶层会话。`session/title` 本身不算活动，因此后台根会话的
标题事件不会把当前标题覆盖掉。

顶层会话判定：`header.origin` 为空，且 `header.delegationDepth` 缺省或为 `0`。
DSH 0.4 的 v4 顶层会话会显式写入 `delegationDepth: 0`；不能把"字段存在"
当成子会话。判定错误会把整条 `user/message`、工具事件与 `turn/end` 事件流
过滤掉，只剩 `agent/status`，导致气泡停在泛化文案且永远收不到完成事件。

## 状态机（plugin/state.js）

分层状态机：

- **运行门闩 `gateRunning`**：由 `agent/status`（以及启动时的
  `onAgentsSnapshot` 初始化）开合；`turn/start` 仍作为事件丢失时的兜底开闸。
- **展示态 `mode`**：`idle | running | review | waiting`，由 `turn/end`、
  `approval/*`、`goal/change`、`agent/status idle` 等结论事件设置。
- **内容事件**只刷新活动时间与气泡，不改写展示态。
- **完成判定**：普通回合 `completed` 或 goal `complete` 均进入静默窗口
  （默认 8s），窗口内任何真实活动会取消；到期且 agent 已空闲或 30s 无实际
  活动才发 `done`。有 active goal 时普通回合完成不庆祝。
- **子代理**：`header.origin` 非空或 `delegationDepth >= 1` 的会话只贡献活动
  时间与门闩，不触发父任务的完成/标题。`agent/disposed` 会从运行集合中清理。
- **诊断历史**：固定容量 40 的环形缓冲，`push` 为 O(1)；`snapshot()` 只
  返回最近 20 条，不再有任何写盘。

## 动画与用户动作模型

业务协议只传语义，不传“第几行动画”。`pet/animation_model.py` 定义：

- 9 个精灵槽位（Codex 宠物契约的 9 行）：`idle`、`running-right`、
  `running-left`、`waving`、`jumping`、`failed`、`waiting`、`running`、`review`。
- 9 个固定触发枚举：`idle`、`running`、`waiting`、`review`、`drag_left`、
  `drag_right`、`permission`、`complete`、`error`。**不执行用户输入的代码/表达式。**
- 每个动作可保存：名称（≤16 字符）、触发条件、帧数（0=全部可用帧，否则
  1–64，实际运行时再按当前宠物帧数截断）、单帧时长（40–2000ms）、执行时长
  （0=自动，或 200–60000ms；用于一次性动作/点击/悬停/预览）。
- 设置页中“播放帧数”只提供“全部可用帧”或 1..当前宠物该动作可用帧数的下拉
  选项；“执行时长”只提供自动（0）或 0.2/0.5/1/2/3/5/10/30/60 秒固定档位。
  旧配置里不在档位中的值会作为“旧配置”保留项出现，避免打开设置就被改写。
- 触发条件与动作是一一对应的：界面中若选到已被占用的触发条件，会与原动作
  **交换**触发条件，不丢失动作。手改坏 JSON 时 `normalize_actions` 也会做
  确定性去重与回退。
- 气泡/中断圆圈/拖拽看业务 `mode`；动画看解析后的动作槽位，二者解耦，所以
  用户把“running”改成播放“review”行不会影响中断按钮或气泡语义。
- 一次性触发播完（或到达执行时长）后回到当前持久模式；`error` 的自动时长
  至少 3 秒（自然时长不足时循环失败帧，显式固定档位优先），避免错误动作
  一闪而过。新的业务模式事件会立即打断一次性动画。拖拽期间业务变化延后到
  松手时应用。

## 资源加载与渲染

- `scan_pets()` 只读 `pet.json` 与图片头，不加载任何像素；扫描 2 个宠物只
  需要约 0.5 MB 额外内存（旧版 21 MB）。
- 当前宠物用 Qt 的图片插件直接解码为一个 RGBA `QImage`；帧索引只记录
  可见帧的 `(row, col)`，不再保留 PIL 帧列表 + 等量 QPixmap。绘制时从这张
  QImage 直接按源矩形画到窗口。
- 动画定时器是单次 `QTimer`，按当前动作的单帧时长与截止时间安排；窗口隐藏
  时停止，显示时恢复。没有固定 10fps 的空转刷新。
- 右键设置页里的动作预览是对话框内的小画布，不会打扰桌宠的实时状态。
- 提示音按需懒加载 QtMultimedia，默认静音（保持旧版无声体验）。

## 配置与防呆

`pet/pet_config.json` 升到 v2，全部读写走 `pet_config.normalize_config`：

- 所有数值有硬范围（scale 0.5–2.5、opacity 0.3–1.0、port 1024–65535 等）；
- 未知枚举（点击动作、悬停动作、触发条件）回退到默认值；
- 动作名称去控制字符并截断；帧数/时长/帧间隔超界会被夹到安全范围；设置页的
  播放帧数与执行时长只允许从受约束的下拉选项选择；
- 旧版只有 `fps` 的配置会自动换算为单帧时长，且不会覆盖已有的 v2 动作；
- 文件缺失/损坏/非对象 → 回到完整默认值；写入使用同目录临时文件
  `os.replace` 原子替换；
- 设置页“恢复默认外观与行为”保留当前宠物与窗口位置，其余外观/行为/动作全部回到
  旧版默认值；动作编辑是草稿，只有点“保存动作设置”才写入；关闭/退出时若有未保存
  草稿会先询问“保存 / 放弃 / 取消”；每个动作还可单独恢复默认。
- 动作列表常驻显示“动作名 · 当前触发条件”；触发交换会写明哪些动作被互换，
  并提供只撤销触发交换的按钮。所有页签共用一条全局状态栏显示保存/写入失败
  与跨页操作结果；写入失败为红色警示，不会伪装成已保存。

## 自动启动与开关

- `PetVisibility` 默认开启；关闭发送 `pet/quit`（不再额外发会干扰退出的
  SessionStart），持久化 `enabled`。若桌宠尚未连接导致 `pet/quit` 无法送达，
  则通过 `terminate` 回调兜底终止由插件拉起的子进程；开启时调用 `launchPet()`，
  它按配置的 `petPath` 启动可执行文件。
- 桌宠的子进程退出/启动失败时会同步把开关置为关闭；插件卸载导致的主动结束
  不改开关意图。
- 桌宠连接恢复不再依赖延时猜测：PetChannel 每次连接成功（初次/重连）都会
  调用 `onConnect`，由 `bridge.syncEvents()` 发当前状态快照与标题。
  `SessionStart` 会清空桌宠上一轮的标题、摘要和气泡；等待态用
  `SyncWaiting` 只恢复等待动作，不在重连时重新弹出等待气泡。
