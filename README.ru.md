[English](README.md) | [Русский](README.ru.md)

# mc-tg-gradient

Drop-in Python-библиотека для моста **Minecraft (MiniMessage) → Telegram**.

![mc-tg-gradient preview](docs/preview.png)

Парсит MiniMessage (`<gradient>`, `<rainbow>`, `<#HEX>`, `<b>`, `<i>`, `<u>`, `<st>`, `<obf>`, `<reset>`, `<shadow>` и т.д.), рендерит цветные и обфусцированные фрагменты пиксельным майнкрафт-шрифтом (латиница + кириллица + тень), режет на тайлы **100×100** (`.webp` для статики и `.webm` VP9 с прозрачностью для живой анимации `<obf>`), загружает их в кастомный эмодзи-пак бота (с SQLite-кэшем и авто-ротацией по 200 эмодзи) и возвращает готовый Telegram HTML / `entities`.

---

## Быстрая интеграция (3 строки)

```python
from mc_tg_gradient import GradientTelegramRenderer

renderer = GradientTelegramRenderer(
    bot_token="123456:ABC...",
    owner_user_id=123456789,  # Telegram ID владельца бота (нужен Premium или Fragment-юзернейм бота)
    fallback_on_api_error=True,
)

res = await renderer.render_for_telegram("<gradient:#FF00E0:#00E5FF><b>Привет</b></gradient> обычный текст")
await bot.send_message(chat_id, res.html, parse_mode="HTML")
```

Если нужен JSON `text` + `entities` (для отправки без `parse_mode`):

```python
await bot.send_message(chat_id, text=res.text, entities=res.entities)
```

Если в сообщении обычный текст или включён фоллбэк:
- `res.plain_html` — чистый Telegram HTML (`<b>`, `<i>`, `<u>`, `<s>`), **без мусорных тегов вроде `<gradient:...>`**.
- `res.plain_text` — полностью чистый текст без разметки.

---

## Требования Telegram

По правилам Telegram Bot API, чтобы бот мог отправлять `<tg-emoji>` в чаты:
1. Либо у **владельца бота** (`owner_user_id`) активен **Telegram Premium**;
2. Либо у самого **бота** привязан коллекционный юзернейм с **Fragment**.

---

## Установка

```bash
pip install git+https://github.com/Nedomyzekant/mc-tg-gradient.git
```

Или локально для разработки:

```bash
git clone https://github.com/Nedomyzekant/mc-tg-gradient.git
cd mc-tg-gradient
pip install -e .
```

Зависимости минимальные: `Pillow`, `httpx`, `imageio-ffmpeg` (уже включает `ffmpeg` с `libvpx-vp9` для анимированных `<obf>`).

---

## Что поддерживается

- **Цвета и градиенты:** `<#RRGGBB>`, `<color:red>`, `<red>`, `<gradient:#FF00E0:#00E5FF[:...]>` (2–N цветов + `phase`), `<rainbow[:[!][phase]]>`, `<transition:...>`, `<pride:...>`.
- **Стили:** `<b>`/`<bold>`, `<i>`/`<italic>`/`<em>`, `<u>`/`<underlined>`, `<st>`/`<strikethrough>`, `<obf>`/`<obfuscated>`, отрицания `<!b>`, `<bold:false>`, `<reset>`, `<shadow:#RRGGBBAA>`, `<newline>`/`<br>`.
- **Безопасность парсинга:** экранирование `\<` и `\\`, вложенные теги без поломки закрытия, не-теги вроде `2 < 3` или `<3` остаются обычным текстом, `<click>`/`<hover>`/`<font>` аккуратно разворачиваются без мусора.
- **Шрифт:** встроенный пиксельный кириллический и латинский **Monocraft** (SIL OFL 1.1) + опциональная загрузка оригинальных `.png` шрифтов прямо из `minecraft_jar=".../client.jar"`.
- **Режимы (`RenderOptions.mode`):**
  - `"hybrid"` *(по умолчанию)* — обычный текст остаётся текстом (с родными `<b>/<i>/<u>/<s>`), а цветные/градиентные/обфусцированные куски рендерятся майнкрафт-шрифтом в `<tg-emoji>`.
  - `"full"` — вся строка рендерится майнкрафт-шрифтом.
  - `"plain"` — только чистый `plain_html` без загрузки эмодзи.
- **Кэш и ротация паков:** все тайлы кэшируются в SQLite по SHA-256 (`mc_tg_gradient_cache.db`), одинаковые ники/префиксы/фразы переиспользуются мгновенно без повторной загрузки; при достижении лимита Telegram **200 эмодзи в паке** автоматически создаётся следующий пак (`mc_rgb_0_by_bot` → `mc_rgb_1_by_bot`).

---

## Офлайн-проверка и превью (без токена бота)

```bash
# Разобрать MiniMessage и посмотреть спаны
python -m mc_tg_gradient parse "<gradient:#FF00E0:#00E5FF><b>Hello! Привет!</b></gradient> тест"

# Сгенерировать картинку-превью и нарезанные тайлы 100x100 (.webp + .webm)
python -m mc_tg_gradient preview "<gradient:#FF00E0:#00E5FF><b>Hello! Привет!</b></gradient> <obf>secret</obf>" --out preview.png --tiles-dir tiles/
```

Примеры интеграции лежат в [`examples/`](examples/) (`aiogram`, `python-telegram-bot`, `pyTelegramBotAPI`).

---

## Лицензия

- Код библиотеки: **MIT License** — см. [`LICENSE`](LICENSE).
- Встроенный шрифт [`Monocraft.ttf`](mc_tg_gradient/assets/Monocraft.ttf): **SIL Open Font License 1.1** — см. [`MONOCRAFT_LICENSE.txt`](mc_tg_gradient/assets/MONOCRAFT_LICENSE.txt).
