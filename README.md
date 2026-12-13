[English](README.md) | [Русский](README.ru.md)

# mc-tg-gradient

Drop-in Python library for rendering **Minecraft MiniMessage** formatting (gradients, rainbow, hex colors, decorations, and live `<obf>` obfuscation) inside **Telegram** using custom emoji tiles (`<tg-emoji>`).

![mc-tg-gradient preview](docs/preview.png)

Instead of flooding Telegram chat bridges with raw tags like `<gradient:#FF00E0:#00E5FF>Hello</gradient>`, `mc-tg-gradient` parses full Kyori MiniMessage, renders colored/obfuscated spans in a crisp pixel Minecraft font (both Latin & Cyrillic + drop shadow), slices them into `100×100` custom emoji tiles (lossless `.webp` for static spans, transparent VP9 `.webm` animations for `<obf>`), manages Bot API custom emoji packs with SQLite caching and automatic 200-sticker rotation, and outputs ready-to-send Telegram HTML or `MessageEntity` arrays.

---

## Features

- **Full Kyori MiniMessage parser**
  - `<gradient:#FF00E0:#00E5FF[:...][:phase]>`, `<rainbow[:[!][phase]]>`, `<transition:...>`, `<pride:...>`
  - `<#RRGGBB>`, `<color:...>`, all 16 vanilla named colors
  - Decorations with closing & negation: `<b>`/`<bold>`, `<i>`/`<italic>`/`<em>`, `<u>`/`<underlined>`, `<st>`/`<strikethrough>`, `<obf>`/`<obfuscated>`, `<!b>`, `<bold:false>`, `<reset>`, `<shadow:#RRGGBBAA>`, `<newline>`/`<br>`
  - Preserves non-tags (`2 < 3`, `<3`), handles escapes (`\<`, `\\`), and cleanly unwraps `<click>`, `<hover>`, `<font>`, `<lang>` without raw tag garbage.
- **Crisp Minecraft Font Engine (Latin + Cyrillic)**
  - Bundles open-source **Monocraft** (SIL OFL 1.1) pre-calibrated at exact 1:1 native pixel grid with proportional widths.
  - Optional vanilla client JAR loader (`RenderOptions(minecraft_jar=".../26.3.jar")`) to read `ascii.png`, `nonlatin_european.png`, and `accented.png` directly.
- **Live Animated `<obf>` Custom Emojis**
  - Encodes `100×100` VP9 `.webm` (`yuva420p` alpha transparency, `-auto-alt-ref 0`, 30 FPS, capped `<= 64 KB`) cycling through random same-width glyphs just like vanilla Minecraft.
- **Three Rendering Modes (`RenderOptions.mode`)**
  - `"hybrid"` *(default)* — normal text stays crisp native Telegram text (`<b>`, `<i>`, `<u>`, `<s>`), while colored/gradient/rainbow/`<obf>` spans render as pixel `<tg-emoji>` tiles.
  - `"full"` — renders the entire message in Minecraft pixel font.
  - `"plain"` — outputs clean tag-free `plain_html` (`<b>/<i>/<u>/<s>`) with zero custom emojis.
- **Production Bot Pack Manager**
  - SHA-256 SQLite deduplication cache (`TileCacheStore`) — repeated player names, prefixes, or phrases reuse existing `custom_emoji_id`s immediately without re-uploading.
  - Automatic pack rotation across Telegram's **200 stickers per pack** limit (`prefix_0_by_bot` → `prefix_1_by_bot`).
  - Handles Bot API `429 Retry-After` backpressure and overflow protection (`shrink` scale down → `fallback_plain`).

---

## Telegram Bot API Requirements

Per Telegram Bot API rules, for a bot to send `<tg-emoji>` custom emojis:
1. Either the **bot owner** (`owner_user_id`) has an active **Telegram Premium** subscription, **or**
2. The bot owns a collectible username from **Fragment**.

If neither is available or an API limit occurs, set `fallback_on_api_error=True` to automatically degrade to clean `plain_html` with zero raw MiniMessage tags.

---

## Installation

```bash
pip install git+https://github.com/Nedomyzekant/mc-tg-gradient.git
```

Or locally for development:

```bash
git clone https://github.com/Nedomyzekant/mc-tg-gradient.git
cd mc-tg-gradient
pip install -e .
```

Minimal dependencies: `Pillow`, `httpx`, `imageio-ffmpeg` (bundles `ffmpeg` with `libvpx-vp9` and `libwebp` — no separate system install needed).

---

## Quick Start (3 Lines)

```python
from mc_tg_gradient import GradientTelegramRenderer

renderer = GradientTelegramRenderer(
    bot_token="123456:ABC...",
    owner_user_id=123456789,  # Telegram user ID of the bot owner
    fallback_on_api_error=True,
)

res = await renderer.render_for_telegram(
    "<gradient:#FF00E0:#00E5FF><b>Steve</b></gradient>: Hello! <rainbow><u>Rainbow</u></rainbow>"
)
await bot.send_message(chat_id, res.html, parse_mode="HTML")
```

Or send raw UTF-16 `text` + `entities` without `parse_mode`:

```python
await bot.send_message(chat_id, text=res.text, entities=res.entities)
```

For synchronous bots (`pyTelegramBotAPI`), use `renderer.render_for_telegram_sync(...)`. Ready-to-use examples for `aiogram 3.x`, `python-telegram-bot v20+`, and `telebot` are in [`examples/`](examples/).

---

## CLI Usage

```bash
# Parse MiniMessage and inspect spans + clean fallback text/HTML
python -m mc_tg_gradient parse "<gradient:#FF00E0:#00E5FF><b>Hello, World!</b></gradient> 2 < 3 <obf>secret</obf>"

# Render offline preview PNG and inspect 100x100 .webp/.webm tiles (no bot token needed)
python -m mc_tg_gradient preview "<gradient:#FF00E0:#00E5FF><b>Hello!</b></gradient> <obf>secret</obf>" --out preview.png --tiles-dir tiles/

# Optionally use vanilla Minecraft client font PNGs from a local JAR
python -m mc_tg_gradient preview "<gradient:#00E5FF:#7B2FF7><b>Minecraft!</b></gradient>" --jar /path/to/client.jar --out preview.png

# End-to-end live Telegram test send
python -m mc_tg_gradient send "<gradient:#FF00E0:#00E5FF><b>Test</b></gradient>" --token "$TG_BOT_TOKEN" --owner 123456789 --chat 123456789
```

---

## License

- Library code: **MIT License** — see [`LICENSE`](LICENSE).
- Bundled font [`Monocraft.ttf`](mc_tg_gradient/assets/Monocraft.ttf): **SIL Open Font License 1.1** by Idrees Hassan — see [`MONOCRAFT_LICENSE.txt`](mc_tg_gradient/assets/MONOCRAFT_LICENSE.txt).
