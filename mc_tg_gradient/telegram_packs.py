from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx

from .models import RenderedTile
from .storage import ActivePack, TileCacheStore

MAX_STICKERS_PER_PACK = 200
MAX_CREATE_BATCH = 50


class TelegramPackError(RuntimeError):
    """Raised when Telegram Bot API refuses custom emoji upload or returns invalid data."""


def sanitize_pack_prefix(prefix: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", prefix)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "mc_rgb"
    if not cleaned[0].isalpha():
        cleaned = f"m_{cleaned}"
    return cleaned


def build_pack_name(prefix: str, pack_index: int, bot_username: str) -> str:
    clean_prefix = sanitize_pack_prefix(prefix)
    suffix = f"_{pack_idx_str(pack_index)}_by_{bot_username}"
    max_prefix_len = max(1, 64 - len(suffix))
    short = clean_prefix[:max_prefix_len].rstrip("_") or "m"
    name = f"{short}{suffix}"
    name = re.sub(r"_+", "_", name)
    return name[:64]


def pack_idx_str(pack_index: int) -> str:
    return str(pack_index)


def _tile_file_tuple(tile: RenderedTile, idx: int) -> tuple[str, bytes, str]:
    if tile.format == "video":
        return (f"tile_{idx}.webm", tile.data, "video/webm")
    return (f"tile_{idx}.webp", tile.data, "image/webp")


def _input_sticker_dict(tile: RenderedTile, attach_name: str) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "sticker": f"attach://{attach_name}",
        "format": tile.format,
        "emoji_list": [tile.fallback_emoji],
    }
    hint = re.sub(r"\s+", " ", tile.plain_hint).strip()[:64]
    if hint:
        obj["keywords"] = [hint]
    return obj


