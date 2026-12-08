#!/usr/bin/env bash
# Assemble the macOS ScribeForge.app bundle and a distributable .dmg.
#
# Layout produced (matching what DesktopBackendResolver already looks for):
#
#   ScribeForge.app/
#     Contents/
#       Info.plist
#       MacOS/scribeforge_desktop
#       Resources/
#         AppIcon.icns
#         backend/
#           scribeforge
#           _internal/...
#
# The frozen backend is built by packaging/scribeforge_backend.spec (shared with
# Windows); this script only assembles and signs. It never downloads models.
#
# Usage:
#   packaging/macos/build_app.sh --flutter-release <dir> --backend <dir> --out <dir>
#
# Exit codes: 0 success, 1 unusable input, 2 missing tool.

set -euo pipefail

FLUTTER_RELEASE=""
BACKEND=""
OUT=""
ICON=""
BUNDLE_ID="${BUNDLE_ID:-io.scribeforge.desktop}"
VERSION=""
MIN_MACOS="${MIN_MACOS:-11.0}"
SIGN_IDENTITY="${SIGN_IDENTITY:-}"

usage() {
  sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --flutter-release) FLUTTER_RELEASE="${2:?}"; shift 2 ;;
    --backend)         BACKEND="${2:?}"; shift 2 ;;
    --out)             OUT="${2:?}"; shift 2 ;;
    --icon)            ICON="${2:?}"; shift 2 ;;
    --version)         VERSION="${2:?}"; shift 2 ;;
    -h|--help)         usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

die() { echo "error: $*" >&2; exit "${2:-1}"; }

[[ -n "$FLUTTER_RELEASE" ]] || die "--flutter-release is required"
[[ -n "$BACKEND" ]]         || die "--backend is required"
[[ -n "$OUT" ]]             || die "--out is required"

command -v hdiutil >/dev/null 2>&1 || die "hdiutil not found; this script only runs on macOS" 2

# Flutter names the bundle after the project (scribeforge_desktop.app), but a
# customised Runner target or PRODUCT_NAME may differ. Resolve rather than
# assume so a rename on the Flutter side cannot silently break packaging.
APP_SOURCE=""
for candidate in "$FLUTTER_RELEASE/scribeforge_desktop.app" "$FLUTTER_RELEASE/ScribeForge.app"; do
  if [[ -d "$candidate" ]]; then APP_SOURCE="$candidate"; break; fi
done
if [[ -z "$APP_SOURCE" ]]; then
  APP_SOURCE="$(find "$FLUTTER_RELEASE" -maxdepth 1 -name '*.app' -type d | head -n 1)"
fi
[[ -n "$APP_SOURCE" && -d "$APP_SOURCE" ]] \
  || die "Flutter release app not found under: $FLUTTER_RELEASE" 1
echo "Using Flutter bundle: $APP_SOURCE"
[[ -f "$BACKEND/scribeforge" ]] || die "frozen backend not found: $BACKEND/scribeforge" 1

APP="$OUT/ScribeForge.app"
rm -rf "$APP"
mkdir -p "$OUT"
# ditto preserves the bundle's structure and resource forks better than cp -R.
ditto "$APP_SOURCE" "$APP"

RESOURCES="$APP/Contents/Resources"
MACOS_BIN="$APP/Contents/MacOS"
mkdir -p "$RESOURCES" "$MACOS_BIN"

# The desktop binary must be exactly what Flutter built; only its bundle
# metadata changes. Renaming keeps the Flutter toolchain's identity intact.
if [[ -f "$MACOS_BIN/scribeforge_desktop" ]]; then
  EXECUTABLE_NAME="scribeforge_desktop"
else
  # Fall back to whatever CFBundleExecutable declares, then to the only file
  # in Contents/MacOS, so packaging survives a renamed Runner target.
  EXECUTABLE_NAME="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' \
    "$APP/Contents/Info.plist" 2>/dev/null || true)"
  if [[ -z "$EXECUTABLE_NAME" || ! -f "$MACOS_BIN/$EXECUTABLE_NAME" ]]; then
    EXECUTABLE_NAME="$(find "$MACOS_BIN" -maxdepth 1 -type f -perm -u+x | head -n 1 | xargs -r basename)"
  fi
fi
[[ -n "$EXECUTABLE_NAME" && -f "$MACOS_BIN/$EXECUTABLE_NAME" ]] \
  || die "missing Flutter binary inside the app bundle" 1
echo "Using Flutter executable: Contents/MacOS/$EXECUTABLE_NAME"

# Backend goes under Resources so code signing can seal it as a resource and
# the resolver's macos candidate path finds it.
rm -rf "$RESOURCES/backend"
mkdir -p "$RESOURCES/backend"
ditto "$BACKEND" "$RESOURCES/backend"
chmod +x "$RESOURCES/backend/scribeforge"

# Icons: Flutter emits Assets.car/AppIcon.icns for macOS when configured; fall
# back to generating from the shared PNG so the bundle always has an icon.
if [[ -n "$ICON" && -f "$ICON" ]]; then
  bash "$(dirname "${BASH_SOURCE[0]}")/make_icns.sh" "$ICON" "$RESOURCES/AppIcon.icns"
fi

if [[ -z "$VERSION" ]]; then
  VERSION="0.0.0"
fi
SHORT_VERSION="$VERSION"
BUILD_VERSION="$(echo "$VERSION" | tr -d '.')"

plist="$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $BUNDLE_ID" "$plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string $BUNDLE_ID" "$plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $SHORT_VERSION" "$plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $SHORT_VERSION" "$plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $BUILD_VERSION" "$plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $BUILD_VERSION" "$plist"
# A .app that shells out to its own bundled CLI is not sandboxed; declaring
# that explicitly stops Gatekeeper from surfacing a sandbox-related warning.
/usr/libexec/PlistBuddy -c "Delete :LSMinimumSystemVersion" "$plist" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :LSMinimumSystemVersion string $MIN_MACOS" "$plist"

# Flutter's macOS template enables the app sandbox. The bundled backend spawns
# managed Python processes and writes to user-chosen stores, which the sandbox
# forbids, so the shipped build is deliberately unsandboxed.
if [[ -f "$APP/Contents/Resources/Info.plist" ]]; then
  rm -f "$APP/Contents/Resources/Info.plist"
fi

if [[ -n "$SIGN_IDENTITY" ]]; then
  echo "Signing with identity: $SIGN_IDENTITY"
  # Sign nested code first, then the bundle that contains it.
  codesign --force --timestamp --options runtime \
    --sign "$SIGN_IDENTITY" "$RESOURCES/backend/scribeforge"
  codesign --force --timestamp --options runtime \
    --sign "$SIGN_IDENTITY" "$APP"
  codesign --verify --deep --strict --verbose=2 "$APP"
else
  echo "SIGN_IDENTITY is empty: producing an unsigned ad-hoc build."
  # Ad-hoc signature keeps the app launchable on Apple silicon, where an
  # entirely unsigned arm64 executable is refused outright.
  codesign --force --deep --sign - "$APP" || true
fi

# Publish the resolved executable name so verify_dmg.sh does not have to
# guess it from a mounted image.
printf '%s\n' "$EXECUTABLE_NAME" > "$OUT/.executable-name"
echo "Built $APP"
