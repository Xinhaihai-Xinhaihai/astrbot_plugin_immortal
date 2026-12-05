"""修仙状态渲染：把状态文字画在背景图的中间留白区域."""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# 中间留白区域（相对比例）
_SAFE_X0 = 0.18
_SAFE_X1 = 0.82
_SAFE_Y0 = 0.15
_SAFE_Y1 = 0.88

# 文字色：深紫色，与浅色背景对比明显
C_TITLE = (60, 40, 120)
C_BODY = (70, 60, 140)
C_ACCENT = (140, 60, 180)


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
        "\U0001F300-\U0001FAFF"  # 大部分 emoji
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


def render_text_card(title: str, body_lines: list[str], accent_lines: list[str] = None) -> str:
    """把标题+正文渲染到背景图中间留白区，返回本地图片路径.

    行数较多时自动缩放字号，避免超出留白区域。
    """
    import tempfile

    template = _load_template()
    if template is None:
        return ""

    accent_lines = accent_lines or []

    # 尝试多个字号缩放系数，找到能画完的
    for scale in [1.0, 0.9, 0.8, 0.7, 0.6, 0.5]:
        out = _render_with_scale(template, title, body_lines, accent_lines, scale)
        if out:
            return out
    return ""


def _render_with_scale(template: Image.Image, title: str, body_lines: list[str],
                       accent_lines: list[str], scale: float) -> str | None:
    """按 scale 缩放字号绘制，绘制内容超出留白区返回 None."""
    import tempfile

    canvas = template.copy()
    draw = ImageDraw.Draw(canvas)
    W, H = canvas.size

    x0 = int(W * _SAFE_X0)
    x1 = int(W * _SAFE_X1)
    y0 = int(H * _SAFE_Y0)
    y1 = int(H * _SAFE_Y1)
    tw = x1 - x0

    f_title = _load_font(int(48 * scale), bold=True)
    f_body = _load_font(int(26 * scale))
    f_body_bold = _load_font(int(28 * scale), bold=True)
    f_accent = _load_font(int(30 * scale), bold=True)
    f_section = _load_font(int(24 * scale), bold=True)

    y = y0

    draw.text((x0, y), _strip_emoji(title), font=f_title, fill=C_TITLE)
    y += int(f_title.size * 1.4) + 8
    draw.line((x0, y, x1, y), fill=(150, 130, 200), width=2)
    y += 18

    for line in body_lines:
        line = _strip_emoji(line)
        if not line:
            continue
        is_section = line.startswith("【") and line.endswith("】")

        if line in accent_lines:
            font_to_use = f_accent
            color = C_ACCENT
        elif is_section:
            font_to_use = f_section
            color = C_TITLE
        else:
            font_to_use = f_body_bold if line.endswith(("：", "！")) else f_body
            color = C_BODY

        wrapped = _wrap(draw, line, font_to_use, tw)
        for wl in wrapped:
            if y + font_to_use.size > y1:
                return None
            draw.text((x0, y), wl, font=font_to_use, fill=color)
            y += int(font_to_use.size * 1.35)
        y += 6

    out = Path(tempfile.mktemp(suffix=".jpg"))
    canvas.save(out, quality=88)
    return str(out)