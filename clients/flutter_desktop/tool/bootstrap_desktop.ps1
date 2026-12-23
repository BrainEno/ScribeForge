$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot/..

# Resolve dependencies against the official pub.dev / Google storage.
# Third-party mirrors (e.g. pub.flutter-io.cn) re-pack some archives
# (pdfrx, pdfrx_engine), so pub aborts with "wrong content-hash" even though
# the versions are fine. The official endpoints serve archives whose hashes
# match the version listings. Set PUB_HOSTED_URL yourself first to override.
if (-not $env:PUB_HOSTED_URL) {
  $env:PUB_HOSTED_URL = "https://pub.dev"
}
if (-not $env:FLUTTER_STORAGE_BASE_URL) {
  $env:FLUTTER_STORAGE_BASE_URL = "https://storage.googleapis.com"
}

function Require-Command([string]$Name, [string]$Hint) {
  if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
    Write-Host ""
    Write-Host "未找到 $Name。" -ForegroundColor Yellow
    Write-Host $Hint
    Write-Host "详细步骤见 docs/user-guide-zh.md 与 clients/flutter_desktop/README.md"
    exit 1
  }
}

Require-Command "flutter" "请安装 Flutter 3.47.7 stable 并加入 PATH：https://docs.flutter.dev/get-started/install/windows"

flutter --version
if ($LASTEXITCODE -ne 0) {
  Write-Host "flutter --version 失败；请先修复 Flutter SDK，再重新运行本脚本。" -ForegroundColor Yellow
  exit 1
}

flutter create --platforms=windows,macos,linux --project-name scribeforge_desktop .
if ($LASTEXITCODE -ne 0) {
  Write-Host "生成桌面运行器失败（windows/macos/linux）。见上方输出与 flutter doctor。" -ForegroundColor Yellow
  exit 1
}
Copy-Item -Force "assets/branding/app_icon.ico" "windows/runner/resources/app_icon.ico"
# Patch the generated Windows runner title & product name from scribeforge_desktop -> ScribeForge
if (Test-Path "windows/runner/main.cpp") {
  $mainCpp = Get-Content "windows/runner/main.cpp" -Raw -Encoding UTF8
  $mainCpp = $mainCpp -replace 'L"scribeforge_desktop"', 'L"ScribeForge"'
  Set-Content "windows/runner/main.cpp" $mainCpp -Encoding UTF8
}
if (Test-Path "windows/runner/Runner.rc") {
  $runnerRc = Get-Content "windows/runner/Runner.rc" -Raw -Encoding UTF8
  $runnerRc = $runnerRc -replace '"scribeforge_desktop"', '"ScribeForge"'
  Set-Content "windows/runner/Runner.rc" $runnerRc -Encoding UTF8
}
flutter pub get
if ($LASTEXITCODE -ne 0) {
  Write-Host ""
  Write-Host "依赖解析失败。若提示 wrong content-hash，请确认使用的是官方源：" -ForegroundColor Yellow
  Write-Host "  `$env:PUB_HOSTED_URL = 'https://pub.dev'"
  Write-Host "  `$env:FLUTTER_STORAGE_BASE_URL = 'https://storage.googleapis.com'"
  exit 1
}

Write-Host ""
Write-Host "完成。下一步：" -ForegroundColor Green
Write-Host "  flutter run -d windows"
Write-Host "首次启动后，在应用内点击「下载并配置」即可完成 OCR 环境与模型准备（无需命令行）。"
Write-Host "已下载过模型的机器会自动复用，不会重复下载。"
