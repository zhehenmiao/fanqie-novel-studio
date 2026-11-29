"""Fanqie Novel 3:4 (600x800) vertical book cover generator (zero-cost Pillow + optional AI image API)."""

import base64
import io
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.config import DATA_DIR
from app.db import get_all_app_settings

logger = logging.getLogger(__name__)

COVER_DIR = DATA_DIR / "covers"
COVER_DIR.mkdir(parents=True, exist_ok=True)

BOLD_FONTS: List[Tuple[str, int]] = [
    (r"C:\Windows\Fonts\msyhbd.ttc", 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 2),
    ("/System/Library/Fonts/PingFang.ttc", 0),
    (r"C:\Windows\Fonts\simhei.ttf", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
]

REG_FONTS: List[Tuple[str, int]] = [
    (r"C:\Windows\Fonts\msyh.ttc", 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 2),
    ("/System/Library/Fonts/PingFang.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
]

EMOJI_RE = re.compile(r"[\U00010000-\U0010FFFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")

PALETTES: Dict[str, Dict[str, Tuple[int, int, int]]] = {
    "xuanhuan_gold": {
        "top": (15, 17, 25),
        "bot": (34, 24, 18),
        "accent": (236, 188, 72),
        "accent2": (184, 52, 42),
        "title": (252, 224, 138),
        "text": (228, 222, 208),
        "muted": (164, 152, 128),
        "frame": (196, 148, 52),
    },
    "urban_neon": {
        "top": (12, 24, 48),
        "bot": (18, 46, 84),
        "accent": (46, 188, 255),
        "accent2": (255, 212, 59),
        "title": (255, 255, 255),
        "text": (214, 236, 255),
        "muted": (140, 178, 218),
        "frame": (74, 178, 248),
    },
    "crimson_suspense": {
        "top": (24, 10, 14),
        "bot": (54, 14, 22),
        "accent": (232, 66, 78),
        "accent2": (255, 208, 54),
        "title": (255, 244, 244),
        "text": (238, 210, 212),
        "muted": (188, 138, 142),
        "frame": (196, 48, 60),
    },
    "pastel_sweet": {
        "top": (255, 242, 246),
        "bot": (255, 249, 238),
        "accent": (228, 78, 120),
        "accent2": (255, 196, 72),
        "title": (62, 34, 48),
        "text": (102, 68, 82),
        "muted": (156, 118, 132),
        "frame": (244, 168, 190),
    },
}


def _clean(s: str) -> str:
    return EMOJI_RE.sub("", str(s or "")).strip()


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path, idx in (BOLD_FONTS if bold else REG_FONTS):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size, index=idx) if path.endswith(".ttc") else ImageFont.truetype(path, size=size)
            except Exception:
                try:
                    return ImageFont.truetype(path, size=size)
                except Exception:
                    continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int, max_lines: int = 3) -> List[str]:
    text = _clean(text)
    if not text:
        return []
    lines: List[str] = []
    cur = ""
    for ch in text:
        cand = cur + ch
        bb = draw.textbbox((0, 0), cand, font=font)
        if bb[2] - bb[0] <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def _grad(img: Image.Image, c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> None:
    w, h = img.size
    d = ImageDraw.Draw(img)
    for y in range(h):
        r = y / max(1, h - 1)
        col = tuple(int(c1[i] + (c2[i] - c1[i]) * r) for i in range(3))
        d.line([(0, y), (w, y)], fill=col)


def render_book_cover(book: Dict[str, Any], style_id: Optional[str] = None, author_name: str = "阿喵冲浪日记") -> str:
    """Render an official Fanqie 600x800 (3:4) book cover PNG and return its /api/covers/... URL."""
    W, H = 600, 800
    st = style_id or book.get("cover_style") or "urban_neon"
    pal = PALETTES.get(st) or PALETTES["urban_neon"]

    img = Image.new("RGB", (W, H), pal["top"])
    _grad(img, pal["top"], pal["bot"])
    draw = ImageDraw.Draw(img)

    # Sleek corner lighting accent strictly above title zone (y<=145) for 100% title contrast
    draw.polygon([(430, 0), (600, 0), (600, 145)], fill=pal["accent"])
    draw.rectangle([24, 24, W - 24, H - 24], outline=pal["frame"], width=3)
    draw.rectangle([34, 34, W - 34, H - 34], outline=pal["frame"], width=1)

    # Top genre badge
    genre_txt = _clean(book.get("genre") or "番茄热推")
    f_badge = _load_font(22, bold=True)
    gb = draw.textbbox((0, 0), genre_txt, font=f_badge)
    gw = (gb[2] - gb[0]) + 36
    draw.rounded_rectangle([54, 66, 54 + gw, 108], radius=20, fill=pal["accent2"])
    badge_fg = (24, 24, 30) if st in ("urban_neon", "crimson_suspense", "pastel_sweet") else (255, 255, 255)
    draw.text((72, 74), genre_txt, font=f_badge, fill=badge_fg)

    # Bold book title (centered/editorial left aligned)
    title_txt = _clean(book.get("title") or "未命名新作")
    f_size = 64 if len(title_txt) <= 8 else (54 if len(title_txt) <= 13 else 46)
    f_title = _load_font(f_size, bold=True)
    t_lines = _wrap(draw, title_txt, f_title, W - 110, max_lines=3)
    y = 180
    for line in t_lines:
        draw.text((54, y), line, font=f_title, fill=pal["title"])
        y += int(f_size * 1.38)

    # Decorative accent divider
    draw.rounded_rectangle([54, y + 18, 180, y + 26], radius=4, fill=pal["accent"])
    y += 58

    # Short hook blurb excerpt
    blurb = _clean(book.get("blurb") or book.get("premise") or "")
    if blurb:
        f_sub = _load_font(22, bold=False)
        for bl in _wrap(draw, blurb[:90], f_sub, W - 110, max_lines=4):
            draw.text((54, y), bl, font=f_sub, fill=pal["text"])
            y += 34

    # Tags row
    tags = [_clean(t) for t in (book.get("tags") or []) if _clean(t)][:3]
    if tags:
        f_tag = _load_font(19, bold=True)
        tx = 54
        ty = H - 146
        for t in tags:
            label = f"# {t}"
            tb = draw.textbbox((0, 0), label, font=f_tag)
            tw = (tb[2] - tb[0]) + 24
            if tx + tw > W - 54:
                break
            draw.rounded_rectangle([tx, ty, tx + tw, ty + 34], radius=17, outline=pal["frame"], width=2)
            draw.text((tx + 12, ty + 5), label, font=f_tag, fill=pal["text"])
            tx += tw + 10

    # Author footer
    f_auth = _load_font(22, bold=True)
    draw.text((54, H - 84), f"著 · {_clean(author_name)}", font=f_auth, fill=pal["muted"])

    fname = f"book_{int(book['id'])}_cover.png"
    out_path = COVER_DIR / fname
    img.save(out_path, format="PNG", optimize=True)
    return f"/api/covers/{fname}"


def generate_ai_cover(book: Dict[str, Any], prompt: str) -> Optional[str]:
    """Optional AI book cover generation via OpenAI-compatible /images/generations."""
    saved = get_all_app_settings()
    api_key = (saved.get("image_api_key") or os.getenv("IMAGE_API_KEY", "")).strip()
    if not api_key or not prompt.strip():
        return None
    base_url = (saved.get("image_base_url") or os.getenv("IMAGE_BASE_URL", "https://api.siliconflow.cn/v1")).strip().rstrip("/")
    model = (saved.get("image_model") or os.getenv("IMAGE_MODEL", "Kwai-Kolors/Kolors")).strip()
    try:
        with httpx.Client(timeout=45.0, follow_redirects=True) as client:
            r = client.post(
                f"{base_url}/images/generations",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "prompt": f"Chinese webnovel vertical book cover illustration, high contrast cinematic lighting, no text, {prompt}",
                    "image_size": "768x1024",
                    "size": "768x1024",
                    "n": 1,
                },
            )
            r.raise_for_status()
            item = (r.json().get("data") or r.json().get("images") or [None])[0]
            if not item:
                return None
            fname = f"book_{int(book['id'])}_ai_cover.png"
            out_path = COVER_DIR / fname
            if item.get("b64_json"):
                out_path.write_bytes(base64.b64decode(item["b64_json"]))
                return f"/api/covers/{fname}"
            if item.get("url"):
                ir = client.get(item["url"])
                ir.raise_for_status()
                out_path.write_bytes(ir.content)
                return f"/api/covers/{fname}"
    except Exception as e:
        logger.warning("AI cover generation failed: %s", e)
    return None


