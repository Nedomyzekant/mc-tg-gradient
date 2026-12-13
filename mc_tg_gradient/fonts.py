from __future__ import annotations

import io
import json
import pathlib
import random
import zipfile
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True, slots=True)
class GlyphBitmap:
    """1-bit virtual-pixel glyph representation in unified Minecraft baseline coordinates."""

    mask: tuple[tuple[bool, ...], ...]
    width: int
    height: int
    ascent: int  # rows above baseline (7 for standard ASCII/Cyrillic, 9-10 for accented)
    advance: int  # virtual pixel advance before next glyph


_ASSETS_DIR = pathlib.Path(__file__).resolve().parent / "assets"
_BUNDLED_MONOCRAFT = _ASSETS_DIR / "Monocraft.ttf"

# Printable characters pre-indexed for <obf> matching vanilla width buckets
_OBF_POOL = (
    [chr(c) for c in range(0x21, 0x7F) if chr(c) not in ("\\",)]
    + [chr(c) for c in range(0x0410, 0x0450)]  # А-Я, а-я
    + ["Ё", "ё"]
)


class _JarBitmapSource:
    """Optional loader for vanilla Minecraft JAR bitmap font sheets."""

    def __init__(self, jar_path: str) -> None:
        self.glyphs: dict[str, GlyphBitmap] = {}
        self.space_advances: dict[str, int] = {" ": 4}

        with zipfile.ZipFile(jar_path, "r") as zf:
            try:
                space_cfg = json.loads(zf.read("assets/minecraft/font/include/space.json").decode("utf-8"))
                for prov in space_cfg.get("providers", []):
                    if prov.get("type") == "space":
                        for ch, adv in prov.get("advances", {}).items():
                            self.space_advances[ch] = max(0, int(round(float(adv))))
            except KeyError:
                pass

            default_cfg = json.loads(zf.read("assets/minecraft/font/include/default.json").decode("utf-8"))
            for prov in default_cfg.get("providers", []):
                if prov.get("type") != "bitmap":
                    continue
                file_ref = prov.get("file", "")
                if ":" in file_ref:
                    ns, rel = file_ref.split(":", 1)
                else:
                    ns, rel = "minecraft", file_ref
                tex_path = f"assets/{ns}/textures/{rel}"
                if tex_path not in zf.namelist():
                    continue
                chars_rows: list[str] = prov.get("chars", [])
                if not chars_rows or not chars_rows[0]:
                    continue

                img = Image.open(io.BytesIO(zf.read(tex_path))).convert("RGBA")
                rows = len(chars_rows)
                cols = len(chars_rows[0])
                cw = img.width // cols
                ch = img.height // rows
                ascent = int(prov.get("ascent", 7))
                if cw <= 0 or ch <= 0:
                    continue

                pixels = img.load()
                for r, row_str in enumerate(chars_rows):
                    for c, char in enumerate(row_str):
                        if char == "\x00" or char in self.glyphs:
                            continue
                        if char in self.space_advances:
                            continue
                        x0 = c * cw
                        y0 = r * ch
                        lit_cols = -1
                        raw_rows: list[tuple[bool, ...]] = []
                        for gy in range(ch):
                            row_bits: list[bool] = []
                            for gx in range(cw):
                                lit = pixels[x0 + gx, y0 + gy][3] > 127
                                if lit and gx > lit_cols:
                                    lit_cols = gx
                                row_bits.append(lit)
                            raw_rows.append(tuple(row_bits))

                        if lit_cols < 0:
                            # Empty slot (e.g. non-printable or space)
                            continue
                        w = lit_cols + 1
                        trimmed = tuple(row[:w] for row in raw_rows)
                        # Vanilla Minecraft proportional advance: rightmost lit column + 2
                        advance = lit_cols + 2
                        self.glyphs[char] = GlyphBitmap(
                            mask=trimmed,
                            width=w,
                            height=ch,
                            ascent=ascent,
                            advance=advance,
                        )

    def get(self, char: str) -> GlyphBitmap | None:
        if char in self.space_advances:
            return GlyphBitmap(mask=(), width=0, height=0, ascent=7, advance=self.space_advances[char])
        return self.glyphs.get(char)


