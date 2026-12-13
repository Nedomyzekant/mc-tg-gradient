from __future__ import annotations

import colorsys
import html
import re
from dataclasses import dataclass, replace

from .models import (
    RGB,
    RGBA,
    NewlineSegment,
    PlainSegment,
    RenderMode,
    Segment,
    StyledChar,
    VisualSegment,
)

NAMED_COLORS: dict[str, RGB] = {
    "black": (0, 0, 0),
    "dark_blue": (0, 0, 170),
    "dark_green": (0, 170, 0),
    "dark_aqua": (0, 170, 170),
    "dark_red": (170, 0, 0),
    "dark_purple": (170, 0, 170),
    "gold": (255, 170, 0),
    "gray": (170, 170, 170),
    "grey": (170, 170, 170),
    "dark_gray": (85, 85, 85),
    "dark_grey": (85, 85, 85),
    "blue": (85, 85, 255),
    "green": (85, 255, 85),
    "aqua": (85, 255, 255),
    "red": (255, 85, 85),
    "light_purple": (255, 85, 255),
    "yellow": (255, 255, 85),
    "white": (255, 255, 255),
}

PRIDE_FLAGS: dict[str, list[RGB]] = {
    "pride": [(229, 0, 0), (255, 141, 0), (255, 238, 0), (2, 129, 33), (0, 76, 255), (119, 0, 136)],
    "trans": [(91, 207, 250), (245, 171, 185), (255, 255, 255), (245, 171, 185), (91, 207, 250)],
    "bi": [(214, 2, 112), (214, 2, 112), (155, 79, 150), (0, 56, 168), (0, 56, 168)],
    "pan": [(255, 27, 141), (255, 218, 0), (27, 179, 255)],
    "nb": [(252, 244, 49), (255, 255, 255), (157, 89, 210), (40, 40, 40)],
    "lesbian": [(214, 41, 0), (255, 155, 85), (255, 255, 255), (212, 97, 166), (165, 0, 98)],
    "ace": [(0, 0, 0), (164, 164, 164), (255, 255, 255), (129, 0, 129)],
    "aro": [(61, 165, 66), (167, 211, 121), (255, 255, 255), (169, 169, 169), (0, 0, 0)],
}

DECORATION_ALIASES: dict[str, str] = {
    "b": "bold",
    "bold": "bold",
    "i": "italic",
    "italic": "italic",
    "em": "italic",
    "u": "underlined",
    "underlined": "underlined",
    "st": "strikethrough",
    "strikethrough": "strikethrough",
    "obf": "obfuscated",
    "obfuscated": "obfuscated",
}

NON_VISUAL_CONTAINER_TAGS = {
    "click",
    "hover",
    "insertion",
    "font",
}

NON_VISUAL_SELF_TAGS = {
    "lang",
    "tr",
    "translate",
    "translatable",
    "key",
    "selector",
    "score",
    "nbt",
    "head",
    "sprite",
}

_HEX6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEX8_RE = re.compile(r"^#[0-9a-fA-F]{8}$")


def parse_rgb(token: str) -> RGB | None:
    t = token.strip().lower()
    if t in NAMED_COLORS:
        return NAMED_COLORS[t]
    if _HEX6_RE.match(t):
        return (int(t[1:3], 16), int(t[3:5], 16), int(t[5:7], 16))
    return None


def parse_rgba(token: str) -> RGBA | None:
    t = token.strip().lower()
    if _HEX8_RE.match(t):
        return (int(t[1:3], 16), int(t[3:5], 16), int(t[5:7], 16), int(t[7:9], 16))
    rgb = parse_rgb(t)
    if rgb is not None:
        return (rgb[0], rgb[1], rgb[2], 255)
    return None


def parse_float(token: str) -> float | None:
    try:
        v = float(token)
        if v != v:  # NaN
            return None
        return v
    except ValueError:
        return None


def interpolate_rgb(stops: list[RGB], t: float) -> RGB:
    if not stops:
        return (255, 255, 255)
    if len(stops) == 1:
        return stops[0]
    t = max(0.0, min(1.0, t))
    scaled = t * (len(stops) - 1)
    idx = min(int(scaled), len(stops) - 2)
    frac = scaled - idx
    r1, g1, b1 = stops[idx]
    r2, g2, b2 = stops[idx + 1]
    return (
        int(round(r1 + (r2 - r1) * frac)),
        int(round(g1 + (g2 - g1) * frac)),
        int(round(b1 + (b2 - b1) * frac)),
    )


