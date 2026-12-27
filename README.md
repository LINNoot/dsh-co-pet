# DSH 桌宠（dsh-co-pet）

让桌面宠物实时响应 **DeepSeek Harness** 的工作状态：任务运行时卖力干活、思考时托腮、等待授权时翘首以盼、任务完成时蹦跳庆祝……它还带一个真正属于用户的 **右键设置页**：换形象、调大小/透明度、置顶、自动贴边、点击动作、静音、退出，以及逐动作调整名称、触发条件、帧数、单帧时长和执行时长。

当前版本：**0.3.0**，面向 **DeepSeek Harness 0.4.0-rc.1**（`engines.dsh: ^0.4.0-rc.1`，Node ≥ 20）。

> 旧版 0.2.0 的“UDP + 状态文件 + 命令文件轮询”已经整体淘汰，改为一条本机回环 TCP 长连接。**插件和桌宠端必须同时升级到 0.3.0**；继续使用旧版 `DshPet.exe` 会连不上新插件。请用新版源码重新运行 `scripts/build.ps1`，或直接用 Python 启动。

## 🖼️ 界面预览

下面是直接由真实 Windows 桌面 Qt 渲染的设置页（非网页模拟）：

![外观设置：点选形象、尺寸、透明度、置顶、贴边、点击/悬停动作](docs/images/settings-appearance.png)

![动作编辑与单动作预览：触发条件自动交换、未保存标记、保存前可先预览](docs/images/settings-actions-preview.png)

## ✨ 这个版本改了什么

### 1. 适配当前 DSH

- `engines.dsh` 明确声明 `^0.4.0-rc.1`，使用当前 bundle patch / client 模块 / locale / icon 规范。
- 适配 0.4 的真实接口变化：`agents.roots()` 已移除 → 用 `agents.list()` 一次性快照 +
  `agent/created` / `agent/disposed` 维护根会话；标题改为 `session/title` 事件驱动；
  实时推理改监听 `agent/assistant-stream`；`goal/change` 的 `blockedReason` 兼容对象 `.message`。
- Web 侧客户端不再直接引用被禁止的 Harness UI 原语包，只 `require("react")`，自建无障碍电源按钮；使用 `--dsw-alias-*` 主题变量，亮/暗主题自动适配；带忙碌、失败反馈与折叠栏圆形布局。
- 侧边栏开关仍保留：开启 = 拉起桌宠进程，关闭 = 退出桌宠进程；若桌宠手动退出/启动失败会自动同步为关闭。

### 2. 更流畅、更省资源

| 关键路径 | 旧版 | 新版 | 实测 |
| --- | ---: | ---: | ---: |
| 状态事件 → 桌宠状态回调 p50 延迟 | 151.06 ms | 0.824 ms | **约 183× 更快** |
| 桥接 `send()` 吞吐 | 1,611 次/秒 | 65,083 次/秒 | **约 40×** |
| 插件空闲定时器回调 | 3.2333 次/秒 | 0.0167 次/秒 | **约 194× 更少** |
| 启动后进程工作集（含 Qt 基线） | 76.80 MB | 62.10 MB | **−19.1%** |
| 启动峰值工作集 | 102.27 MB | 75.66 MB | **−26.0%** |
| 扫描宠物目录新增内存 | 21.00 MB | 0.49 MB | **−97.7%** |
| “扫描→加载→显示”耗时 | 120.32 ms | 71.26 ms | **约 1.7×** |

**不夸大战绩：** 关键交互延迟与空转唤醒达到了 100× 级；总内存不可能降到 1/100
（Python + Qt 不加载宠物时就约 45 MB），实际是总工作集降约 19%、峰值降约 26%、
扫描加载降约 97.7%。原始桥接吞吐约 40×，渲染帧率没有虚报成 100×。完整方法、
数据与脚本见 [docs/performance.md](docs/performance.md)、[docs/architecture.md](docs/architecture.md)。

