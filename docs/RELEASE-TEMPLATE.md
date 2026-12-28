# Release checklist — v0.3.0（DSH 0.4）

## 版本与兼容

- [ ] `plugin/package.json`：`version: 0.3.0`，`engines.dsh: ^0.4.0-rc.1`，确认真实运行版本未变。
- [ ] 说明破坏性变更：协议 v2 只使用本机回环 TCP；旧版 UDP/状态文件体系的 `DshPet.exe` 必须重编或改用源码运行。
- [ ] `plugin/locale/zh.json`、`en.json` 标题/描述准确，无 HTML/外链；`plugin/icon.png` 可渲染且 ≤256 KiB。

## 验证

- [ ] `python -m unittest discover -s pet -p "test_*.py" -v` 全绿。
- [ ] `python pet/test_bubble_model.py`、`python pet/test_bubble.py`、`python pet/test_style.py` 全绿。
- [ ] `node plugin/test/state.test.mjs`（58）、`visibility.test.mjs`（10）、`link.test.mjs`（7）全绿。
- [ ] 可选：用磁盘上的真实 cordis 副本运行 `plugin/test/inject.test.mjs`；普通 Node 读 app.asar 不可用时应清晰 skip。
- [ ] `python scripts/run_all_checks.py` 或等价命令跑完。
- [ ] 本机 profile 用 `plugin_manager.install_bundle` 安装成功，`application: applied`。
- [ ] Client 插槽 `sidebar.footer.action` 中 `dsh-pet-toggle` 为 active；真实页面亮/暗主题与折叠栏均检查。
- [ ] 侧边栏开关能切换状态并持久化；测试后恢复用户原状态。
- [ ] 右键桌宠能打开设置页；三页布局、中文、各选项直接点选可用。
- [ ] 一键换宠物、大小/透明度、置顶、自动贴边、点击动作、静音、隐藏、退出逐个验证。
- [ ] 动作编辑：改名、换触发（自动交换且仍一一对应）、帧数、单帧时长、执行时长、预览、保存、未保存丢弃、单动作恢复、全局恢复默认全部验证。
- [ ] 用真实 DSH 事件（用户消息、推理流、工具调用、授权、完成）驱动桌宠，状态与气泡正确；完成动画确实播放。
- [ ] 气泡 hover 断开按钮发出 `interrupt` 帧，DSH 侧取消当前回合且保留输入。
- [ ] 用旧版 worktree 重跑 `benchmarks/run_python_bench.py` 与 `run_node_bench.ps1`，对照 `benchmarks/results/*.json`；性能文档数字与结果一致。
- [ ] 重新构建 `scripts/build.ps1`；打包后的 `DshPet.exe` 与 `_internal/`、`pets/`、`assets/` 同目录实跑一次，设置页音频资源存在。
- [ ] 确认 `DshPet.exe` 与桌面快捷方式显示 `dsh-co` 图标，而不是 PyInstaller/Python 默认图标（由 `python scripts/make_app_icon.py` 生成 `pet/assets/DshPet.ico`）。
- [ ] 卸载/重新启用插件后无残留定时器、socket 或桌宠进程。

## 发布物

- [ ] 更新 `pet_config.json` 示例为 v2（或让旧配置经 `normalize_config` 自动迁移）。
- [ ] README 的安装命令、profile 名称、Python/Node 版本与实际一致。
- [ ] `docs/architecture.md`、`docs/performance.md` 与实际行为一致；末尾写明未验证项。
- [ ] Git tag `v0.3.0`；Release notes 明确性能数字的边界（延迟/空转达到 100× 级，总内存不是）。