def hsv_rainbow(t: float, reverse: bool = False) -> RGB:
    hue = (1.0 - t if reverse else t) % 1.0
    r, g, b = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def _split_tag_args(raw: str) -> list[str]:
    """Split MiniMessage tag arguments by ':' respecting single/double quotes and '\\'."""
    parts: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            cur.append(raw[i + 1])
            i += 2
            continue
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        else:
            if ch in ("'", '"'):
                quote = ch
            elif ch == ":":
                parts.append("".join(cur))
                cur.clear()
            else:
                cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


@dataclass(frozen=True, slots=True)
class _ParsedTag:
    closing: bool
    negated: bool
    name: str
    args: list[str]
    kind: str  # canonical matching kind for closing tags


def _recognize_tag(inner: str) -> _ParsedTag | None:
    if not inner or "\n" in inner:
        return None
    s = inner.strip()
    if not s:
        return None

    closing = False
    if s.startswith("/"):
        closing = True
        s = s[1:].strip()
        if not s:
            return None

    args_raw = _split_tag_args(s)
    head = args_raw[0].strip()
    args = args_raw[1:]
    if not head:
        return None

    negated = False
    if not closing and head.startswith("!"):
        negated = True
        head = head[1:].strip()
        if not head:
            return None

    lower = head.lower()

    # Exact closing or opening hex tag <#RRGGBB>
    if _HEX6_RE.match(lower) and not args:
        return _ParsedTag(closing=closing, negated=False, name=lower, args=[], kind="color")

    # Named color directly as tag <red>, </red>
    if lower in NAMED_COLORS and not args and not negated:
        return _ParsedTag(closing=closing, negated=False, name=lower, args=[], kind="color")

    # <color:...>, <colour:...>, <c:...>
    if lower in ("color", "colour", "c") and not negated:
        if closing and not args:
            return _ParsedTag(closing=True, negated=False, name="color", args=[], kind="color")
        if not closing and len(args) == 1 and parse_rgb(args[0]) is not None:
            return _ParsedTag(closing=False, negated=False, name="color", args=args, kind="color")
        return None

    # <gradient[:...]>
    if lower == "gradient" and not negated:
        if closing:
            return _ParsedTag(closing=True, negated=False, name="gradient", args=[], kind="gradient")
        return _ParsedTag(closing=False, negated=False, name="gradient", args=args, kind="gradient")

    # <rainbow[:[!][phase]]>
    if lower == "rainbow" and not negated:
        if closing:
            return _ParsedTag(closing=True, negated=False, name="rainbow", args=[], kind="rainbow")
        if len(args) <= 1:
            return _ParsedTag(closing=False, negated=False, name="rainbow", args=args, kind="rainbow")
        return None

    # <pride[:flag[:phase]]>
    if lower == "pride" and not negated:
        if closing:
            return _ParsedTag(closing=True, negated=False, name="pride", args=[], kind="pride")
        return _ParsedTag(closing=False, negated=False, name="pride", args=args, kind="pride")

    # <transition:c1:c2[:...][:phase]>
    if lower == "transition" and not negated:
        if closing:
            return _ParsedTag(closing=True, negated=False, name="transition", args=[], kind="transition")
        if len(args) >= 2:
            return _ParsedTag(closing=False, negated=False, name="transition", args=args, kind="transition")
        return None

    # Decorations
    if lower in DECORATION_ALIASES:
        canon = DECORATION_ALIASES[lower]
        if closing:
            return _ParsedTag(closing=True, negated=False, name=canon, args=[], kind=canon)
        if not args or (len(args) == 1 and args[0].strip().lower() in ("true", "false")):
            return _ParsedTag(closing=False, negated=negated, name=canon, args=args, kind=canon)
        return None

    # <shadow:...>, <!shadow>, </shadow>
    if lower == "shadow":
        if closing:
            return _ParsedTag(closing=True, negated=False, name="shadow", args=[], kind="shadow")
        if negated and not args:
            return _ParsedTag(closing=False, negated=True, name="shadow", args=[], kind="shadow")
        if not negated and len(args) == 1 and (
            args[0].strip().lower() in ("false", "none") or parse_rgba(args[0]) is not None
        ):
            return _ParsedTag(closing=False, negated=False, name="shadow", args=args, kind="shadow")
        return None

    # <reset>
    if lower == "reset" and not closing and not negated and not args:
        return _ParsedTag(closing=False, negated=False, name="reset", args=[], kind="reset")

    # <newline> / <br>
    if lower in ("newline", "br") and not closing and not negated and not args:
        return _ParsedTag(closing=False, negated=False, name="newline", args=[], kind="newline")

    # Non-visual containers (<click>, <hover>, <insertion>, <font>)
    if lower in NON_VISUAL_CONTAINER_TAGS and not negated:
        return _ParsedTag(closing=closing, negated=False, name=lower, args=args, kind=lower)

    # Non-visual self-closing/placeholder tags (<lang>, <key>, <selector>, <score>, <nbt>, ...)
    if lower in NON_VISUAL_SELF_TAGS and not closing and not negated:
        return _ParsedTag(closing=False, negated=False, name=lower, args=args, kind="placeholder")

    return None


