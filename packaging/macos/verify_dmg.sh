#!/usr/bin/env bash
# Verify a ScribeForge .dmg is installable and its bundled backend runs.
#
# This is the macOS counterpart of packaging/windows/Test-InstalledDesktop.ps1:
# it mounts the image, copies the app out the way a user would, and proves the
# frozen backend works with no system Python available.
#
# Usage: verify_dmg.sh <path.dmg> <work dir>
#
# Exit codes: 0 success, 1 verification failure, 2 missing tool.

set -euo pipefail

DMG="${1:?path to dmg required}"
WORK="${2:?work directory required}"

[[ -f "$DMG" ]] || { echo "error: no such dmg: $DMG" >&2; exit 1; }
command -v hdiutil >/dev/null 2>&1 || { echo "error: hdiutil not found (macOS only)" >&2; exit 2; }

MOUNT="$WORK/mnt"
rm -rf "$MOUNT" "$WORK/installed"
mkdir -p "$MOUNT"

cleanup() {
  hdiutil detach "$MOUNT" -quiet -force >/dev/null 2>&1 || true
}
trap cleanup EXIT

hdiutil attach "$DMG" -mountpoint "$MOUNT" -nobrowse -readonly -quiet

APP="$MOUNT/ScribeForge.app"
[[ -d "$APP" ]] || { echo "error: ScribeForge.app missing from the image" >&2; exit 1; }
[[ -L "$MOUNT/Applications" ]] || {
  echo "error: the image has no /Applications symlink; drag-to-install is broken" >&2
  exit 1
}

# Copy out while still mounted, exactly as Finder's drag does.
mkdir -p "$WORK/installed"
ditto "$APP" "$WORK/installed/ScribeForge.app"
hdiutil detach "$MOUNT" -quiet -force >/dev/null 2>&1 || true
trap - EXIT

INSTALLED="$WORK/installed/ScribeForge.app"
# Resolve the executable name rather than hard-coding it: build_app.sh writes
# the resolved name next to the .app, and CFBundleExecutable is authoritative.
EXEC_NAME=""
if [[ -f "$WORK/executable-name" ]]; then
  EXEC_NAME="$(cat "$WORK/executable-name")"
fi
if [[ -z "$EXEC_NAME" ]]; then
  EXEC_NAME="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' \
    "$INSTALLED/Contents/Info.plist" 2>/dev/null || true)"
fi
if [[ -z "$EXEC_NAME" ]]; then
  EXEC_NAME="$(find "$INSTALLED/Contents/MacOS" -maxdepth 1 -type f | head -n 1 | xargs -r basename)"
fi
[[ -n "$EXEC_NAME" ]] || { echo "error: cannot resolve the bundle executable" >&2; exit 1; }
BIN="$INSTALLED/Contents/MacOS/$EXEC_NAME"
echo "Resolved bundle executable: Contents/MacOS/$EXEC_NAME"
BACKEND="$INSTALLED/Contents/Resources/backend/scribeforge"

# A failure here is almost always an assembly mistake, and "missing" alone does
# not say *what* is there. Dump the layout so the CI log is diagnosable.
dump_bundle() {
  echo "--- bundle layout under $INSTALLED ---" >&2
  find "$INSTALLED" -maxdepth 4 -print 2>/dev/null | sed "s|$INSTALLED|.|" | head -n 80 >&2
  echo "--- Contents/MacOS ---" >&2
  ls -la "$INSTALLED/Contents/MacOS" >&2 2>/dev/null || echo "(no Contents/MacOS)" >&2
  echo "--- Resources/backend ---" >&2
  ls -la "$INSTALLED/Contents/Resources/backend" >&2 2>/dev/null || echo "(no backend)" >&2
}

if [[ ! -x "$BIN" ]]; then
  echo "error: desktop binary missing or not executable: $BIN" >&2
  dump_bundle
  exit 1
fi
if [[ ! -x "$BACKEND" ]]; then
  echo "error: bundled backend missing or not executable: $BACKEND" >&2
  dump_bundle
  exit 1
fi

# Signature: an arm64 macOS binary must at least carry an ad-hoc signature.
if command -v codesign >/dev/null 2>&1; then
  if ! codesign --verify --deep --strict --verbose=4 "$INSTALLED"; then
    echo "error: bundle signature verification failed" >&2
    echo "--- codesign -dv ---" >&2
    codesign -dv --verbose=4 "$INSTALLED" 2>&1 | sed 's/^/  /' >&2 || true
    echo "--- nested signatures ---" >&2
    find "$INSTALLED" -type f -perm -u+x -print0 2>/dev/null \
      | xargs -0 -I{} sh -c 'codesign -dv "{}" 2>&1 | head -n 4; echo' >&2 || true
    exit 1
  fi
fi

# The backend must run with a PATH that contains no developer toolchain: the
# whole point of the frozen build is that the user needs no Python install.
echo "Running the bundled backend without the developer toolchain on PATH..."
SAVED_PATH="$PATH"
export PATH="/usr/bin:/bin:/usr/sbin:/sbin"
if ! "$BACKEND" --help > "$WORK/backend-help.txt" 2>&1; then
  echo "error: bundled backend --help failed" >&2
  cat "$WORK/backend-help.txt" >&2
  export PATH="$SAVED_PATH"
  exit 1
fi
if ! "$BACKEND" runtime-status --json > "$WORK/runtime-status.json" 2> "$WORK/runtime-status.err"; then
  echo "error: bundled backend runtime-status failed" >&2
  echo "--- stdout ---" >&2; cat "$WORK/runtime-status.json" >&2
  echo "--- stderr ---" >&2; cat "$WORK/runtime-status.err" >&2
  export PATH="$SAVED_PATH"
  exit 1
fi
export PATH="$SAVED_PATH"

python3 - "$WORK/runtime-status.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    status = json.load(handle)
assert status.get("schema_version") == 1, status
assert "backends" in status, status
print("bundled backend reported schema_version 1 with a backends block")
PY

# Worker sources and runtime locks must ship inside the bundle; without them a
# user could install the app but never set up OCR.
WORKER_ROOT="$INSTALLED/Contents/Resources/backend/_internal/worker-src/scribeforge/workers"
for worker in paddle_worker.py mineru_worker.py; do
  [[ -f "$WORKER_ROOT/$worker" ]] || { echo "error: missing worker source: $worker" >&2; exit 1; }
done
LOCK_ROOT="$INSTALLED/Contents/Resources/backend/_internal/worker-src/scribeforge/runtime/locks"
lock_count=$(find "$LOCK_ROOT" -name '*-py312-universal.txt' 2>/dev/null | wc -l | tr -d ' ')
[[ "$lock_count" = "6" ]] || { echo "error: expected 6 runtime locks, found $lock_count" >&2; exit 1; }

echo "OK: $DMG mounts, installs, is signed, and its backend runs without Python."
