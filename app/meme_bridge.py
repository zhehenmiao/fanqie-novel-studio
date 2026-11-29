"""Bridge to the existing meme-kb service (GET /api/memes).

Pulls genre-matched & scene-matched memes in real time with:
1. Book-level hard cooldown (last N chapters of this book)
2. Matrix-wide cross-book soft cooldown (demotes memes used in OTHER books over the last 4 days)
3. Genre relevance scoring (prevents ACG/niche mismatch & raw long news headlines dominating fiction)
4. Intensity-aware candidate pool floor (medium >= 8, heavy >= 12)
"""

import hashlib
import logging
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple
import httpx

from app.config import GENRE_TO_MEME_GENRE, normalize_scene_tags, settings
from app.db import get_all_app_settings, get_book_recent_used_memes, get_matrix_recent_used_memes

logger = logging.getLogger(__name__)

INTENSITY_MIN_POOL = {"off": 0, "light": 6, "medium": 10, "heavy": 14}

# 25-minute in-memory in-flight soft lease so parallel multi-book next-task pulls don't collide on head memes
_INFLIGHT_LEASE_SEC = 25 * 60
_inflight_lock = threading.Lock()
_inflight_meme_leases: Dict[str, Tuple[int, float]] = {}  # term -> (book_id, expires_at)


def clear_inflight_meme_leases() -> None:
    with _inflight_lock:
        _inflight_meme_leases.clear()


def _get_other_books_inflight_leases(exclude_book_id: int) -> Set[str]:
    now_ts = time.time()
    out: Set[str] = set()
    with _inflight_lock:
        expired = [t for t, (_, exp) in _inflight_meme_leases.items() if exp <= now_ts]
        for t in expired:
            del _inflight_meme_leases[t]
        for term, (bid, _exp) in _inflight_meme_leases.items():
            if bid != exclude_book_id:
                out.add(term)
    return out


def _record_inflight_leases(book_id: int, terms: List[str]) -> None:
    if book_id <= 0 or not terms:
        return
    exp = time.time() + _INFLIGHT_LEASE_SEC
    with _inflight_lock:
        for t in terms:
            tt = str(t or "").strip()
            if tt:
                _inflight_meme_leases[tt] = (int(book_id), exp)

