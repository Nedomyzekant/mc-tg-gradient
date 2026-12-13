from __future__ import annotations

import hashlib
import io
import math
import random
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw

from .fonts import GlyphBitmap, MinecraftFontEngine, get_font_engine
from .minimessage import parse_minimessage, segment_chars
from .models import (
    RGB,
    RGBA,
    NewlineSegment,
    PlainSegment,
    RenderedTile,
    RenderOptions,
    Segment,
    StyledChar,
    VisualSegment,
)

TILE_SIZE = 100
VIRTUAL_HEIGHT = 12
BASELINE_Y = 10
MAX_STATIC_BYTES = 512 * 1024
MAX_VIDEO_BYTES = 64 * 1024


@lru_cache(maxsize=1)
def get_ffmpeg_executable() -> str:
    """Locate system ffmpeg or fall back to imageio-ffmpeg's bundled binary."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - surfaced if packaging omits ffmpeg
        raise RuntimeError(
            "ffmpeg not found. Install system ffmpeg or the imageio-ffmpeg package."
        ) from exc


def _lerp_rgb(a: RGB, b: RGB, t: float) -> RGB:
    t = max(0.0, min(1.0, t))
    return (
        int(round(a[0] + (b[0] - a[0]) * t)),
        int(round(a[1] + (b[1] - a[1]) * t)),
        int(round(a[2] + (b[2] - a[2]) * t)),
    )


def _char_fg_rgba(sc: StyledChar, default_color: RGB) -> RGBA:
    rgb = sc.color if sc.color is not None else default_color
    return (rgb[0], rgb[1], rgb[2], 255)


def _char_shadow_rgba(sc: StyledChar, fg_rgba: RGBA, shadow_enabled: bool) -> RGBA | None:
    if sc.shadow_color is not None:
        return sc.shadow_color if sc.shadow_color[3] > 0 else None
    if not shadow_enabled:
        return None
    return (fg_rgba[0] // 4, fg_rgba[1] // 4, fg_rgba[2] // 4, 255)


@dataclass(frozen=True, slots=True)
class _PlacedGlyph:
    sc: StyledChar
    glyph: GlyphBitmap
    vx: int
    step_advance: int
    next_color: RGB | None


def _layout_visual_segment(
    chars: list[StyledChar],
    font: MinecraftFontEngine,
    right_margin: int = 1,
) -> tuple[list[_PlacedGlyph], int]:
    placed: list[_PlacedGlyph] = []
    vx = 0
    n = len(chars)
    for i, sc in enumerate(chars):
        glyph = font.get_glyph(sc.char)
        extra_bold = 1 if (sc.bold and glyph.width > 0) else 0
        step_advance = glyph.advance + extra_bold
        next_color = chars[i + 1].color if i + 1 < n else None
        placed.append(
            _PlacedGlyph(
                sc=sc,
                glyph=glyph,
                vx=vx,
                step_advance=step_advance,
                next_color=next_color,
            )
        )
        vx += step_advance
    # Reserve 1 virtual pixel on the right only when shadow/outline/italic can draw there
    total_vw = max(1, vx + right_margin)
    return placed, total_vw


def _stamp_virtual_pixel(
    px_map: dict[tuple[int, int], RGBA],
    vx: int,
    vy: int,
    color: RGBA,
    overwrite: bool = True,
) -> None:
    if vx < 0 or vy < 0 or vy > VIRTUAL_HEIGHT:
        return
    if overwrite or (vx, vy) not in px_map:
        px_map[(vx, vy)] = color


def _render_segment_pixels(
    placed: list[_PlacedGlyph],
    options: RenderOptions,
    glyph_overrides: dict[int, GlyphBitmap] | None = None,
) -> tuple[dict[tuple[int, int], RGBA], dict[tuple[int, int], RGBA]]:
    """Build background (outline+shadow) and foreground virtual pixel maps."""
    bg_map: dict[tuple[int, int], RGBA] = {}
    fg_map: dict[tuple[int, int], RGBA] = {}
    outline_col: RGBA = (14, 16, 22, 230)

    for idx, item in enumerate(placed):
        sc = item.sc
        glyph = glyph_overrides.get(idx, item.glyph) if glyph_overrides else item.glyph
        fg = _char_fg_rgba(sc, options.default_color)
        sh = _char_shadow_rgba(sc, fg, options.shadow)
        bold_offsets = (0, 1) if (sc.bold and glyph.width > 0) else (0,)
        fg_rgb = (fg[0], fg[1], fg[2])

        # Collect glyph foreground coordinates so outline/shadow/fg are layered cleanly
        char_fg_cells: list[tuple[int, int, RGBA]] = []
        top_vy = BASELINE_Y - glyph.ascent
        for r_idx, row in enumerate(glyph.mask):
            vy = top_vy + r_idx
            italic_shift = 1 if (sc.italic and vy <= 6) else 0
            for c_idx, lit in enumerate(row):
                if not lit:
                    continue
                if options.smooth_gradient and item.next_color is not None and glyph.width > 1:
                    col_rgb = _lerp_rgb(fg_rgb, item.next_color, c_idx / max(1, glyph.width))
                    cell_fg = (col_rgb[0], col_rgb[1], col_rgb[2], 255)
                else:
                    cell_fg = fg
                for bx in bold_offsets:
                    char_fg_cells.append((item.vx + c_idx + bx + italic_shift, vy, cell_fg))

        # Horizontal decorations (strikethrough at vy=6, underlined at vy=11)
        deco_ys: list[int] = []
        if sc.strikethrough:
            deco_ys.append(6)
        if sc.underlined:
            deco_ys.append(11)
        for dv_y in deco_ys:
            for dx in range(item.step_advance):
                if options.smooth_gradient and item.next_color is not None and item.step_advance > 1:
                    col_rgb = _lerp_rgb(fg_rgb, item.next_color, dx / item.step_advance)
                    cell_fg = (col_rgb[0], col_rgb[1], col_rgb[2], 255)
                else:
                    cell_fg = fg
                char_fg_cells.append((item.vx + dx, dv_y, cell_fg))

        for cx, cy, cell_fg in char_fg_cells:
            if options.outline:
                for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    _stamp_virtual_pixel(bg_map, cx + ox, cy + oy, outline_col, overwrite=False)
            if sh is not None:
                c_sh = (cell_fg[0] // 4, cell_fg[1] // 4, cell_fg[2] // 4, sh[3]) if options.smooth_gradient and sc.shadow_color is None else sh
                _stamp_virtual_pixel(bg_map, cx + 1, cy + 1, c_sh, overwrite=True)
            _stamp_virtual_pixel(fg_map, cx, cy, cell_fg, overwrite=True)

    return bg_map, fg_map


def _rasterize_window(
    bg_map: dict[tuple[int, int], RGBA],
    fg_map: dict[tuple[int, int], RGBA],
    x_offset_px: int,
    width_px: int,
    height_px: int,
    scale: int,
) -> Image.Image:
    """Blit virtual pixel rectangles intersecting [x_offset_px, x_offset_px + width_px)."""
    img = Image.new("RGBA", (width_px, height_px), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    y_pad = max(0, (height_px - VIRTUAL_HEIGHT * scale) // 2)
    x_end_px = x_offset_px + width_px

    for layer in (bg_map, fg_map):
        for (vx, vy), col in layer.items():
            px0 = vx * scale
            px1 = px0 + scale
            if px1 <= x_offset_px or px0 >= x_end_px:
                continue
            py0 = y_pad + vy * scale
            py1 = min(height_px, py0 + scale)
            if py1 <= 0 or py0 >= height_px:
                continue
            lx0 = max(0, px0 - x_offset_px)
            lx1 = min(width_px - 1, px1 - x_offset_px - 1)
            ly0 = max(0, py0)
            ly1 = min(height_px - 1, py1 - 1)
            if lx1 >= lx0 and ly1 >= ly0:
                draw.rectangle([lx0, ly0, lx1, ly1], fill=col)

    return img


def _encode_static_webp(tile_img: Image.Image) -> bytes:
    buf = io.BytesIO()
    tile_img.save(buf, format="WEBP", lossless=True, quality=100, method=4)
    data = buf.getvalue()
    if len(data) > MAX_STATIC_BYTES:
        buf = io.BytesIO()
        tile_img.save(buf, format="WEBP", lossless=False, quality=92, method=6)
        data = buf.getvalue()
    return data


def _encode_vp9_webm(raw_frames: bytes, fps: int) -> bytes:
    ffmpeg = get_ffmpeg_executable()
    attempts = [
        (len(raw_frames), fps, "180k", "32"),
        (len(raw_frames), fps, "110k", "40"),
        (len(raw_frames), fps, "70k", "48"),
    ]
    frame_bytes = TILE_SIZE * TILE_SIZE * 4
    total_frames = len(raw_frames) // frame_bytes

    for raw_len, cur_fps, bitrate, crf in attempts:
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            f"{TILE_SIZE}x{TILE_SIZE}",
            "-r",
            str(cur_fps),
            "-i",
            "pipe:0",
            "-c:v",
            "libvpx-vp9",
            "-pix_fmt",
            "yuva420p",
            "-auto-alt-ref",
            "0",
            "-b:v",
            bitrate,
            "-crf",
            crf,
            "-an",
            "-f",
            "webm",
            "pipe:1",
        ]
        proc = subprocess.run(cmd, input=raw_frames[:raw_len], capture_output=True, check=False)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg VP9 WEBM encoding error: {err}")
        if len(proc.stdout) <= MAX_VIDEO_BYTES:
            return proc.stdout

    # Last-resort shorter loop (~0.6s) to guarantee <= 64 KB
    shorter_frames = max(6, min(total_frames, int(round(0.6 * fps))))
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{TILE_SIZE}x{TILE_SIZE}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-c:v",
        "libvpx-vp9",
        "-pix_fmt",
        "yuva420p",
        "-auto-alt-ref",
        "0",
        "-b:v",
        "70k",
        "-crf",
        "48",
        "-an",
        "-f",
        "webm",
        "pipe:1",
    ]
    proc = subprocess.run(
        cmd,
        input=raw_frames[: shorter_frames * frame_bytes],
        capture_output=True,
        check=True,
    )
    if len(proc.stdout) > MAX_VIDEO_BYTES:
        raise RuntimeError(f"Encoded WEBM exceeded 64 KB cap ({len(proc.stdout)} bytes)")
    return proc.stdout


def _build_obf_spec_hash(
    overlapping: list[_PlacedGlyph],
    tile_x_px: int,
    options: RenderOptions,
) -> str:
    h = hashlib.sha256()
    h.update(
        f"v1|scale={options.pixel_scale}|shadow={options.shadow}|outline={options.outline}"
        f"|smooth={options.smooth_gradient}|fps={options.obf_fps}|dur={options.obf_duration_sec}"
        f"|jar={bool(options.minecraft_jar)}|tile_x={tile_x_px}|def={options.default_color}".encode(
            "utf-8"
        )
    )
    for item in overlapping:
        sc = item.sc
        # Obfuscated char's identity only matters for its advance width; non-obf chars preserve exact glyph
        ident = f"adv:{item.glyph.advance}" if sc.obfuscated else sc.char
        h.update(
            f"|{item.vx}:{ident}:{sc.color}:{sc.shadow_color}:{sc.bold}:{sc.italic}"
            f":{sc.underlined}:{sc.strikethrough}:{sc.obfuscated}:{item.next_color}".encode("utf-8")
        )
    return h.hexdigest()


def render_visual_segment(
    segment: VisualSegment,
    options: RenderOptions,
    font: MinecraftFontEngine | None = None,
) -> list[RenderedTile]:
    """Render a VisualSegment into a list of 100x100 static WEBP / video WEBM tiles."""
    if not segment.chars:
        return []

    font = font or get_font_engine(options.minecraft_jar)
    need_margin = 1 if (
        options.shadow or options.outline or any(c.italic or c.shadow_color for c in segment.chars)
    ) else 0
    placed, total_vw = _layout_visual_segment(segment.chars, font, right_margin=need_margin)
    scale = max(4, min(10, options.pixel_scale))
    total_px_w = total_vw * scale
    num_tiles = max(1, math.ceil(total_px_w / TILE_SIZE))

    # Precompute static strip pixels once (only used for tiles with no <obf> overlap)
    has_any_static = False
    tile_overlaps: list[list[_PlacedGlyph]] = []
    tile_has_obf: list[bool] = []
    for t_idx in range(num_tiles):
        tx0 = t_idx * TILE_SIZE
        tx1 = tx0 + TILE_SIZE
        overlap: list[_PlacedGlyph] = []
        has_obf = False
        for item in placed:
            gx0 = item.vx * scale
            # Account for +1 italic/shadow pixel
            gx1 = (item.vx + item.step_advance + 2) * scale
            if gx1 > tx0 and gx0 < tx1:
                overlap.append(item)
                if item.sc.obfuscated:
                    has_obf = True
        tile_overlaps.append(overlap)
        tile_has_obf.append(has_obf)
        if not has_obf:
            has_any_static = True

    static_bg: dict[tuple[int, int], RGBA] = {}
    static_fg: dict[tuple[int, int], RGBA] = {}
    if has_any_static:
        static_bg, static_fg = _render_segment_pixels(placed, options)

    tiles: list[RenderedTile] = []
    for t_idx in range(num_tiles):
        tx0 = t_idx * TILE_SIZE
        overlap = tile_overlaps[t_idx]
        hint = "".join(it.sc.char for it in overlap if it.sc.char.strip())[:16]

        if not tile_has_obf[t_idx]:
            tile_img = _rasterize_window(static_bg, static_fg, tx0, TILE_SIZE, TILE_SIZE, scale)
            data = _encode_static_webp(tile_img)
            content_hash = hashlib.sha256(b"static:" + data).hexdigest()
            tiles.append(
                RenderedTile(
                    data=data,
                    format="static",
                    content_hash=content_hash,
                    fallback_emoji=options.fallback_emoji,
                    plain_hint=hint,
                )
            )
            continue

        # Animated <obf> tile: generate VP9 WEBM with alpha channel
        spec_hash = _build_obf_spec_hash(overlap, tx0, options)
        rng = random.Random(spec_hash)
        fps = max(10, min(30, options.obf_fps))
        duration = max(0.4, min(3.0, options.obf_duration_sec))
        total_frames = max(6, min(90, int(round(fps * duration))))

        # Locate global indices in `placed` that overlap this tile and are obfuscated
        overlap_indices = [
            i for i, item in enumerate(placed)
            if (item.vx + item.step_advance + 2) * scale > tx0 and item.vx * scale < tx0 + TILE_SIZE
        ]
        # Shift placed subset into a local mini-list so per-frame pixel rendering only touches this tile
        local_placed = [placed[i] for i in overlap_indices]
        obf_local_indices = [li for li, item in enumerate(local_placed) if item.sc.obfuscated]

        frame_chunks: list[bytes] = []
        current_overrides: dict[int, GlyphBitmap] = {}
        last_bytes: bytes | None = None

        for frame_idx in range(total_frames):
            # Scramble obfuscated characters every 2 frames (~15 scrambles/sec at 30 FPS)
            if frame_idx % 2 == 0 or last_bytes is None:
                current_overrides = {
                    li: font.random_obf_glyph(local_placed[li].sc.char, rng)
                    for li in obf_local_indices
                }
                bg_map, fg_map = _render_segment_pixels(
                    local_placed, options, glyph_overrides=current_overrides
                )
                frame_img = _rasterize_window(bg_map, fg_map, tx0, TILE_SIZE, TILE_SIZE, scale)
                last_bytes = frame_img.tobytes()
            frame_chunks.append(last_bytes)

        webm_bytes = _encode_vp9_webm(b"".join(frame_chunks), fps=fps)
        content_hash = hashlib.sha256(b"video:" + spec_hash.encode("utf-8")).hexdigest()
        tiles.append(
            RenderedTile(
                data=webm_bytes,
                format="video",
                content_hash=content_hash,
                fallback_emoji=options.fallback_emoji,
                plain_hint=hint or "obf",
            )
        )

    return tiles


def render_preview_png(minimessage_text: str, options: RenderOptions | None = None) -> bytes:
    """Render an offline Minecraft-chat-style preview PNG for visual inspection (no Telegram needed)."""
    opts = options or RenderOptions()
    chars = parse_minimessage(minimessage_text)
    segments = segment_chars(chars, opts.mode)
    font = get_font_engine(opts.minecraft_jar)
    scale = max(4, min(10, opts.pixel_scale))

    # Build lines from NewlineSegment
    lines: list[list[Segment]] = [[]]
    for seg in segments:
        if isinstance(seg, NewlineSegment):
            lines.append([])
        else:
            lines[-1].append(seg)

    rendered_lines: list[list[Image.Image]] = []
    max_line_w = 1
    for line_segs in lines:
        pieces: list[Image.Image] = []
        cur_w = 0
        for seg in line_segs:
            if isinstance(seg, VisualSegment):
                placed, total_vw = _layout_visual_segment(seg.chars, font)
                bg, fg = _render_segment_pixels(placed, opts)
                strip_w = max(1, total_vw * scale)
                pieces.append(_rasterize_window(bg, fg, 0, strip_w, TILE_SIZE, scale))
                cur_w += strip_w
            elif isinstance(seg, PlainSegment):
                # Render plain spans in crisp white Minecraft font at slightly dimmed contrast
                plain_chars = [
                    StyledChar(
                        char=c.char,
                        color=(235, 238, 245),
                        bold=c.bold,
                        italic=c.italic,
                        underlined=c.underlined,
                        strikethrough=c.strikethrough,
                        obfuscated=c.obfuscated,
                    )
                    for c in seg.chars
                ]
                placed, total_vw = _layout_visual_segment(plain_chars, font)
                bg, fg = _render_segment_pixels(placed, opts)
                strip_w = max(1, total_vw * scale)
                pieces.append(_rasterize_window(bg, fg, 0, strip_w, TILE_SIZE, scale))
                cur_w += strip_w
        rendered_lines.append(pieces)
        if cur_w > max_line_w:
            max_line_w = cur_w

    pad_x, pad_y = 20, 16
    line_gap = 8
    canvas_w = max(320, max_line_w + pad_x * 2)
    canvas_h = max(120, len(rendered_lines) * TILE_SIZE + max(0, len(rendered_lines) - 1) * line_gap + pad_y * 2)

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (24, 26, 32, 255))
    y = pad_y
    for pieces in rendered_lines:
        x = pad_x
        for p in pieces:
            canvas.alpha_composite(p, dest=(x, y))
            x += p.width
        y += TILE_SIZE + line_gap

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()
