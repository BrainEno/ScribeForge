"""Generate ScribeForge desktop brand icons (1024px PNG + multi-size Windows ICO).

Design motif:
  - Deep forest-emerald squircle (#1E5042 -> #113028) with burnished-gold border (#E4B95E)
  - Open antique stitched volume: warm-ivory parchment left page with classical lines
    transforming across a luminous gold fountain-nib diamond prism in the spine into
    clean modern structured typography lines on the right page.
  - Supersampled 2x (2048 -> 1024) for razor-sharp edges at 16px..1024px.
"""

from __future__ import annotations

import io
import math
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZES_ICO = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def _lerp_color(
    c1: tuple[int, int, int], c2: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def render_icon(size: int = 1024) -> Image.Image:
    s = size * 2  # 2x supersampling
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # 1. Forest-emerald vertical/radial gradient plate
    pad = int(s * 0.05)
    radius = int(s * 0.215)
    grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    top_c = (35, 89, 75)
    bot_c = (17, 48, 40)
    for y in range(pad, s - pad):
        t = (y - pad) / max(1, (s - 2 * pad))
        col = _lerp_color(top_c, bot_c, t)
        gdraw.line([(pad, y), (s - pad, y)], fill=(*col, 255))

    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((pad, pad, s - pad, s - pad), radius=radius, fill=255)
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)

    # 2. Outer subtle highlight + burnished-gold double border
    gold = (230, 185, 92, 255)
    gold_soft = (230, 185, 92, 110)
    gold_deep = (176, 132, 48, 255)
    border_inset = int(s * 0.075)
    draw.rounded_rectangle(
        (border_inset, border_inset, s - border_inset, s - border_inset),
        radius=int(radius * 0.90),
        outline=gold,
        width=max(4, int(s * 0.0085)),
    )
    inner_inset = int(s * 0.092)
    draw.rounded_rectangle(
        (inner_inset, inner_inset, s - inner_inset, s - inner_inset),
        radius=int(radius * 0.84),
        outline=gold_soft,
        width=max(2, int(s * 0.003)),
    )

    # 3. Book drop shadow
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    bx0, by0 = int(s * 0.165), int(s * 0.255)
    bx1, by1 = int(s * 0.835), int(s * 0.775)
    sdraw.rounded_rectangle(
        (bx0, by0 + int(s * 0.02), bx1, by1 + int(s * 0.025)),
        radius=int(s * 0.03),
        fill=(6, 18, 14, 155),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=int(s * 0.025)))
    img = Image.alpha_composite(img, shadow)
    draw = ImageDraw.Draw(img)

    # 4. Book leather cover & stacked page edges
    cx = s // 2
    cover_col = (68, 49, 36, 255)
    cover_right = (24, 66, 55, 255)
    draw.rounded_rectangle(
        (bx0, by0, cx + int(s * 0.01), by1), radius=int(s * 0.025), fill=cover_col
    )
    draw.rounded_rectangle(
        (cx - int(s * 0.01), by0, bx1, by1), radius=int(s * 0.025), fill=cover_right
    )

    # Stacked parchment edges
    edge_col = (214, 198, 168, 255)
    edge_dark = (180, 161, 130, 255)
    px0, py0 = int(s * 0.19), int(s * 0.24)
    px1, py1 = int(s * 0.81), int(s * 0.745)
    draw.rounded_rectangle(
        (px0 - int(s * 0.012), py0 + int(s * 0.014), px1 + int(s * 0.012), py1 + int(s * 0.018)),
        radius=int(s * 0.018),
        fill=edge_dark,
    )
    draw.rounded_rectangle(
        (px0 - int(s * 0.006), py0 + int(s * 0.007), px1 + int(s * 0.006), py1 + int(s * 0.009)),
        radius=int(s * 0.018),
        fill=edge_col,
    )

    # 5. Left antique parchment page & Right crisp ivory digital page
    parchment_l = (242, 230, 204, 255)
    parchment_r = (252, 250, 244, 255)
    draw.rounded_rectangle((px0, py0, cx, py1), radius=int(s * 0.016), fill=parchment_l)
    draw.rounded_rectangle((cx, py0, px1, py1), radius=int(s * 0.016), fill=parchment_r)

    # Center gutter crease
    for dx in range(-int(s * 0.022), int(s * 0.022)):
        alpha = int(58 * (1.0 - abs(dx) / (s * 0.022)))
        draw.line([(cx + dx, py0), (cx + dx, py1)], fill=(65, 52, 36, alpha))

    # 6. Left page: classical woodblock frame & ruled calligraphy lines
    ink_antique = (64, 52, 40, 225)
    ink_muted = (112, 95, 74, 180)
    lf_x0, lf_y0 = int(s * 0.225), int(s * 0.285)
    lf_x1, lf_y1 = int(s * 0.455), int(s * 0.695)
    draw.rectangle((lf_x0, lf_y0, lf_x1, lf_y1), outline=ink_antique, width=max(3, int(s * 0.005)))
    draw.rectangle(
        (
            lf_x0 + int(s * 0.01),
            lf_y0 + int(s * 0.01),
            lf_x1 - int(s * 0.01),
            lf_y1 - int(s * 0.01),
        ),
        outline=ink_muted,
        width=max(2, int(s * 0.0025)),
    )
    # Classical vertical/horizontal woodblock ink strokes
    line_y = lf_y0 + int(s * 0.042)
    step_y = int(s * 0.036)
    lengths = [0.85, 0.92, 0.78, 0.90, 0.68, 0.88, 0.80, 0.92, 0.72, 0.84]
    for idx, ratio in enumerate(lengths):
        y = line_y + idx * step_y
        if y > lf_y1 - int(s * 0.03):
            break
        w = int((lf_x1 - lf_x0 - int(s * 0.05)) * ratio)
        x_start = lf_x0 + int(s * 0.025)
        draw.rounded_rectangle(
            (x_start, y, x_start + w, y + int(s * 0.012)),
            radius=int(s * 0.004),
            fill=ink_antique if idx % 3 != 2 else ink_muted,
        )

    # 7. Right page: crisp modern OCR crop brackets + luminous gold & emerald typography bars
    rf_x0, rf_y0 = int(s * 0.545), int(s * 0.285)
    rf_x1, rf_y1 = int(s * 0.775), int(s * 0.695)
    forest_ink = (31, 81, 67, 255)
    corner_len = int(s * 0.038)
    cw = max(4, int(s * 0.0065))
    # Four viewfinder corner brackets
    for bx, by, dx, dy in [
        (rf_x0, rf_y0, 1, 1),
        (rf_x1, rf_y0, -1, 1),
        (rf_x0, rf_y1, 1, -1),
        (rf_x1, rf_y1, -1, -1),
    ]:
        draw.line([(bx, by), (bx + dx * corner_len, by)], fill=forest_ink, width=cw)
        draw.line([(bx, by), (bx, by + dy * corner_len)], fill=forest_ink, width=cw)

    # Modern structured text bars (gold heading + emerald body + gold verse)
    ry = rf_y0 + int(s * 0.042)
    r_specs = [
        (0.55, gold_deep, 0.018),
        (0.92, gold, 0.012),
        (0.86, gold, 0.012),
        (0.74, forest_ink, 0.013),
        (0.90, forest_ink, 0.013),
        (0.82, forest_ink, 0.013),
        (0.60, forest_ink, 0.013),
        (0.88, gold, 0.012),
        (0.76, gold, 0.012),
    ]
    for ratio, col, thick in r_specs:
        w = int((rf_x1 - rf_x0 - int(s * 0.045)) * ratio)
        x_start = rf_x0 + int(s * 0.022)
        h = int(s * thick)
        draw.rounded_rectangle((x_start, ry, x_start + w, ry + h), radius=h // 2, fill=col)
        ry += int(s * 0.039)

    # 8. Centerpiece: glowing burnished-gold fountain-nib diamond prism
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    g2 = ImageDraw.Draw(glow)
    cy = int(s * 0.495)
    g2.ellipse(
        (cx - int(s * 0.13), cy - int(s * 0.16), cx + int(s * 0.13), cy + int(s * 0.16)),
        fill=(242, 200, 96, 130),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=int(s * 0.045)))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    # Radiating crisp light ticks around prism
    for deg in range(0, 360, 24):
        if deg in (90, 270):
            continue
        rad = math.radians(deg)
        r_in = s * 0.095
        r_out = s * (0.128 if deg % 48 == 0 else 0.114)
        draw.line(
            [
                (cx + math.cos(rad) * r_in, cy + math.sin(rad) * r_in),
                (cx + math.cos(rad) * r_out, cy + math.sin(rad) * r_out),
            ],
            fill=(230, 185, 92, 200),
            width=max(3, int(s * 0.0045)),
        )

    # Diamond nib facets
    top = (cx, cy - int(s * 0.145))
    bot = (cx, cy + int(s * 0.145))
    left = (cx - int(s * 0.088), cy)
    right = (cx + int(s * 0.088), cy)
    mid = (cx, cy + int(s * 0.015))
    draw.polygon([top, left, mid], fill=(252, 224, 140, 255))
    draw.polygon([top, right, mid], fill=(235, 188, 86, 255))
    draw.polygon([left, bot, mid], fill=(214, 162, 62, 255))
    draw.polygon([right, bot, mid], fill=(176, 126, 40, 255))
    draw.polygon([top, right, bot, left], outline=(138, 96, 26, 255), width=max(3, int(s * 0.005)))

    # Fountain nib slit & breather hole
    hole_r = int(s * 0.015)
    hole_y = cy - int(s * 0.025)
    draw.line(
        [(cx, top[1] + int(s * 0.012)), (cx, hole_y)],
        fill=(120, 80, 22, 255),
        width=max(4, int(s * 0.006)),
    )
    draw.ellipse(
        (cx - hole_r, hole_y - hole_r, cx + hole_r, hole_y + hole_r),
        fill=(120, 80, 22, 255),
    )

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _encode_bmp_ico_frame(frame: Image.Image) -> bytes:
    """Encode an RGBA image as a Windows 32-bit BGRA BMP/DIB ICO payload."""
    rgba = frame.convert("RGBA")
    width, height = rgba.size
    pixels = rgba.load()
    if pixels is None:
        raise RuntimeError("Failed to read icon pixel buffer")

    xor_bytes = bytearray()
    and_stride = ((width + 31) // 32) * 4
    and_bytes = bytearray()
    for y in range(height - 1, -1, -1):
        and_row = bytearray(and_stride)
        for x in range(width):
            r, g, b, a = pixels[x, y]
            xor_bytes.extend((b, g, r, a))
            if a < 128:
                and_row[x >> 3] |= 0x80 >> (x & 7)
        and_bytes.extend(and_row)

    header = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        height * 2,
        1,
        32,
        0,
        len(xor_bytes) + len(and_bytes),
        0,
        0,
        0,
        0,
    )
    return header + bytes(xor_bytes) + bytes(and_bytes)


