from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx

from .minimessage import (
    parse_minimessage,
    plain_html_from_chars,
    plain_text_from_chars,
)
from .models import RenderOptions
from .pipeline import GradientTelegramRenderer
from .renderer import render_preview_png


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mc-tg-gradient",
        description="Minecraft MiniMessage -> Telegram custom emoji (<tg-emoji>) generator",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    p_parse = sub.add_parser("parse", help="Parse MiniMessage and show plain_text + plain_html + char spans")
    p_parse.add_argument("text", help="MiniMessage string")

    p_prev = sub.add_parser("preview", help="Render offline Minecraft preview PNG (and optional 100x100 tiles)")
    p_prev.add_argument("text", help="MiniMessage string")
    p_prev.add_argument("--out", default="preview.png", help="Output PNG path")
    p_prev.add_argument("--tiles-dir", default=None, help="Directory to save 100x100 .webp/.webm tiles")
    p_prev.add_argument("--mode", choices=["hybrid", "full", "plain"], default="hybrid")
    p_prev.add_argument("--scale", type=int, default=8, help="Virtual pixel scale (default: 8)")
    p_prev.add_argument("--jar", default=None, help="Optional path to vanilla Minecraft client JAR")
    p_prev.add_argument("--no-shadow", action="store_true")
    p_prev.add_argument("--outline", action="store_true")
    p_prev.add_argument("--smooth", action="store_true")

    p_send = sub.add_parser("send", help="Upload emoji tiles via Bot API and send message to a Telegram chat")
    p_send.add_argument("text", help="MiniMessage string")
    p_send.add_argument("--token", required=True, help="Telegram bot token")
    p_send.add_argument("--owner", required=True, type=int, help="Sticker set owner Telegram user_id")
    p_send.add_argument("--chat", required=True, help="Target chat_id or @username")
    p_send.add_argument("--mode", choices=["hybrid", "full", "plain"], default="hybrid")
    p_send.add_argument("--scale", type=int, default=8)
    p_send.add_argument("--jar", default=None)
    p_send.add_argument("--db", default="mc_tg_gradient_cache.db")
    p_send.add_argument("--prefix", default="mc_rgb")
    p_send.add_argument("--use-entities", action="store_true", help="Send text+entities instead of HTML")
    return p


async def _cmd_send(args: argparse.Namespace) -> int:
    opts = RenderOptions(mode=args.mode, pixel_scale=args.scale, minecraft_jar=args.jar)
    renderer = GradientTelegramRenderer(
        bot_token=args.token,
        owner_user_id=args.owner,
        pack_prefix=args.prefix,
        cache_db_path=args.db,
        options=opts,
    )
    try:
        res = await renderer.render_for_telegram(args.text)
        body: dict[str, object] = {"chat_id": args.chat}
        if args.use_entities:
            body["text"] = res.text
            body["entities"] = res.entities
        else:
            body["text"] = res.html
            body["parse_mode"] = "HTML"

        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(f"https://api.telegram.org/bot{args.token}/sendMessage", json=body)
            data = r.json()
        print(json.dumps({
            "ok": data.get("ok"),
            "custom_emoji_count": res.custom_emoji_count,
            "tiles_uploaded": res.tiles_uploaded,
            "tiles_cached": res.tiles_cached,
            "used_fallback": res.used_fallback,
            "telegram_response": data,
        }, ensure_ascii=False, indent=2))
        return 0 if data.get("ok") else 1
    finally:
        await renderer.aclose()


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    args = _build_parser().parse_args(argv)
    if args.cmd == "parse":
        chars = parse_minimessage(args.text)
        print("plain_text:", plain_text_from_chars(chars))
        print("plain_html:", plain_html_from_chars(chars))
        print("chars:", len(chars))
        for sc in chars:
            print(
                f"  {sc.char!r:5s} color={sc.color} b={int(sc.bold)} i={int(sc.italic)} "
                f"u={int(sc.underlined)} st={int(sc.strikethrough)} obf={int(sc.obfuscated)}"
            )
        return 0

    if args.cmd == "preview":
        opts = RenderOptions(
            mode=args.mode,
            pixel_scale=args.scale,
            shadow=not args.no_shadow,
            outline=args.outline,
            smooth_gradient=args.smooth,
            minecraft_jar=args.jar,
        )
        png_bytes = render_preview_png(args.text, opts)
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(png_bytes)
        print(f"Saved preview PNG: {out_path} ({len(png_bytes)} bytes)")

        if args.tiles_dir:
            tiles_dir = Path(args.tiles_dir)
            tiles_dir.mkdir(parents=True, exist_ok=True)
            renderer = GradientTelegramRenderer(cache_db_path=":memory:", options=opts)
            try:
                items = renderer.render_tiles(args.text, opts)
            finally:
                renderer.close()
            idx = 0
            for item in items:
                if isinstance(item, list):
                    for tile in item:
                        ext = "webm" if tile.format == "video" else "webp"
                        tp = tiles_dir / f"tile_{idx:03d}_{tile.format}.{ext}"
                        tp.write_bytes(tile.data)
                        print(f"  {tp.name}: {len(tile.data)} bytes ({tile.plain_hint})")
                        idx += 1
        return 0

    if args.cmd == "send":
        return asyncio.run(_cmd_send(args))

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
