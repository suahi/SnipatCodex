# 一键打包免安装单文件 SnipatCodex.exe 脚本
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== 正在使用 PyInstaller 打包免安装单文件 SnipatCodex.exe ===" -ForegroundColor Cyan

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "SnipatCodex" `
    --exclude-module "numpy" `
    --exclude-module "scipy" `
    --exclude-module "pandas" `
    --exclude-module "matplotlib" `
    --exclude-module "PIL" `
    --exclude-module "tkinter" `
    --exclude-module "IPython" `
    --exclude-module "pytest" `
    --collect-data "certifi" `
    --hidden-import "certifi" `
    --hidden-import "comtypes" `
    --hidden-import "comtypes.client" `
    --hidden-import "comtypes.stream" `
    --hidden-import "win32gui" `
    --hidden-import "win32con" `
    --hidden-import "win32process" `
    --hidden-import "win32api" `
    main.py

if ($LASTEXITCODE -ne 0) {
    Write-Error "打包失败，退出码：$LASTEXITCODE"
    exit $LASTEXITCODE
}

$exePath = Join-Path $PSScriptRoot "dist\SnipatCodex.exe"
if (Test-Path $exePath) {
    $sizeMB = [math]::Round((Get-Item $exePath).Length / 1MB, 2)
    Write-Host "✅ 打包成功：$exePath（体积约 ${sizeMB} MB）" -ForegroundColor Green
    Write-Host "提示：你可以直接把 dist\SnipatCodex.exe 复制到任意 Windows 电脑双击运行，无需安装 Python。" -ForegroundColor Yellow
}