def _tokenize_minimessage(text: str) -> list[str | _ParsedTag]:
    tokens: list[str | _ParsedTag] = []
    buf: list[str] = []
    i = 0
    n = len(text)

    def flush() -> None:
        if buf:
            tokens.append("".join(buf))
            buf.clear()

    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ("<", "\\"):
            buf.append(text[i + 1])
            i += 2
            continue
        if ch == "<":
            # Scan forward for matching '>' respecting quotes and escapes
            quote: str | None = None
            j = i + 1
            found_end = -1
            while j < n:
                c2 = text[j]
                if c2 == "\\" and j + 1 < n:
                    j += 2
                    continue
                if quote is not None:
                    if c2 == quote:
                        quote = None
                else:
                    if c2 in ("'", '"'):
                        quote = c2
                    elif c2 == "<":
                        # Nested unquoted '<' before '>' means the earlier '<' wasn't a tag
                        break
                    elif c2 == ">":
                        found_end = j
                        break
                j += 1
            if found_end != -1:
                inner = text[i + 1 : found_end]
                tag = _recognize_tag(inner)
                if tag is not None:
                    flush()
                    tokens.append(tag)
                    i = found_end + 1
                    continue
        buf.append(ch)
        i += 1
    flush()
    return tokens


@dataclass
class _Node:
    tag: _ParsedTag | None
    children: list[_Node | str]


def _build_ast(tokens: list[str | _ParsedTag]) -> _Node:
    root = _Node(tag=None, children=[])
    stack: list[_Node] = [root]

    for tok in tokens:
        if isinstance(tok, str):
            stack[-1].children.append(tok)
            continue

        if tok.name == "newline":
            stack[-1].children.append("\n")
            continue

        if tok.name == "placeholder":
            # For <lang:key:fallback> or <key:bind>, emit readable fallback/placeholder
            if tok.args:
                if len(tok.args) >= 2 and tok.args[1]:
                    stack[-1].children.append(tok.args[1])
                else:
                    stack[-1].children.append(tok.args[0])
            continue

        if tok.name == "reset":
            # Reset pops everything back to root, closing active spans
            stack = [root]
            continue

        if tok.closing:
            # Find innermost matching open tag
            match_idx = -1
            for idx in range(len(stack) - 1, 0, -1):
                if stack[idx].tag and stack[idx].tag.kind == tok.kind:
                    match_idx = idx
                    break
            if match_idx != -1:
                del stack[match_idx:]
            # Ignore unmatched closing tag silently
            continue

        node = _Node(tag=tok, children=[])
        stack[-1].children.append(node)
        stack.append(node)

    return root


@dataclass(frozen=True, slots=True)
class _StyleState:
    color: RGB | None = None
    color_mode: str = "none"  # "none" | "solid" | "gradient" | "rainbow"
    shadow_color: RGBA | None = None
    bold: bool | None = None
    italic: bool | None = None
    underlined: bool | None = None
    strikethrough: bool | None = None
    obfuscated: bool | None = None


def _resolve_gradient_spec(args: list[str]) -> tuple[list[RGB], float]:
    stops: list[RGB] = []
    phase = 0.0
    if not args:
        return [(255, 255, 255), (0, 0, 0)], 0.0
    for idx, a in enumerate(args):
        rgb = parse_rgb(a)
        if rgb is not None:
            stops.append(rgb)
        elif idx == len(args) - 1:
            ph = parse_float(a)
            if ph is not None:
                phase = max(-1.0, min(1.0, ph))
    if not stops:
        stops = [(255, 255, 255), (0, 0, 0)]
    elif len(stops) == 1:
        stops = [stops[0], (0, 0, 0)]
    return stops, phase


def _resolve_rainbow_spec(args: list[str]) -> tuple[bool, float]:
    reverse = False
    phase = 0.0
    if args:
        raw = args[0].strip()
        if raw.startswith("!"):
            reverse = True
            raw = raw[1:].strip()
        if raw:
            ph = parse_float(raw)
            if ph is not None:
                # Integer phases in Kyori (e.g. <rainbow:2>) divide by 10, floats in [0,1] shift directly
                if "." not in raw and abs(ph) > 1.0:
                    phase = (ph / 10.0) % 1.0
                else:
                    phase = ph % 1.0
    return reverse, phase