class TelegramCustomEmojiUploader:
    """Manages Bot API custom emoji sticker packs with SQLite caching and 200-sticker rotation."""

    def __init__(
        self,
        bot_token: str,
        owner_user_id: int,
        store: TileCacheStore,
        pack_prefix: str = "mc_rgb",
        pack_title: str = "Minecraft RGB Chat",
        api_base: str = "https://api.telegram.org",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.bot_token = bot_token
        self.owner_user_id = owner_user_id
        self.store = store
        self.pack_prefix = sanitize_pack_prefix(pack_prefix)
        self.pack_title = pack_title.strip() or "Minecraft RGB Chat"
        self.api_base = api_base.rstrip("/")
        self._external_client = http_client is not None
        self._client = http_client or httpx.AsyncClient(timeout=30.0)
        self._bot_username: str | None = None
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        if not self._external_client:
            await self._client.aclose()

    def _url(self, method: str) -> str:
        return f"{self.api_base}/bot{self.bot_token}/{method}"

    async def _api_call(
        self,
        method: str,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        max_retries: int = 3,
    ) -> Any:
        url = self._url(method)
        for attempt in range(max_retries + 1):
            resp = await self._client.post(url, data=data or {}, files=files)
            try:
                payload = resp.json()
            except ValueError as exc:
                raise TelegramPackError(
                    f"Telegram {method} returned non-JSON HTTP {resp.status_code}: {resp.text[:200]}"
                ) from exc

            if payload.get("ok"):
                return payload.get("result")

            err_code = payload.get("error_code", resp.status_code)
            desc = str(payload.get("description", "Unknown Telegram API error"))
            if err_code == 429 and attempt < max_retries:
                retry_after = float(payload.get("parameters", {}).get("retry_after", 1))
                await asyncio.sleep(min(retry_after, 15.0))
                continue

            raise TelegramPackError(f"Telegram {method} error {err_code}: {desc}")

        raise TelegramPackError(f"Telegram {method} exceeded retry budget")

    async def ensure_bot_username(self) -> str:
        if self._bot_username:
            return self._bot_username
        me = await self._api_call("getMe")
        username = me.get("username")
        if not username:
            raise TelegramPackError("Telegram getMe did not return bot username")
        self._bot_username = str(username)
        return self._bot_username

    async def _fetch_set_stickers(self, pack_name: str) -> list[dict[str, Any]]:
        res = await self._api_call("getStickerSet", data={"name": pack_name})
        return list(res.get("stickers", []))

    async def _create_pack_with_batch(
        self,
        bot_username: str,
        pack_index: int,
        batch: list[RenderedTile],
    ) -> tuple[ActivePack, list[str]]:
        assert 1 <= len(batch) <= MAX_CREATE_BATCH
        cur_index = pack_index
        while True:
            pack_name = build_pack_name(self.pack_prefix, cur_index, bot_username)
            title = f"{self.pack_title} #{cur_index + 1}"[:64]
            stickers_json = json.dumps(
                [_input_sticker_dict(tile, f"f{i}") for i, tile in enumerate(batch)],
                ensure_ascii=False,
            )
            files = {f"f{i}": _tile_file_tuple(tile, i) for i, tile in enumerate(batch)}
            data = {
                "user_id": str(self.owner_user_id),
                "name": pack_name,
                "title": title,
                "sticker_type": "custom_emoji",
                "stickers": stickers_json,
            }
            try:
                await self._api_call("createNewStickerSet", data=data, files=files)
            except TelegramPackError as exc:
                msg = str(exc).lower()
                if "already occupied" in msg or "stickerpack_name_occupied" in msg:
                    # Sync existing pack count if it still has room, otherwise bump index
                    cur_index += 1
                    continue
                raise

            stickers = await self._fetch_set_stickers(pack_name)
            ids = [str(s["custom_emoji_id"]) for s in stickers[-len(batch) :] if "custom_emoji_id" in s]
            if len(ids) != len(batch):
                raise TelegramPackError(
                    f"Expected {len(batch)} custom_emoji_ids in {pack_name}, got {len(ids)}"
                )
            active = ActivePack(pack_name=pack_name, pack_index=cur_index, sticker_count=len(stickers))
            self.store.upsert_pack(
                pack_name=active.pack_name,
                prefix=self.pack_prefix,
                bot_username=bot_username,
                pack_index=active.pack_index,
                sticker_count=active.sticker_count,
            )
            return active, ids

    async def _append_batch_to_pack(
        self,
        bot_username: str,
        active: ActivePack,
        batch: list[RenderedTile],
    ) -> tuple[ActivePack, list[RenderedTile], list[str], bool]:
        """Upload up to room remaining in active pack. Returns (updated_active, uploaded_tiles, ids, pack_full)."""
        uploaded_tiles: list[RenderedTile] = []
        pack_full = False
        start_count = active.sticker_count

        for tile in batch:
            sticker_json = json.dumps(_input_sticker_dict(tile, "f0"), ensure_ascii=False)
            files = {"f0": _tile_file_tuple(tile, 0)}
            data = {
                "user_id": str(self.owner_user_id),
                "name": active.pack_name,
                "sticker": sticker_json,
            }
            try:
                await self._api_call("addStickerToSet", data=data, files=files)
                uploaded_tiles.append(tile)
            except TelegramPackError as exc:
                msg = str(exc).upper()
                if "STICKERS_TOO_MUCH" in msg or "STICKERSET_FULL" in msg:
                    pack_full = True
                    break
                raise

        if not uploaded_tiles:
            full_pack = ActivePack(
                pack_name=active.pack_name,
                pack_index=active.pack_index,
                sticker_count=MAX_STICKERS_PER_PACK if pack_full else active.sticker_count,
            )
            self.store.upsert_pack(
                pack_name=full_pack.pack_name,
                prefix=self.pack_prefix,
                bot_username=bot_username,
                pack_index=full_pack.pack_index,
                sticker_count=full_pack.sticker_count,
            )
            return full_pack, [], [], pack_full

        stickers = await self._fetch_set_stickers(active.pack_name)
        n_new = len(uploaded_tiles)
        # Prefer slicing from start_count if consistent, else tail slice
        if len(stickers) >= start_count + n_new:
            slice_stickers = stickers[start_count : start_count + n_new]
        else:
            slice_stickers = stickers[-n_new:]

        ids = [str(s["custom_emoji_id"]) for s in slice_stickers if "custom_emoji_id" in s]
        if len(ids) != n_new:
            raise TelegramPackError(
                f"Expected {n_new} new custom_emoji_ids in {active.pack_name}, got {len(ids)}"
            )

        new_count = MAX_STICKERS_PER_PACK if pack_full else len(stickers)
        updated = ActivePack(
            pack_name=active.pack_name,
            pack_index=active.pack_index,
            sticker_count=new_count,
        )
        self.store.upsert_pack(
            pack_name=updated.pack_name,
            prefix=self.pack_prefix,
            bot_username=bot_username,
            pack_index=updated.pack_index,
            sticker_count=updated.sticker_count,
        )
        return updated, uploaded_tiles, ids, pack_full

    async def upload_tiles(self, tiles: list[RenderedTile]) -> tuple[dict[str, str], int, int]:
        """Ensure all tiles exist on Telegram. Returns (hash->emoji_id, uploaded_count, cached_count)."""
        if not tiles:
            return {}, 0, 0

        hashes = [t.content_hash for t in tiles]
        resolved = self.store.get_many_emoji_ids(hashes)
        cached_count = sum(1 for h in hashes if h in resolved)

        # Preserve order of unique missing tiles
        unique_missing: list[RenderedTile] = []
        seen_missing: set[str] = set()
        for t in tiles:
            if t.content_hash not in resolved and t.content_hash not in seen_missing:
                seen_missing.add(t.content_hash)
                unique_missing.append(t)

        if not unique_missing:
            return resolved, 0, cached_count

        uploaded_count = 0
        async with self._lock:
            # Re-check cache under lock in case a concurrent coroutine uploaded some hashes
            rechecked = self.store.get_many_emoji_ids([t.content_hash for t in unique_missing])
            resolved.update(rechecked)
            pending = [t for t in unique_missing if t.content_hash not in resolved]
            if not pending:
                cached_count = sum(1 for h in hashes if h in resolved)
                return resolved, 0, cached_count

            bot_username = await self.ensure_bot_username()
            active = self.store.get_active_pack(self.pack_prefix, bot_username, MAX_STICKERS_PER_PACK)

            idx = 0
            while idx < len(pending):
                if active is None or active.sticker_count >= MAX_STICKERS_PER_PACK:
                    next_index = 0 if active is None else active.pack_index + 1
                    batch = pending[idx : idx + MAX_CREATE_BATCH]
                    active, ids = await self._create_pack_with_batch(bot_username, next_index, batch)
                    entries = [
                        (tile.content_hash, eid, active.pack_name, tile.format)
                        for tile, eid in zip(batch, ids)
                    ]
                    self.store.put_tiles(entries)
                    for tile, eid in zip(batch, ids):
                        resolved[tile.content_hash] = eid
                    uploaded_count += len(batch)
                    idx += len(batch)
                    continue

                room = MAX_STICKERS_PER_PACK - active.sticker_count
                batch = pending[idx : idx + room]
                active, done_tiles, ids, pack_full = await self._append_batch_to_pack(
                    bot_username, active, batch
                )
                if done_tiles:
                    entries = [
                        (tile.content_hash, eid, active.pack_name, tile.format)
                        for tile, eid in zip(done_tiles, ids)
                    ]
                    self.store.put_tiles(entries)
                    for tile, eid in zip(done_tiles, ids):
                        resolved[tile.content_hash] = eid
                    uploaded_count += len(done_tiles)
                    idx += len(done_tiles)
                if pack_full:
                    active = ActivePack(
                        pack_name=active.pack_name,
                        pack_index=active.pack_index,
                        sticker_count=MAX_STICKERS_PER_PACK,
                    )

        return resolved, uploaded_count, cached_count