架构层面真正的改动：

- **单通道、事件驱动**：一条本机 TCP（默认 `127.0.0.1:47890`）完成双向通信；
  插件不再每个事件同步写状态文件、不再每 1 秒/500 毫秒/5 秒/30 秒轮询或写诊断快照；
  桌宠不再每 300 毫秒轮询 UDP/状态文件、不再每 500 毫秒查命令文件、不再同步写事件日志。
- **内存有界**：插件仅在连接回压时最多排 128 条（离线旧事件不会被缓存在下次连接回放），诊断历史为 O(1) 环形缓冲；桌宠端只加载当前宠物一张 QImage，
  扫描阶段只读图片头；隐藏窗口时动画定时器停止。
- **气泡与中断等业务语义与动画行解耦**：重映射动作不会弄坏中断按钮或气泡文案；
  完成事件现在会真正播放用户配置的完成动作（旧版完成动画实际漏播）。
- **可观测性不丢**：桌宠设 `DSH_PET_DEBUG=1` 或 `--debug` 才写详细事件日志；插件走 DSH 自身 logger。

### 3. 右键设置页（新功能）

右键桌宠本体（或托盘菜单的“打开设置…”）打开一个原生 Qt 设置页，分三页：

- **外观**：宠物缩略图卡片，**点一下即换形象**；“刷新列表”；大小尺寸滑块；不透明度滑块；
  窗口置顶；自动贴边（松手吸附到最近左右屏幕边缘）；显示气泡框；显示状态文字；
  点击桌宠时的动作（不响应 / 挥手 / 跳跃 / 工作 / 随机 / 打开设置）；鼠标悬停时的动作。
  另有“导入宠物包…”（选择文件夹后校验并复制到 `pets/`，同名文件夹不会被覆盖）和“打开 pets 文件夹”，不需要用户自己找部署路径。
- **动作**：9 个动作全部可编辑——
  - **动作名称**：最多 16 字符（支持中文/emoji）；
  - **触发条件**：固定下拉选项，不允许写表达式/脚本；
  - **播放帧数**：0=全部可用帧，或显式 1–N（N 超界时按当前宠物实际帧数安全截断）；
  - **单帧时长**：40–2000 ms；
  - **执行时长**：0=自动（一次性动作按“帧数 × 单帧时长”，循环动作持续到状态变化），或显式 200–60000 ms，用于一次性动作/点击/悬停/预览；
  - **预览此动作**：对话框内有独立小画布按当前草稿参数播放，不打断桌宠实时状态，也不需要先保存；
  - **保存动作设置**：预览满意后一次性保存并立即生效；可还原未保存更改、单独恢复此动作默认；关闭/退出时若有未保存草稿会先询问“保存 / 放弃 / 取消”。
- **通用**：静音（默认开启，与旧版无声体验一致；取消静音后完成/请求授权时播放本地合成轻提示音）；
  隐藏/显示桌宠；**恢复默认设置**（恢复旧版默认外观、行为、动作参数，保留当前宠物和窗口位置）；
  退出桌宠。

旧版右键菜单里的宠物、大小、置顶、状态文字、气泡、隐藏、退出功能都在设置页中保留并强化。

#### 防呆设计