def save_uploaded_book_cover(
    book_id: int,
    image_data: str,
    auto_fit: bool = True,
    max_bytes: int = 10 * 1024 * 1024,
) -> Tuple[str, Tuple[int, int]]:
    """Decode a base64 / data-URL custom cover image, optionally smart-crop to Fanqie 600x800 (3:4), and save as PNG."""
    raw_str = str(image_data or "").strip()
    if "," in raw_str and raw_str.lower().startswith("data:"):
        raw_str = raw_str.split(",", 1)[1]
    raw_str = re.sub(r"\s+", "", raw_str)
    try:
        raw_bytes = base64.b64decode(raw_str)
    except Exception:
        raise ValueError("图片数据编码无效，请选择正常的 PNG / JPG / WEBP 图片文件。")
    if not raw_bytes:
        raise ValueError("上传的图片为空。")
    if len(raw_bytes) > max_bytes:
        raise ValueError("图片体积超过 10MB 上限，请压缩后再上传。")

    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img)
    except Exception:
        raise ValueError("无法识别该图片格式，仅支持 PNG / JPG / WEBP。")

    # Flatten transparency onto dark canvas if RGBA/P
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        bg = Image.new("RGB", img.size, (20, 22, 30))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")

    if auto_fit:
        img = ImageOps.fit(img, (600, 800), method=Image.Resampling.LANCZOS)
    else:
        img.thumbnail((1200, 1600), Image.Resampling.LANCZOS)

    COVER_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"book_{int(book_id)}_custom_cover.png"
    out_path = COVER_DIR / fname
    img.save(out_path, format="PNG", optimize=True)
    return f"/api/covers/{fname}", img.size