def _resolve_pride_spec(args: list[str]) -> tuple[list[RGB], float]:
    flag = "pride"
    phase = 0.0
    if args:
        cand = args[0].strip().lower()
        if cand in PRIDE_FLAGS:
            flag = cand
            if len(args) >= 2:
                ph = parse_float(args[1])
                if ph is not None:
                    phase = max(-1.0, min(1.0, ph))
        else:
            ph = parse_float(cand)
            if ph is not None:
                phase = max(-1.0, min(1.0, ph))
    return PRIDE_FLAGS[flag], phase


def _resolve_transition_color(args: list[str]) -> RGB | None:
    stops: list[RGB] = []
    phase = 0.0
    for idx, a in enumerate(args):
        rgb = parse_rgb(a)
        if rgb is not None:
            stops.append(rgb)
        elif idx == len(args) - 1:
            ph = parse_float(a)
            if ph is not None:
                phase = ph
    if not stops:
        return None
    if len(stops) == 1:
        return stops[0]
    # Kyori <transition> takes phase in [-1.0, 1.0] or [0.0, 1.0]
    t = (phase + 1.0) * 0.5 if phase < 0.0 else max(0.0, min(1.0, phase))
    return interpolate_rgb(stops, t)


def _count_visible_chars(node: _Node | str) -> int:
    if isinstance(node, str):
        return len(node)
    return sum(_count_visible_chars(ch) for ch in node.children)


def _apply_tag_state(tag: _ParsedTag, state: _StyleState) -> _StyleState:
    if tag.kind == "color":
        rgb = parse_rgb(tag.name) if not tag.args else parse_rgb(tag.args[0])
        if rgb is not None:
            return replace(state, color=rgb, color_mode="solid")
    elif tag.kind == "transition":
        rgb = _resolve_transition_color(tag.args)
        if rgb is not None:
            return replace(state, color=rgb, color_mode="solid")
    elif tag.kind in DECORATION_ALIASES.values():
        val = False if tag.negated else True
        if tag.args:
            val = tag.args[0].strip().lower() == "true"
        return replace(state, **{tag.kind: val})
    elif tag.kind == "shadow":
        if tag.negated or (tag.args and tag.args[0].strip().lower() in ("false", "none")):
            return replace(state, shadow_color=(0, 0, 0, 0))
        if tag.args:
            rgba = parse_rgba(tag.args[0])
            if rgba is not None:
                return replace(state, shadow_color=rgba)
    return state


def _gradient_color_at(stops: list[RGB], phase: float, idx: int, total: int) -> RGB:
    if total <= 1:
        base_t = 0.0
    else:
        base_t = idx / (total - 1)
    # Apply phase matching Kyori MiniMessage gradient traversal
    if phase != 0.0:
        # Mirror-ping-pong in [0, 1] when phase shifts across bounds
        raw = base_t + (phase * 0.5 if phase < 0 else phase)
        t = raw % 2.0
        if t > 1.0:
            t = 2.0 - t
    else:
        t = base_t
    return interpolate_rgb(stops, t)


def _rainbow_color_at(reverse: bool, phase: float, idx: int, total: int) -> RGB:
    if total <= 1:
        t = phase % 1.0
    else:
        t = (idx / total + phase) % 1.0
    return hsv_rainbow(t, reverse=reverse)


@dataclass
class _DynamicColorFrame:
    kind: str  # "gradient" | "rainbow"
    stops: list[RGB]
    phase: float
    reverse: bool
    total: int
    cursor: int = 0


