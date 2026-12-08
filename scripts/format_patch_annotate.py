"""Turn a git diff into ::error annotations that survive GitHub's size limit."""

import pathlib
import sys

path = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fmt.patch")
if not path.is_file():
    print("::notice title=FMT::no diff file; dart format made no changes")
    raise SystemExit(0)

lines = path.read_text(errors="replace").splitlines()
if not lines:
    print("::notice title=FMT::dart format made no changes")
    raise SystemExit(0)

print(f"::notice title=FMT::dart format would rewrite {len(lines)} diff lines")

chunk = []
size = 0
index = 0
for line in lines:
    if size + len(line) > 3500:
        encoded = "%0A".join(item.replace("%", "%25") for item in chunk)
        print(f"::error title=FMT{index}::{encoded}")
        index += 1
        chunk, size = [], 0
    chunk.append(line)
    size += len(line) + 4
if chunk:
    encoded = "%0A".join(item.replace("%", "%25") for item in chunk)
    print(f"::error title=FMT{index}::{encoded}")
