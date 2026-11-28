"""Bridge to the existing meme-kb service (GET /api/memes).

Pulls genre-matched & scene-matched memes in real time with book-level cooldown
so webnovel chapters stay fresh, funny, and contextually grounded.
"""

import logging
import random
from typing import Any, Dict, List, Optional, Set
import httpx

from app.config import GENRE_TO_MEME_GENRE, settings
from app.db import get_all_app_settings, get_book_recent_used_memes

logger = logging.getLogger(__name__)

# Minimal built-in fallback memes if meme-kb is temporarily unreachable
FALLBACK_MEMES: List[Dict[str, Any]] = [
    {"term": "草台班子", "meaning": "表面看着高大上，其实内部全靠硬撑糊弄", "example_dialogue": "合着这偌大宗门也是个草台班子？", "source_type": "classic"},
    {"term": "精神状态遥遥领先", "meaning": "面对离谱事件反而笑出声、彻底放飞自我", "example_dialogue": "打完这顿，我的精神状态已经遥遥领先了。", "source_type": "classic"},
    {"term": "尊嘟假嘟", "meaning": "真的假的，略带沙雕质疑语气", "example_dialogue": "你管这叫炼气期？尊嘟假嘟？", "source_type": "classic"},
    {"term": "主打一个已读乱回", "meaning": "完全不按常理接茬，气死对面", "example_dialogue": "反派放完狠话，他主打一个已读乱回。", "source_type": "classic"},
    {"term": "汗流浃背了吧老弟", "meaning": "当面拆穿对手装逼或破防瞬间", "example_dialogue": "刚才不是很狂吗？汗流浃背了吧老弟。", "source_type": "classic"},
    {"term": "班味太重", "meaning": "满身打工人疲惫感与职场条件反射", "example_dialogue": "穿越到修仙界怎么还这么班味重！", "source_type": "classic"},
    {"term": "这很难评", "meaning": "离谱到无力吐槽的优雅委婉说法", "example_dialogue": "长老这波操作，说实话这很难评。", "source_type": "classic"},
    {"term": "你礼貌吗", "meaning": "面对离谱要求或神补刀的反问", "example_dialogue": "刚入门就让我单挑元婴老祖，你礼貌吗？", "source_type": "classic"},
]


def get_runtime_meme_kb_config(db_path: Optional[str] = None) -> Dict[str, str]:
    saved = get_all_app_settings(db_path=db_path)
    return {
        "url": (saved.get("meme_kb_url") or settings.MEME_KB_URL or "").strip().rstrip("/"),
        "api_key": (saved.get("meme_kb_api_key") or settings.MEME_KB_API_KEY or "").strip(),
    }


def _headers(api_key: str) -> Dict[str, str]:
    h = {"Accept": "application/json", "User-Agent": "FanqieNovelStudio/1.0"}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    return h


def test_meme_kb_connection(db_path: Optional[str] = None) -> Dict[str, Any]:
    cfg = get_runtime_meme_kb_config(db_path=db_path)
    if not cfg["url"]:
        return {"ok": False, "message": "未配置 meme-kb 地址"}
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            r = client.get(f"{cfg['url']}/api/memes?limit=3", headers=_headers(cfg["api_key"]))
            if r.status_code == 401:
                return {"ok": False, "message": "连接成功但鉴权失败（401），请填入 meme-kb 的 API_KEY 或管理密码"}
            r.raise_for_status()
            data = r.json()
            total = int(data.get("total", 0))
            return {"ok": True, "total": total, "message": f"已连上 meme-kb 热梗中台！当前可调用 {total} 条热梗。"}
    except Exception as e:
        return {"ok": False, "message": f"连接 meme-kb 失败：{e}"}


def fetch_memes_for_chapter(
    book_id: int,
    genre: str,
    scene_tags: Optional[List[str]] = None,
    query: str = "",
    cooldown_chapters: int = 15,
    current_chapter_no: int = 0,
    limit: int = 14,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch fresh, genre+scene matched memes from meme-kb while excluding recently used memes in this book."""
    cfg = get_runtime_meme_kb_config(db_path=db_path)
    cooled: Set[str] = get_book_recent_used_memes(
        book_id=book_id,
        last_n_chapters=cooldown_chapters,
        exclude_chapter_no=current_chapter_no,
        db_path=db_path,
    )
    meme_genre = GENRE_TO_MEME_GENRE.get(genre, "全题材通用")
    scenes = [s for s in (scene_tags or []) if s][:2]

    candidates: List[Dict[str, Any]] = []
    source = "fallback"

    if cfg["url"]:
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                hdrs = _headers(cfg["api_key"])
                # 1. Pull scene-matched + genre-matched memes
                if scenes:
                    for sc in scenes:
                        r = client.get(
                            f"{cfg['url']}/api/memes",
                            params={"genre": meme_genre, "scene": sc, "limit": 16},
                            headers=hdrs,
                        )
                        if r.status_code == 200:
                            candidates.extend(r.json().get("items") or [])
                            source = "meme-kb"
                # 2. Optional keyword search from chapter outline
                if query.strip():
                    r = client.get(
                        f"{cfg['url']}/api/memes",
                        params={"q": query.strip()[:24], "limit": 10},
                        headers=hdrs,
                    )
                    if r.status_code == 200:
                        candidates.extend(r.json().get("items") or [])
                        source = "meme-kb"
                # 3. Fresh trending memes + general genre memes
                for params in (
                    {"source_type": "trending", "limit": 12},
                    {"genre": meme_genre, "limit": 24},
                ):
                    r = client.get(f"{cfg['url']}/api/memes", params=params, headers=hdrs)
                    if r.status_code == 200:
                        candidates.extend(r.json().get("items") or [])
                        source = "meme-kb"
        except Exception as e:
            logger.warning("meme-kb fetch failed, using fallback memes: %s", e)

    if not candidates:
        candidates = list(FALLBACK_MEMES)
        source = "fallback"

    # Deduplicate & filter cooled memes, adding mild randomization for classic pool diversity
    seen: Set[str] = set()
    fresh: List[Dict[str, Any]] = []
    for m in candidates:
        term = str(m.get("term") or "").strip()
        if not term or term in seen or term in cooled:
            continue
        seen.add(term)
        fresh.append(
            {
                "term": term,
                "meaning": str(m.get("meaning") or "").strip()[:160],
                "example_dialogue": str(m.get("example_dialogue") or "").strip()[:160],
                "source_type": str(m.get("source_type") or "classic"),
                "scene_tags": m.get("scene_tags") or [],
            }
        )

    # Keep top trending first, shuffle the rest slightly so chapters don't always get the same top 10
    trending_part = [m for m in fresh if m["source_type"] == "trending"][:5]
    classic_part = [m for m in fresh if m["source_type"] != "trending"]
    if len(classic_part) > limit:
        random.shuffle(classic_part)
    picked = (trending_part + classic_part)[:limit]

    # Graceful fallback if every single meme happened to be cooled
    if not picked and candidates:
        picked = [
            {
                "term": str(m.get("term") or ""),
                "meaning": str(m.get("meaning") or "")[:160],
                "example_dialogue": str(m.get("example_dialogue") or "")[:160],
                "source_type": str(m.get("source_type") or "classic"),
                "scene_tags": m.get("scene_tags") or [],
            }
            for m in candidates[:limit]
            if m.get("term")
        ]

    return {
        "source": source,
        "cooled_count": len(cooled),
        "items": picked,
    }
