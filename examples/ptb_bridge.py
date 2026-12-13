"""Example integration of mc-tg-gradient with python-telegram-bot (v20+ async)."""

import asyncio
import os
from telegram import Bot, MessageEntity
from telegram.constants import ParseMode

from mc_tg_gradient import GradientTelegramRenderer

BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
OWNER_USER_ID = int(os.environ["TG_OWNER_ID"])
CHAT_ID = int(os.environ["TG_CHAT_ID"])


async def main() -> None:
    renderer = GradientTelegramRenderer(
        bot_token=BOT_TOKEN,
        owner_user_id=OWNER_USER_ID,
        fallback_on_api_error=True,
    )
    bot = Bot(token=BOT_TOKEN)
    try:
        res = await renderer.render_for_telegram(
            "<gradient:#00FF87:#60EFFF><b>[VIP] Alex</b></gradient>: normal text & <st><red>strikethrough</red></st>"
        )
        # Option 1: Send rendered HTML (<tg-emoji emoji-id="...">⬜</tg-emoji>)
        await bot.send_message(chat_id=CHAT_ID, text=res.html, parse_mode=ParseMode.HTML)

        # Option 2: Send raw text + precomputed UTF-16 MessageEntity list
        ptb_entities = [MessageEntity(**e) for e in res.entities]
        await bot.send_message(chat_id=CHAT_ID, text=res.text, entities=ptb_entities)
    finally:
        await renderer.aclose()


if __name__ == "__main__":
    asyncio.run(main())
