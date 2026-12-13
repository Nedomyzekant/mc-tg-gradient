from __future__ import annotations

import asyncio
import html
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx

from .fonts import get_font_engine
from .minimessage import (
    parse_minimessage,
    plain_html_from_chars,
    plain_text_from_chars,
    segment_chars,
)
from .models import (
    NewlineSegment,
    PlainSegment,
    RenderedTile,
    RenderOptions,
    Segment,
    StyledChar,
    TelegramRenderResult,
    VisualSegment,
)
from .renderer import render_preview_png, render_visual_segment
from .storage import TileCacheStore
from .telegram_packs import TelegramCustomEmojiUploader, TelegramPackError


def utf16_len(s: str) -> int:
    """Return exact UTF-16 code unit count required by Telegram Bot API MessageEntity offsets."""
    return len(s.encode("utf-16-le")) // 2


def _append_plain_to_entities(
    chars: list[StyledChar],
    text_parts: list[str],
    entities: list[dict[str, Any]],
    utf16_pos: int,
) -> int:
    attr_to_type = (
        ("bold", "bold"),
        ("italic", "italic"),
        ("underlined", "underline"),
        ("strikethrough", "strikethrough"),
    )
    open_start: dict[str, int | None] = {t: None for _, t in attr_to_type}

    def close_ended(target_flags: dict[str, bool], at_pos: int) -> None:
        for _, etype in reversed(attr_to_type):
            start = open_start[etype]
            if start is not None and not target_flags[etype]:
                if at_pos > start:
                    entities.append({"type": etype, "offset": start, "length": at_pos - start})
                open_start[etype] = None

    def open_started(target_flags: dict[str, bool], at_pos: int) -> None:
        for _, etype in attr_to_type:
            if target_flags[etype] and open_start[etype] is None:
                open_start[etype] = at_pos

    for sc in chars:
        flags = {
            "bold": sc.bold,
            "italic": sc.italic,
            "underline": sc.underlined,
            "strikethrough": sc.strikethrough,
        }
        close_ended(flags, utf16_pos)
        open_started(flags, utf16_pos)
        text_parts.append(sc.char)
        utf16_pos += utf16_len(sc.char)

    close_ended({t: False for _, t in attr_to_type}, utf16_pos)
    return utf16_pos


