"""Minimal zero-dependency ISO/IEC 18004 QR Code encoder (Versions 1–6, Level L).

Encodes LAN URLs up to 134 UTF-8 bytes into a boolean matrix and crisp SVG
without adding external Python or Dart packages.
"""

from __future__ import annotations

from collections.abc import Callable

# (version, size, total_data_cw, ec_cw_per_block, num_blocks, alignment_centers)
_VERSION_SPECS: tuple[tuple[int, int, int, int, int, tuple[int, ...]], ...] = (
    (1, 21, 19, 7, 1, ()),
    (2, 25, 34, 10, 1, (6, 18)),
    (3, 29, 55, 15, 1, (6, 22)),
    (4, 33, 80, 20, 1, (6, 26)),
    (5, 37, 108, 26, 1, (6, 30)),
    (6, 41, 136, 18, 2, (6, 34)),
)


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


def _format_bits_level_l(mask: int) -> int:
    data = (0b01 << 3) | (mask & 0b111)
    rem = data << 10
    for bit in range(14, 9, -1):
        if (rem >> bit) & 1:
            rem ^= 0x537 << (bit - 10)
    return ((data << 10) | rem) ^ 0x5412


def _encode_data_codewords(payload: bytes, data_cw: int) -> list[int]:
    bits: list[int] = []

    def append_bits(value: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((value >> shift) & 1)

    # Byte mode indicator (0100) + 8-bit length (valid for versions 1-9)
    append_bits(0b0100, 4)
    append_bits(len(payload), 8)
    for byte in payload:
        append_bits(byte, 8)

    capacity_bits = data_cw * 8
    terminator = min(4, capacity_bits - len(bits))
    append_bits(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = [int("".join(str(b) for b in bits[i : i + 8]), 2) for i in range(0, len(bits), 8)]
    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < data_cw:
        codewords.append(pad_cycle[pad_idx % 2])
        pad_idx += 1
    return codewords


def _interleave_blocks(data_cw: list[int], ec_per_block: int, num_blocks: int) -> list[int]:
    block_size = len(data_cw) // num_blocks
    data_blocks = [data_cw[i * block_size : (i + 1) * block_size] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(block, ec_per_block) for block in data_blocks]
    out: list[int] = []
    for i in range(block_size):
        for block in data_blocks:
            out.append(block[i])
    for i in range(ec_per_block):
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


def _build_base_matrix(
    size: int, alignment: tuple[int, ...]
) -> tuple[list[list[int | None]], list[list[bool]]]:
    grid: list[list[int | None]] = [[None] * size for _ in range(size)]
    _place_finder(grid, 0, 0)
    _place_finder(grid, 0, size - 7)
    _place_finder(grid, size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        grid[6][i] = bit
        grid[i][6] = bit

    # Alignment patterns
    for r in alignment:
        for c in alignment:
            if grid[r][c] is None:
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

    is_function = [[cell is not None for cell in row] for row in grid]
    return grid, is_function


def _apply_format_bits(matrix: list[list[int]], mask: int) -> None:
    size = len(matrix)
    bits = _format_bits_level_l(mask)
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


def _penalty(matrix: list[list[int]]) -> int:
    size = len(matrix)
    score = 0
    # Rule 1: adjacent modules in row/col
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
    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = matrix[r][c]
            if v == matrix[r][c + 1] == matrix[r + 1][c] == matrix[r + 1][c + 1]:
                score += 3
    # Rule 4: dark/light balance
    dark = sum(sum(row) for row in matrix)
    ratio = abs(dark * 100 // (size * size) - 50)
    score += (ratio // 5) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode ``text`` (up to 134 UTF-8 bytes) into a QR boolean matrix."""
    payload = text.encode("utf-8")
    if not payload:
        raise ValueError("QR payload must not be empty")

    chosen = None
    for spec in _VERSION_SPECS:
        # 4-bit mode + 8-bit length = 12 bits overhead -> max bytes = data_cw - 2
        if len(payload) <= spec[2] - 2:
            chosen = spec
            break
    if chosen is None:
        raise ValueError(f"QR payload too long ({len(payload)} bytes; max supported is 134 bytes)")

    _version, size, total_data_cw, ec_per_block, num_blocks, alignment = chosen
    data_cw = _encode_data_codewords(payload, total_data_cw)
    all_cw = _interleave_blocks(data_cw, ec_per_block, num_blocks)
    bit_stream = [(cw >> shift) & 1 for cw in all_cw for shift in range(7, -1, -1)]

    base_grid, is_function = _build_base_matrix(size, alignment)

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
        _apply_format_bits(candidate, mask_idx)
        score = _penalty(candidate)
        if score < best_score:
            best_score = score
            best_matrix = candidate

    assert best_matrix is not None
    return [[bool(cell) for cell in row] for row in best_matrix]


def render_qr_svg(
    text: str,
    *,
    module_size: int = 6,
    quiet_zone: int = 4,
    dark_color: str = "#1b1917",
    light_color: str = "#ffffff",
) -> str:
    """Render ``text`` as a crisp self-contained SVG QR code."""
    matrix = encode_qr_matrix(text)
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
