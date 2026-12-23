#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."

# Resolve dependencies against the official pub.dev / Google storage.
# Third-party mirrors (e.g. pub.flutter-io.cn) re-pack some archives
# (pdfrx, pdfrx_engine), so pub aborts with "wrong content-hash" even though
# the versions are fine. The official endpoints serve archives whose hashes
# match the version listings. Export PUB_HOSTED_URL yourself first to override.
: "${PUB_HOSTED_URL:=https://pub.dev}"
: "${FLUTTER_STORAGE_BASE_URL:=https://storage.googleapis.com}"
export PUB_HOSTED_URL FLUTTER_STORAGE_BASE_URL

if ! command -v flutter >/dev/null 2>&1; then
  echo "未找到 flutter。请安装 Flutter 3.47.7 stable 并加入 PATH："
  echo "  https://docs.flutter.dev/get-started/install"
  echo "详细步骤见 docs/user-guide-zh.md 与 clients/flutter_desktop/README.md"
  exit 1
fi

flutter --version
flutter create --platforms=windows,macos,linux --project-name scribeforge_desktop .
cp assets/branding/app_icon.ico windows/runner/resources/app_icon.ico
# Apply ScribeForge branding to macOS runner icon set & display name when on macOS
if [ "$(uname -s)" = "Darwin" ] && [ -f "assets/branding/scribeforge-icon.png" ] && command -v sips >/dev/null 2>&1; then
  ICONSET_DIR="macos/Runner/Assets.xcassets/AppIcon.appiconset"
  if [ -d "$ICONSET_DIR" ]; then
    for sz in 16 32 64 128 256 512 1024; do
      sips -z "$sz" "$sz" "assets/branding/scribeforge-icon.png" --out "$ICONSET_DIR/app_icon_${sz}.png" >/dev/null 2>&1 || true
    done
  fi
  if [ -f "macos/Runner/Info.plist" ] && [ -x "/usr/libexec/PlistBuddy" ]; then
    /usr/libexec/PlistBuddy -c "Set :CFBundleName ScribeForge" "macos/Runner/Info.plist" >/dev/null 2>&1 || true
  fi
fi
if [ -f "windows/runner/main.cpp" ]; then
  sed -i.bak 's/L"scribeforge_desktop"/L"ScribeForge"/g' "windows/runner/main.cpp" && rm -f "windows/runner/main.cpp.bak"
fi
if ! flutter pub get; then
  echo ""
  echo "依赖解析失败。若提示 wrong content-hash，请使用官方源："
  echo "  export PUB_HOSTED_URL=https://pub.dev"
  echo "  export FLUTTER_STORAGE_BASE_URL=https://storage.googleapis.com"
  exit 1
fi

echo ""
echo "完成。下一步：flutter run -d windows（或 macos / linux）"
echo "首次启动后在应用内点击「下载并配置」即可完成 OCR 环境与模型准备，无需命令行；"
echo "已下载过模型的机器会自动复用，不会重复下载。"