- 触发条件只能从 9 个固定枚举中选择；选到其他动作已占用的触发条件时**自动交换**，始终一一对应，不会产生歧义或丢失触发。
- 每条动作列表常驻显示“动作名 · 当前触发条件”；交换后立刻在全局状态栏说明“谁改成了什么”，并提供 **撤销交换**（只撤销触发交换，不影响其他已改参数）。
- 动作名过滤控制字符并截断；所有数值都经过硬范围校验；手改坏 JSON 时能确定性修复。
- 帧数按当前宠物可用帧截断（换宠物不会越界崩溃）；未知点击/悬停动作回退安全默认值。
- `pet_config.json` 原子写入；缺失、损坏或不是对象时回退完整默认值；旧版 `fps` 会迁移成帧时长且不覆盖已定制的 v2 动作。
- 页面上的动作编辑是草稿 + 本页预览；只有点“保存动作设置”才写盘。点关闭/窗口 X/Esc/退出时如有未保存草稿，会询问“保存 / 放弃 / 取消”，不会静默丢失。
- 保存结果（成功或写入失败）显示在所有页签都能看到的状态栏；写入失败会用红色提示“仅本次运行生效”，不会伪装成已保存成功。DSH 连接状态也会在打开设置页时正确显示，不依赖打开后才发生的重连事件。
- 恢复默认只保留宠物与窗口位置，其余全回默认；按钮明确写作“恢复默认外观与行为”，并在确认框说明范围。

### 4. 原有功能都保留

- 实时状态感知：`agent/status`、`agent/created`、`agent/disposed`、`agent/error`、`session/event`、实时 token 流；
- 完成判定：普通 `turn/end completed` 或无 active goal 的回合 → 8 秒静默去抖后庆祝；有 goal 时只认 `goal complete`；异常结束不庆祝；
- 气泡：会话标题 + 状态短语 + AI 总结第二行 + 状态圆圈（完成绿勾、失败红叹号、hover 中断灰方块）；
- 任务进行中 hover 气泡可点击中断当前任务（`cancel({kind:"user"}, {keepInbox:true})`，保留输入）；
- 拖拽、左右/向上拖动动作、松手回位、系统托盘、单实例锁、位置记忆、窗口置顶、显示气泡/状态文字、默认宠物包；
- Codex 宠物包兼容：`pet.json` + `spritesheet.webp|png|gif`，8 列 × 9/11 行，空帧过滤与缺行动画回退；
- 零网络、零 LLM 成本：插件只连本机回环地址，不请求任何远程服务。

## 📦 安装

> 桌宠运行文件在 `pet/`，DSH 桥接插件在 `plugin/`。`scripts/install.ps1` 会把桌宠部署到
> `%LOCALAPPDATA%\dsh-pet`、把 `plugin/` 注册进 profile、写入 `petPath` 覆盖并创建桌面快捷方式。
> 默认 profile 是 `web`；**Desktop 版请加 `-Profile desktop`**（实际 profile 以 DSH 为准）。

### 前置要求

| 依赖 | 说明 |
| --- | --- |
| DeepSeek Harness 0.4.0-rc.1 系列 | 已在运行或至少启动过一次，对应 profile 已生成 |
| Windows 10/11 | 桌宠窗口与脚本 Windows 优先 |
| Python 3.11+（推荐；可不需要 exe） | 运行桌宠或重新构建 `DshPet.exe`；依赖 `PySide6>=6.8`、`Pillow>=10.0` |
| 宠物包素材 | 自带 `yuexinmiao`（月薪喵）与 `dpsk-girl`（鲸鱼娘），来自 codex-pet.org 开源社区 |

### 方式一：一键安装（Windows）

```powershell
git clone https://github.com/LINNoot/dsh-co-pet.git
cd dsh-co-pet

# 普通 dsh web：默认 -Profile web
powershell -ExecutionPolicy Bypass -File scripts\install.ps1

# DSH Desktop：明确指定 desktop profile
powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Profile desktop
```

已有 `dist\DshPet.exe` 或部署目录已有旧 `DshPet.exe` 不会自动变成新协议版本：**请先运行
`scripts\build.ps1` 重新构建**，或在安装时加 `-NoAutoLaunch` 并让插件用
`petPath` 指向 Python 启动方式。最稳妥的做法是直接让 `install.ps1` 在无自定义
`-PetExe` 的情况下使用自动构建/`pythonw` 回退。

脚本完成后按提示重启 DSH（或重新加载 profile）。首次使用若 DSH 的开关处于关闭状态，
在侧边栏底部点击电源按钮即可拉起。也可以在 DSH「插件」页确认 **桌宠桥接 / Desktop pet bridge** 已启用。

