# dsh-pet 桌宠打包脚本（PyInstaller）
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts/build.ps1
#
# 产出：dist/DshPet.exe + dist/_internal/（onedir；启动/退出比 onefile 快）
# 前置：Python 3.11+（自动检测：仓库 .venv → py 启动器 → 系统 python）
param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PetDir = Join-Path $RepoRoot "pet"
$DistDir = Join-Path $RepoRoot "dist"

if (-not $Python) {
    $venvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $venvPy) {
        $Python = $venvPy
    } else {
        $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
        if ($pyLauncher) {
            # py 启动器：取实际解释器路径（避免 3.x 选择歧义）
            # 有些机器上 py.exe 存在但没有注册任何 Python 3 运行时；此时
            # 需要静默回退到 PATH 上的 python.exe，不能让探测错误中止构建。
            $oldErrorAction = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $probe = & py -3 -c "import sys; print(sys.executable)" 2>$null
            $probeExit = $LASTEXITCODE
            $ErrorActionPreference = $oldErrorAction
            if ($probeExit -eq 0 -and $probe) { $Python = $probe.Trim() }
        }
        if (-not $Python) {
            $sysPy = Get-Command python.exe -ErrorAction SilentlyContinue
            if ($sysPy) { $Python = $sysPy.Source }
        }
    }
}
if (-not $Python -or -not (Test-Path $Python)) {
    throw "未找到 Python 3.11+。请安装 Python（https://www.python.org/downloads/，安装时勾选 Add to PATH），或使用 GitHub Releases 当前版本的完整运行包（DshPet.exe 与 _internal/ 同目录，install.ps1 -PetExe 指定其中的 DshPet.exe）。"
}

function Invoke-Native {
    # 在 $ErrorActionPreference=Stop 下安全调用外部命令：
    # stderr 输出（如 pip 提示）不应被当作终止错误。
    param([scriptblock]$Command)
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Command
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    return $code
}

Write-Host "==> 安装构建依赖（PyInstaller）"
$code = Invoke-Native { & $Python -m pip install --quiet pyinstaller 2>$null }
if ($code -ne 0) { throw "pip install pyinstaller 失败（退出码 $code）" }

Write-Host "==> PyInstaller 打包 DshPet.exe"
$appIcon = Join-Path $PetDir "assets\DshPet.ico"
if (-not (Test-Path -LiteralPath $appIcon)) {
    throw "未找到应用图标: $appIcon（运行 python scripts\make_app_icon.py 生成）"
}
Push-Location $PetDir
try {
    # onedir：Python/Qt 运行库只解包一次到 _internal，启动不再像 onefile
    # 那样每次把整包释放到临时目录。pets/assets 由下方复制到 exe 同级目录。
    $pyArgs = @(
        "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", "DshPet", "--icon", $appIcon,
        "--hidden-import", "pet_settings", "--hidden-import", "animation_model",
        "--hidden-import", "pet_config", "--hidden-import", "pet_log"
    )
    $code = Invoke-Native { & $Python @pyArgs pet_app.py }
    if ($code -ne 0) { throw "PyInstaller 失败（退出码 $code）" }
} finally {
    Pop-Location
}

New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
$builtDir = Join-Path $PetDir "dist\DshPet"
$builtExe = Join-Path $builtDir "DshPet.exe"
if (-not (Test-Path $builtExe)) { throw "PyInstaller 未生成预期的 onedir 产物: $builtExe" }
$staleInternal = Join-Path $DistDir "_internal"
if (Test-Path $staleInternal) { Remove-Item $staleInternal -Recurse -Force }
Copy-Item (Join-Path $builtDir "*") $DistDir -Recurse -Force
foreach ($dir in @("pets", "assets", "fonts")) {
    $src = Join-Path $PetDir $dir
    if (Test-Path $src) {
        $dst = Join-Path $DistDir $dir
        if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
        Copy-Item $src $dst -Recurse -Force
    }
}

Write-Host ""
Write-Host "打包完成：$DistDir\DshPet.exe" -ForegroundColor Green
Write-Host "便携目录已包含 _internal/、pets/ 与 assets/：整个 dist/ 目录可直接运行或替换部署目录。" -ForegroundColor Green
