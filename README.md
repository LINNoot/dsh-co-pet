# DSH 桌宠（dsh-co-pet）

一款给 **DeepSeek Harness Desktop** 用的桌面宠物。

DSH 开始任务、思考、调用工具、等待授权、审阅或完成任务时，桌宠会同步切换动作并显示气泡。仓库同时包含**桌宠端**和**DSH 桥接插件**，运行一次安装脚本即可全部装好，不需要单独装插件，也不需要手写配置。

![dsh-co 的九个动作](docs/images/dsh-co-preview.png)

当前版本 0.3.0，支持 DeepSeek Harness 0.4.0-rc.1，适用 Windows 10/11。

**最新版本与完整运行包：** [GitHub Releases](https://github.com/LINNoot/dsh-co-pet/releases/latest)

## 安装（DSH Desktop）

1. 先安装并打开过一次 **DeepSeek Harness Desktop**，让桌面端生成 profile：

   ```text
   %USERPROFILE%\.dsh\profiles\desktop
   ```

2. 下载本项目并进入项目目录（也可以在 GitHub 页面点 `Code → Download ZIP` 后解压）：

   ```powershell
   git clone https://github.com/LINNoot/dsh-co-pet.git
   cd dsh-co-pet
   ```

3. 在项目根目录运行：

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
   ```

   脚本会自动识别 Desktop profile，并一次完成：

   - 构建/部署桌宠到 `%LOCALAPPDATA%\dsh-pet`
   - 把项目自带的桥接插件注册到 `desktop` profile
   - 配置桌宠自动启动，并创建使用 `dsh-co` 图标的桌面快捷方式“DSH 桌宠”

4. **完全退出并重新打开 DeepSeek Harness Desktop**。

   在 DSH「插件」页应能看到 **DSH桥接**（图标是 dsh-co 的空闲状态）；侧边栏底部会出现桌宠开关。如果开关处于关闭状态，点一下即可拉起桌宠。

> 本机有 Python 3.11+ 时，安装脚本会自动准备运行端。没有 Python 时，请先从 [Releases](https://github.com/LINNoot/dsh-co-pet/releases/latest) 下载当前版本的完整运行包并解压（保留 `DshPet.exe` 同级的 `_internal` 目录），再运行：
>
> ```powershell
> powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -PetExe D:\Downloads\DshPet\DshPet.exe
> ```
>
> 旧版 0.2 的 `DshPet.exe` 与本版插件不兼容。通常不需要传 `-Profile`；如果同时存在多个 profile，可加 `-Profile desktop` 明确指定。

安装脚本和桥接插件都在本项目内，**不需要再单独安装桥接插件**。

## 使用

- **侧边栏底部开关**：显示/隐藏桌宠，也会退出或重新拉起桌宠进程。
- **右键桌宠**：打开设置页，可切换宠物、调整大小和透明度、窗口置顶、自动贴边、气泡、点击/悬停动作；「动作」页可以逐动作设置名称、触发条件、帧数、单帧时长、执行时长，并在保存前预览。
- **托盘菜单**：也可以打开设置、静音、隐藏/显示和退出。
- **拖动桌宠**：播放左右移动动作，松手回到桌面上的记忆位置。
- 默认宠物是 **dsh-co**，还内置测试宠物 **测试菌**（`stickman`）。设置页里可一键切换，或把兼容的宠物包导入 `pet/pets/`。

## 文件位置

| 内容 | 位置 |
| --- | --- |
| DSH Desktop profile | `%USERPROFILE%\.dsh\profiles\desktop` |
| 桌宠程序和配置 | `%LOCALAPPDATA%\dsh-pet\DshPet.exe`、`_internal/`、`pet_config.json` |
| DSH 桥接插件 | 仓库的 `plugin/`，安装脚本会注册到上面的 `desktop` profile |
| 桌宠开关状态 | `%USERPROFILE%\.dsh\dsh-pet-visibility.json` |
| 调试日志 | `%USERPROFILE%\.dsh\dsh-pet.log`（需要 `--debug` 或 `DSH_PET_DEBUG=1`） |

桌宠的日常设置都在右键设置页里，不需要手改文件。

## 卸载

在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -RemovePlugin -RemovePetDir
```

这会移除桥接插件、桌宠部署和桌面快捷方式；如果只想移除插件，去掉 `-RemovePetDir` 即可。

## 项目结构

```text
pet/       桌宠端（Python/PySide6）
plugin/    随项目内置的 DSH 桥接插件；安装脚本会自动注册
scripts/   安装、卸载、构建
docs/      截图、设计、测试和性能资料
```

桥接插件已作为独立项目开源：[**LINNoot/dsh-pet-bridge**](https://github.com/LINNoot/dsh-pet-bridge)。本项目内置一份同版本副本，使用一键安装时会把它和桌宠一起装好；需要单独安装或开发插件时，请前往独立仓库。

## License

MIT。`dsh-co` 使用用户提供的 AI 生成动作图；测试菌由项目代码生成。详见 [LICENSE](LICENSE) 与宠物包内的说明。