### 方式二：在 DSH 里直接添加本地插件

1. 在 DSH 的 Plugins / 插件页选择添加本地插件，指向本仓库的 `plugin` 文件夹（当前 DSH 会走
   `install_bundle` 的本地链接安装流程）。
2. 安装桌宠运行端：直接 `python -m pip install -r pet\requirements.txt`，然后在仓库根目录
   `python pet\pet_app.py`。或者运行 `scripts\install.ps1 -Profile <你的 profile> -NoAutoLaunch`
   只部署运行端，再手动启动 `%LOCALAPPDATA%\dsh-pet\pet_app.py`。
3. 需要“随 DSH 自动启动桌宠”时，在插件的 `pet-bridge` 行配置里设置：
   - Python 源码启动：`petPath` 指向 `pythonw.exe`，`petArgs` 为 `["<绝对路径>/pet_app.py"]`；
   - 打包 exe 启动：`petPath` 指向 `DshPet.exe`，`petArgs` 留空。
   自动启动也受侧边栏开关状态控制（上次是关闭则不会自动拉起）。

### 开发模式

```powershell
python -m pip install -r pet/requirements.txt
python pet/pet_app.py                 # 或 pythonw pet/pet_app.py
python pet/pet_app.py --debug         # 打开事件日志
python pet/pet_app.py --port 47890 --pet dpsk-girl --scale 1.25 --opacity 0.9
```

桌宠会监听本机 TCP `127.0.0.1:47890`；启动已安装的 DSH 插件后会自动连上。

### 重新构建 exe

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

需要 Python 3.11+ 和 PyInstaller。脚本会把 `DshPet.exe` 以及 `pets/`、`assets/`
（含设置页提示音）一并放进 `dist/`，整个目录可直接运行或替换部署目录。
若使用旧版预构建 exe，它仍走 UDP/状态文件协议，与本版不兼容。

### 卸载

```powershell
powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -RemovePlugin -RemovePetDir
```

（Desktop 版加 `-Profile desktop`。）

## 🎮 状态 → 默认动画

| 触发条件（可重映射） | 默认播放动作槽 | 默认弹跳/循环行为 |
| --- | --- | --- |
| 空闲 `idle` | 待机 idle | 循环 |
| 任务进行中 `running` | 工作中 running | 循环 |
| 等待输入 `waiting` | 等待 waiting | 循环 |
| 审阅代码 `review` | 审阅 review | 循环 |
| 向右/向左拖动 `drag_right` / `drag_left` | running-right / running-left | 拖动期间循环 |
| 请求授权 `permission` | 跳跃 jumping | 一次性，回等待 |
| 任务完成 `complete` | 挥手 waving | 一次性，回等待（配合 10 秒完成气泡与 20 秒等待收起） |
| 发生错误 `error` | 出错 failed | 一次性，回空闲 |

DSH 信号与默认行为：

- 用户提交消息 / 回合开始 → 工作中；推理流首个文本/推理 delta → 气泡“正在思考”，同段流只提示一次；
- 模型完整回复 → AI 总结进第二行（≤20 字）；工具调用/完成 → 相应动作行与气泡；
- 工具产出 diff → 审阅态循环；授权请求 → 等待授权气泡 + 暂时跳跃；
- `turn/end` 正常完成 → 等待；异常（blocked/max-tokens/interrupted/error）不庆祝；
- 静默窗口到期且 agent 空闲或 30 秒无实际活动 → `done` 完成事件；
- 全部持久业务状态只在主进程中计算，不依赖外部轮询。

## 🐱 宠物包

```text
pet/pets/<宠物>/
  pet.json                 # 可选：id / displayName / description / spriteVersionNumber
  spritesheet.webp|png|gif # 8 列；9 行 v1，或 11 行 v2（多 look-0/look-1）
```

