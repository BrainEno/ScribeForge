#!/usr/bin/env bash
# Build an .icns from a single PNG using only macOS tooling.
#
# Usage: make_icns.sh <source.png> <out.icns>

set -euo pipefail

SOURCE="${1:?source png required}"
OUT="${2:?output icns required}"

[[ -f "$SOURCE" ]] || { echo "error: no such png: $SOURCE" >&2; exit 1; }
command -v sips    >/dev/null 2>&1 || { echo "error: sips not found (macOS only)" >&2; exit 2; }
command -v iconutil >/dev/null 2>&1 || { echo "error: iconutil not found (macOS only)" >&2; exit 2; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

ICONSET="$WORK/AppIcon.iconset"
mkdir -p "$ICONSET"

# The 10 canonical sizes an .icns is expected to carry.
for size in 16 32 128 256 512; do
  sips -z "$size" "$size"          "$SOURCE" --out "$ICONSET/icon_${size}x${size}.png"    >/dev/null
  double=$((size * 2))
  sips -z "$double" "$double"      "$SOURCE" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done

mkdir -p "$(dirname "$OUT")"
iconutil -c icns "$ICONSET" -o "$OUT"
echo "Wrote $OUT"
