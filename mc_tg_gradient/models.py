from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

RGB = tuple[int, int, int]
RGBA = tuple[int, int, int, int]

RenderMode = Literal["hybrid", "full", "plain"]
OverflowPolicy = Literal["shrink", "fallback_plain", "truncate"]


@dataclass(frozen=True, slots=True)
class StyledChar:
    """A single resolved character with Minecraft styling attributes."""

    char: str
    color: RGB | None = None
    shadow_color: RGBA | None = None
    bold: bool = False
    italic: bool = False
    underlined: bool = False
    strikethrough: bool = False
    obfuscated: bool = False


@dataclass(slots=True)
class PlainSegment:
    """A contiguous text segment rendered as native Telegram text/HTML."""

    chars: list[StyledChar]


@dataclass(slots=True)
class VisualSegment:
    """A contiguous text segment rendered as Minecraft-font custom emoji tiles."""

    chars: list[StyledChar]


@dataclass(frozen=True, slots=True)
class NewlineSegment:
    """Explicit line break between segments."""


Segment = PlainSegment | VisualSegment | NewlineSegment


@dataclass(frozen=True, slots=True)
class RenderedTile:
    """A single 100x100 Telegram custom emoji tile (.webp static or .webm video)."""

    data: bytes
    format: Literal["static", "video"]
    content_hash: str
    fallback_emoji: str = "⬜"
    plain_hint: str = ""


@dataclass(slots=True)
class RenderOptions:
    """Configuration for parsing, rendering, slicing, and Telegram limits."""

    mode: RenderMode = "hybrid"
    pixel_scale: int = 8
    shadow: bool = True
    outline: bool = False
    default_color: RGB = (255, 255, 255)
    smooth_gradient: bool = False
    obf_fps: int = 30
    obf_duration_sec: float = 1.0
    max_custom_emojis: int = 100
    overflow_policy: OverflowPolicy = "shrink"
    fallback_emoji: str = "⬜"
    minecraft_jar: str | None = None


@dataclass(slots=True)
class TelegramRenderResult:
    """Complete Telegram-ready output with both HTML and raw UTF-16 MessageEntity list."""

    html: str
    text: str
    entities: list[dict[str, Any]]
    plain_html: str
    plain_text: str
    custom_emoji_count: int
    used_fallback: bool = False
    tiles_uploaded: int = 0
    tiles_cached: int = 0
    segments: list[Segment] = field(default_factory=list)