def parse_minimessage(text: str) -> list[StyledChar]:
    """Parse full Kyori MiniMessage text into resolved per-character StyledChar items."""
    tokens = _tokenize_minimessage(text)
    root = _build_ast(tokens)
    out: list[StyledChar] = []

    def walk(node: _Node, state: _StyleState, frames: list[_DynamicColorFrame]) -> None:
        tag = node.tag
        next_state = state
        pushed_frame = False

        if tag is not None:
            if tag.kind in ("gradient", "pride"):
                stops, phase = (
                    _resolve_pride_spec(tag.args)
                    if tag.kind == "pride"
                    else _resolve_gradient_spec(tag.args)
                )
                total = max(1, _count_visible_chars(node))
                frames.append(
                    _DynamicColorFrame(
                        kind="gradient",
                        stops=stops,
                        phase=phase,
                        reverse=False,
                        total=total,
                    )
                )
                pushed_frame = True
                next_state = replace(next_state, color=None, color_mode="gradient")
            elif tag.kind == "rainbow":
                reverse, phase = _resolve_rainbow_spec(tag.args)
                total = max(1, _count_visible_chars(node))
                frames.append(
                    _DynamicColorFrame(
                        kind="rainbow",
                        stops=[],
                        phase=phase,
                        reverse=reverse,
                        total=total,
                    )
                )
                pushed_frame = True
                next_state = replace(next_state, color=None, color_mode="rainbow")
            else:
                next_state = _apply_tag_state(tag, next_state)

        for child in node.children:
            if isinstance(child, _Node):
                walk(child, next_state, frames)
                continue

            for ch in child:
                resolved_color = next_state.color
                if resolved_color is None and frames and next_state.color_mode in ("gradient", "rainbow"):
                    top = frames[-1]
                    if top.kind == "gradient":
                        resolved_color = _gradient_color_at(top.stops, top.phase, top.cursor, top.total)
                    else:
                        resolved_color = _rainbow_color_at(top.reverse, top.phase, top.cursor, top.total)

                # Advance ALL enclosing gradient/rainbow cursors for every visible char
                for fr in frames:
                    fr.cursor += 1

                out.append(
                    StyledChar(
                        char=ch,
                        color=resolved_color,
                        shadow_color=next_state.shadow_color,
                        bold=bool(next_state.bold),
                        italic=bool(next_state.italic),
                        underlined=bool(next_state.underlined),
                        strikethrough=bool(next_state.strikethrough),
                        obfuscated=bool(next_state.obfuscated),
                    )
                )

        if pushed_frame:
            frames.pop()

    walk(root, _StyleState(), [])
    return out


def _is_visual_char(sc: StyledChar) -> bool:
    return sc.color is not None or sc.obfuscated


def segment_chars(chars: list[StyledChar], mode: RenderMode = "hybrid") -> list[Segment]:
    """Group StyledChars into PlainSegment, VisualSegment, and NewlineSegment runs."""
    segments: list[Segment] = []
    buf: list[StyledChar] = []
    buf_kind: str | None = None  # "plain" | "visual"

    def flush() -> None:
        nonlocal buf_kind
        if not buf:
            return
        if buf_kind == "visual":
            segments.append(VisualSegment(chars=list(buf)))
        else:
            segments.append(PlainSegment(chars=list(buf)))
        buf.clear()
        buf_kind = None

    for sc in chars:
        if sc.char == "\n":
            flush()
            segments.append(NewlineSegment())
            continue

        if mode == "full":
            kind = "visual"
        elif mode == "plain":
            kind = "plain"
        else:
            kind = "visual" if _is_visual_char(sc) else "plain"

        if buf_kind is not None and kind != buf_kind:
            flush()
        buf_kind = kind
        buf.append(sc)

    flush()
    return segments


def plain_text_from_chars(chars: list[StyledChar]) -> str:
    """Return tag-free plain text."""
    return "".join(sc.char for sc in chars)


def plain_html_from_chars(chars: list[StyledChar]) -> str:
    """Render StyledChars to clean Telegram HTML using native <b>/<i>/<u>/<s> tags."""
    out: list[str] = []
    # Fixed tag nesting order avoids overlapping malformed HTML
    tag_order = (
        ("bold", "b"),
        ("italic", "i"),
        ("underlined", "u"),
        ("strikethrough", "s"),
    )
    active = {"bold": False, "italic": False, "underlined": False, "strikethrough": False}

    def sync_tags(target: dict[str, bool]) -> None:
        # Find earliest differing level to close cleanly in reverse and reopen
        first_diff = None
        for idx, (attr, _) in enumerate(tag_order):
            if active[attr] != target[attr]:
                first_diff = idx
                break
        if first_diff is None:
            return
        for idx in range(len(tag_order) - 1, first_diff - 1, -1):
            attr, tg = tag_order[idx]
            if active[attr]:
                out.append(f"</{tg}>")
                active[attr] = False
        for idx in range(first_diff, len(tag_order)):
            attr, tg = tag_order[idx]
            if target[attr]:
                out.append(f"<{tg}>")
                active[attr] = True

    for sc in chars:
        if sc.char == "\n":
            sync_tags({"bold": False, "italic": False, "underlined": False, "strikethrough": False})
            out.append("\n")
            continue
        target = {
            "bold": sc.bold,
            "italic": sc.italic,
            "underlined": sc.underlined,
            "strikethrough": sc.strikethrough,
        }
        sync_tags(target)
        out.append(html.escape(sc.char, quote=False))

    sync_tags({"bold": False, "italic": False, "underlined": False, "strikethrough": False})
    return "".join(out)
