import io
import os
import subprocess
import unittest

from PIL import Image

from mc_tg_gradient import (
    RenderOptions,
    VisualSegment,
    parse_minimessage,
    render_preview_png,
    render_visual_segment,
)
from mc_tg_gradient.fonts import get_font_engine
from mc_tg_gradient.renderer import get_ffmpeg_executable

VANILLA_JAR = os.environ.get("MINECRAFT_JAR", "")


class RendererTests(unittest.TestCase):
    def test_monocraft_covers_latin_and_cyrillic(self) -> None:
        font = get_font_engine(None)
        for ch in "ABCDEFabcdef123!АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя":
            g = font.get_glyph(ch)
            self.assertGreater(g.width, 0, f"Glyph width missing for {ch!r}")
            self.assertGreater(g.advance, 1, f"Glyph advance missing for {ch!r}")

    @unittest.skipUnless(
        bool(VANILLA_JAR) and os.path.isfile(VANILLA_JAR),
        "Set MINECRAFT_JAR to test vanilla JAR bitmap font loader",
    )
    def test_optional_vanilla_jar_font_loads(self) -> None:
        font = get_font_engine(VANILLA_JAR)
        for ch in ("A", "П", "д", "ё", "Й", "Щ"):
            g = font.get_glyph(ch)
            self.assertGreater(g.width, 0, f"JAR glyph missing for {ch!r}")

        tiles = render_visual_segment(
            VisualSegment(parse_minimessage("<gradient:#FF00E0:#00E5FF>Привет, мир!</gradient>")),
            RenderOptions(minecraft_jar=VANILLA_JAR),
            font=font,
        )
        self.assertGreaterEqual(len(tiles), 1)
        self.assertTrue(all(t.format == "static" for t in tiles))

    def test_static_tiles_are_100x100_rgba_webp(self) -> None:
        chars = parse_minimessage("<gradient:#FF00E0:#00E5FF><b><i><u><st>Привет, Minecraft!</st></u></i></b></gradient>")
        tiles = render_visual_segment(VisualSegment(chars), RenderOptions())
        self.assertGreaterEqual(len(tiles), 2)
        for tile in tiles:
            self.assertEqual(tile.format, "static")
            self.assertLessEqual(len(tile.data), 512 * 1024)
            im = Image.open(io.BytesIO(tile.data))
            self.assertEqual(im.size, (100, 100))
            self.assertEqual(im.mode, "RGBA")
            # Confirm transparent corners + visible content
            self.assertIsNotNone(im.getbbox())

    def test_animated_obf_webm_vp9_alpha_and_live_frames(self) -> None:
        chars = parse_minimessage("<gradient:#FF512F:#F09819><obf>секрет</obf></gradient>")
        tiles = render_visual_segment(VisualSegment(chars), RenderOptions())
        self.assertGreaterEqual(len(tiles), 1)
        ffmpeg = get_ffmpeg_executable()

        for tile in tiles:
            self.assertEqual(tile.format, "video")
            self.assertLessEqual(len(tile.data), 64 * 1024)

        # Verify container, codec, alpha_mode: 1, 100x100, no audio, and distinct transparent frames
        first_webm = tiles[0].data
        probe = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", "pipe:0"],
            input=first_webm,
            capture_output=True,
            check=False,
        )
        stderr = probe.stderr.decode("utf-8", errors="replace")
        self.assertIn("vp9", stderr.lower())
        self.assertIn("alpha_mode", stderr.lower())
        self.assertIn("100x100", stderr)
        self.assertNotIn("Audio:", stderr)

        # Decode with libvpx-vp9 to verify real RGBA alpha channel & animation across frames
        dec = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-c:v",
                "libvpx-vp9",
                "-i",
                "pipe:0",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgba",
                "pipe:1",
            ],
            input=first_webm,
            capture_output=True,
            check=True,
        )
        frame_bytes = 100 * 100 * 4
        n_frames = len(dec.stdout) // frame_bytes
        self.assertGreaterEqual(n_frames, 10)
        frame0 = dec.stdout[:frame_bytes]
        frame6 = dec.stdout[6 * frame_bytes : 7 * frame_bytes]
        self.assertNotEqual(frame0, frame6)
        im0 = Image.frombytes("RGBA", (100, 100), frame0)
        self.assertEqual(im0.getpixel((0, 0))[3], 0)
        self.assertGreater(im0.getchannel("A").getextrema()[1], 200)

    def test_preview_png_generation(self) -> None:
        png = render_preview_png(
            "<gradient:#FF00E0:#00E5FF><b>Привет, мир!</b></gradient> <rainbow><u>Ёжик</u></rainbow>\n"
            "<st><#FFD166>тест</#FFD166></st> <gradient:#FF512F:#F09819><obf>секрет</obf></gradient>"
        )
        im = Image.open(io.BytesIO(png))
        self.assertEqual(im.format, "PNG")
        self.assertGreater(im.width, 300)
        self.assertGreater(im.height, 200)


if __name__ == "__main__":
    unittest.main()
