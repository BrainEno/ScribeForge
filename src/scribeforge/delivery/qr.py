"""Zero-dependency ISO/IEC 18004 QR Code encoder (Versions 1-10, Levels L & M).

Encodes LAN URLs up to 213 UTF-8 bytes at Error Correction Level M (default,
15% recovery for reliable mobile camera scanning under screen glare) or up to
271 UTF-8 bytes at Level L (7% recovery), with full ISO/IEC 18004 mask
evaluation (Rules 1-4), 18-bit BCH version information for Versions 7-10,
and standard 4-module quiet zones.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


class QrPayloadTooLongError(ValueError):
    """Raised when the UTF-8 payload exceeds the maximum QR capacity."""


@dataclass(frozen=True, slots=True)
class _VersionSpec:
    version: int
    size: int
    total_data_cw: int
    ec_cw_per_block: int
    group1_blocks: int
    group1_data_cw: int
    group2_blocks: int
    group2_data_cw: int
    alignment_centers: tuple[int, ...]


# ISO/IEC 18004 Table 9 — Versions 1-10 for Level L and Level M
_SPECS_BY_LEVEL: dict[str, tuple[_VersionSpec, ...]] = {
    "L": (
        _VersionSpec(1, 21, 19, 7, 1, 19, 0, 0, ()),
        _VersionSpec(2, 25, 34, 10, 1, 34, 0, 0, (6, 18)),
        _VersionSpec(3, 29, 55, 15, 1, 55, 0, 0, (6, 22)),
        _VersionSpec(4, 33, 80, 20, 1, 80, 0, 0, (6, 26)),
        _VersionSpec(5, 37, 108, 26, 1, 108, 0, 0, (6, 30)),
        _VersionSpec(6, 41, 136, 18, 2, 68, 0, 0, (6, 34)),
        _VersionSpec(7, 45, 156, 20, 2, 78, 0, 0, (6, 22, 38)),
        _VersionSpec(8, 49, 194, 24, 2, 97, 0, 0, (6, 24, 42)),
        _VersionSpec(9, 53, 232, 30, 2, 116, 0, 0, (6, 26, 46)),
        _VersionSpec(10, 57, 274, 18, 2, 68, 2, 69, (6, 28, 50)),
    ),
    "M": (
        _VersionSpec(1, 21, 16, 10, 1, 16, 0, 0, ()),
        _VersionSpec(2, 25, 28, 16, 1, 28, 0, 0, (6, 18)),
        _VersionSpec(3, 29, 44, 26, 1, 44, 0, 0, (6, 22)),
        _VersionSpec(4, 33, 64, 18, 2, 32, 0, 0, (6, 26)),
        _VersionSpec(5, 37, 86, 24, 2, 43, 0, 0, (6, 30)),
        _VersionSpec(6, 41, 108, 16, 4, 27, 0, 0, (6, 34)),
        _VersionSpec(7, 45, 124, 18, 4, 31, 0, 0, (6, 22, 38)),
        _VersionSpec(8, 49, 154, 22, 2, 38, 2, 39, (6, 24, 42)),
        _VersionSpec(9, 53, 182, 22, 3, 36, 2, 37, (6, 26, 46)),
        _VersionSpec(10, 57, 216, 26, 4, 43, 1, 44, (6, 28, 50)),
    ),
}

_EC_INDICATOR_BITS: dict[str, int] = {
    "L": 0b01,
    "M": 0b00,
}

# ISO/IEC 18004 Annex D — 18-bit BCH(18,6) version info for Versions 7-10
_VERSION_INFO_BITS: dict[int, int] = {
    7: 0x07C94,
    8: 0x085BC,
    9: 0x09A99,
    10: 0x0A4D3,
}


def max_qr_payload_bytes(error_correction: str = "M") -> int:
    """Return maximum UTF-8 byte capacity for the given error-correction level."""
    level = error_correction.upper()
    if level not in _SPECS_BY_LEVEL:
        raise ValueError(
            f"Unsupported error correction level: {error_correction!r} (use 'L' or 'M')"
        )
    # Version 10 uses 16-bit byte-mode length indicator (4 + 16 = 20 bits -> 3 bytes overhead)
    return _SPECS_BY_LEVEL[level][-1].total_data_cw - 3


def _gf_mul(x: int, y: int) -> int:
    result = 0
    for i in range(7, -1, -1):
        result = (result << 1) ^ ((result >> 7) * 0x11D)
        if (y >> i) & 1:
            result ^= x
    return result


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    root = 1
    for _ in range(degree):
        next_poly = [0] * (len(poly) + 1)
        for i, coeff in enumerate(poly):
            next_poly[i] ^= coeff
            next_poly[i + 1] ^= _gf_mul(coeff, root)
        poly = next_poly
        root = _gf_mul(root, 2)
    return poly


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = _rs_generator(degree)
    rem = [0] * degree
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        for i in range(degree):
            rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _format_bits(level: str, mask: int) -> int:
    data = (_EC_INDICATOR_BITS[level] << 3) | (mask & 0b111)
    rem = data << 10
    for bit in range(14, 9, -1):
        if (rem >> bit) & 1:
            rem ^= 0x537 << (bit - 10)
    return ((data << 10) | rem) ^ 0x5412


def _char_count_bits(version: int) -> int:
    # Byte mode uses 8 bits for Versions 1-9, and 16 bits for Versions 10-40.
    return 8 if version <= 9 else 16


def _max_bytes_for_spec(spec: _VersionSpec) -> int:
    header_bits = 4 + _char_count_bits(spec.version)
    return (spec.total_data_cw * 8 - header_bits) // 8


def _encode_data_codewords(payload: bytes, spec: _VersionSpec) -> list[int]:
    bits: list[int] = []

    def append_bits(value: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((value >> shift) & 1)

    append_bits(0b0100, 4)  # Byte mode indicator
    append_bits(len(payload), _char_count_bits(spec.version))
    for byte in payload:
        append_bits(byte, 8)

    capacity_bits = spec.total_data_cw * 8
    terminator = min(4, capacity_bits - len(bits))
    append_bits(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = [int("".join(str(b) for b in bits[i : i + 8]), 2) for i in range(0, len(bits), 8)]
    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < spec.total_data_cw:
        codewords.append(pad_cycle[pad_idx % 2])
        pad_idx += 1
    return codewords


def _interleave_blocks(data_cw: list[int], spec: _VersionSpec) -> list[int]:
    data_blocks: list[list[int]] = []
    offset = 0
    for _ in range(spec.group1_blocks):
        data_blocks.append(data_cw[offset : offset + spec.group1_data_cw])
        offset += spec.group1_data_cw
    for _ in range(spec.group2_blocks):
        data_blocks.append(data_cw[offset : offset + spec.group2_data_cw])
        offset += spec.group2_data_cw

    ec_blocks = [_rs_remainder(block, spec.ec_cw_per_block) for block in data_blocks]

    max_data_len = max(len(block) for block in data_blocks)
    out: list[int] = []
    for i in range(max_data_len):
        for block in data_blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(spec.ec_cw_per_block):
        for block in ec_blocks:
            out.append(block[i])
    return out


def _place_finder(grid: list[list[int | None]], row: int, col: int) -> None:
    size = len(grid)
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            r, c = row + dr, col + dc
            if not (0 <= r < size and 0 <= c < size):
                continue
            if 0 <= dr <= 6 and 0 <= dc <= 6:
                is_dark = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
            else:
                is_dark = False
            grid[r][c] = 1 if is_dark else 0


def _place_alignment(grid: list[list[int | None]], row: int, col: int) -> None:
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            is_dark = max(abs(dr), abs(dc)) in (0, 2)
            grid[row + dr][col + dc] = 1 if is_dark else 0


def _place_version_info(grid: list[list[int | None]], version: int) -> None:
    bits = _VERSION_INFO_BITS.get(version)
    if bits is None:
        return
    size = len(grid)
    for i in range(18):
        bit = (bits >> i) & 1
        row = i // 3
        col = size - 11 + (i % 3)
        grid[row][col] = bit
        grid[col][row] = bit


def _build_base_matrix(spec: _VersionSpec) -> tuple[list[list[int | None]], list[list[bool]]]:
    size = spec.size
    grid: list[list[int | None]] = [[None] * size for _ in range(size)]
    _place_finder(grid, 0, 0)
    _place_finder(grid, 0, size - 7)
    _place_finder(grid, size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        grid[6][i] = bit
        grid[i][6] = bit

    # Alignment patterns (skip only positions overlapping the three finder patterns)
    for r in spec.alignment_centers:
        for c in spec.alignment_centers:
            overlaps_finder = (
                (r <= 8 and c <= 8) or (r <= 8 and c >= size - 9) or (r >= size - 9 and c <= 8)
            )
            if not overlaps_finder:
                _place_alignment(grid, r, c)

    # Dark module
    grid[size - 8][8] = 1

    # Reserve format info cells
    for i in range(9):
        if i != 6:
            grid[8][i] = grid[8][i] if grid[8][i] is not None else 0
            grid[i][8] = grid[i][8] if grid[i][8] is not None else 0
    for i in range(8):
        grid[8][size - 1 - i] = 0
        grid[size - 1 - i][8] = 0

    # Version information blocks (Versions 7+)
    if spec.version >= 7:
        _place_version_info(grid, spec.version)

    is_function = [[cell is not None for cell in row] for row in grid]
    return grid, is_function


def _apply_format_bits(matrix: list[list[int]], level: str, mask: int) -> None:
    size = len(matrix)
    bits = _format_bits(level, mask)
    for i in range(6):
        matrix[8][i] = (bits >> (14 - i)) & 1
    matrix[8][7] = (bits >> 8) & 1
    matrix[8][8] = (bits >> 7) & 1
    matrix[7][8] = (bits >> 6) & 1
    for i in range(6):
        matrix[5 - i][8] = (bits >> (5 - i)) & 1

    for i in range(8):
        matrix[8][size - 1 - i] = (bits >> i) & 1
    for i in range(7):
        matrix[size - 7 + i][8] = (bits >> (14 - i)) & 1


_MASKS: tuple[Callable[[int, int], bool], ...] = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
    lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
    lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
    lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
)

_FINDER_LIKE_A = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
_FINDER_LIKE_B = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)


def _penalty(matrix: list[list[int]]) -> int:
    size = len(matrix)
    score = 0
    # Rule 1: adjacent modules of the same color in row/col
    for r in range(size):
        run = 1
        for c in range(1, size):
            if matrix[r][c] == matrix[r][c - 1]:
                run += 1
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
            else:
                run = 1
    for c in range(size):
        run = 1
        for r in range(1, size):
            if matrix[r][c] == matrix[r - 1][c]:
                run += 1
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
            else:
                run = 1
    # Rule 2: 2x2 blocks of same color
    for r in range(size - 1):
        for c in range(size - 1):
            v = matrix[r][c]
            if v == matrix[r][c + 1] == matrix[r + 1][c] == matrix[r + 1][c + 1]:
                score += 3
    # Rule 3: finder-like 1:1:3:1:1 patterns in rows and columns
    for r in range(size):
        row = matrix[r]
        for c in range(size - 10):
            window = tuple(row[c : c + 11])
            if window == _FINDER_LIKE_A or window == _FINDER_LIKE_B:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            window = tuple(matrix[r + k][c] for k in range(11))
            if window == _FINDER_LIKE_A or window == _FINDER_LIKE_B:
                score += 40
    # Rule 4: dark/light balance
    dark = sum(sum(row) for row in matrix)
    ratio = abs(dark * 100 // (size * size) - 50)
    score += (ratio // 5) * 10
    return score


def encode_qr_matrix(text: str, *, error_correction: str = "M") -> list[list[bool]]:
    """Encode ``text`` into an ISO/IEC 18004 QR boolean matrix.

    Defaults to Error Correction Level M (15% recovery, Versions 1-10, up to
    213 UTF-8 bytes). Pass ``error_correction='L'`` for up to 271 UTF-8 bytes.
    """
    level = error_correction.upper()
    if level not in _SPECS_BY_LEVEL:
        raise ValueError(
            f"Unsupported error correction level: {error_correction!r} (use 'L' or 'M')"
        )
    payload = text.encode("utf-8")
    if not payload:
        raise ValueError("QR payload must not be empty")

    specs = _SPECS_BY_LEVEL[level]
    chosen = next((spec for spec in specs if len(payload) <= _max_bytes_for_spec(spec)), None)
    if chosen is None:
        max_bytes = _max_bytes_for_spec(specs[-1])
        raise QrPayloadTooLongError(
            f"QR payload too long ({len(payload)} bytes; max supported for Level {level} is {max_bytes} bytes)"
        )

    data_cw = _encode_data_codewords(payload, chosen)
    all_cw = _interleave_blocks(data_cw, chosen)
    bit_stream = [(cw >> shift) & 1 for cw in all_cw for shift in range(7, -1, -1)]

    base_grid, is_function = _build_base_matrix(chosen)
    size = chosen.size

    # Place data bits in zig-zag order
    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_function[row][c]:
                    bit = bit_stream[bit_idx] if bit_idx < len(bit_stream) else 0
                    base_grid[row][c] = bit
                    bit_idx += 1
        col -= 2
        upward = not upward

    best_matrix: list[list[int]] | None = None
    best_score = 10**9
    for mask_idx, mask_fn in enumerate(_MASKS):
        candidate = [
            [
                (cell ^ 1) if (not is_function[r][c] and mask_fn(r, c)) else cell
                for c, cell in enumerate(row)
            ]
            for r, row in enumerate(
                [[cell if cell is not None else 0 for cell in r_row] for r_row in base_grid]
            )
        ]
        _apply_format_bits(candidate, level, mask_idx)
        score = _penalty(candidate)
        if score < best_score:
            best_score = score
            best_matrix = candidate

    assert best_matrix is not None
    return [[bool(cell) for cell in row] for row in best_matrix]


def render_qr_svg(
    text: str,
    *,
    error_correction: str = "M",
    module_size: int = 6,
    quiet_zone: int = 4,
    dark_color: str = "#1b1917",
    light_color: str = "#ffffff",
) -> str:
    """Render ``text`` as a crisp self-contained SVG QR code with 4-module quiet zone."""
    if quiet_zone < 4:
        raise ValueError("quiet_zone must be at least 4 modules per ISO/IEC 18004")
    matrix = encode_qr_matrix(text, error_correction=error_correction)
    dim = len(matrix)
    total = (dim + quiet_zone * 2) * module_size
    rects: list[str] = []
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                x = (c + quiet_zone) * module_size
                y = (r + quiet_zone) * module_size
                rects.append(
                    f'<rect x="{x}" y="{y}" width="{module_size}" height="{module_size}"/>'
                )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="{light_color}"/>'
        f'<g fill="{dark_color}">{"".join(rects)}</g>'
        "</svg>"
    )
