"""修仙状态渲染：把状态文字画在背景图中间留白区域.

内容超出留白区时，向下延长画布（用背景雾白色渐变填充），保持字号不变。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# 中间留白区域（相对比例）
_SAFE_X0 = 0.18
_SAFE_X1 = 0.82
_SAFE_Y0 = 0.15
_SAFE_Y1 = 0.88

# 底部留白占原图高度比例
_BOTTOM_MARGIN = 0.05

# 文字色：深紫色，与浅色背景对比明显
C_TITLE = (60, 40, 120)
C_BODY = (70, 60, 140)
C_ACCENT = (140, 60, 180)

# 延长区填充色（从背景图中间留白采样出的雾白）
EXTEND_COLOR_TOP = (233, 237, 250)
EXTEND_COLOR_BOTTOM = (245, 246, 253)


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """加载中文字体."""
    if bold:
        path = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
    else:
        path = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
    return ImageFont.truetype(path, size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    """按像素宽度换行."""
    lines: list[str] = []
    for raw_line in text.split("\n"):
        if not raw_line:
            lines.append("")
            continue
        cur = ""
        for ch in raw_line:
            test = cur + ch
            if draw.textlength(test, font=font) > max_w and cur:
                lines.append(cur)
                cur = ch
            else:
                cur = test
        if cur:
            lines.append(cur)
    return lines


def _strip_emoji(text: str) -> str:
    """去掉 emoji 字符，CJK 字体不包含这些字符会渲染成方块."""
    import re
    emoji_pattern = re.compile(
        "["
        "\U0001F300-\U0001FAFF"
        "\U00002600-\U000027BF"
        "\U0001F1E6-\U0001F1FF"
        "\u2b00-\u2bff"
        "\U0001f900-\U0001f9ff"
        "\uFE0F\u200D"
        "]+",
        flags=re.UNICODE,
    )
    return emoji_pattern.sub("", text).strip()


def _load_template() -> Image.Image | None:
    template_path = Path(__file__).resolve().parent.parent / "assets" / "background.jpg"
    if not template_path.exists():
        return None
    try:
        return Image.open(template_path).convert("RGB")
    except Exception:
        return None


# 字号固定，不再缩放
F_TITLE = 48
F_BODY = 26
F_BODY_BOLD = 28
F_ACCENT = 30
F_SECTION = 24


def _layout(template: Image.Image, title: str, body_lines: list[str],
            accent_lines: list[str]) -> tuple[list[tuple], int]:
    """预排一遍，返回 [(kind, text, font, color, x, y)], 以及内容底部 y.

    kind: "title" / "line" / "rule"
    """
    W, H = template.size
    x0 = int(W * _SAFE_X0)
    x1 = int(W * _SAFE_X1)
    tw = x1 - x0
    y = int(H * _SAFE_Y0)

    f_title = _load_font(F_TITLE, bold=True)
    f_body = _load_font(F_BODY)
    f_body_bold = _load_font(F_BODY_BOLD, bold=True)
    f_accent = _load_font(F_ACCENT, bold=True)
    f_section = _load_font(F_SECTION, bold=True)

    # 用一个临时 draw 只为了测宽
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    items: list[tuple] = []

    # 标题
    items.append(("title", _strip_emoji(title), f_title, C_TITLE, x0, y))
    y += int(f_title.size * 1.4) + 8
    items.append(("rule", "", None, None, x0, y))
    y += 18

    for line in body_lines:
        line = _strip_emoji(line)
        if not line:
            continue
        is_section = line.startswith("【") and line.endswith("】")
        if line in accent_lines:
            font_to_use, color = f_accent, C_ACCENT
        elif is_section:
            font_to_use, color = f_section, C_TITLE
        else:
            font_to_use = f_body_bold if line.endswith(("：", "！")) else f_body
            color = C_BODY

        for wl in _wrap(probe, line, font_to_use, tw):
            items.append(("line", wl, font_to_use, color, x0, y))
            y += int(font_to_use.size * 1.35)
        y += 6

    return items, y


def _extend_canvas(template: Image.Image, content_bottom: int, bottom_margin: int) -> tuple[Image.Image, int]:
    """短内容保留原图完整背景，长内容裁掉底部装饰并雾白延伸。"""
    W, H = template.size
    need_h = content_bottom + bottom_margin

    # 短内容：原图原样保留
    if need_h <= H:
        return template.copy(), H

    # 长内容：裁掉原图底部 25% 装饰区（栏杆/鼎/瀑布），下方接雾白渐变
    keep_h = int(H * 0.75)
    cropped = template.crop((0, 0, W, keep_h))
    extra = max(80, need_h - keep_h)

    new_h = keep_h + extra
    canvas = Image.new("RGB", (W, new_h), EXTEND_COLOR_BOTTOM)

    sample = cropped.crop((0, keep_h - 1, W, keep_h)).resize((W, 1)).getpixel((W // 2, 0))
    for i in range(extra):
        t = i / max(1, extra - 1)
        rr = int(sample[0] * (1 - t) + EXTEND_COLOR_BOTTOM[0] * t)
        gg = int(sample[1] * (1 - t) + EXTEND_COLOR_BOTTOM[1] * t)
        bb = int(sample[2] * (1 - t) + EXTEND_COLOR_BOTTOM[2] * t)
        ImageDraw.Draw(canvas).line([(0, keep_h + i), (W, keep_h + i)], fill=(rr, gg, bb))

    canvas.paste(cropped, (0, 0))
    return canvas, new_h


def render_text_card(title: str, body_lines: list[str], accent_lines: list[str] = None) -> str:
    """把标题+正文渲染到背景图中间留白区；内容超长时向下延长画布，字号不变."""
    import tempfile

    template = _load_template()
    if template is None:
        return ""

    accent_lines = accent_lines or []
    items, content_bottom = _layout(template, title, body_lines, accent_lines)

    W, H = template.size
    bottom_margin = int(H * _BOTTOM_MARGIN)
    canvas, new_h = _extend_canvas(template, content_bottom, bottom_margin)

    draw = ImageDraw.Draw(canvas)
    x0 = int(W * _SAFE_X0)
    x1 = int(W * _SAFE_X1)

    for kind, text, font, color, x, y in items:
        if kind == "rule":
            draw.line((x0, y, x1, y), fill=(150, 130, 200), width=2)
        elif kind in ("title", "line"):
            draw.text((x, y), text, font=font, fill=color)

    out = Path(tempfile.mktemp(suffix=".jpg"))
    canvas.save(out, quality=88)
    return str(out)