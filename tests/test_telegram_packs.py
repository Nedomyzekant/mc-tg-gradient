import json
import re
import unittest

import httpx

from mc_tg_gradient import GradientTelegramRenderer, RenderOptions, utf16_len


class _MockTelegramBotAPI:
    def __init__(self, username: str = "test_mc_bot", initial_packs: dict[str, int] | None = None, fail_429_once: bool = False) -> None:
        self.username = username
        self.packs: dict[str, list[dict]] = {}
        for pname, cnt in (initial_packs or {}).items():
            self.packs[pname] = [
                {"custom_emoji_id": f"existing_{pname}_{i}"} for i in range(cnt)
            ]
        self.next_id = 100000
        self.calls: list[str] = []
        self.created_batches: list[list[dict]] = []
        self.added_stickers: list[dict] = []
        self.fail_429_once = fail_429_once
        self._did_429 = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        self.calls.append(method)

        if self.fail_429_once and method == "createNewStickerSet" and not self._did_429:
            self._did_429 = True
            return httpx.Response(
                429,
                json={"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 0.01}},
            )

        body_str = request.content.decode("latin1", errors="ignore")

        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 999, "is_bot": True, "username": self.username}})

        if method == "createNewStickerSet":
            name = self._extract_field(request, "name")
            sticker_type = self._extract_field(request, "sticker_type")
            stickers_json = self._extract_field(request, "stickers")
            assert sticker_type == "custom_emoji"
            assert re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name), f"Invalid pack name {name}"
            assert "__" not in name
            assert name.endswith(f"_by_{self.username}")
            if name in self.packs:
                return httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request: sticker set name is already occupied"})

            items = json.loads(stickers_json)
            self.created_batches.append(items)
            created = []
            for _ in items:
                self.next_id += 1
                created.append({"custom_emoji_id": str(self.next_id)})
            self.packs[name] = created
            return httpx.Response(200, json={"ok": True, "result": True})

        if method == "addStickerToSet":
            name = self._extract_field(request, "name")
            sticker_json = self._extract_field(request, "sticker")
            item = json.loads(sticker_json)
            if name not in self.packs:
                return httpx.Response(400, json={"ok": False, "error_code": 400, "description": "STICKERSET_INVALID"})
            if len(self.packs[name]) >= 200:
                return httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request: STICKERS_TOO_MUCH"})
            self.added_stickers.append(item)
            self.next_id += 1
            self.packs[name].append({"custom_emoji_id": str(self.next_id)})
            return httpx.Response(200, json={"ok": True, "result": True})

        if method == "getStickerSet":
            name = self._extract_field(request, "name")
            if name not in self.packs:
                return httpx.Response(400, json={"ok": False, "error_code": 400, "description": "STICKERSET_INVALID"})
            return httpx.Response(200, json={"ok": True, "result": {"name": name, "stickers": self.packs[name]}})

        return httpx.Response(404, json={"ok": False, "error_code": 404, "description": f"Unknown method {method}"})

    @staticmethod
    def _extract_field(request: httpx.Request, field: str) -> str:
        raw = request.content.decode("utf-8", errors="ignore")
        # Multipart form field parser or form-urlencoded
        m = re.search(rf'name="{re.escape(field)}"\r\n\r\n(.*?)\r\n--', raw, re.DOTALL)
        if m:
            return m.group(1)
        from urllib.parse import parse_qs

        qs = parse_qs(raw)
        if field in qs:
            return qs[field][0]
        raise AssertionError(f"Field {field!r} not found in request body")


class TelegramPacksTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_upload_cache_hit_and_utf16_entities(self) -> None:
        mock_api = _MockTelegramBotAPI(fail_429_once=True)
        client = httpx.AsyncClient(transport=httpx.MockTransport(mock_api.handler))
        renderer = GradientTelegramRenderer(
            bot_token="123:TEST",
            owner_user_id=42,
            pack_prefix="mc_rgb",
            cache_db_path=":memory:",
            http_client=client,
        )
        try:
            msg = "<b>Привет 😀</b> <gradient:#FF00E0:#00E5FF>Градиент</gradient> <obf>секрет</obf>"
            res1 = await renderer.render_for_telegram(msg)
            self.assertFalse(res1.used_fallback)
            self.assertGreater(res1.custom_emoji_count, 2)
            self.assertEqual(res1.tiles_uploaded, res1.custom_emoji_count)
            self.assertEqual(res1.tiles_cached, 0)

            # Verify mixed static + video formats were uploaded in InputSticker array
            fmts = {it["format"] for batch in mock_api.created_batches for it in batch}
            self.assertEqual(fmts, {"static", "video"})

            # Check UTF-16 entity offsets match exact slices of res1.text
            u16 = res1.text.encode("utf-16-le")
            bold_ent = next(e for e in res1.entities if e["type"] == "bold")
            bold_slice = u16[bold_ent["offset"] * 2 : (bold_ent["offset"] + bold_ent["length"]) * 2].decode("utf-16-le")
            self.assertEqual(bold_slice, "Привет 😀")

            emoji_ents = [e for e in res1.entities if e["type"] == "custom_emoji"]
            self.assertEqual(len(emoji_ents), res1.custom_emoji_count)
            for ent in emoji_ents:
                s = u16[ent["offset"] * 2 : (ent["offset"] + ent["length"]) * 2].decode("utf-16-le")
                self.assertEqual(s, "⬜")
                self.assertEqual(utf16_len(s), ent["length"])

            # Second call with identical message MUST hit SQLite cache (0 new uploads!)
            calls_before = len(mock_api.calls)
            res2 = await renderer.render_for_telegram(msg)
            self.assertEqual(res2.tiles_uploaded, 0)
            self.assertEqual(res2.tiles_cached, res2.custom_emoji_count)
            self.assertEqual(res2.html, res1.html)
            self.assertEqual(len(mock_api.calls), calls_before)
        finally:
            await renderer.aclose()
            await client.aclose()

    async def test_pack_rotation_at_200_limit(self) -> None:
        mock_api = _MockTelegramBotAPI(initial_packs={"mc_rgb_0_by_test_mc_bot": 198})
        client = httpx.AsyncClient(transport=httpx.MockTransport(mock_api.handler))
        renderer = GradientTelegramRenderer(
            bot_token="123:TEST",
            owner_user_id=42,
            pack_prefix="mc_rgb",
            cache_db_path=":memory:",
            http_client=client,
        )
        # Seed active pack in SQLite as having 198 stickers
        renderer.store.upsert_pack("mc_rgb_0_by_test_mc_bot", "mc_rgb", "test_mc_bot", 0, 198)
        try:
            # Generate 5+ tiles to overflow 198 -> 200 and rotate into pack _1_by_test_mc_bot
            res = await renderer.render_for_telegram("<gradient:#FF0000:#00FF00>Длинный текст для переполнения пака</gradient>")
            self.assertGreater(res.custom_emoji_count, 2)
            self.assertIn("mc_rgb_1_by_test_mc_bot", mock_api.packs)
            self.assertEqual(len(mock_api.packs["mc_rgb_0_by_test_mc_bot"]), 200)
            self.assertGreaterEqual(len(mock_api.packs["mc_rgb_1_by_test_mc_bot"]), 1)
        finally:
            await renderer.aclose()
            await client.aclose()

    async def test_overflow_shrink_and_fallback_plain(self) -> None:
        mock_api = _MockTelegramBotAPI()
        client = httpx.AsyncClient(transport=httpx.MockTransport(mock_api.handler))
        renderer = GradientTelegramRenderer(
            bot_token="123:TEST",
            owner_user_id=42,
            cache_db_path=":memory:",
            http_client=client,
        )
        try:
            long_msg = "<gradient:#FF0000:#0000FF>Один Два Три Четыре Пять Шесть Семь Восемь</gradient>"
            # Force shrink to smaller scale
            res_shrunk = await renderer.render_for_telegram(
                long_msg,
                options=RenderOptions(max_custom_emojis=18, overflow_policy="shrink"),
            )
            self.assertFalse(res_shrunk.used_fallback)
            self.assertLessEqual(res_shrunk.custom_emoji_count, 18)

            # Too tiny cap -> graceful plain_html fallback
            res_fb = await renderer.render_for_telegram(
                "<gradient:#FF0000:#0000FF><b>Привет</b></gradient>",
                options=RenderOptions(max_custom_emojis=1, overflow_policy="fallback_plain"),
            )
            self.assertTrue(res_fb.used_fallback)
            self.assertEqual(res_fb.custom_emoji_count, 0)
            self.assertEqual(res_fb.html, "<b>Привет</b>")
        finally:
            await renderer.aclose()
            await client.aclose()


if __name__ == "__main__":
    unittest.main()