- 把 Codex 桌宠社区包目录复制到 `pet/pets/`，在设置页点“刷新列表”，再点缩略图卡片即可切换；
  不需要重启，也不需要记宠物 id。
- 空列/不可见帧会被自动剔除；缺失的动作行回退到 idle 行（或首个可用行）。
- `pet/pets/yuexinmiao/`（月薪喵）与 `pet/pets/deepseek/`（dpsk-girl）随仓库分发，仅作演示，版权/许可见各自目录说明与仓库 LICENSE；其余素材请自备并确保授权。

## ⚙️ 配置位置

- 桌宠运行配置：`pet/pet_config.json`（exe 旁或 `%LOCALAPPDATA%\dsh-pet\pet_config.json`）。
  一般不需要手改——设置页会即时保存；手改损坏时会自动回退默认值。
- 插件开关意图：`~/.dsh/dsh-pet-visibility.json`（`enabled`，兼容旧 `visible`）。
- 插件本身配置在 DSH profile 的插件行里（`pet-bridge`：`port`、`petPath`、`petArgs`、`autoLaunch`、
  `completionQuietMs`、`idleTimeoutMs`）。旧 `stateFile` / `debugStateFile` 已废弃并被忽略。
- 桌宠调试日志默认关闭；`DSH_PET_DEBUG=1` 或 `--debug` 时写到 `~/.dsh/dsh-pet.log`。

## 🧪 测试与基准

```powershell
# Python：38 个 unittest + 旧版气泡/样式脚本断言
$env:QT_QPA_PLATFORM='offscreen'
python -m unittest discover -s pet -p "test_*.py" -v
python pet\test_bubble_model.py
python pet\test_bubble.py
python pet\test_style.py

# Node：状态机 57 + 可见性 10 + 本地 TCP 通道 7 = 74 项
node plugin\test\state.test.mjs
node plugin\test\visibility.test.mjs
node plugin\test\link.test.mjs
node plugin\test\inject.test.mjs   # 无可用 cordis 磁盘副本时清晰跳过

# 对比基准（先取旧版 worktree）
git worktree add ..\dsh-co-pet-baseline b394cdacca07526a36a36373cb11bec603b74651
python benchmarks\run_python_bench.py --baseline ..\dsh-co-pet-baseline --runs 3 --trials 25
powershell -ExecutionPolicy Bypass -File benchmarks\run_node_bench.ps1 -Baseline ..\dsh-co-pet-baseline
```

详细报告：[docs/performance.md](docs/performance.md) · [docs/architecture.md](docs/architecture.md)。

## 📁 目录结构

```text
dsh-co-pet/
  plugin/                 # DSH 0.4 Host + Web Client 插件（bundle patch、locale、icon）
  pet/                    # Python/PySide6 桌宠：动画模型、配置、监听、设置页、测试
    animation_model.py    # 纯逻辑：动作/触发/播放时钟/校验
    pet_config.py         # 配置默认值、迁移、原子保存
    pet_settings.py       # 右键设置页 + 动作预览
    pet_app.py            # 窗口、气泡、动画绘制、交互
    state_listener.py     # 本机 TCP 事件监听（selector 线程）
    pet_loader.py         # 宠物扫描/单宠物解码
  scripts/                # 安装/卸载/构建/提示音生成
  benchmarks/             # 可复现基线与结果 JSON
  docs/                   # 架构、性能报告
```

## 🔒 隐私与安全

- 插件只在 `127.0.0.1` 上连接桌宠（桌宠只监听回环 TCP），不把会话内容发到网络；桌宠不调用 LLM。
- 桌面设置页与配置都在本机；提示音由 `scripts/make_sounds.py` 本地合成。
- Web 开关路由仍受 DSH 同源登录态保护；没有绕过 DSH 鉴权的旁路。

## License

MIT。宠物素材版权归原作者，随仓库分发仅作演示；许可证详见 [LICENSE](LICENSE) 与宠物包内说明。