class GradientTelegramRenderer:
    """High-level MiniMessage -> Minecraft custom emoji Telegram message generator."""

    def __init__(
        self,
        bot_token: str | None = None,
        owner_user_id: int | None = None,
        pack_prefix: str = "mc_rgb",
        pack_title: str = "Minecraft RGB Chat",
        cache_db_path: str | Path = "mc_tg_gradient_cache.db",
        options: RenderOptions | None = None,
        api_base: str = "https://api.telegram.org",
        http_client: httpx.AsyncClient | None = None,
        fallback_on_api_error: bool = False,
    ) -> None:
        self.options = options or RenderOptions()
        self.store = TileCacheStore(cache_db_path)
        self.fallback_on_api_error = fallback_on_api_error
        self._uploader: TelegramCustomEmojiUploader | None = None
        if bot_token and owner_user_id is not None:
            self._uploader = TelegramCustomEmojiUploader(
                bot_token=bot_token,
                owner_user_id=owner_user_id,
                store=self.store,
                pack_prefix=pack_prefix,
                pack_title=pack_title,
                api_base=api_base,
                http_client=http_client,
            )

    async def aclose(self) -> None:
        if self._uploader is not None:
            await self._uploader.aclose()
        self.store.close()

    def close(self) -> None:
        self.store.close()

    def render_tiles(
        self,
        minimessage_text: str,
        options: RenderOptions | None = None,
    ) -> list[PlainSegment | list[RenderedTile] | NewlineSegment]:
        """Offline render: parse MiniMessage and produce plain segments + 100x100 tiles."""
        opts = options or self.options
        chars = parse_minimessage(minimessage_text)
        segments = segment_chars(chars, opts.mode)
        font = get_font_engine(opts.minecraft_jar)
        out: list[PlainSegment | list[RenderedTile] | NewlineSegment] = []
        for seg in segments:
            if isinstance(seg, VisualSegment):
                out.append(render_visual_segment(seg, opts, font=font))
            else:
                out.append(seg)
        return out

    def render_preview_png(
        self,
        minimessage_text: str,
        options: RenderOptions | None = None,
    ) -> bytes:
        """Offline visual preview PNG rendered onto a Minecraft chat backdrop."""
        return render_preview_png(minimessage_text, options or self.options)

    def _build_plain_fallback(
        self,
        chars: list[StyledChar],
        segments: list[Segment],
        used_fallback: bool,
    ) -> TelegramRenderResult:
        p_text = plain_text_from_chars(chars)
        p_html = plain_html_from_chars(chars)
        text_parts: list[str] = []
        entities: list[dict[str, Any]] = []
        utf16_pos = 0
        # Split by newline so entities cleanly match lines
        cur: list[StyledChar] = []
        for sc in chars:
            if sc.char == "\n":
                if cur:
                    utf16_pos = _append_plain_to_entities(cur, text_parts, entities, utf16_pos)
                    cur.clear()
                text_parts.append("\n")
                utf16_pos += 1
            else:
                cur.append(sc)
        if cur:
            utf16_pos = _append_plain_to_entities(cur, text_parts, entities, utf16_pos)

        return TelegramRenderResult(
            html=p_html,
            text="".join(text_parts),
            entities=entities,
            plain_html=p_html,
            plain_text=p_text,
            custom_emoji_count=0,
            used_fallback=used_fallback,
            tiles_uploaded=0,
            tiles_cached=0,
            segments=segments,
        )

    async def render_for_telegram(
        self,
        minimessage_text: str,
        options: RenderOptions | None = None,
    ) -> TelegramRenderResult:
        """Parse, render tiles, upload missing custom emojis, and build HTML + UTF-16 entities."""
        opts = options or self.options
        chars = parse_minimessage(minimessage_text)
        p_text = plain_text_from_chars(chars)
        p_html = plain_html_from_chars(chars)
        segments = segment_chars(chars, opts.mode)

        if opts.mode == "plain" or not any(isinstance(s, VisualSegment) for s in segments):
            return self._build_plain_fallback(chars, segments, used_fallback=False)

        font = get_font_engine(opts.minecraft_jar)

        def render_all(cur_opts: RenderOptions) -> tuple[list[PlainSegment | list[RenderedTile] | NewlineSegment], int]:
            rendered: list[PlainSegment | list[RenderedTile] | NewlineSegment] = []
            total = 0
            for seg in segments:
                if isinstance(seg, VisualSegment):
                    tiles = render_visual_segment(seg, cur_opts, font=font)
                    rendered.append(tiles)
                    total += len(tiles)
                else:
                    rendered.append(seg)
            return rendered, total

        rendered_items, total_tiles = await asyncio.to_thread(render_all, opts)
        active_opts = opts

        # Overflow handling under Telegram's max custom_emoji cap
        if total_tiles > opts.max_custom_emojis:
            if opts.overflow_policy == "fallback_plain":
                return self._build_plain_fallback(chars, segments, used_fallback=True)
            if opts.overflow_policy == "shrink":
                for smaller in (6, 5):
                    if smaller < active_opts.pixel_scale:
                        cand_opts = replace(active_opts, pixel_scale=smaller)
                        rendered_items, total_tiles = await asyncio.to_thread(render_all, cand_opts)
                        active_opts = cand_opts
                        if total_tiles <= opts.max_custom_emojis:
                            break
                if total_tiles > opts.max_custom_emojis:
                    return self._build_plain_fallback(chars, segments, used_fallback=True)
            elif opts.overflow_policy == "truncate":
                # Trim visual tiles after max_custom_emojis cleanly by converting tail visual segments to plain
                remaining = opts.max_custom_emojis
                trimmed_items: list[PlainSegment | list[RenderedTile] | NewlineSegment] = []
                for item, seg in zip(rendered_items, segments):
                    if isinstance(item, list):
                        if remaining >= len(item):
                            trimmed_items.append(item)
                            remaining -= len(item)
                        else:
                            assert isinstance(seg, VisualSegment)
                            trimmed_items.append(PlainSegment(chars=seg.chars))
                            remaining = 0
                    else:
                        trimmed_items.append(item)
                rendered_items = trimmed_items
                total_tiles = sum(len(x) for x in rendered_items if isinstance(x, list))

        if total_tiles == 0:
            return self._build_plain_fallback(chars, segments, used_fallback=False)

        if self._uploader is None:
            raise ValueError(
                "bot_token and owner_user_id are required to upload Telegram custom emojis"
            )

        all_tiles = [t for item in rendered_items if isinstance(item, list) for t in item]
        try:
            id_map, uploaded_count, cached_count = await self._uploader.upload_tiles(all_tiles)
        except TelegramPackError:
            if self.fallback_on_api_error:
                return self._build_plain_fallback(chars, segments, used_fallback=True)
            raise

        html_parts: list[str] = []
        text_parts: list[str] = []
        entities: list[dict[str, Any]] = []
        utf16_pos = 0
        custom_emoji_count = 0

        for item in rendered_items:
            if isinstance(item, NewlineSegment):
                html_parts.append("\n")
                text_parts.append("\n")
                utf16_pos += 1
            elif isinstance(item, PlainSegment):
                html_parts.append(plain_html_from_chars(item.chars))
                utf16_pos = _append_plain_to_entities(item.chars, text_parts, entities, utf16_pos)
            else:
                for tile in item:
                    eid = id_map[tile.content_hash]
                    fb = tile.fallback_emoji
                    elen = utf16_len(fb)
                    html_parts.append(f'<tg-emoji emoji-id="{eid}">{html.escape(fb, quote=False)}</tg-emoji>')
                    text_parts.append(fb)
                    entities.append(
                        {
                            "type": "custom_emoji",
                            "offset": utf16_pos,
                            "length": elen,
                            "custom_emoji_id": eid,
                        }
                    )
                    utf16_pos += elen
                    custom_emoji_count += 1

        return TelegramRenderResult(
            html="".join(html_parts),
            text="".join(text_parts),
            entities=entities,
            plain_html=p_html,
            plain_text=p_text,
            custom_emoji_count=custom_emoji_count,
            used_fallback=False,
            tiles_uploaded=uploaded_count,
            tiles_cached=cached_count,
            segments=segments,
        )

    def render_for_telegram_sync(
        self,
        minimessage_text: str,
        options: RenderOptions | None = None,
    ) -> TelegramRenderResult:
        """Synchronous convenience wrapper for sync bots (pyTelegramBotAPI / scripts)."""
        return asyncio.run(self.render_for_telegram(minimessage_text, options=options))
