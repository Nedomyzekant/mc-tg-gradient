"""Synchronous example integration of mc-tg-gradient with pyTelegramBotAPI (telebot)."""

import os
import telebot

from mc_tg_gradient import GradientTelegramRenderer

BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
OWNER_USER_ID = int(os.environ["TG_OWNER_ID"])
CHAT_ID = int(os.environ["TG_CHAT_ID"])

bot = telebot.TeleBot(BOT_TOKEN)
renderer = GradientTelegramRenderer(
    bot_token=BOT_TOKEN,
    owner_user_id=OWNER_USER_ID,
    fallback_on_api_error=True,
)


def send_mc_chat_line(minimessage_line: str) -> None:
    res = renderer.render_for_telegram_sync(minimessage_line)
    bot.send_message(CHAT_ID, res.html, parse_mode="HTML")


if __name__ == "__main__":
    try:
        send_mc_chat_line("<gradient:#FF00E0:#00E5FF><b>Hello from Minecraft!</b></gradient>")
    finally:
        renderer.close()
