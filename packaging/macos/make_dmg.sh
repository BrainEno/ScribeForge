#!/usr/bin/env bash
# Package ScribeForge.app into a distributable .dmg.
#
# The image is a compressed (UDZO) disk image containing the app next to an
# /Applications symlink, which is the layout users expect for drag-to-install.
#
# Usage: make_dmg.sh <ScribeForge.app> <out.dmg> [volume name]
#
# Exit codes: 0 success, 1 unusable input, 2 missing tool.

set -euo pipefail

APP="${1:?path to ScribeForge.app required}"
DMG="${2:?output dmg path required}"
VOLUME="${3:-ScribeForge}"

[[ -d "$APP" ]] || { echo "error: not an app bundle: $APP" >&2; exit 1; }
command -v hdiutil >/dev/null 2>&1 || { echo "error: hdiutil not found (macOS only)" >&2; exit 2; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
STAGE="$WORK/stage"
mkdir -p "$STAGE"

# ditto copies the bundle verbatim, including symlinks inside the framework
# directories that cp -R can mangle.
ditto "$APP" "$STAGE/$(basename "$APP")"
ln -s /Applications "$STAGE/Applications"

mkdir -p "$(dirname "$DMG")"
rm -f "$DMG"

# UDZO keeps the download small; a fixed volume name keeps the mount point
# predictable for the smoke test that mounts this image.
# Retry transient "Resource busy" failures caused by macOS Spotlight/diskarbitration
# indexing the temporary staging mount on CI runners.
MAX_ATTEMPTS=5
DELAY=2
attempt=1
while true; do
  rm -f "$DMG"
  err_file="$WORK/hdiutil.err"
  if hdiutil create \
    -volname "$VOLUME" \
    -srcfolder "$STAGE" \
    -ov \
    -format UDZO \
    -imagekey zlib-level=9 \
    "$DMG" >/dev/null 2>"$err_file"; then
    break
  fi
  err_msg="$(cat "$err_file")"
  if [[ "$attempt" -lt "$MAX_ATTEMPTS" && "$err_msg" == *"Resource busy"* ]]; then
    echo "hdiutil create hit transient Resource busy (attempt $attempt/$MAX_ATTEMPTS); retrying in ${DELAY}s..." >&2
    sleep "$DELAY"
    DELAY=$((DELAY * 2))
    attempt=$((attempt + 1))
    continue
  fi
  printf '%s\n' "$err_msg" >&2
  exit 1
done

echo "Wrote $DMG"