# Rich genre-tagged built-in fallback memes (used if meme-kb is unreachable or pool < intensity floor)
FALLBACK_MEMES: List[Dict[str, Any]] = [
    {"term": "草台班子", "meaning": "表面看着高大上，其实内部全靠硬撑糊弄", "example_dialogue": "合着这偌大宗门也是个草台班子？", "source_type": "classic", "genre_tags": ["全题材通用", "都市职场", "修仙玄幻"]},
    {"term": "精神状态遥遥领先", "meaning": "面对离谱事件反而笑出声、彻底放飞自我", "example_dialogue": "打完这顿，我的精神状态已经遥遥领先了。", "source_type": "classic", "genre_tags": ["全题材通用", "都市职场"]},
    {"term": "尊嘟假嘟", "meaning": "真的假的，略带沙雕质疑语气", "example_dialogue": "你管这叫炼气期？尊嘟假嘟？", "source_type": "classic", "genre_tags": ["全题材通用", "校园二次元"]},
    {"term": "主打一个已读乱回", "meaning": "完全不按常理接茬，气死对面", "example_dialogue": "反派放完狠话，他主打一个已读乱回。", "source_type": "classic", "genre_tags": ["全题材通用", "都市职场"]},
    {"term": "汗流浃背了吧老弟", "meaning": "当面拆穿对手装逼或破防瞬间", "example_dialogue": "刚才不是很狂吗？汗流浃背了吧老弟。", "source_type": "classic", "genre_tags": ["全题材通用", "修仙玄幻", "末世爽剧"]},
    {"term": "班味太重", "meaning": "满身打工人疲惫感与职场条件反射", "example_dialogue": "穿越到修仙界怎么还这么班味重！", "source_type": "classic", "genre_tags": ["都市职场", "修仙玄幻"]},
    {"term": "这很难评", "meaning": "离谱到无力吐槽的优雅委婉说法", "example_dialogue": "长老这波操作，说实话这很难评。", "source_type": "classic", "genre_tags": ["全题材通用"]},
    {"term": "你礼貌吗", "meaning": "面对离谱要求或神补刀的反问", "example_dialogue": "刚入门就让我单挑元婴老祖，你礼貌吗？", "source_type": "classic", "genre_tags": ["全题材通用"]},
    {"term": "画大饼", "meaning": "领导/高层空口许诺画虚无蓝图骗人卖命", "example_dialogue": "这饼画得比宗门护山大阵还圆。", "source_type": "classic", "genre_tags": ["都市职场", "修仙玄幻"]},
    {"term": "反向画饼", "meaning": "下属反过来给老板/长老画更大更虚的饼", "example_dialogue": "只要长老先批十万灵石，明年我带你飞升！", "source_type": "classic", "genre_tags": ["都市职场", "修仙玄幻"]},
    {"term": "格局打开", "meaning": "跳出常规思路或用离谱脑回路碾压全场", "example_dialogue": "拿灵石砸人算什么，拿劳动法砸才叫格局打开。", "source_type": "classic", "genre_tags": ["全题材通用", "都市职场"]},
    {"term": "纯纯大冤种", "meaning": "干最多活背最大锅还一无所获的倒霉蛋", "example_dialogue": "谁爱当这个大冤种谁当去，反正我不伺候。", "source_type": "classic", "genre_tags": ["全题材通用"]},
    {"term": "cpu我呢", "meaning": "指对方试图用洗脑/PUA话术精神控制自己", "example_dialogue": "别拿那套宗门荣誉来CPU我，先结灵石。", "source_type": "classic", "genre_tags": ["都市职场", "全题材通用"]},
    {"term": "包的", "meaning": "绝对稳了、包在我身上的自信口癖", "example_dialogue": "这波打脸稳不稳？那必须是包的。", "source_type": "classic", "genre_tags": ["全题材通用"]},
    {"term": "硬控三秒", "meaning": "一句话或一幕离谱场面让人当场石化愣住", "example_dialogue": "长老被他一句算时薪直接硬控了三秒。", "source_type": "classic", "genre_tags": ["全题材通用", "修仙玄幻", "末世爽剧"]},
    {"term": "红温破防", "meaning": "被精准戳中痛点气到满脸通红失去理智", "example_dialogue": "王执事瞬间红温，手里的戒尺差点捏断。", "source_type": "classic", "genre_tags": ["全题材通用", "修仙玄幻", "都市职场"]},
    {"term": "怎么不算呢", "meaning": "理直气壮把歪理说得合情合理的神转折", "example_dialogue": "把诡异BOSS劝退去考编，怎么不算渡化呢？", "source_type": "classic", "genre_tags": ["全题材通用"], "scene_tags": ["吐槽无语", "阴阳怪气"]},
    {"term": "情绪价值拉满", "meaning": "极其会哄人或反讽对方把自己气笑", "example_dialogue": "反派临死前还在帮我叠buff，情绪价值直接拉满。", "source_type": "classic", "genre_tags": ["都市职场", "古风宫斗", "全题材通用"], "scene_tags": ["阴阳怪气", "恋爱吃瓜"]},
    {"term": "已老实求放过", "meaning": "秒怂认错或装可怜反向拿捏对手", "example_dialogue": "刚才还叫嚣灭门的护法，三招后已老实求放过。", "source_type": "classic", "genre_tags": ["全题材通用", "修仙玄幻"], "scene_tags": ["装逼打脸", "摆烂自嘲"]},
    {"term": "那咋了", "meaning": "理直气壮拒绝内耗、绝不接对方道德绑架", "example_dialogue": "“你把长老丹炉炸了！”“那咋了，他炉子质量不过关。”", "source_type": "classic", "genre_tags": ["全题材通用", "都市职场"], "scene_tags": ["社畜发疯", "摆烂自嘲"]},
    {"term": "偷感很重", "meaning": "鬼鬼祟祟、做贼心虚的搞笑既视感", "example_dialogue": "大反派半夜摸进厨房偷吃灵果，浑身偷感很重。", "source_type": "classic", "genre_tags": ["全题材通用", "都市职场"], "scene_tags": ["吐槽无语", "恋爱吃瓜"]},
    {"term": "水灵灵地", "meaning": "丝滑又莫名其妙地突然发生某件离谱事", "example_dialogue": "护山大阵就这么水灵灵地被他用一张请假条干碎了。", "source_type": "classic", "genre_tags": ["全题材通用", "修仙玄幻"], "scene_tags": ["震惊反转", "吐槽无语"]},
    {"term": "泼天富贵", "meaning": "突如其来的巨额好处或天降横财", "example_dialogue": "这波泼天富贵终于轮到我这个外门杂役接住了！", "source_type": "classic", "genre_tags": ["全题材通用", "都市职场"], "scene_tags": ["装逼打脸", "震惊反转"]},
    {"term": "人生是旷野", "meaning": "反内卷跳出既定轨道的松弛宣言", "example_dialogue": "卷什么卷，修仙是旷野不是轨道，下班！", "source_type": "classic", "genre_tags": ["都市职场", "全题材通用"], "scene_tags": ["摆烂自嘲", "社畜发疯"]},
    {"term": "主打一个陪伴", "meaning": "毫无实际输出全靠在场凑数混功劳", "example_dialogue": "打BOSS时师兄全程在角落喊加油，主打一个陪伴。", "source_type": "classic", "genre_tags": ["全题材通用", "校园二次元"], "scene_tags": ["吐槽无语", "摆烂自嘲"]},
    {"term": "世界是个巨大的草台班子", "meaning": "看穿高层权威背后全是漏洞的清醒吐槽", "example_dialogue": "见了总坛长老会才懂，世界真是个巨大的草台班子。", "source_type": "classic", "genre_tags": ["都市职场", "历史架空", "全题材通用"], "scene_tags": ["大厂黑话", "吐槽无语"]},
    {"term": "规则就是用来卡Bug的", "meaning": "把死亡规则当成系统漏洞反向白嫖的冷静操作", "example_dialogue": "纸条写着午夜不能回头，那我倒着走不就行了？规则就是用来卡Bug的。", "source_type": "classic", "genre_tags": ["规则悬疑", "末世爽剧", "全题材通用"], "scene_tags": ["细思极恐", "震惊反转"]},
    {"term": "屏幕前的我直接起立", "meaning": "弹幕或天幕观众看到神操作时的集体沸腾刷屏", "example_dialogue": "公屏瞬间炸了：‘好家伙，屏幕前的我直接起立鼓掌！’", "source_type": "classic", "genre_tags": ["历史架空", "都市职场", "全题材通用"], "scene_tags": ["弹幕刷屏", "装逼打脸"]},
    {"term": "头皮发麻", "meaning": "忽然意识到某个细节藏着致命真相的瞬间寒意", "example_dialogue": "他低头数了数镜子里的影子——多了一个，瞬间头皮发麻。", "source_type": "classic", "genre_tags": ["规则悬疑", "全题材通用"], "scene_tags": ["细思极恐"]},
    {"term": "降维打击", "meaning": "用跨时代知识或绝对实力轻松碾压旧秩序", "example_dialogue": "拿现代会计复式记账法查古代户部账本，纯属降维打击。", "source_type": "classic", "genre_tags": ["历史架空", "年代市井", "全题材通用"], "scene_tags": ["装逼打脸", "震惊反转"]},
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
            r = client.get(
                f"{cfg['url']}/api/memes?source_type=classic&novel_usable=1&limit=3",
                headers=_headers(cfg["api_key"]),
            )
            if r.status_code == 401:
                return {"ok": False, "message": "连接成功但鉴权失败（401），请填入 meme-kb 的 API_KEY 或管理密码"}
            r.raise_for_status()
            data = r.json()
            total = int(data.get("total", 0))
            return {"ok": True, "total": total, "message": f"已连上 meme-kb 经典底库！当前网文可用经典梗 {total} 条。"}
    except Exception as e:
        return {"ok": False, "message": f"连接 meme-kb 失败：{e}"}


def _deterministic_book_offset(book_id: int, chapter_no: int, term: str) -> float:
    """Deterministic [0.0, 14.0) tie-breaker keyed by (book_id, chapter_no, term) so concurrent books naturally stagger head memes."""
    digest = hashlib.md5(f"{book_id}:{chapter_no}:{term}".encode("utf-8")).digest()
    val = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF
    return val * 14.0


def _score_meme_candidate(
    m: Dict[str, Any],
    meme_genre: str,
    scenes_set: Set[str],
    matrix_soft_cooled: Set[str],
    inflight_leased: Set[str],
    book_id: int,
    chapter_no: int,
) -> float:
    term = str(m.get("term") or "").strip()
    m_genres = set(m.get("genre_tags") or [])
    m_scenes = set(m.get("scene_tags") or [])
    src_type = str(m.get("source_type") or "classic")

    score = 10.0
    # 1. Genre relevance: strongly prefer exact genre or universal; demote mismatched niche genres
    if meme_genre in m_genres:
        score += 32.0
    elif "全题材通用" in m_genres or not m_genres:
        score += 16.0
    else:
        score -= 24.0

    # 2. Scene tag relevance
    if scenes_set and (scenes_set & m_scenes):
        score += 20.0

    # 3. Time-decayed heat & recency preference (newer memes with higher heat_score naturally outrank ancient memes)
    heat_val = int(m.get("heat_score") or 75)
    score += (heat_val - 50) * 0.45
    origin_year = int(m.get("origin_year") or 0)
    if origin_year >= 2024:
        score += 8.0
    elif 2005 <= origin_year <= 2017:
        score -= 10.0

    # 4. Matrix cross-book soft cooldown (demote memes already used in OTHER books over the last 4 days)
    if term in matrix_soft_cooled:
        score -= 36.0

    # 5. In-flight soft lease (demote head memes just dispatched to ANOTHER book within last 25 mins)
    if term in inflight_leased:
        score -= 32.0

    # 6. Deterministic per-(book_id, chapter_no) stagger so same-tier uncooled memes naturally differ across books
    score += _deterministic_book_offset(book_id, chapter_no, term)
    return score


def fetch_memes_for_chapter(
    book_id: int,
    genre: str,
    scene_tags: Optional[List[str]] = None,
    query: str = "",
    cooldown_chapters: int = 15,
    current_chapter_no: int = 0,
    limit: int = 14,
    meme_intensity: str = "medium",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch genre+scene matched memes with book hard-cooldown, matrix soft-cooldown, in-flight lease & deterministic stagger."""
    if meme_intensity == "off":
        return {"source": "off", "cooled_count": 0, "matrix_soft_cooled_count": 0, "inflight_demoted_count": 0, "items": []}

    min_pool = INTENSITY_MIN_POOL.get(meme_intensity, 10)
    eff_limit = max(limit, min_pool)

    cfg = get_runtime_meme_kb_config(db_path=db_path)
    cooled: Set[str] = get_book_recent_used_memes(
        book_id=book_id,
        last_n_chapters=cooldown_chapters,
        exclude_chapter_no=current_chapter_no,
        db_path=db_path,
    )
    matrix_soft_cooled: Set[str] = get_matrix_recent_used_memes(
        exclude_book_id=book_id,
        days=4,
        db_path=db_path,
    )
    meme_genre = GENRE_TO_MEME_GENRE.get(genre, "全题材通用")
    scenes = normalize_scene_tags(scene_tags or [], max_tags=4)
    scenes_set = set(scenes)
    heavy_floor = 12 if meme_intensity == "heavy" else min_pool

    candidates: List[Dict[str, Any]] = []
    source = "fallback"

    if cfg["url"]:
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                hdrs = _headers(cfg["api_key"])
                # 1. Pull scene-matched + genre-matched CLASSIC novel-usable memes across ALL chapter scene_tags
                if scenes:
                    for sc in scenes:
                        r = client.get(
                            f"{cfg['url']}/api/memes",
                            params={"genre": meme_genre, "scene": sc, "source_type": "classic", "novel_usable": 1, "limit": 18},
                            headers=hdrs,
                        )
                        if r.status_code == 200:
                            candidates.extend(r.json().get("items") or [])
                            source = "meme-kb"
                # 2. Optional keyword search from chapter outline (classic only)
                if query.strip():
                    r = client.get(
                        f"{cfg['url']}/api/memes",
                        params={"q": query.strip()[:24], "source_type": "classic", "novel_usable": 1, "limit": 12},
                        headers=hdrs,
                    )
                    if r.status_code == 200:
                        candidates.extend(r.json().get("items") or [])
                        source = "meme-kb"
                # 3. Classic genre pool + classic universal pool (platform-scraped trending memes excluded!)
                for params in (
                    {"genre": meme_genre, "source_type": "classic", "novel_usable": 1, "limit": 28},
                    {"genre": "全题材通用", "source_type": "classic", "novel_usable": 1, "limit": 24},
                ):
                    r = client.get(f"{cfg['url']}/api/memes", params=params, headers=hdrs)
                    if r.status_code == 200:
                        candidates.extend(r.json().get("items") or [])
                        source = "meme-kb"

                # 4. Heavy-intensity (or narrow pool) union backfill: relax genre filter and union ALL chapter scene_tags (classic only)
                uncooled_preview = {
                    str(m.get("term") or "").strip()
                    for m in candidates
                    if str(m.get("source_type") or "classic") == "classic"
                    and str(m.get("term") or "").strip()
                    and str(m.get("term") or "").strip() not in cooled
                }
                if len(uncooled_preview) < max(heavy_floor, min_pool):
                    for sc in scenes:
                        r = client.get(
                            f"{cfg['url']}/api/memes",
                            params={"scene": sc, "source_type": "classic", "novel_usable": 1, "limit": 24},
                            headers=hdrs,
                        )
                        if r.status_code == 200:
                            candidates.extend(r.json().get("items") or [])
                            source = "meme-kb"
                    uncooled_after = {
                        str(m.get("term") or "").strip()
                        for m in candidates
                        if str(m.get("source_type") or "classic") == "classic"
                        and str(m.get("term") or "").strip()
                        and str(m.get("term") or "").strip() not in cooled
                    }
                    if len(uncooled_after) < max(heavy_floor, min_pool):
                        r = client.get(
                            f"{cfg['url']}/api/memes",
                            params={"source_type": "classic", "novel_usable": 1, "limit": 36},
                            headers=hdrs,
                        )
                        if r.status_code == 200:
                            candidates.extend(r.json().get("items") or [])
                            source = "meme-kb"
        except Exception as e:
            logger.warning("meme-kb fetch failed, using fallback memes: %s", e)

    # Deduplicate & filter book-cooled memes (strictly classic library + novel_usable only; exclude all trending!)
    seen: Set[str] = set()
    fresh: List[Dict[str, Any]] = []

    inflight_leased: Set[str] = _get_other_books_inflight_leases(exclude_book_id=book_id)

    def _ingest(pool: List[Dict[str, Any]]) -> None:
        for m in pool:
            if str(m.get("source_type") or "classic") != "classic":
                continue
            if m.get("novel_usable") is False:
                continue
            if str(m.get("usage_type") or "") in ("news_event", "niche_media"):
                continue
            term = str(m.get("term") or "").strip()
            if not term or term in seen or term in cooled:
                continue
            seen.add(term)
            fresh.append(
                {
                    "term": term,
                    "meaning": str(m.get("meaning") or "").strip()[:160],
                    "example_dialogue": str(m.get("example_dialogue") or "").strip()[:160],
                    "source_type": "classic",
                    "heat_score": int(m.get("heat_score") or 75),
                    "origin_year": int(m.get("origin_year") or 0),
                    "genre_tags": list(m.get("genre_tags") or []),
                    "scene_tags": list(m.get("scene_tags") or []),
                    "cross_book_recent": term in matrix_soft_cooled,
                    "inflight_leased": term in inflight_leased,
                }
            )

    _ingest(candidates)
    # Guarantee minimum candidate pool (heavy >= 12 uncooled!) using scene/genre-tagged built-in classics
    if len(fresh) < max(heavy_floor, min_pool):
        _ingest(FALLBACK_MEMES)

    scored = sorted(
        fresh,
        key=lambda m: _score_meme_candidate(
            m, meme_genre, scenes_set, matrix_soft_cooled, inflight_leased, book_id, current_chapter_no
        ),
        reverse=True,
    )
    picked = scored[:eff_limit]

    # Graceful fallback if every single meme happened to be cooled (strictly classic + novel_usable only)
    if not picked:
        classic_candidates = [
            m for m in candidates
            if str(m.get("source_type") or "classic") == "classic"
            and m.get("novel_usable") is not False
            and str(m.get("usage_type") or "") not in ("news_event", "niche_media")
        ]
        base = classic_candidates or FALLBACK_MEMES
        picked = [
            {
                "term": str(m.get("term") or ""),
                "meaning": str(m.get("meaning") or "")[:160],
                "example_dialogue": str(m.get("example_dialogue") or "")[:160],
                "source_type": "classic",
                "genre_tags": list(m.get("genre_tags") or []),
                "scene_tags": list(m.get("scene_tags") or []),
                "cross_book_recent": False,
                "inflight_leased": False,
            }
            for m in base[:eff_limit]
            if m.get("term")
        ]

    # Soft-lease top 6 dispatched memes for this book (25 mins) so parallel multi-book pulls stagger cleanly
    _record_inflight_leases(book_id, [m["term"] for m in picked[:6]])

    return {
        "source": source,
        "cooled_count": len(cooled),
        "matrix_soft_cooled_count": len(matrix_soft_cooled),
        "inflight_demoted_count": sum(1 for m in fresh if m.get("inflight_leased")),
        "min_pool_target": min_pool,
        "items": picked,
    }
