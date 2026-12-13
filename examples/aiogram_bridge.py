"""Example integration of mc-tg-gradient with aiogram 3.x."""

import asyncio
import os
from aiogram import Bot

from mc_tg_gradient import GradientTelegramRenderer, RenderOptions

BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
OWNER_USER_ID = int(os.environ["TG_OWNER_ID"])  # Telegram ID of the bot owner (Premium required unless bot has Fragment username)
CHAT_ID = int(os.environ["TG_CHAT_ID"])

renderer = GradientTelegramRenderer(
    bot_token=BOT_TOKEN,
    owner_user_id=OWNER_USER_ID,
    pack_prefix="srv_chat",
    pack_title="Server Chat RGB",
    cache_db_path="mc_tg_gradient_cache.db",
    fallback_on_api_error=True,  # Fall back to clean plain_html if Bot API rejects custom emojis
    options=RenderOptions(mode="hybrid", pixel_scale=8, shadow=True),
)


async def relay_mc_message(player_mm_name: str, message_mm: str) -> None:
    bot = Bot(token=BOT_TOKEN)
    try:
        raw_mm = f"{player_mm_name}<gray>:</gray> {message_mm}"
        res = await renderer.render_for_telegram(raw_mm)
        await bot.send_message(chat_id=CHAT_ID, text=res.html, parse_mode="HTML")
    finally:
        await bot.session.close()


async def main() -> None:
    try:
        await relay_mc_message(
            "<gradient:#FF00E0:#00E5FF><b>Steve</b></gradient>",
            "Hello! <rainbow><u>Привет!</u></rainbow> and <obf>secret</obf>",
        )
    finally:
        await renderer.aclose()


if __name__ == "__main__":
    asyncio.run(main())
