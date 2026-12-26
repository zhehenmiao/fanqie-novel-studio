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
from app.db import (
    get_all_app_settings,
    get_book,
    get_book_meme_last_used_chapters,
    get_book_recent_used_memes,
    get_matrix_recent_used_memes,
)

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


def get_runtime_meme_kb_config(db_path: Optional[str] = None) -> Dict[str, Any]:
    saved = get_all_app_settings(db_path=db_path)
    curated_raw = str(saved.get("meme_curated_only") or "0").strip().lower()
    return {
        "url": (saved.get("meme_kb_url") or settings.MEME_KB_URL or "").strip().rstrip("/"),
        "api_key": (saved.get("meme_kb_api_key") or settings.MEME_KB_API_KEY or "").strip(),
        "curated_only": curated_raw in ("1", "true", "yes", "on"),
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
        params: Dict[str, Any] = {"source_type": "classic", "novel_usable": 1, "limit": 3}
        if cfg["curated_only"]:
            params["pinned_only"] = "true"
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            r = client.get(
                f"{cfg['url']}/api/memes",
                params=params,
                headers=_headers(cfg["api_key"]),
            )
            if r.status_code == 401:
                return {"ok": False, "message": "连接成功但鉴权失败（401），请填入 meme-kb 的 API_KEY 或管理密码"}
            r.raise_for_status()
            data = r.json()
            total = int(data.get("total", 0))
            if cfg["curated_only"]:
                return {
                    "ok": True,
                    "total": total,
                    "curated_only": True,
                    "message": f"已连上 meme-kb 置顶精选白名单！当前亲挑神梗 {total} 条。",
                }
            return {
                "ok": True,
                "total": total,
                "curated_only": False,
                "message": f"已连上 meme-kb 经典底库！当前网文可用经典梗 {total} 条。",
            }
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


_PERIOD_GENRES = {"玄幻修仙", "古风宫斗", "历史脑洞", "年代重生", "规则怪谈"}
_STRICT_PERIOD_GENRES = {"古风宫斗", "历史脑洞", "年代重生", "规则怪谈"}
_SUBCULTURE_ANACHRONISM_KWS = (
    "主播", "英雄联盟", "王者荣耀", "原神", "鬼畜", "up主", "b站", "抖音", "微博",
    "贴吧", "吧友", "微信", "朋友圈", "网购", "外卖", "快递", "二次元", "番剧",
)
_CORPORATE_MODERN_KWS = (
    "ppt", "kpi", "okr", "打卡", "加班", "调休", "hr", "wifi", "手机", "app", "大厂",
)
_MODERN_CROSSOVER_HINTS = ("穿越", "系统", "天幕", "直播", "反内卷", "沙雕", "职场", "打工", "发疯")


def _is_meme_genre_compatible(
    m: Dict[str, Any],
    genre: str,
    meme_genre: str,
    allow_modern_crossover: bool = False,
) -> bool:
    """Reject niche cross-genre memes and anachronistic subculture/modern jargon that break immersion."""
    m_genres = set(m.get("genre_tags") or [])
    m_scenes = set(m.get("scene_tags") or [])
    if m_genres and (meme_genre not in m_genres) and ("全题材通用" not in m_genres):
        return False

    if genre in _PERIOD_GENRES:
        blob = f"{m.get('term', '')} {m.get('meaning', '')}".lower()
        if any(kw in blob for kw in _SUBCULTURE_ANACHRONISM_KWS):
            return False
        if genre in _STRICT_PERIOD_GENRES and not allow_modern_crossover:
            if "大厂黑话" in m_scenes or any(kw in blob for kw in _CORPORATE_MODERN_KWS):
                return False
    return True


def _resolve_planned_memes(
    planned_terms: List[str],
    cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Enrich author pre-selected planned_meme_terms from meme-kb or local FALLBACK_MEMES."""
    fallback_by_term = {str(m.get("term") or "").strip(): m for m in FALLBACK_MEMES}
    resolved: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    hdrs = _headers(cfg.get("api_key") or "")

    def _lookup_all(client: Optional[Any]) -> None:
        for raw_t in planned_terms:
            term = str(raw_t or "").strip()
            if not term or term in seen:
                continue
            seen.add(term)
            found: Optional[Dict[str, Any]] = None
            if client is not None:
                try:
                    r = client.get(
                        f"{cfg['url']}/api/memes",
                        params={"q": term[:24], "limit": 6},
                        headers=hdrs,
                    )
                    if r.status_code == 200:
                        for it in (r.json().get("items") or []):
                            if str(it.get("term") or "").strip() == term:
                                found = it
                                break
                except Exception:
                    pass
            if not found:
                found = fallback_by_term.get(term)
            resolved.append(
                {
                    "term": term,
                    "meaning": str((found or {}).get("meaning") or "").strip()[:160],
                    "example_dialogue": str((found or {}).get("example_dialogue") or "").strip()[:160],
                    "source_type": str((found or {}).get("source_type") or "classic"),
                    "heat_score": int((found or {}).get("heat_score") or 95),
                    "origin_year": int((found or {}).get("origin_year") or 2026),
                    "genre_tags": list((found or {}).get("genre_tags") or []),
                    "scene_tags": list((found or {}).get("scene_tags") or []),
                    "author_planned": True,
                    "cross_book_recent": False,
                    "inflight_leased": False,
                }
            )

    if cfg.get("url"):
        try:
            with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                _lookup_all(client)
        except Exception:
            _lookup_all(None)
    else:
        _lookup_all(None)
    return resolved


def fetch_memes_for_chapter(
    book_id: int,
    genre: str,
    scene_tags: Optional[List[str]] = None,
    query: str = "",
    cooldown_chapters: int = 15,
    current_chapter_no: int = 0,
    limit: int = 14,
    meme_intensity: str = "medium",
    planned_meme_terms: Optional[List[str]] = None,
    curated_only: Optional[bool] = None,
    book_context_hint: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch genre-compatible classic memes with author planned override, curated pinned-only whitelist,
    book hard-cooldown, matrix soft-cooldown, in-flight lease & deterministic stagger."""
    cfg = get_runtime_meme_kb_config(db_path=db_path)
    use_curated = bool(cfg.get("curated_only")) if curated_only is None else bool(curated_only)

    # Priority 1: Author manually pre-selected memes for this chapter -> return ONLY those exact memes!
    cleaned_planned = [str(t or "").strip() for t in (planned_meme_terms or []) if str(t or "").strip()][:5]
    if cleaned_planned:
        planned_items = _resolve_planned_memes(cleaned_planned, cfg)
        return {
            "source": "manual_planned",
            "curated_only": use_curated,
            "planned_mode": True,
            "cooled_count": 0,
            "matrix_soft_cooled_count": 0,
            "inflight_demoted_count": 0,
            "min_pool_target": len(planned_items),
            "items": planned_items,
        }

    if meme_intensity == "off":
        return {
            "source": "off",
            "curated_only": use_curated,
            "planned_mode": False,
            "cooled_count": 0,
            "matrix_soft_cooled_count": 0,
            "inflight_demoted_count": 0,
            "items": [],
        }

    min_pool = INTENSITY_MIN_POOL.get(meme_intensity, 10)
    eff_limit = max(limit, min_pool)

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
    allow_modern_crossover = any(h in str(book_context_hint or "") for h in _MODERN_CROSSOVER_HINTS)

    candidates: List[Dict[str, Any]] = []
    source = "fallback"

    def _base_params(**extra: Any) -> Dict[str, Any]:
        p: Dict[str, Any] = {"source_type": "classic", "novel_usable": 1}
        if use_curated:
            p["pinned_only"] = "true"
        p.update(extra)
        return p

    if cfg["url"]:
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                hdrs = _headers(cfg["api_key"])
                # 1. Pull scene-matched + genre-matched CLASSIC novel-usable memes across ALL chapter scene_tags
                if scenes:
                    for sc in scenes:
                        r = client.get(
                            f"{cfg['url']}/api/memes",
                            params=_base_params(genre=meme_genre, scene=sc, limit=18),
                            headers=hdrs,
                        )
                        if r.status_code == 200:
                            candidates.extend(r.json().get("items") or [])
                            source = "meme-kb"
                # 2. Optional keyword search from chapter outline (classic only)
                if query.strip():
                    r = client.get(
                        f"{cfg['url']}/api/memes",
                        params=_base_params(q=query.strip()[:24], limit=12),
                        headers=hdrs,
                    )
                    if r.status_code == 200:
                        candidates.extend(r.json().get("items") or [])
                        source = "meme-kb"
                # 3. Classic genre pool + classic universal pool (platform-scraped trending memes excluded!)
                for params in (
                    _base_params(genre=meme_genre, limit=28),
                    _base_params(genre="全题材通用", limit=24),
                ):
                    r = client.get(f"{cfg['url']}/api/memes", params=params, headers=hdrs)
                    if r.status_code == 200:
                        candidates.extend(r.json().get("items") or [])
                        source = "meme-kb"

                # 4. Union backfill ONLY within compatible genre / universal pool (never blind-mix incompatible niche genres!)
                uncooled_preview = {
                    str(m.get("term") or "").strip()
                    for m in candidates
                    if str(m.get("source_type") or "classic") == "classic"
                    and _is_meme_genre_compatible(m, genre, meme_genre, allow_modern_crossover)
                    and str(m.get("term") or "").strip()
                    and str(m.get("term") or "").strip() not in cooled
                }
                if len(uncooled_preview) < max(heavy_floor, min_pool):
                    for sc in scenes:
                        r = client.get(
                            f"{cfg['url']}/api/memes",
                            params=_base_params(genre="全题材通用", scene=sc, limit=24),
                            headers=hdrs,
                        )
                        if r.status_code == 200:
                            candidates.extend(r.json().get("items") or [])
                            source = "meme-kb"
                    if use_curated:
                        r = client.get(f"{cfg['url']}/api/memes", params=_base_params(limit=60), headers=hdrs)
                        if r.status_code == 200:
                            candidates.extend(r.json().get("items") or [])
                            source = "meme-kb"
        except Exception as e:
            logger.warning("meme-kb fetch failed, using fallback memes: %s", e)

    # Deduplicate & filter book-cooled memes (strictly classic + novel_usable + genre-compatible!)
    seen: Set[str] = set()
    fresh: List[Dict[str, Any]] = []

    inflight_leased: Set[str] = _get_other_books_inflight_leases(exclude_book_id=book_id)

    def _ingest(pool: List[Dict[str, Any]], enforce_pinned: bool = False) -> None:
        for m in pool:
            if str(m.get("source_type") or "classic") != "classic":
                continue
            if enforce_pinned and m.get("is_pinned") is False:
                continue
            if m.get("novel_usable") is False:
                continue
            if str(m.get("usage_type") or "") in ("news_event", "niche_media"):
                continue
            if not _is_meme_genre_compatible(m, genre, meme_genre, allow_modern_crossover):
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
                    "is_pinned": bool(m.get("is_pinned", False)),
                    "genre_tags": list(m.get("genre_tags") or []),
                    "scene_tags": list(m.get("scene_tags") or []),
                    "cross_book_recent": term in matrix_soft_cooled,
                    "inflight_leased": term in inflight_leased,
                }
            )

    _ingest(candidates, enforce_pinned=use_curated)
    # In curated_only mode, respect the author's pinned pool without flooding unpinned fallback unless completely empty!
    if (not use_curated and len(fresh) < max(heavy_floor, min_pool)) or (use_curated and not fresh and source == "fallback"):
        _ingest(FALLBACK_MEMES, enforce_pinned=False)

    scored = sorted(
        fresh,
        key=lambda m: _score_meme_candidate(
            m, meme_genre, scenes_set, matrix_soft_cooled, inflight_leased, book_id, current_chapter_no
        ),
        reverse=True,
    )
    picked = scored[:eff_limit]

    # Graceful fallback if every single meme happened to be cooled (strictly classic + genre-compatible)
    if not picked:
        classic_candidates = [
            m for m in candidates
            if str(m.get("source_type") or "classic") == "classic"
            and (not use_curated or m.get("is_pinned") is not False)
            and m.get("novel_usable") is not False
            and str(m.get("usage_type") or "") not in ("news_event", "niche_media")
            and _is_meme_genre_compatible(m, genre, meme_genre, allow_modern_crossover)
        ]
        base = classic_candidates or ([] if (use_curated and source == "meme-kb") else FALLBACK_MEMES)
        picked = [
            {
                "term": str(m.get("term") or ""),
                "meaning": str(m.get("meaning") or "")[:160],
                "example_dialogue": str(m.get("example_dialogue") or "")[:160],
                "source_type": "classic",
                "heat_score": int(m.get("heat_score") or 75),
                "origin_year": int(m.get("origin_year") or 0),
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
        "curated_only": use_curated,
        "planned_mode": False,
        "cooled_count": len(cooled),
        "matrix_soft_cooled_count": len(matrix_soft_cooled),
        "inflight_demoted_count": sum(1 for m in fresh if m.get("inflight_leased")),
        "min_pool_target": min_pool,
        "items": picked,
    }


_GENRE_ALIAS_MAP: Dict[str, Set[str]] = {
    "都市脑洞": {"都市职场", "都市", "urban", "comedy", "modern"},
    "玄幻修仙": {"修仙玄幻", "玄幻", "修仙", "xianxia", "combat"},
    "末世爽剧": {"末世爽剧", "末世", "apocalypse", "combat"},
    "规则怪谈": {"规则悬疑", "怪谈", "rules_horror", "mystery"},
    "现言甜宠": {"都市职场", "校园二次元", "甜宠", "romance", "campus", "urban", "comedy"},
    "校园二次元": {"校园二次元", "校园", "二次元", "campus", "acg", "comedy", "urban"},
    "古风宫斗": {"古风宫斗", "古风", "historical", "romance"},
    "历史脑洞": {"历史架空", "历史", "historical"},
    "年代重生": {"年代市井", "年代", "urban"},
}
_UNIVERSAL_GENRE_TOKENS = {"全题材通用", "通用", "universal", "all"}
_COMBAT_ONLY_GENRE_TOKENS = {"修仙玄幻", "末世爽剧", "xianxia", "combat", "apocalypse"}


def _classify_pinned_meme_tier(
    m: Dict[str, Any],
    book: Optional[Dict[str, Any]],
) -> Tuple[int, str]:
    """#20 Classify a pinned meme into Tier 1 (推荐) / Tier 2 (备选) / Tier 3 (跨界/慎用沉底) for a target book."""
    tone = str(m.get("tone_flag") or "clean").strip().lower()
    if tone == "caution":
        return 3, "跨界/慎用沉底"
    if not book:
        return 1, "高贴合推荐"

    b_genre = str(book.get("genre") or "").strip()
    b_combat = str(book.get("combat_mode") or "combat").strip().lower()
    b_meme_genre = GENRE_TO_MEME_GENRE.get(b_genre, "都市职场")
    target_tokens = {b_genre.lower(), b_meme_genre.lower()} | {x.lower() for x in _GENRE_ALIAS_MAP.get(b_genre, set())}
    raw_genres = [str(g).strip() for g in (m.get("genre_tags") or []) if str(g).strip()]
    g_lower = {g.lower() for g in raw_genres}

    is_universal = (not g_lower) or bool(g_lower & _UNIVERSAL_GENRE_TOKENS)
    is_direct_match = bool(g_lower & target_tokens)

    # Tier 3: non_combat book + purely combat/xianxia/apocalypse meme (not universal and not direct match)
    if b_combat == "non_combat" and (not is_universal) and (not is_direct_match) and bool(g_lower & _COMBAT_ONLY_GENRE_TOKENS):
        return 3, "跨界/慎用沉底"

    # Tier 1: clean + direct genre match or universal
    if is_direct_match or is_universal:
        return 1, "高贴合推荐"

    # Tier 2: clean other-genre fallback
    return 2, "通用备选"


def fetch_pinned_memes_for_agent(
    pinned_only: bool = True,
    limit: int = 50,
    book_id: Optional[int] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """#7 + #20 Lightweight read-only endpoint helper for Writing Agents with book-aware Tier 1/2/3 relevance sorting."""
    cfg = get_runtime_meme_kb_config(db_path=db_path)
    book = get_book(book_id, db_path=db_path) if book_id else None
    last_used_map = get_book_meme_last_used_chapters(book_id, db_path=db_path) if book_id else {}
    lim = max(1, min(200, int(limit or 50)))
    raw_items: List[Dict[str, Any]] = []
    source = "fallback"

    if cfg["url"]:
        try:
            params: Dict[str, Any] = {"limit": lim, "sort_by": "heat"}
            if pinned_only:
                params["pinned_only"] = "true"
            else:
                params["novel_usable"] = 1
            with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                r = client.get(f"{cfg['url']}/api/memes", params=params, headers=_headers(cfg["api_key"]))
                if r.status_code == 200:
                    data = r.json()
                    raw_items = list(data.get("items") or [])
                    source = "meme-kb"
        except Exception as exc:
            logger.warning("fetch_pinned_memes_for_agent fallback due to error: %s", exc)

    if source == "fallback":
        raw_items = [
            {**m, "id": idx, "is_pinned": True, "study_note": "", "tone_flag": "clean", "match_pattern": ""}
            for idx, m in enumerate(FALLBACK_MEMES[:lim], 1)
        ]

    out_items: List[Dict[str, Any]] = []
    for m in raw_items[:lim]:
        term = str(m.get("term") or "").strip()
        if not term:
            continue
        ex_txt = str(m.get("example_dialogue") or m.get("example") or "").strip()
        study_note = str(m.get("study_note") or "").strip()
        tone_flag = "caution" if str(m.get("tone_flag") or "clean").strip().lower() == "caution" else "clean"
        match_pattern = str(m.get("match_pattern") or "").strip()
        scenes = list(m.get("scene_tags") or [])
        genres = list(m.get("genre_tags") or [])
        usage_tip = " / ".join(x for x in (",".join(scenes[:3]), ",".join(genres[:3])) if x)
        tier, tier_label = _classify_pinned_meme_tier({**m, "tone_flag": tone_flag}, book)
        out_items.append(
            {
                "id": int(m.get("id") or 0),
                "term": term,
                "meaning": str(m.get("meaning") or "").strip(),
                "example": ex_txt,
                "example_dialogue": ex_txt,
                "study_note": study_note,
                "tone_flag": tone_flag,
                "match_pattern": match_pattern,
                "relevance_tier": tier,
                "relevance_label": tier_label,
                "heat_score": int(m.get("heat_score") or 75),
                "usage_tip": usage_tip,
                "scene_tags": scenes,
                "genre_tags": genres,
                "is_pinned": bool(m.get("is_pinned", pinned_only)),
                "last_used_chapter": last_used_map.get(term),
            }
        )
    if book:
        out_items.sort(key=lambda x: (int(x.get("relevance_tier") or 2), -int(x.get("heat_score") or 0), int(x.get("id") or 0)))
    return {
        "ok": True,
        "source": source,
        "pinned_only": bool(pinned_only),
        "book_id": book_id,
        "total": len(out_items),
        "items": out_items,
    }


def update_meme_study_note_via_bridge(
    meme_id: int,
    study_note: str,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Proxy study_note writeback from Writing Agent -> meme-kb."""
    cfg = get_runtime_meme_kb_config(db_path=db_path)
    if not cfg["url"]:
        raise ValueError("未配置 meme-kb 地址，无法回写 study_note")
    with httpx.Client(timeout=8.0, follow_redirects=True) as client:
        r = client.patch(
            f"{cfg['url']}/api/memes/{int(meme_id)}/study-note",
            json={"study_note": str(study_note or "").strip()[:2000]},
            headers=_headers(cfg["api_key"]),
        )
        if r.status_code == 404:
            raise LookupError("meme-kb 中未找到该热梗 ID")
        if r.status_code == 401:
            raise PermissionError("meme-kb 鉴权失败，请检查系统设置里的 meme-kb API Key")
        r.raise_for_status()
        return r.json()
