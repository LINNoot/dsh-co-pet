# DSH 桌宠桥接插件（dsh-pet-bridge）

本插件已独立开源：[**LINNoot/dsh-pet-bridge**](https://github.com/LINNoot/dsh-pet-bridge)。

本目录是 **dsh-co-pet** 内置的同版本副本，负责把 DeepSeek Harness Desktop 的工作状态推送给本机桌宠。普通用户不需要单独安装它：项目根目录的 `scripts/install.ps1` 会连同桌宠端一起安装并配置好。独立安装、配置与测试说明以独立仓库为准。

- 插件显示名：**DSH桥接 / DSH bridge**
- 插件图标：`dsh-co` 的空闲状态
- 包名：`dsh-pet-bridge`
- 版本：`0.3.0`
- 目标 DSH：`^0.4.0-rc.1`

## 功能

- 订阅 DSH 的 agent、工具调用、授权、审阅、完成和错误事件，驱动桌宠动作与气泡。
- 通过本机回环 TCP（默认 `127.0.0.1:47890`）连接桌宠，不访问远程网络。
- 在 DSH 桌面端侧边栏底部显示桌宠开关；开启时拉起桌宠，关闭时让桌宠退出。
- 可选随 DSH 启动自动拉起桌宠（`autoLaunch` + `petPath`/`petArgs`）。

## 单独使用

本目录也可以作为独立的 DSH 插件加载，但需要另外提供匹配的 0.3.0 桌宠端（旧版 UDP/状态文件协议的 `DshPet.exe` 不兼容）。

在 DSH 的插件管理中添加本 `plugin` 目录后，如需自动启动桌宠，请在 profile 的 `cordis.patch.yml` 中设置：

```yaml
- id: pet-bridge
  config:
    petPath: 'C:/Path/To/DshPet.exe'
    petArgs: []
    autoLaunch: true
```

`petPath` 留空时，侧边栏开关只切换显示意图，不会自动启动桌宠进程。

## 验证

```powershell
node plugin\test\state.test.mjs
node plugin\test\visibility.test.mjs
node plugin\test\link.test.mjs
```

`inject.test.mjs` 需要可被普通 Node 读取的 Cordis 副本；使用打包版 DSH 时会清晰地跳过。

## License

MIT（与 `dsh-co-pet` 仓库一致）。