class _MonocraftSource:
    """Bundled open-source Monocraft font calibrated at exact 1:1 native pixel grid (size=9)."""

    _FONT_SIZE = 9
    _DRAW_X = 4
    _DRAW_Y = 8
    _BASELINE_Y = 16  # For size=9 drawn at (4, 8), cap baseline sits right before y=16

    def __init__(self, ttf_path: pathlib.Path) -> None:
        self._font = ImageFont.truetype(str(ttf_path), self._FONT_SIZE)
        self._cache: dict[str, GlyphBitmap] = {}

    def get(self, char: str) -> GlyphBitmap | None:
        cached = self._cache.get(char)
        if cached is not None:
            return cached

        if char == " ":
            g = GlyphBitmap(mask=(), width=0, height=0, ascent=7, advance=4)
            self._cache[char] = g
            return g
        if char in ("\t", "\u200c", "\u200d", "\r"):
            adv = 12 if char == "\t" else 0
            g = GlyphBitmap(mask=(), width=0, height=0, ascent=7, advance=adv)
            self._cache[char] = g
            return g

        # Verify glyph actually exists in Monocraft (non-blank render unless whitespace)
        im = Image.new("L", (24, 24), 0)
        d = ImageDraw.Draw(im)
        d.fontmode = "1"
        d.text((self._DRAW_X, self._DRAW_Y), char, font=self._font, fill=255)
        bbox = im.getbbox()
        if bbox is None:
            return None

        # Detect Monocraft tofu/missing-glyph box vs genuine character mask via replacement char
        if char != "\ufffd" and self._is_tofu(im, bbox):
            return None

        x0, y0, x1, y1 = bbox
        w = x1 - x0
        h = y1 - y0
        px = im.load()
        rows = tuple(
            tuple(px[x0 + dx, y0 + dy] > 0 for dx in range(w))
            for dy in range(h)
        )
        ascent = self._BASELINE_Y - y0
        # Proportional Minecraft-like advance: narrow glyphs stay compact, wide ones get 1px gap
        advance = w + 1
        g = GlyphBitmap(mask=rows, width=w, height=h, ascent=ascent, advance=advance)
        self._cache[char] = g
        return g

    @lru_cache(maxsize=1)
    def _tofu_signature(self) -> tuple[bytes, int, int] | None:
        im = Image.new("L", (24, 24), 0)
        d = ImageDraw.Draw(im)
        d.fontmode = "1"
        d.text((self._DRAW_X, self._DRAW_Y), "\uffff", font=self._font, fill=255)
        b = im.getbbox()
        if b is None:
            return None
        crop = im.crop(b)
        return (crop.tobytes(), crop.width, crop.height)

    def _is_tofu(self, im: Image.Image, bbox: tuple[int, int, int, int]) -> bool:
        sig = self._tofu_signature()
        if sig is None:
            return False
        crop = im.crop(bbox)
        return (crop.tobytes(), crop.width, crop.height) == sig


class _FallbackSource:
    """Universal 8px fallback rasterizer for uncommon Unicode glyphs (CJK, symbols, emoji text)."""

    def __init__(self) -> None:
        self._cache: dict[str, GlyphBitmap] = {}
        self._font = ImageFont.load_default(size=10)

    def get(self, char: str) -> GlyphBitmap:
        cached = self._cache.get(char)
        if cached is not None:
            return cached

        if char.isspace():
            adv = 4 if char == " " else 0
            g = GlyphBitmap(mask=(), width=0, height=0, ascent=7, advance=adv)
            self._cache[char] = g
            return g

        im = Image.new("L", (24, 20), 0)
        d = ImageDraw.Draw(im)
        d.fontmode = "1"
        d.text((2, 2), char, font=self._font, fill=255)
        bbox = im.getbbox()
        if bbox is None:
            # Draw a neat 4x6 replacement box if even default font has no pixels
            rows = (
                (True, True, True, True),
                (True, False, False, True),
                (True, False, False, True),
                (True, False, False, True),
                (True, False, False, True),
                (True, True, True, True),
            )
            g = GlyphBitmap(mask=rows, width=4, height=6, ascent=7, advance=5)
            self._cache[char] = g
            return g

        x0, y0, x1, y1 = bbox
        w = min(10, x1 - x0)
        h = min(9, y1 - y0)
        px = im.load()
        rows = tuple(
            tuple(px[x0 + dx, y0 + dy] > 0 for dx in range(w))
            for dy in range(h)
        )
        ascent = min(8, h)
        g = GlyphBitmap(mask=rows, width=w, height=h, ascent=ascent, advance=w + 1)
        self._cache[char] = g
        return g


class MinecraftFontEngine:
    """3-tier pixel font lookup + Minecraft authentic width-bucketed <obf> pool."""

    def __init__(self, minecraft_jar: str | None = None) -> None:
        self._jar = _JarBitmapSource(minecraft_jar) if minecraft_jar else None
        self._monocraft = _MonocraftSource(_BUNDLED_MONOCRAFT)
        self._fallback = _FallbackSource()
        self._obf_buckets: dict[int, list[str]] | None = None

    def get_glyph(self, char: str) -> GlyphBitmap:
        if self._jar is not None:
            g = self._jar.get(char)
            if g is not None:
                return g
        g = self._monocraft.get(char)
        if g is not None:
            return g
        return self._fallback.get(char)

    def _ensure_obf_buckets(self) -> dict[int, list[str]]:
        if self._obf_buckets is not None:
            return self._obf_buckets
        buckets: dict[int, list[str]] = {}
        for ch in _OBF_POOL:
            if ch.isspace():
                continue
            g = self.get_glyph(ch)
            if g.width <= 0:
                continue
            buckets.setdefault(g.advance, []).append(ch)
        self._obf_buckets = buckets
        return buckets

    def random_obf_glyph(self, original_char: str, rng: random.Random) -> GlyphBitmap:
        """Pick a random printable glyph matching original_char's advance width."""
        orig = self.get_glyph(original_char)
        if orig.width <= 0:
            return orig
        buckets = self._ensure_obf_buckets()
        pool = buckets.get(orig.advance)
        if not pool and buckets:
            nearest_adv = min(buckets.keys(), key=lambda a: abs(a - orig.advance))
            pool = buckets[nearest_adv]
        if not pool:
            return orig
        chosen = rng.choice(pool)
        return self.get_glyph(chosen)


@lru_cache(maxsize=4)
def get_font_engine(minecraft_jar: str | None = None) -> MinecraftFontEngine:
    """Cached font engine factory keyed by optional Minecraft JAR path."""
    return MinecraftFontEngine(minecraft_jar=minecraft_jar)