def save_windows_ico(icon: Image.Image, path: Path, sizes: list[tuple[int, int]]) -> None:
    """Write a Windows-compatible ICO with DIB frames (<256px) and PNG (256px)."""
    frames: list[tuple[int, int, bytes]] = []
    for width, height in sizes:
        resized = icon.resize((width, height), Image.Resampling.LANCZOS).convert("RGBA")
        if width >= 256 or height >= 256:
            buf = io.BytesIO()
            resized.save(buf, format="PNG", optimize=True)
            payload = buf.getvalue()
        else:
            payload = _encode_bmp_ico_frame(resized)
        frames.append((width, height, payload))

    out = bytearray(struct.pack("<HHH", 0, 1, len(frames)))
    offset = 6 + 16 * len(frames)
    for width, height, payload in frames:
        out.extend(
            struct.pack(
                "<BBBBHHII",
                0 if width == 256 else width,
                0 if height == 256 else height,
                0,
                0,
                1,
                32,
                len(payload),
                offset,
            )
        )
        offset += len(payload)
    for _, _, payload in frames:
        out.extend(payload)
    path.write_bytes(bytes(out))


def main() -> None:
    branding = Path(__file__).resolve().parent.parent / "assets" / "branding"
    branding.mkdir(parents=True, exist_ok=True)
    icon = render_icon(1024)
    png_path = branding / "scribeforge-icon.png"
    ico_path = branding / "app_icon.ico"
    icon.save(png_path, format="PNG", optimize=True)
    save_windows_ico(icon, ico_path, SIZES_ICO)
    print(f"Wrote {png_path} ({png_path.stat().st_size} bytes)")
    print(f"Wrote {ico_path} ({ico_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
