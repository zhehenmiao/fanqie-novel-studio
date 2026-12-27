"""Fanqie Novel AI writing engine:
1. Dual-model support (outline_model for planning/state, write_model for prose)
2. 4,000-token anti-amnesia memory assembler (Story Bible + characters + foreshadows + rolling summaries + prev tail)
3. Book blueprint wizard + Golden-3 evaluation
4. Chapter generation with Fanqie Skill rules + controllable meme-kb integration
5. Post-chapter state extraction & automatic DB writeback
6. One-click Polish (anti-AI-flavor) / Expand / Rewrite Ending Hook
7. Deterministic Fanqie quality gate
"""

import json
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from openai import OpenAI

from app.config import (
    AI_WEBNOVEL_CLICHES,
    BANNED_OVERUSED_NAMES,
    BOOK_MODES,
    CHAPTER_SCENES,
    COMIC_ONOMATOPOEIA_LINE_PATTERN,
    CROSS_CHAPTER_HOOK_PATTERNS,
    CROSS_CHAPTER_TICS,
    ELONGATED_DASH_PATTERN,
    FANQIE_SENSITIVE_PATTERNS,
    MEME_INTENSITY_MAP,
    ONOMATOPOEIA_DASH_PATTERN,
    PROMPT_MEME_MAX_BY_INTENSITY,
    RECALL_ALIAS_STOPWORDS,
    REPEATED_BANG_SFX_PATTERN,
    normalize_meme_density,
    settings,
)
from app.db import (
    count_chinese_words,
    create_foreshadow,
    create_timeline_event,
    get_all_app_settings,
    is_inactive_char_status,
    is_protagonist_role,
    list_characters,
    list_foreshadows,
    touch_foreshadow,
    update_character,
    update_foreshadow,
    upsert_character,
    upsert_character_with_diff,
    upsert_faction,
)

MODE_MAP = {m["id"]: m for m in BOOK_MODES}


def get_runtime_llm_config(db_path: Optional[str] = None) -> Dict[str, str]:
    saved = get_all_app_settings(db_path=db_path)
    return {
        "api_key": (saved.get("llm_api_key") or settings.LLM_API_KEY or "").strip(),
        "base_url": (saved.get("llm_base_url") or settings.LLM_BASE_URL or "https://api.deepseek.com").strip().rstrip("/"),
        "outline_model": (saved.get("llm_outline_model") or settings.LLM_OUTLINE_MODEL or "deepseek-chat").strip(),
        "write_model": (saved.get("llm_write_model") or settings.LLM_WRITE_MODEL or "deepseek-chat").strip(),
    }


def get_runtime_context_config(db_path: Optional[str] = None) -> Dict[str, int]:
    """Return runtime DeepSeek/LLM context & memory funnel limits with safe bounds."""
    saved = get_all_app_settings(db_path=db_path)

    def _clamp_int(key: str, default_val: int, lo: int, hi: int) -> int:
        raw = saved.get(key)
        try:
            val = int(str(raw).strip()) if (raw is not None and str(raw).strip() != "") else int(default_val)
        except Exception:
            val = int(default_val)
        return max(lo, min(hi, val))

    return {
        "memory_context_max_chars": _clamp_int("memory_context_max_chars", settings.MEMORY_CONTEXT_MAX_CHARS, 4000, 32000),
        "deepseek_chapter_read_chars": _clamp_int("deepseek_chapter_read_chars", settings.DEEPSEEK_CHAPTER_READ_CHARS, 3000, 20000),
        "deepseek_max_output_tokens": _clamp_int("deepseek_max_output_tokens", settings.DEEPSEEK_MAX_OUTPUT_TOKENS, 800, 8192),
    }


def _get_client(role: str = "write", db_path: Optional[str] = None) -> tuple[OpenAI, str]:
    cfg = get_runtime_llm_config(db_path=db_path)
    if not cfg["api_key"]:
        raise ValueError("未配置大模型 API Key，请先点击右上角「⚙️ 设置」填入 DeepSeek / OpenAI 兼容 Key。")
    model = cfg["outline_model"] if role == "outline" else cfg["write_model"]
    return OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"]), model


def test_llm_connection(db_path: Optional[str] = None) -> Dict[str, Any]:
    client, model = _get_client("write", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": "回复OK"}],
        max_tokens=8,
        temperature=0,
    )
    return {"ok": True, "model": model, "reply": (resp.choices[0].message.content or "").strip()}


def _strip_json_fences(text: str) -> str:
    s = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", s)
    if m:
        return m.group(1).strip()
    # Fallback: extract outermost JSON object or array
    first_obj, last_obj = s.find("{"), s.rfind("}")
    first_arr, last_arr = s.find("["), s.rfind("]")
    if first_obj != -1 and last_obj > first_obj and (first_arr == -1 or first_obj < first_arr):
        return s[first_obj : last_obj + 1]
    if first_arr != -1 and last_arr > first_arr:
        return s[first_arr : last_arr + 1]
    return s


def normalize_fanqie_mobile_paragraphs(text: str) -> str:
    """Clean stray Markdown markers and format clean Fanqie mobile-friendly plain paragraphs."""
    lines: List[str] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^[-*_]{3,}$", line):
            continue
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^>\s*", "", line)
        line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
        line = re.sub(r"`([^`]+)`", r"\1", line)
        lines.append(line)
    return "\n\n".join(lines).strip()


# ---------- Deterministic Fanqie Quality Gate ----------


def estimate_chapter_emotion(content: str, scene_tags: Optional[List[str]] = None) -> int:
    """Fast deterministic emotion pulse (-5..+5) when no explicit emotion_score is supplied."""
    text = str(content or "")
    if not text.strip():
        return 0
    pos_kw = ("打脸", "震惊", "暴涨", "突破", "轰然", "跪下", "傻眼", "破防", "暴击", "反杀", "满堂喝彩", "目瞪口呆", "直升")
    neg_kw = ("绝境", "重伤", "逼迫", "危机", "血红", "冷汗", "死局", "背叛", "羞辱", "嘲讽", "压迫", "阴冷", "杀意")
    pos_hits = sum(1 for k in pos_kw if k in text)
    neg_hits = sum(1 for k in neg_kw if k in text)
    scenes = set(scene_tags or [])
    if "装逼打脸" in scenes or "震惊反转" in scenes:
        pos_hits += 1
    if pos_hits >= 3:
        return 4 if pos_hits >= 5 else 3
    if pos_hits >= 1 and neg_hits >= 2:
        return 2  # Classic 先抑后扬
    if pos_hits >= 1:
        return 2
    if neg_hits >= 3:
        return -3
    if neg_hits >= 1:
        return -2
    return 0


def analyze_pacing_and_foreshadows(
    chapters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    target_chapter_no: int = 0,
    min_emotion: int = -2,
) -> Dict[str, Any]:
    """Build full-book emotion/quality/foreshadow timeline with #5 genre-graded ECG alerts & #8 upcoming/dormant foreshadow reminders."""
    min_emotion = max(-5, min(-1, int(min_emotion or -2)))
    sorted_chs = sorted(chapters, key=lambda c: int(c.get("chapter_no") or 0))
    last_written_no = max(
        (int(c.get("chapter_no") or 0) for c in sorted_chs if str(c.get("content") or "").strip()),
        default=0,
    )
    is_overview = target_chapter_no <= 0

    # Index foreshadow plant / touch / resolve markers by chapter_no for rich timeline overlay
    fs_planted_map: Dict[int, List[str]] = {}
    fs_touched_map: Dict[int, List[str]] = {}
    fs_resolved_map: Dict[int, List[str]] = {}
    for f in foreshadows:
        ft = str(f.get("title") or "").strip()
        if not ft:
            continue
        pc = max(1, int(f.get("planted_chapter") or 1))
        fs_planted_map.setdefault(pc, []).append(ft)
        lt = int(f.get("last_touched_chapter") or 0)
        if lt > 0 and lt != pc:
            fs_touched_map.setdefault(lt, []).append(ft)
        for m in re.finditer(r"\[第(\d+)章", str(f.get("progress_notes") or "")):
            tch = int(m.group(1))
            if tch != pc and ft not in fs_touched_map.get(tch, []):
                fs_touched_map.setdefault(tch, []).append(ft)
        if f.get("status") == "resolved":
            rc = int(f.get("resolved_chapter") or 0)
            if rc > 0:
                fs_resolved_map.setdefault(rc, []).append(ft)

    emotion_curve: List[Dict[str, Any]] = []
    for c in sorted_chs:
        cno = int(c.get("chapter_no") or 0)
        score = int(c.get("emotion_score") or 0)
        if score == 0 and c.get("content"):
            score = estimate_chapter_emotion(c["content"], c.get("scene_tags"))
        qr = c.get("quality_report") or {}
        emotion_curve.append(
            {
                "id": c.get("id"),
                "chapter_no": cno,
                "title": c.get("title") or "",
                "status": c.get("status") or "outline",
                "word_count": int(c.get("word_count") or 0),
                "quality_score": int(qr.get("score") or 0),
                "quality_level": str(qr.get("level") or ""),
                "emotion_score": score,
                "emotion_note": c.get("emotion_note") or "",
                "used_meme_count": len([t for t in (c.get("used_meme_terms") or []) if str(t).strip()]),
                "fs_planted": fs_planted_map.get(cno, []),
                "fs_touched": fs_touched_map.get(cno, []),
                "fs_resolved": fs_resolved_map.get(cno, []),
            }
        )

    pacing_alerts: List[str] = []
    if is_overview:
        written_prev = [x for x in emotion_curve if x["word_count"] > 0]
        ref_for_foreshadow = last_written_no
    else:
        written_prev = [
            x for x in emotion_curve
            if x["chapter_no"] < target_chapter_no and x["word_count"] > 0
        ]
        ref_for_foreshadow = target_chapter_no

    if len(written_prev) >= 3:
        last3 = written_prev[-3:]
        if all(abs(x["emotion_score"]) <= 1 for x in last3):
            chs_str = "、".join(f"第{x['chapter_no']}章" for x in last3)
            pacing_alerts.append(
                f"【节奏红灯】最近连续 3 章（{chs_str}）情绪平淡、缺少爽点起伏，番茄极易掉读完率！本章必须安排明确冲突爆发/打脸/战力突破（目标情绪值 ≥ +3）！"
            )
        elif all(x["emotion_score"] <= -2 for x in last3):
            chs_str = "、".join(f"第{x['chapter_no']}章" for x in last3)
            pacing_alerts.append(
                f"【压抑过久警告】最近连续 3 章（{chs_str}）持续受压/危机，读者憋屈感过重！本章务必释放爽点反击（先抑后扬）！"
            )

    if ref_for_foreshadow > 10 and len(written_prev) >= 4:
        last4 = written_prev[-4:]
        if all(x["emotion_score"] >= 4 for x in last4):
            chs_str = "、".join(f"第{x['chapter_no']}章" for x in last4)
            pacing_alerts.append(
                f"【高潮过密防疲劳】近 4 章（{chs_str}）连续高潮（情绪值 ≥ +4）易致爽感脱敏，建议本章或下章穿插 1 章危机压迫（-2）或轻松反差过渡（0~+1）蓄力！"
            )

    # #5 Recent 20-chapter negative emotion ratio & streak statistics
    last20 = written_prev[-20:]
    neg_cnt_20 = sum(1 for x in last20 if x["emotion_score"] < 0)
    neg_ratio_20 = round((neg_cnt_20 * 100.0) / len(last20), 1) if last20 else 0.0
    no_neg_streak = 0
    for x in reversed(written_prev):
        if x["emotion_score"] >= 0:
            no_neg_streak += 1
        else:
            break
    neg_streak = 0
    for x in reversed(written_prev):
        if x["emotion_score"] < 0:
            neg_streak += 1
        else:
            break

    if no_neg_streak >= 8:
        pacing_alerts.append(
            f"【节奏偏平提醒】已连续 {no_neg_streak} 章无负分受压章（近20章负分占比 {neg_ratio_20}%，健康参考 15%~25%），建议安排 1 章真实压迫与被动处境的智斗蓄力章！"
        )
    if neg_streak >= 4:
        pacing_alerts.append(
            f"【压抑过长警告】已连续 {neg_streak} 章均为负分，极易引发虐主/憋屈劝退，本章务必靠智斗强反弹释放爽点！"
        )
    if written_prev:
        lowest_recent = min(x["emotion_score"] for x in written_prev[-3:])
        if lowest_recent < min_emotion:
            pacing_alerts.append(
                f"【低于情绪深谷底线警告】近章出现情绪值 {lowest_recent}（低于本书设定底线 {min_emotion}），注意避免过度发刀劝退，并在 1~2 章内靠智斗反弹至 +3/+4！"
            )

    if ref_for_foreshadow > 15 and len(written_prev) >= 10:
        last10 = written_prev[-10:]
        if min(x["emotion_score"] for x in last10) > 0:
            pacing_alerts.append(
                "【缺乏波谷蓄力】近 10 章最低情绪值仍 > 0，缺乏高压蓄力波谷！建议在下一大高潮前安排 1 章「强敌掀底牌/绝境倒计时/惊天黑幕」类高能负分章（-1 ~ -3，严禁写成降智窝囊虐主）！"
            )

    # #26 Reverse anti-checklist gentle reminder when >=80% (8~10) of recent 10 written chapters used pinned memes
    if len(written_prev) >= 10:
        recent10_meme_hits = sum(1 for x in written_prev[-10:] if int(x.get("used_meme_count") or 0) > 0)
        if recent10_meme_hits >= 8:
            pacing_alerts.append(
                f"💡 近10章有 {recent10_meme_hits}/10 章使用了置顶梗词表，请注意避免“每章打卡小抄”惯性，多放开手脚用原创剧情反差与人物碰撞制造笑点（整章留空 used_meme_terms: [] 完全正常）。"
            )

    overdue_foreshadows: List[Dict[str, Any]] = []
    upcoming_foreshadows: List[Dict[str, Any]] = []
    dormant_foreshadows: List[Dict[str, Any]] = []
    for f in foreshadows:
        if f.get("status") != "open" or ref_for_foreshadow <= 0:
            continue
        planted = max(1, int(f.get("planted_chapter") or 1))
        last_touch = max(planted, int(f.get("last_touched_chapter") or 0))
        planned = max(0, int(f.get("planned_resolve_chapter") or 0))
        since_touch = ref_for_foreshadow - last_touch
        prio = str(f.get("priority") or "normal")
        threshold = 10 if prio == "high" else 18

        # #8 Upcoming 5-chapter resolve warm-up countdown
        if planned > 0 and 0 <= (planned - ref_for_foreshadow) <= 5:
            upcoming_foreshadows.append(
                {
                    "id": f.get("id"),
                    "title": f.get("title", ""),
                    "details": f.get("details", ""),
                    "planted_chapter": planted,
                    "planned_resolve_chapter": planned,
                    "chapters_left": planned - ref_for_foreshadow,
                    "priority": prio,
                }
            )
        # #8 Dormant >= 15 chapters untouched wake-up reminder
        if since_touch >= 15:
            dormant_foreshadows.append(
                {
                    "id": f.get("id"),
                    "title": f.get("title", ""),
                    "details": f.get("details", ""),
                    "planted_chapter": planted,
                    "last_touched_chapter": last_touch,
                    "planned_resolve_chapter": planned,
                    "dormant_chapters": since_touch,
                    "priority": prio,
                }
            )

        if planned > 0 and ref_for_foreshadow >= planned - 2:
            overdue_foreshadows.append(
                {
                    "id": f.get("id"),
                    "title": f.get("title", ""),
                    "details": f.get("details", ""),
                    "planted_chapter": planted,
                    "last_touched_chapter": last_touch,
                    "planned_resolve_chapter": planned,
                    "age_chapters": since_touch,
                    "kind": "resolve_due",
                    "priority": prio,
                }
            )
            pacing_alerts.append(
                f"【伏笔临近回收】#{f.get('id')}「{f.get('title','')}」（第{planted}章埋下，预计第{planned}章回收）——即将到期，请准备自然收网回收！"
            )
        elif since_touch >= threshold:
            far_from_resolve = planned > 0 and (planned - ref_for_foreshadow) > 3
            overdue_foreshadows.append(
                {
                    "id": f.get("id"),
                    "title": f.get("title", ""),
                    "details": f.get("details", ""),
                    "planted_chapter": planted,
                    "last_touched_chapter": last_touch,
                    "planned_resolve_chapter": planned,
                    "age_chapters": since_touch,
                    "kind": "touch_reminder" if far_from_resolve else "overdue",
                    "priority": prio,
                }
            )
            if far_from_resolve:
                pacing_alerts.append(
                    f"【伏笔推进提醒】#{f.get('id')}「{f.get('title','')}」（第{planted}章埋下，上次推进第{last_touch}章，预计第{planned}章回收）——距上次推进已隔 {since_touch} 章，建议自然露出一条小线索刷新读者记忆，严禁提前揭晓真相！"
                )
            else:
                pacing_alerts.append(
                    f"【伏笔超时提醒】#{f.get('id')}「{f.get('title','')}」（第{planted}章埋下，上次推进第{last_touch}章，已隔 {since_touch} 章未推进，优先级:{prio}）——请在本章或下章推进线索或回收填坑！"
                )

    return {
        "emotion_curve": emotion_curve,
        "pacing_alerts": pacing_alerts,
        "overdue_foreshadows": overdue_foreshadows,
        "upcoming_foreshadows": upcoming_foreshadows,
        "dormant_foreshadows": dormant_foreshadows,
        "ecg_stats": {
            "window_size": len(last20),
            "negative_count": neg_cnt_20,
            "negative_ratio": neg_ratio_20,
            "healthy_range": "15%–25%",
            "min_emotion_limit": min_emotion,
            "consecutive_no_negative": no_neg_streak,
            "consecutive_negative": neg_streak,
        },
    }


_RE_COMIC_SFX_LINE = re.compile(COMIC_ONOMATOPOEIA_LINE_PATTERN)
_RE_ELONGATED_DASH = re.compile(ELONGATED_DASH_PATTERN)
_RE_SFX_DASH = re.compile(ONOMATOPOEIA_DASH_PATTERN)
_RE_REPEAT_BANG_SFX = re.compile(REPEATED_BANG_SFX_PATTERN)
_RE_MD_BOLD = re.compile(r"\*\*")
_RE_MD_HEADING = re.compile(r"^#{1,6}\s*")
_RE_MD_FENCE = re.compile(r"```")
_RE_MD_QUOTE = re.compile(r"^>\s+")


_RE_MD_HR = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")


def detect_markdown_artifacts(content: str) -> List[Dict[str, Any]]:
    """#6 + #31 Explicitly flag stray Markdown tokens (**, ##, ```, > , ---, inline `) with exact paragraph number."""
    hits: List[Dict[str, Any]] = []
    paras = [p.strip() for p in str(content or "").split("\n") if p.strip()]
    for idx, p in enumerate(paras, 1):
        if _RE_MD_FENCE.search(p):
            hits.append({"para_no": idx, "kind": "code_fence", "match": "```", "preview": p[:32]})
        elif _RE_MD_HEADING.match(p) and (p.startswith("##") or p.startswith("# ")):
            hits.append({"para_no": idx, "kind": "heading", "match": p[:12], "preview": p[:32]})
        elif _RE_MD_BOLD.search(p):
            hits.append({"para_no": idx, "kind": "bold", "match": "**", "preview": p[:32]})
        elif _RE_MD_QUOTE.match(p):
            hits.append({"para_no": idx, "kind": "blockquote", "match": "> ", "preview": p[:32]})
        elif _RE_MD_HR.match(p):
            hits.append({"para_no": idx, "kind": "hr", "match": p[:12], "preview": p[:32]})
        elif "`" in p:
            hits.append({"para_no": idx, "kind": "inline_code", "match": "`", "preview": p[:32]})
    return hits


def detect_comic_onomatopoeia(content: str) -> List[Dict[str, Any]]:
    """#3 Hard Gate: pinpoint standalone comic sound-effect lines, 3+ em-dashes, SFX+dash & repeated bang SFX."""
    hits: List[Dict[str, Any]] = []
    paras = [p.strip() for p in str(content or "").split("\n") if p.strip()]
    for idx, p in enumerate(paras, 1):
        if _RE_COMIC_SFX_LINE.match(p):
            hits.append({"para_no": idx, "kind": "standalone_sfx", "match": p[:24], "preview": p[:32]})
            continue
        m_dash = _RE_ELONGATED_DASH.search(p)
        if m_dash:
            hits.append({"para_no": idx, "kind": "elongated_dash", "match": m_dash.group(0)[:16], "preview": p[:32]})
            continue
        m_sfx_dash = _RE_SFX_DASH.search(p)
        if m_sfx_dash:
            hits.append({"para_no": idx, "kind": "sfx_dash", "match": m_sfx_dash.group(0)[:16], "preview": p[:32]})
            continue
        m_bang = _RE_REPEAT_BANG_SFX.search(p)
        if m_bang:
            hits.append({"para_no": idx, "kind": "repeated_bang_sfx", "match": m_bang.group(0)[:20], "preview": p[:32]})
    return hits


def _clean_chapter_title_text(title: str) -> str:
    t = str(title or "").strip()
    t = re.sub(r"^第\s*[0-9一二三四五六七八九十百千零〇两]+\s*章[\s：:·\-—]*", "", t).strip()
    return t


SKIP_LEAD_CHARS = ("“", '"', "「", "『", "（", "(", "【", "[", "《", "—", "-", ">", "·", "•")
_FLEXIBLE_MEME_STUDY_HINTS = ("句式", "变形", "造名", "意会", "活学活用", "严禁死板照搬", "切忌照搬", "灵活化用")


def check_title_pattern_warnings(
    recent_titles: List[str],
    candidate_titles: Optional[List[str]] = None,
) -> List[str]:
    """#4 + #21 Detect title template repetition using trailing streaks ending in candidate titles (zero lag on short fixes)."""
    prev_clean = [_clean_chapter_title_text(t) for t in (recent_titles or []) if _clean_chapter_title_text(t)]
    cand_clean = [_clean_chapter_title_text(t) for t in (candidate_titles or []) if _clean_chapter_title_text(t)]
    seq = prev_clean + cand_clean
    window = seq[-10:]
    if len(window) < 2:
        return []

    cand_len = len(cand_clean)
    # Index inside `window` where candidate titles begin (if single-chapter submit, checks trailing streak at window[-1])
    cand_start_in_win = max(0, len(window) - cand_len) if cand_len > 0 else 0

    warnings: List[str] = []

    def _active_streak(pred) -> int:
        if cand_len == 1:
            # Single-chapter submission: strictly count trailing streak ending at this chapter (#21)
            cur = 0
            for item in reversed(window):
                if pred(item):
                    cur += 1
                else:
                    break
            return cur
        # Batch outlines or whole-window audit: longest streak that ends inside the candidate slice
        best = cur = 0
        for idx, item in enumerate(window):
            if pred(item):
                cur += 1
                if idx >= cand_start_in_win:
                    best = max(best, cur)
            else:
                cur = 0
        return best

    # 1. Comma split (X，Y): >=3 consecutive ending in candidate OR >40% in last 10 (when candidate itself has comma)
    is_comma = lambda s: ("，" in s) or ("," in s)
    comma_streak = _active_streak(is_comma)
    comma_cnt = sum(1 for s in window if is_comma(s))
    cand_has_comma = True if cand_len == 0 else any(is_comma(s) for s in cand_clean)
    if comma_streak >= 3:
        warnings.append(f"标题句式模板化：连续 {comma_streak} 章使用逗号二分句（X，Y），建议穿插 4~6 字短钩子或人物原话金句")
    elif len(window) >= 5 and cand_has_comma and (comma_cnt / len(window)) > 0.40:
        warnings.append(f"标题句式偏单一：近 {len(window)} 章有 {comma_cnt} 章为逗号二分句（占比 {int(comma_cnt * 100 / len(window))}% > 40%），请轮换短钩子/动作白描")

    # 2. High-frequency connectors (和/与/顺手/竟): >=2 consecutive ending in candidate
    for kw in ("顺手", "竟", "和", "与"):
        st = _active_streak(lambda s, k=kw: k in s)
        if st >= 2:
            warnings.append(f"标题高频连接词重复：连续 {st} 章包含「{kw}」，请换用干脆动词或反差短句")
            break

    # 3. Colon structure (X：Y): >=2 consecutive ending in candidate
    colon_streak = _active_streak(lambda s: ("：" in s) or (":" in s))
    if colon_streak >= 2:
        warnings.append(f"标题冒号结构重复：连续 {colon_streak} 章使用「X：Y」冒号式标题，请改换自然短句")

    # 4. >=5 consecutive long titles (>8 chars) ending in candidate (#21: immediately clears when a <=8 char title is submitted!)
    long_streak = _active_streak(lambda s: len(s) > 8)
    if long_streak >= 5:
        warnings.append(f"标题节奏偏长：连续 {long_streak} 章均超过 8 字，缺少 4~6 字反差短钩子调节点击节奏")

    return warnings


STYLE_RADAR_HYPERBOLE_WORDS = (
    "万丈",
    "千里",
    "亿万",
    "轰然",
    "骤然",
    "恐怖绝伦",
    "毁天灭地",
    "震耳欲聋",
)
STYLE_RADAR_GROUP_WORDS = (
    "齐齐",
    "异口同声",
    "同时拔剑",
    "纷纷点头",
    "一齐",
)
STYLE_RADAR_CONTRAST_PATTERNS = (
    r"不是[^，。！？\n]{1,18}[，,]?而是",
    r"不仅仅?[^，。！？\n]{1,18}[，,]?更是?",
    r"与其说[^，。！？\n]{1,18}[，,]?不如说",
)
# Explicit curated coined-tag list ONLY (never loose `.*文学` regex so real academic/campus terms
# like 汉语言文学 / 现当代文学 / 外国文学 / 文学社 are 100% immune from false positives).
STYLE_RADAR_MEME_CLICHE_WORDS = (
    "发疯文学",
    "嘴硬文学",
    "伤痛文学",
    "发癫文学",
    "疼痛文学",
    "废话文学",
    "舔狗文学",
    "鼠鼠文学",
    "吗喽文学",
    "怨种文学",
    "娇妻文学",
    "救赎文学",
    "神经毒舌",
)
# Corporate/academic buzzwords (advisory-only at >=2 hits so technical/defense exceptions are never blocked).
STYLE_RADAR_CORP_JARGON_WORDS = (
    "底层逻辑",
    "闭环",
    "赋能",
    "抓手",
    "颗粒度",
    "链路",
    "生态位",
    "范式",
)

# #25 Cross-chapter anti-inertia soft radar patterns (advisory-only, ZERO score deduction).
STYLE_RADAR_OPENING_WEATHER_PATTERN = (
    r"^(?:[一二三四五六七八九十\d]+月[一二三四五六七八九十\d]+[日号]"
    r"|(?:周[一二三四五六日天]|星期[一二三四五六日天]|清晨|上午|中午|下午|傍晚|深夜|次日).{0,18}(?:阳光|日光|微风|晚风|晴空|夜色|雨|雪))"
)
STYLE_RADAR_ANNOUNCER_ENDING_PATTERN = (
    r"拉开了.{0,6}序幕|崭新(?:的)?篇章|悄然启程|新的一页|拉开大幕|新的征程"
)


def extract_chapter_opening(content: str, max_chars: int = 45) -> str:
    """Return the first non-empty paragraph truncated to max_chars for #25 opening_monotony detection."""
    for line in re.split(r"\n+", str(content or "")):
        s = line.strip()
        if s:
            return s[:max_chars]
    return ""


def detect_style_radar(content: str, recent_openings: Optional[List[str]] = None) -> List[str]:
    """Advisory-only living-prose soft radar (NEVER deducts score or blocks green/ready)."""
    text = str(content or "")
    tips: List[str] = []
    hyp_hits = [(w, text.count(w)) for w in STYLE_RADAR_HYPERBOLE_WORDS if text.count(w) > 0]
    hyp_total = sum(c for _, c in hyp_hits)
    if hyp_total >= 4:
        hyp_hits.sort(key=lambda kv: (-kv[1], kv[0]))
        top_str = "、".join(f"「{w}」×{c}" for w, c in hyp_hits[:4])
        tips.append(
            f"宏观夸张词偏密（共 {hyp_total} 次：{top_str}），建议改用具体触感/近景声响/道具动作增强画面实感"
        )
    grp_hits = [(w, text.count(w)) for w in STYLE_RADAR_GROUP_WORDS if text.count(w) > 0]
    grp_total = sum(c for _, c in grp_hits)
    if grp_total >= 2:
        grp_hits.sort(key=lambda kv: (-kv[1], kv[0]))
        top_str = "、".join(f"「{w}」×{c}" for w, c in grp_hits[:4])
        tips.append(
            f"多人群体打包描写偏多（共 {grp_total} 次：{top_str}），建议给配角/女主拆出各自的微动作或反应，避免沦为背景板"
        )
    mc_hits = [(w, text.count(w)) for w in STYLE_RADAR_MEME_CLICHE_WORDS if text.count(w) > 0]
    mc_total = sum(c for _, c in mc_hits)
    if mc_total >= 1:
        mc_hits.sort(key=lambda kv: (-kv[1], kv[0]))
        top_str = "、".join(f"「{w}」×{c}" for w, c in mc_hits[:4])
        tips.append(
            f"出现生造网络标签词（共 {mc_total} 次：{top_str}），建议改用具体动作、嘴硬台词或情境反差直接演出来"
        )
    cj_hits = [(w, text.count(w)) for w in STYLE_RADAR_CORP_JARGON_WORDS if text.count(w) > 0]
    cj_total = sum(c for _, c in cj_hits)
    if cj_total >= 2:
        cj_hits.sort(key=lambda kv: (-kv[1], kv[0]))
        top_str = "、".join(f"「{w}」×{c}" for w, c in cj_hits[:4])
        tips.append(
            f"大厂黑话/论文腔偏密（共 {cj_total} 次：{top_str}），若非主角做专业技术答辩或行业介绍，建议换成接地气大白话"
        )
    contrast_matches: List[str] = []
    for pat in STYLE_RADAR_CONTRAST_PATTERNS:
        contrast_matches.extend(re.findall(pat, text))
    if len(contrast_matches) >= 3:
        sample_c = "、".join(f"「{m[:14]}」" for m in contrast_matches[:3])
        tips.append(
            f"翻译腔/假对比句式偏密（共 {len(contrast_matches)} 处：{sample_c}），若删掉前半句不影响语义建议直说动作或事实"
        )
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    if len(paras) >= 15:
        p_lens = [len(re.sub(r"\s+", "", p)) for p in paras]
        avg_len = sum(p_lens) / len(p_lens)
        stdev_len = (sum((x - avg_len) ** 2 for x in p_lens) / len(p_lens)) ** 0.5
        short_ratio = sum(1 for x in p_lens if x <= 18) / len(p_lens)
        mid_ratio = sum(1 for x in p_lens if 40 <= x <= 95) / len(p_lens)
        if stdev_len < 15.0 and short_ratio < 0.08 and mid_ratio >= 0.70:
            tips.append(
                f"段落长度偏均匀「AI节拍器」（标准差 {stdev_len:.1f}，极短句占比 {short_ratio * 100:.0f}%），建议穿插若干 5~18 字极短断句或动作打断拉出呼吸起伏"
            )
    # #25 Cross-chapter opening_monotony (recent 5 chapters >=3 starting with date/weather)
    cur_opening = paras[0][:45] if paras else ""
    if cur_opening and re.search(STYLE_RADAR_OPENING_WEATHER_PATTERN, cur_opening):
        prev_ops = [str(op or "").strip()[:45] for op in (recent_openings or []) if str(op or "").strip()][-4:]
        hit_cnt = 1 + sum(1 for op in prev_ops if re.search(STYLE_RADAR_OPENING_WEATHER_PATTERN, op))
        if hit_cnt >= 3:
            tips.append(
                f"✨ [开场同构提醒] 近5章有 {hit_cnt} 章均以日期/天气切入，建议下章改用台词直入、突发动作或承接上章半截话破除套路感"
            )
    # #25 Announcer-style elevated ending summary in the last 2 paragraphs
    if paras:
        tail_2 = "\n".join(paras[-2:])
        ann_m = re.search(STYLE_RADAR_ANNOUNCER_ENDING_PATTERN, tail_2)
        if ann_m:
            tips.append(
                f"✨ [章尾收口提醒] 章尾出现播音员式总结语（「{ann_m.group(0)}」），建议改为停在具体动作、物件特写、半截台词或反转瞬间"
            )
    return tips


def compute_book_word_bounds(book: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """Single source of truth for per-book min/max/target word bounds across lint-rules, submit, polish & writing-pack."""
    b = book or {}
    mode_id = str(b.get("mode") or "serial")
    mode_cfg = MODE_MAP.get(mode_id, MODE_MAP["serial"])
    target_w = int(b.get("target_words_per_chapter") or mode_cfg["target_words"])
    custom_min = int(b.get("min_words_per_chapter") or 0)
    custom_max = int(b.get("max_words_per_chapter") or 0)
    if mode_id == "short_story":
        min_w = custom_min if custom_min > 0 else max(500, target_w - 300)
        max_w = custom_max if custom_max > 0 else (target_w + 600)
    else:
        min_w = custom_min if custom_min > 0 else max(500, target_w - 200)
        max_w = custom_max if custom_max > 0 else (target_w + 150)
    if max_w < min_w:
        max_w = min_w + 200
    raw_cb = b.get("climax_max_words_bonus")
    climax_bonus = max(0, int(raw_cb)) if raw_cb is not None else 150
    return {"min": min_w, "max": max_w, "target": target_w, "climax_bonus": climax_bonus}


def evaluate_chapter_quality(
    chapter: Dict[str, Any],
    book: Dict[str, Any],
    recent_chapters: Optional[List[Dict[str, Any]]] = None,
    known_character_names: Optional[List[str]] = None,
    raw_content: Optional[str] = None,
    meme_metadata: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Audit chapter prose with per-book strict word bounds, climax elastic ceiling, Markdown/SFX hard gates & pinpoint diagnostics."""
    content = str(chapter.get("content") or "").strip()
    md_source = str(raw_content if raw_content is not None else content).strip()
    wc = count_chinese_words(content)
    bounds = compute_book_word_bounds(book)
    min_w, base_max_w, target_w = bounds["min"], bounds["max"], bounds["target"]
    climax_bonus = int(bounds.get("climax_bonus") or 0)

    # #19 Climax elastic ceiling: applies when is_climax=True (or |emotion_score|>=4) AND <2 uses in trailing 5 written chapters
    cur_ch_no = int(chapter.get("chapter_no") or 0)
    prior_written_all = [
        rc for rc in sorted((recent_chapters or []), key=lambda x: int(x.get("chapter_no") or 0))
        if str(rc.get("content") or "").strip()
        and (cur_ch_no <= 0 or int(rc.get("chapter_no") or 0) < cur_ch_no)
        and str(rc.get("status") or "draft") in ("draft", "ready", "published")
    ]
    trailing_5 = prior_written_all[-5:]
    # #32 Only chapters that ACTUALLY exceeded base_max_w consume the trailing-5 climax ceiling quota!
    recent_climax_used = sum(
        1 for rc in trailing_5
        if count_chinese_words(str(rc.get("content") or "")) > base_max_w
    )
    raw_emo = chapter.get("emotion_score")
    wants_climax = bool(chapter.get("is_climax")) or (raw_emo is not None and abs(int(raw_emo)) >= 4)
    climax_bonus_applied = bool(climax_bonus > 0 and wants_climax and recent_climax_used < 2)
    max_w = (base_max_w + climax_bonus) if climax_bonus_applied else base_max_w

    issues: List[str] = []
    score = 100

    if wc == 0:
        return {
            "level": "yellow",
            "score": 0,
            "word_count": 0,
            "word_bounds": {"min": min_w, "max": max_w, "target": target_w, "climax_bonus": climax_bonus, "climax_bonus_applied": climax_bonus_applied},
            "climax_bonus_applied": climax_bonus_applied,
            "ai_cliches_found": [],
            "cliche_hits": [],
            "onomatopoeia_hits": [],
            "markdown_hits": [],
            "long_paragraphs": [],
            "monotone_starts": [],
            "monotone_runs": [],
            "repeated_tics": [],
            "banned_names_found": [],
            "unverified_memes": [],
            "hook_warnings": [],
            "title_pattern_warnings": [],
            "issues": ["尚未生成正文"],
        }

    # 1. Per-book strict word count bounds with exact delta hint
    if wc < min_w:
        diff = min_w - wc
        issues.append(f"字数偏短（{wc} 字，低于下限 {min_w} 字，差 {diff} 字，请补充冲突或细节）")
        score -= 18 if diff > 250 else 12
    elif wc > max_w:
        diff = wc - max_w
        if wants_climax and climax_bonus > 0 and not climax_bonus_applied:
            issues.append(f"字数超限（{wc} 字，近5章已用满2次高潮弹性上限，恢复上限 {max_w} 字，超出 {diff} 字）")
        else:
            issues.append(f"字数超限（{wc} 字，超出上限 {max_w} 字共 {diff} 字，请精简至 {max_w} 字内）")
        score -= 16 if diff > 200 else 12

    paras = [p.strip() for p in content.split("\n") if p.strip()]

    # 2. Anti-AI-flavor cliché detection with exact paragraph localization
    cliches: List[str] = []
    cliche_hits: List[Dict[str, Any]] = []
    for w in AI_WEBNOVEL_CLICHES:
        if w in content:
            cliches.append(w)
            for idx, p in enumerate(paras, 1):
                if w in p:
                    cliche_hits.append({"term": w, "para_no": idx, "preview": p[:24]})
                    break
    if cliches:
        loc_hint = "、".join(f"第{h['para_no']}段「{h['term']}」" for h in cliche_hits[:4])
        issues.append(f"检测到 {len(cliches)} 处网文 AI 高频套话：{loc_hint}")
        score -= min(30, len(cliches) * 7)

    # 3. Mobile readability: pinpoint every paragraph > 170 chars
    long_paragraphs = [
        {"para_no": idx, "length": len(p), "preview": p[:18]}
        for idx, p in enumerate(paras, 1)
        if len(p) > 170
    ]
    if paras and (len(long_paragraphs) >= 3 or len(long_paragraphs) / len(paras) > 0.25):
        lp_hint = "、".join(f"第{lp['para_no']}段({lp['length']}字)" for lp in long_paragraphs[:4])
        issues.append(f"有 {len(long_paragraphs)} 段超过 170 字（{lp_hint}），手机端显密，请拆成短段")
        score -= 10

    # 4. #19 Monotone paragraph-opening check: skip dialogue/system-box/chat/punctuation leads, check CJK prose leads only
    monotone_starts: List[str] = []
    monotone_runs: List[Dict[str, Any]] = []
    narr_entries = [
        (idx, p) for idx, p in enumerate(paras, 1)
        if p and p[0] not in SKIP_LEAD_CHARS and ("\u4e00" <= p[0] <= "\u9fff")
    ]
    if len(narr_entries) >= 4:
        streak_char = ""
        streak_start = 0
        streak_len = 0
        counts: Dict[str, int] = {}
        for pos, (pno, p) in enumerate(narr_entries):
            ch0 = p[0]
            counts[ch0] = counts.get(ch0, 0) + 1
            if ch0 == streak_char:
                streak_len += 1
            else:
                if streak_len >= 4:
                    prev_pno = narr_entries[pos - 1][0]
                    monotone_runs.append({"start_para": streak_start, "end_para": prev_pno, "lead_char": streak_char, "count": streak_len})
                streak_char = ch0
                streak_start = pno
                streak_len = 1
        if streak_len >= 4:
            monotone_runs.append({"start_para": streak_start, "end_para": narr_entries[-1][0], "lead_char": streak_char, "count": streak_len})
        for run in monotone_runs:
            monotone_starts.append(f"第{run['start_para']}~{run['end_para']}段连续以「{run['lead_char']}」开头({run['count']}段)")
        if len(narr_entries) >= 6:
            top_ch, top_cnt = max(counts.items(), key=lambda kv: kv[1])
            if top_cnt / len(narr_entries) > 0.45 and not any(run["lead_char"] == top_ch for run in monotone_runs):
                monotone_starts.append(f"高频以「{top_ch}」开头({top_cnt}/{len(narr_entries)}段)")
    if monotone_starts:
        issues.append(f"句式开头偏单调（{'；'.join(monotone_starts[:2])}），建议交替用动作/环境/对话切入")
        score -= 8

    # 5. Within-chapter & cross-chapter micro-action tic repetition check
    repeated_tics: List[str] = []
    cur_ch_no = int(chapter.get("chapter_no") or 0)
    prev_texts = [
        str(rc.get("content") or "")
        for rc in (recent_chapters or [])
        if rc.get("content") and int(rc.get("chapter_no") or 0) != cur_ch_no
    ][-3:]
    for tic in CROSS_CHAPTER_TICS:
        cnt = content.count(tic)
        if cnt >= 3:
            repeated_tics.append(f"{tic}(本章{cnt}次)")
        elif cnt >= 1 and len(prev_texts) >= 2 and sum(1 for pt in prev_texts if tic in pt) >= 2:
            repeated_tics.append(f"{tic}(连续跨章复读)")
    if repeated_tics:
        issues.append(f"高频微动作/口头禅复读：{'、'.join(repeated_tics[:4])}")
        score -= min(16, len(repeated_tics) * 5)

    # 6. Overused cliché character name guardrail
    known_set = {str(n).strip() for n in (known_character_names or []) if str(n).strip()}
    banned_names_found = [n for n in BANNED_OVERUSED_NAMES if n in content and n not in known_set]
    if banned_names_found:
        issues.append(f"检测到菜市场撞车角色名：{'、'.join(banned_names_found[:4])}，建议换更有辨识度的名字")
        score -= 10

    # 6.5. #3 Hard Gate: Comic-style standalone onomatopoeia & elongated dashes (———+)
    onomatopoeia_hits = detect_comic_onomatopoeia(content)
    if onomatopoeia_hits:
        ono_hint = "、".join(f"第{h['para_no']}段「{h['match']}」" for h in onomatopoeia_hits[:4])
        issues.append(f"检测到 {len(onomatopoeia_hits)} 处漫画式拟声词/拖长破折号（{ono_hint}），请改用具体物理冲击与动作细节描写")
        score -= min(24, len(onomatopoeia_hits) * 8)

    # 6.6. #6 Hard Gate: Explicit Markdown artifact detection (NEVER silently swallow ** / ## / ```)
    markdown_hits = detect_markdown_artifacts(md_source)
    if markdown_hits:
        md_hint = "、".join(f"第{h['para_no']}段「{h['match']}」" for h in markdown_hits[:4])
        issues.append(f"检测到 {len(markdown_hits)} 处残留 Markdown 符号（{md_hint}），请清理后再提交")
        score -= min(24, len(markdown_hits) * 10)

    # 7. #20 Advisory record check on used_meme_terms with regex match_pattern & flexible study_note support
    declared_memes = [str(t).strip() for t in (chapter.get("used_meme_terms") or []) if str(t).strip()]
    unverified_memes: List[str] = []
    content_compact = re.sub(r"[\s，。！？、,.!?:：“”\"'（）()—…-]", "", content).lower()
    meta_map = meme_metadata or {}
    for term in declared_memes:
        t_compact = re.sub(r"[\s，。！？、,.!?:：“”\"'（）()—…-]", "", term).lower()
        if not t_compact or t_compact in content_compact:
            continue
        m_meta = meta_map.get(term) or {}
        pat = str(m_meta.get("match_pattern") or "").strip()
        if pat:
            try:
                if re.search(pat, content):
                    continue
            except re.error:
                pass
        sn = str(m_meta.get("study_note") or "")
        if sn and any(hk in sn for hk in _FLEXIBLE_MEME_STUDY_HINTS):
            continue
        unverified_memes.append(term)

    # 8. Compliance guardrail
    sens = [w for w in FANQIE_SENSITIVE_PATTERNS if w in content]
    if sens:
        issues.append(f"触发番茄敏感红线词：{'、'.join(sens[:3])}")
        score -= 40

    # 9. #27 Ending hook heuristic (last 180 chars) -> zero-penalty advisory soft reminder (NEVER blocks green/ready!)
    tail = content[-180:]
    hook_signals = ("？", "?", "！", "!", "……", "——", "“", "「", "突然", "就在这时", "下一秒", "竟然", "居然")
    ending_hook_weak = not any(sig in tail for sig in hook_signals)

    # 10. Cross-chapter ending hook dedup (gentle advisory warning — never causes red/yellow failure!)
    hook_warnings: List[str] = []
    tail_150 = content[-150:]
    prev_tails = [
        str(rc.get("content") or "")[-150:]
        for rc in (recent_chapters or [])
        if rc.get("content") and int(rc.get("chapter_no") or 0) != cur_ch_no
    ][-4:]
    if prev_tails:
        for pat in CROSS_CHAPTER_HOOK_PATTERNS:
            kws = pat.get("keywords") or []
            if any(k in tail_150 for k in kws):
                prev_hits = sum(1 for pt in prev_tails if any(k in pt for k in kws))
                if prev_hits >= 2:
                    hook_warnings.append(
                        f"近 {prev_hits + 1} 章章尾均出现「{pat['label']}」，建议下章改用反转台词、悬念物件或人物微表情断章以保持新鲜感"
                    )

    # 11. #4 + #21 Title pattern repetition check using strictly prior written chapters + current submitted title
    prev_titles = [
        str(rc.get("title") or "")
        for rc in prior_written_all
        if str(rc.get("title") or "").strip()
    ][-9:]
    cur_title = str(chapter.get("title") or "").strip()
    title_pattern_warnings = check_title_pattern_warnings(prev_titles, [cur_title] if cur_title else [])

    # 12. Advisory-only living-prose soft radar (ZERO score deduction, NEVER blocks green/ready)
    prev_openings = [
        extract_chapter_opening(rc.get("content") or "")
        for rc in prior_written_all
        if extract_chapter_opening(rc.get("content") or "")
    ][-4:]
    style_radar = detect_style_radar(content, recent_openings=prev_openings)
    if ending_hook_weak:
        style_radar.append("章尾悬念/钩子信号偏弱（温馨留白/抒情/卷末收官章可忽略；常规章可补动作反转或半截台词增强断章留存）")

    score = max(0, score)
    level = "red" if sens else ("green" if score >= 85 and not issues else "yellow")
    return {
        "level": level,
        "score": score,
        "word_count": wc,
        "word_bounds": {"min": min_w, "max": max_w, "target": target_w, "climax_bonus": climax_bonus, "climax_bonus_applied": climax_bonus_applied},
        "climax_bonus_applied": climax_bonus_applied,
        "ai_cliches_found": cliches[:10],
        "cliche_hits": cliche_hits[:10],
        "onomatopoeia_hits": onomatopoeia_hits[:10],
        "markdown_hits": markdown_hits[:10],
        "long_paragraphs": long_paragraphs[:10],
        "monotone_starts": monotone_starts[:4],
        "monotone_runs": monotone_runs[:6],
        "repeated_tics": repeated_tics[:8],
        "banned_names_found": banned_names_found[:6],
        "unverified_memes": unverified_memes[:6],
        "hook_warnings": hook_warnings[:4],
        "title_pattern_warnings": title_pattern_warnings[:4],
        "style_radar": style_radar[:8],
        "issues": issues,
    }


# ---------- Anti-Amnesia Memory Assembler (~4000 Tokens) ----------


def _truncate_at_sentence(text: str, max_chars: int) -> str:
    """#28 Gracefully truncate text on a sentence/line boundary so L2 summaries never get chopped mid-word or mid-FS-ID."""
    s = str(text or "").strip()
    if max_chars <= 0 or len(s) <= max_chars:
        return s
    window = s[:max_chars]
    min_sent = int(max_chars * 0.55)
    for sep in ("。", "！", "？", "\n", "；"):
        pos = window.rfind(sep)
        if pos >= min_sent:
            return window[: pos + 1].rstrip() + "（后文略）"
    min_clause = int(max_chars * 0.65)
    for sep in ("，", "、", "）", ")"):
        pos = window.rfind(sep)
        if pos >= min_clause:
            return window[: pos + 1].rstrip() + "…（略）"
    return window.rstrip() + "…（略）"


def _valid_recall_terms(char: Dict[str, Any]) -> List[str]:
    """Return safe >=2-char name/alias terms excluding generic title stopwords."""
    terms: List[str] = []
    nm = str(char.get("name") or "").strip()
    if len(nm) >= 2:
        terms.append(nm)
    for a in (char.get("aliases") or []):
        s = str(a or "").strip()
        if len(s) >= 2 and s not in RECALL_ALIAS_STOPWORDS and s not in terms:
            terms.append(s)
    return terms


def _format_character_card(c: Dict[str, Any], recall_tag: str = "") -> str:
    tag_prefix = f"{recall_tag} " if recall_tag else ""
    bits = [f"{tag_prefix}{c['name']}（{c.get('role', '配角')}｜层级:{c.get('tier', 'supporting')}｜状态:{c.get('status', '活跃')}）"]
    if c.get("aliases"):
        bits.append("别名:" + "/".join(str(a) for a in c["aliases"][:4]))
    if c.get("realm_or_level"):
        bits.append(f"境界/身份:{c['realm_or_level']}")
    if c.get("location"):
        bits.append(f"位置:{c['location']}")
    if c.get("personality"):
        bits.append(f"性格:{str(c['personality'])[:80]}")
    if c.get("items_or_abilities"):
        bits.append(f"能力/道具:{str(c['items_or_abilities'])[:120]}")
    if c.get("relationships"):
        bits.append(f"关系:{str(c['relationships'])[:100]}")
    role_txt = str(c.get("role") or "")
    aff = int(c.get("affinity", -1)) if c.get("affinity") is not None else -1
    if aff >= 0 and not bool(c.get("is_protagonist")) and not is_protagonist_role(role_txt):
        atype = str(c.get("affinity_type") or "romance")
        aff_prefix = {"romance": "💘亲密度", "bond": "🤝羁绊忠诚", "rivalry": "⚔️仇恨敌意"}.get(atype, "💘亲密度")
        stage_s = str(c.get("affinity_stage") or "").strip()
        bits.append(f"{aff_prefix}:{aff}/100" + (f"({stage_s})" if stage_s else ""))
    ms = c.get("milestones") or []
    if ms:
        bits.append("关键恩怨/历程:" + "；".join(str(m)[:50] for m in ms[-4:]))
    return "- " + "；".join(bits)


def build_memory_context_v3(
    book: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    target_chapter_no: int,
    timeline_events: Optional[List[Dict[str, Any]]] = None,
    factions: Optional[List[Dict[str, Any]]] = None,
    volumes: Optional[List[Dict[str, Any]]] = None,
    target_volume_no: int = 0,
    memory_summaries: Optional[List[Dict[str, Any]]] = None,
    target_chapter: Optional[Dict[str, Any]] = None,
    implicit_recall_fn: Optional[Callable[[str, List[Dict[str, Any]], List[Dict[str, Any]]], Dict[str, List[int]]]] = None,
    max_total_chars: Optional[int] = None,
    db_path: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
    """V3 4-Layer Constant-Size Funnel Memory (L0~L3, configurable cap default 12,000 chars) + 15-ch soft auto-fold + deterministic & implicit recall."""
    if max_total_chars is None:
        max_total_chars = get_runtime_context_config(db_path=db_path)["memory_context_max_chars"]
    else:
        max_total_chars = max(1500, min(32000, int(max_total_chars)))
    budget_scale = max(1.0, max_total_chars / 7500.0)
    prev_tail_cap = min(2000, int(680 * budget_scale))
    bible_cap = min(3200, int(1200 * budget_scale))
    anchor_cap = min(1200, int(550 * budget_scale))

    prev_chapters = [
        c for c in sorted(chapters, key=lambda x: int(x.get("chapter_no") or 0))
        if int(c.get("chapter_no") or 0) < target_chapter_no and (c.get("summary") or c.get("content"))
    ]
    last_ch = prev_chapters[-1] if prev_chapters else None
    prev_tail = str(last_ch.get("content") or "")[-prev_tail_cap:].strip() if (last_ch and last_ch.get("content")) else ""
    outline_text = str((target_chapter or {}).get("outline") or "")
    hook_text = str((target_chapter or {}).get("hook_plan") or "")
    probe_text = f"{outline_text}\n{hook_text}\n{prev_tail}"

    # ---------- L0: Constitution, Style Anchor & Protagonist Hard Ledger (Never Trimmed) ----------
    l0_parts: List[str] = [
        f"【书名】《{book.get('title', '')}》｜题材：{book.get('genre', '')}｜模式：{book.get('mode', 'serial')}",
    ]
    bible_text = str(book.get("story_bible") or "").strip()
    if bible_text:
        l0_parts.append(f"【L0·核心设定圣经（绝对不可违背的铁律）】\n{bible_text[:bible_cap]}")
    anchor_text = str(book.get("style_anchor") or "").strip()
    if anchor_text:
        l0_parts.append(f"【L0·本书原生文风锚点（严守主角口癖/节奏/对话密度）】\n{anchor_text[:anchor_cap]}")

    # Protagonist & core structured hard state ledger
    ledger_lines: List[str] = []
    for c in characters:
        st = c.get("stats_json") or {}
        if st and (c.get("tier") == "core" or str(c.get("role") or "") in ("主角", "男主", "女主")):
            st_str = json.dumps(st, ensure_ascii=False)
            ledger_lines.append(f"- {c['name']}：{st_str[:420]}")
    if ledger_lines:
        l0_parts.append("【L0·核心硬状态账本（数值/持有道具/书内时间/未兑现约定，严禁吃书）】\n" + "\n".join(ledger_lines[:3]))

    # ---------- L1: Hot Working Window (Active Volume + Recent 5 Detailed Summaries + Prev 680 Tail) ----------
    l1_vol_block = ""
    active_vol_no = target_volume_no
    if volumes:
        active_vol = None
        if target_volume_no:
            active_vol = next((v for v in volumes if int(v.get("volume_no") or 0) == target_volume_no), None)
        if not active_vol:
            active_vol = next((v for v in volumes if v.get("status") == "active"), volumes[0])
        active_vol_no = int(active_vol.get("volume_no") or 1)
        vol_written_cnt = sum(1 for c in prev_chapters if int(c.get("volume_no") or 1) == active_vol_no)
        v_bits = [f"第{active_vol_no}卷《{active_vol.get('title', '')}》（本卷已写 {vol_written_cnt} 章｜目标 {active_vol.get('target_words', 100000)} 字）"]
        if active_vol.get("main_map"):
            v_bits.append(f"主要地图：{active_vol['main_map']}")
        if active_vol.get("main_boss"):
            v_bits.append(f"核心对手/Boss：{active_vol['main_boss']}")
        if active_vol.get("goal"):
            v_bits.append(f"本卷目标：{active_vol['goal']}")
        if active_vol.get("climax"):
            v_bits.append(f"卷末高潮：{active_vol['climax']}")
        l1_vol_block = "【L1·当前卷纲与主线规划】\n- " + "；".join(v_bits)
        other_vols = [f"第{v.get('volume_no')}卷《{v.get('title')}》" for v in volumes if v.get("id") != active_vol.get("id")][:3]
        if other_vols:
            l1_vol_block += "\n- 后续卷规划：" + " → ".join(other_vols)

    # ---------- L2: Pyramid Compressed History (Completed Volumes + 10-Chapter Arcs) ----------
    summaries = list(memory_summaries or [])
    vol_sums = [
        s for s in summaries
        if s.get("scope") == "volume" and int(s.get("end_chapter") or 0) < target_chapter_no
    ]
    arc_sums = [
        s for s in summaries
        if s.get("scope") == "arc" and int(s.get("end_chapter") or 0) < target_chapter_no
    ]
    vol_covered_ranges = [(int(s["start_chapter"]), int(s["end_chapter"])) for s in vol_sums]
    # Keep arcs not already superseded by a volume summary (or all recent arcs in active volume)
    filtered_arcs = [
        a for a in arc_sums
        if not any(vs <= int(a["start_chapter"]) and ve >= int(a["end_chapter"]) for vs, ve in vol_covered_ranges)
    ]

    # #28 Widen L2 summary budgets & gracefully truncate at sentence boundaries (no mid-word/mid-FS-ID chopping!)
    vol_recent_cap = min(900, max(800, int(600 * budget_scale)))
    vol_older_cap = min(600, max(450, int(400 * budget_scale)))
    arc_sum_cap = min(600, max(500, int(420 * budget_scale)))
    l2_lines: List[str] = []
    recent_vols = vol_sums[-4:]
    for idx_v, vs in enumerate(recent_vols):
        cap_v = vol_recent_cap if idx_v >= max(0, len(recent_vols) - 2) else vol_older_cap
        body_v = _truncate_at_sentence(str(vs.get("summary") or ""), cap_v)
        l2_lines.append(f"- [第{vs.get('volume_no', 1)}卷终遗产｜第{vs['start_chapter']}~{vs['end_chapter']}章] {body_v}")
    for ac in filtered_arcs[-5:]:
        body_a = _truncate_at_sentence(str(ac.get("summary") or ""), arc_sum_cap)
        l2_lines.append(f"- [Arc单元｜第{ac['start_chapter']}~{ac['end_chapter']}章] {body_a}")
    l2_block = ("【L2·金字塔压缩历史（前卷遗产与阶段单元）】\n" + "\n".join(l2_lines)) if l2_lines else ""

    # Recent chapter summaries scale cleanly with context budget
    base_recent = 10 if max_total_chars >= 16000 else (8 if max_total_chars >= 10000 else 5)
    recent_window = base_recent if (l2_lines or len(prev_chapters) > 15) else max(base_recent, 8)
    recent_sum_cap = min(220, int(130 * budget_scale))
    recent_sums = prev_chapters[-recent_window:]
    l1_recent_lines = [
        f"- 第{c['chapter_no']}章《{c['title']}》：{str(c.get('summary') or c.get('outline', ''))[:recent_sum_cap]}"
        for c in recent_sums
    ]
    l1_recent_block = ("【L1·最近章节剧情衔接】\n" + "\n".join(l1_recent_lines)) if l1_recent_lines else ""
    l1_tail_block = (
        f"【L1·上一章（第{last_ch['chapter_no']}章）结尾原文（本章开头必须自然无缝衔接！）】\n{prev_tail}"
        if (last_ch and prev_tail)
        else ""
    )

    # ---------- L3: Entity Routing (Core + Active Supporting + 15-ch Soft Auto-Fold + Explicit & Implicit Recall) ----------
    core_chars: List[Dict[str, Any]] = []
    active_supporting: List[Dict[str, Any]] = []
    recall_pool: List[Dict[str, Any]] = []
    soft_folded_ids: Set[int] = set()

    for c in characters:
        tier = str(c.get("tier") or "supporting").lower()
        inactive_st = is_inactive_char_status(str(c.get("status") or ""))
        last_seen = int(c.get("last_seen_chapter") or 0)
        if tier == "core":
            core_chars.append(c)
        elif tier == "archived" or inactive_st:
            recall_pool.append(c)
        else:
            # Supporting active character: soft auto-fold if unseen > 15 chapters
            if last_seen > 0 and (target_chapter_no - last_seen) > 15:
                soft_folded_ids.add(int(c["id"]))
                recall_pool.append(c)
            else:
                active_supporting.append(c)

    # Cap always-on active supporting to 6 most recently seen; overflow enters recall pool
    active_supporting.sort(key=lambda x: (-int(x.get("last_seen_chapter") or 0), int(x.get("id") or 0)))
    if len(active_supporting) > 6:
        for ov in active_supporting[6:]:
            soft_folded_ids.add(int(ov["id"]))
            recall_pool.append(ov)
        active_supporting = active_supporting[:6]

    # Stage 1: Deterministic explicit keyword recall (with stopword filter)
    scored_recalls: List[Tuple[int, int, str, Dict[str, Any]]] = []
    unhit_pool: List[Dict[str, Any]] = []
    for c in recall_pool:
        terms = _valid_recall_terms(c)
        sc = 0
        if any(t in outline_text for t in terms):
            sc += 3
        if any(t in hook_text for t in terms):
            sc += 2
        if any(t in prev_tail for t in terms):
            sc += 1
        if sc > 0:
            scored_recalls.append((sc, int(c.get("last_seen_chapter") or 0), "explicit", c))
        else:
            unhit_pool.append(c)

    # Resolved foreshadows that might be implicitly or explicitly referenced
    open_fs = [f for f in foreshadows if f.get("status") == "open"][:12]
    resolved_fs = [f for f in foreshadows if f.get("status") == "resolved"]
    recalled_resolved_fs: List[Dict[str, Any]] = []
    unhit_resolved_fs: List[Dict[str, Any]] = []
    for f in resolved_fs:
        ft = str(f.get("title") or "").strip()
        if len(ft) >= 2 and ft in probe_text:
            recalled_resolved_fs.append(f)
        else:
            unhit_resolved_fs.append(f)

    # Stage 2: Optional DeepSeek implicit semantic recall (only when unhit folded/archived entities exist!)
    implicit_recalled_names: List[str] = []
    if implicit_recall_fn and (unhit_pool or unhit_resolved_fs) and (outline_text.strip() or hook_text.strip()):
        try:
            imp = implicit_recall_fn(f"{outline_text}\n{hook_text}".strip(), unhit_pool[:35], unhit_resolved_fs[:20]) or {}
            imp_char_ids = {int(x) for x in (imp.get("char_ids") or []) if str(x).isdigit()}
            imp_fs_ids = {int(x) for x in (imp.get("foreshadow_ids") or []) if str(x).isdigit()}
            still_unhit: List[Dict[str, Any]] = []
            for c in unhit_pool:
                if int(c["id"]) in imp_char_ids:
                    scored_recalls.append((1, int(c.get("last_seen_chapter") or 0), "implicit", c))
                    implicit_recalled_names.append(c["name"])
                else:
                    still_unhit.append(c)
            unhit_pool = still_unhit
            for f in unhit_resolved_fs:
                if int(f["id"]) in imp_fs_ids and f not in recalled_resolved_fs:
                    recalled_resolved_fs.append(f)
        except Exception:
            pass

    # Cap recalled archived/folded characters to max 6 (ranked by match strength)
    scored_recalls.sort(key=lambda x: (-x[0], -x[1], int(x[3].get("id") or 0)))
    selected_recalls = scored_recalls[:6]
    overflow_recalls = [x[3] for x in scored_recalls[6:]]
    folded_remaining = overflow_recalls + unhit_pool

    # #30 Dormant core supporting character cleanup alerts (non-protagonist, non-romance, unseen >=30 chapters)
    dormant_core_alerts: List[str] = []
    if target_chapter_no > 30:
        recent_30_chs = prev_chapters[-30:]
        for c in core_chars:
            if bool(c.get("is_protagonist")):
                continue
            if str(c.get("affinity_type") or "").strip().lower() == "romance":
                continue
            if is_inactive_char_status(str(c.get("status") or "")):
                continue
            eff_last_seen = int(c.get("last_seen_chapter") or 0)
            c_terms = _valid_recall_terms(c)
            if c_terms:
                for rc in recent_30_chs:
                    rc_no = int(rc.get("chapter_no") or 0)
                    if rc_no > eff_last_seen:
                        rc_txt = f"{rc.get('summary') or ''}\n{rc.get('content') or ''}"
                        if any(t in rc_txt for t in c_terms):
                            eff_last_seen = rc_no
            gap = target_chapter_no - eff_last_seen
            if gap >= 30:
                dormant_core_alerts.append(
                    f"💡 [记忆瘦身建议] core 角色「{c['name']}」(id={c['id']}) 已连续 {gap} 章未登场，"
                    f"若已阶段退场可执行 archive-character {c['id']} --tier supporting --status dormant 释放 L3 记忆额度并更新最新身份。"
                )

    char_lines: List[str] = []
    for c in core_chars:
        char_lines.append(_format_character_card(c))
    for c in active_supporting:
        char_lines.append(_format_character_card(c))
    recalled_names: List[str] = []
    for _sc, _ls, mode_tag, c in selected_recalls:
        recalled_names.append(c["name"])
        src_hint = "隐式语义召回" if mode_tag == "implicit" else "历史召回"
        tag = f"[{src_hint}·上次出场第{c.get('last_seen_chapter') or '?'}章·状态:{c.get('status', '归档')}]"
        char_lines.append(_format_character_card(c, recall_tag=tag))
    l3_chars_block = ("【L3·核心与本章关联人物卡（严守姓名/境界/恩怨一致）】\n" + "\n".join(char_lines)) if char_lines else ""

    folded_entries = [
        f"{c['name']}({c.get('status', '归档')}·第{c.get('last_seen_chapter') or '?'}章)"
        for c in folded_remaining
    ]
    l3_folded_block = (
        "【L3·已归档/退场名录（防重复起名或把死人写活）】" + "、".join(folded_entries[:40])
        if folded_entries
        else ""
    )

    # Factions (active + any dormant/dissolved hit in probe_text)
    l3_factions_block = ""
    if factions:
        fac_lines = []
        for fac in factions:
            fst = str(fac.get("status") or "active").lower()
            hit = len(str(fac.get("name") or "")) >= 2 and str(fac["name"]) in probe_text
            if fst == "active" or hit:
                fb = [f"{fac['name']}（{fac.get('kind', '组织')}｜关系:{fac.get('relation', '中立')}｜状态:{fst}）"]
                if fac.get("leaders"):
                    fb.append(f"高层:{fac['leaders']}")
                if fac.get("territory"):
                    fb.append(f"地盘:{fac['territory']}")
                if fac.get("resources"):
                    fb.append(f"资源:{fac['resources']}")
                if fac.get("notes"):
                    fb.append(f"备注:{str(fac['notes'])[:80]}")
                fac_lines.append("- " + "；".join(fb))
        if fac_lines:
            l3_factions_block = "【L3·世界势力与地图账本】\n" + "\n".join(fac_lines[:8])

    # Foreshadows (open + recalled resolved)
    l3_fs_lines = [
        f"- [第{f.get('planted_chapter', 1)}章埋下｜{f.get('priority', 'normal')}] {f['title']}：{str(f.get('details', ''))[:100]}"
        for f in open_fs
    ]
    for rf in recalled_resolved_fs[:3]:
        l3_fs_lines.append(
            f"- [已回收历史伏笔·第{rf.get('resolved_chapter') or '?'}章回收] {rf['title']}：{str(rf.get('details', ''))[:80]}"
        )
    l3_fs_block = ("【L3·伏笔账本（推进/回收或防回溯穿帮）】\n" + "\n".join(l3_fs_lines)) if l3_fs_lines else ""

    # Dual timeline (unrevealed + any revealed hit in probe_text)
    l3_tl_block = ""
    if timeline_events:
        unrevealed = [e for e in timeline_events if not e.get("revealed")][-8:]
        revealed_hit = [
            e for e in timeline_events
            if e.get("revealed") and len(str(e.get("author_truth") or "")) >= 4 and str(e["author_truth"])[:8] in probe_text
        ][:2]
        t_lines = [
            f"- [第{e.get('chapter_no', 1)}章｜{e.get('in_world_time') or '时间线'}] "
            f"读者已知：{str(e.get('reader_known') or '未知')[:60]} ｜ "
            f"幕后真相（严禁提前剧透）：{str(e.get('author_truth') or '')[:90]}"
            for e in unrevealed
        ]
        for re_ev in revealed_hit:
            t_lines.append(f"- [已揭晓真相·第{re_ev.get('chapter_no', 1)}章] {str(re_ev.get('author_truth') or '')[:90]}")
        if t_lines:
            l3_tl_block = "【L3·双时间线信息差账本（控制悬念，严禁提前泄底）】\n" + "\n".join(t_lines)

    pacing = analyze_pacing_and_foreshadows(chapters, foreshadows, target_chapter_no=target_chapter_no)
    pacing_block = (
        "【🚨 节奏与伏笔强制预警（本章必须优先响应！）】\n" + "\n".join(f"- {a}" for a in pacing["pacing_alerts"])
        if pacing["pacing_alerts"]
        else ""
    )

    # ---------- Strict Budget Trimmer (Hard Cap <= max_total_chars, default 7500) ----------
    l0_text = "\n\n".join(l0_parts)
    blocks: Dict[str, str] = {
        "L0": l0_text,
        "L1_vol": l1_vol_block,
        "L2": l2_block,
        "L3_factions": l3_factions_block,
        "L3_chars": l3_chars_block,
        "L3_folded": l3_folded_block,
        "L3_fs": l3_fs_block,
        "L3_tl": l3_tl_block,
        "L1_recent": l1_recent_block,
        "L1_tail": l1_tail_block,
        "pacing": pacing_block,
    }
    order = ["L0", "L1_vol", "L2", "L3_factions", "L3_chars", "L3_folded", "L3_fs", "L3_tl", "L1_recent", "L1_tail", "pacing"]

    def _assemble() -> str:
        return "\n\n".join(blocks[k] for k in order if blocks.get(k))

    trimmed_sections: List[str] = []
    full_text = _assemble()
    if len(full_text) > max_total_chars:
        # Progressive safe trimming scaled by budget (never touches L1_tail or protagonist_stats!)
        trim_plan = [
            ("L2", int(2400 * budget_scale)),
            ("L3_factions", int(550 * budget_scale)),
            ("L3_folded", int(320 * budget_scale)),
            ("L1_recent", int(650 * budget_scale)),
            ("L3_fs", int(650 * budget_scale)),
            ("L3_tl", int(650 * budget_scale)),
            ("L3_chars", int(1600 * budget_scale)),
            ("L2", int(1400 * budget_scale)),
            ("L3_factions", 0),
        ]
        for key, cap in trim_plan:
            if len(full_text) <= max_total_chars:
                break
            cur = blocks.get(key) or ""
            if len(cur) > cap:
                blocks[key] = _truncate_at_sentence(cur, cap) if cap > 0 else ""
                if key not in trimmed_sections:
                    trimmed_sections.append(key)
                full_text = _assemble()

        # Final safeguard if L0 bible itself was extraordinarily long
        l0_guard_hi = int(1400 * budget_scale)
        l0_guard_lo = int(900 * budget_scale)
        if len(full_text) > max_total_chars and len(blocks["L0"]) > l0_guard_hi:
            excess = len(full_text) - max_total_chars + 20
            new_l0_len = max(l0_guard_lo, len(blocks["L0"]) - excess)
            blocks["L0"] = blocks["L0"][:new_l0_len].rstrip() + "…"
            trimmed_sections.append("L0_bible")
            full_text = _assemble()

        # Absolute ceiling guarantee (preserve L1_tail at the end)
        if len(full_text) > max_total_chars:
            tail_keep = blocks.get("L1_tail") or ""
            head_budget = max(200, max_total_chars - len(tail_keep) - 10)
            head = "\n\n".join(blocks[k] for k in order if k != "L1_tail" and blocks.get(k))
            full_text = (head[:head_budget].rstrip() + "…\n\n" + tail_keep).strip() if tail_keep else head[:max_total_chars]
            if "hard_cap" not in trimmed_sections:
                trimmed_sections.append("hard_cap")

    memory_stats = {
        "total_chars": len(full_text),
        "max_chars": max_total_chars,
        "layer_chars": {
            "L0": len(blocks["L0"]),
            "L1": len(blocks["L1_vol"]) + len(blocks["L1_recent"]) + len(blocks["L1_tail"]),
            "L2": len(blocks["L2"]),
            "L3": len(blocks["L3_factions"]) + len(blocks["L3_chars"]) + len(blocks["L3_folded"]) + len(blocks["L3_fs"]) + len(blocks["L3_tl"]),
        },
        "core_chars": [c["name"] for c in core_chars],
        "active_supporting_chars": [c["name"] for c in active_supporting],
        "dormant_core_alerts": dormant_core_alerts,
        "recalled_chars": recalled_names,
        "implicit_recalled_chars": implicit_recalled_names,
        "soft_folded_count": len(soft_folded_ids),
        "archived_folded_count": len(folded_remaining),
        "trimmed_sections": trimmed_sections,
    }
    return full_text, memory_stats


def build_memory_context(
    book: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    target_chapter_no: int,
    timeline_events: Optional[List[Dict[str, Any]]] = None,
    factions: Optional[List[Dict[str, Any]]] = None,
    volumes: Optional[List[Dict[str, Any]]] = None,
    target_volume_no: int = 0,
    memory_summaries: Optional[List[Dict[str, Any]]] = None,
    target_chapter: Optional[Dict[str, Any]] = None,
    db_path: Optional[str] = None,
) -> str:
    """Backward-compatible wrapper returning compact V3 4-layer memory string."""
    text, _ = build_memory_context_v3(
        book=book,
        chapters=chapters,
        characters=characters,
        foreshadows=foreshadows,
        target_chapter_no=target_chapter_no,
        timeline_events=timeline_events,
        factions=factions,
        volumes=volumes,
        target_volume_no=target_volume_no,
        memory_summaries=memory_summaries,
        target_chapter=target_chapter,
        db_path=db_path,
    )
    return text


# ---------- 1. Book Blueprint Wizard ----------


def generate_book_blueprint(
    premise: str,
    mode: str = "serial",
    genre: str = "都市脑洞",
    skill_rules: str = "",
    meme_intensity: str = "medium",
    target_words: int = 2300,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate complete Fanqie Novel launch blueprint: titles, blurb, Story Bible, characters, foreshadows, initial outlines, and Golden-3 evaluation."""
    ch_count = 10 if mode == "serial" else 4
    mode_label = "番茄长篇连载（单章约 2300 字）" if mode == "serial" else "番茄短故事（4 幕合计 1~1.2 万字）"
    banned_names = "、".join(BANNED_OVERUSED_NAMES)

    sys_prompt = f"""你是番茄小说头部主编 + 百万字大神策划，极其精通番茄平台推流机制、黄金三章留存法则与爆款书名简介包装。
请根据用户的一句话脑洞，设计一套可直接开写、高签约潜力的完整立项方案。

写作规则参考：
{skill_rules}

【防撞车起名红线（绝对禁止）】
主角与所有角色严禁使用以下网文菜市场撞车名：{banned_names}！
请为每个角色起有辨识度、贴合题材气质且朗朗上口的新名字。

请严格只输出一个合法 JSON 对象（不要任何多余说明），格式如下：
{{
  "title": "最吸睛的番茄爆款主书名（15字以内，直给卖点/反差）",
  "alt_titles": ["备选书名1", "备选书名2", "备选书名3", "备选书名4"],
  "blurb": "150~280字番茄高转化简介（第一句抛爆点，中间亮金手指与冲突，结尾留钩子）",
  "tags": ["标签1", "标签2", "标签3", "标签4", "标签5"],
  "story_bible": "结构化设定圣经（包含：世界观背景、核心金手指机制与限制、战力/升级体系、主线核心矛盾、爽点循环设计，500~900字）",
  "golden_three_eval": "按番茄主编视角评估黄金三章签约潜力（打分/亮点/核心留存点，150~250字）",
  "volumes": [
    {{
      "volume_no": 1,
      "title": "第一卷 卷名",
      "target_words": 100000,
      "main_map": "本卷主要舞台/地图",
      "main_boss": "本卷核心反派/对手",
      "goal": "本卷主角要达成的阶段目标",
      "climax": "卷末大高潮与情绪总爆发"
    }}
  ],
  "factions": [
    {{
      "name": "势力/宗门/公司/组织名称",
      "kind": "宗门/大厂/家族/官方/神秘组织",
      "leaders": "核心高层人物",
      "territory": "控制地盘/地理方位",
      "resources": "核心资源/特产/法则",
      "relation": "友善/中立/敌对/暗中博弈",
      "notes": "核心利益诉求与潜在冲突点"
    }}
  ],
  "characters": [
    {{
      "name": "有辨识度的人物姓名（严禁撞车名）",
      "role": "主角 或 女主 或 重要配角 或 反派",
      "personality": "性格关键词与口头禅",
      "appearance": "外貌记忆点",
      "realm_or_level": "初始境界/身份",
      "location": "初始位置",
      "relationships": "与主角关系",
      "items_or_abilities": "金手指/核心能力/道具"
    }}
  ],
  "foreshadows": [
    {{
      "title": "伏笔简短标题",
      "details": "具体埋点与预计揭晓方向",
      "planted_chapter": 1,
      "priority": "high 或 normal"
    }}
  ],
  "chapters": [
    {{
      "volume_no": 1,
      "volume_title": "第一卷 卷名",
      "chapter_no": 1,
      "title": "极具点击欲的章名（不含第X章前缀，14字以内）",
      "scene_tags": ["从 {json.dumps(CHAPTER_SCENES, ensure_ascii=False)} 中选 1~2 个最匹配本章冲突的场景"],
      "outline": "本章详细四段式细纲（承接→冲突→爽点反转→推进，120~200字）",
      "hook_plan": "章尾断章强钩子设计（30~60字）"
    }}
  ]
}}
要求：volumes 给 1~2 卷完整卷纲；factions 给 2~4 个核心势力/地图组织；characters 给 4~6 个核心人物；foreshadows 给 3~5 个长线伏笔；chapters 务必严格生成前 **{ch_count}** 章（编号 1 到 {ch_count}），且第 1~3 章必须死磕番茄黄金三章铁律！"""

    user_prompt = (
        f"创作模式：{mode_label}\n"
        f"主力题材：{genre}\n"
        f"单章目标字数：{target_words} 字\n"
        f"玩梗浓度偏好：{MEME_INTENSITY_MAP.get(meme_intensity, {}).get('name', meme_intensity)}\n"
        f"核心脑洞 / 灵感：\n{premise.strip()}"
    )

    client, model = _get_client("outline", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.8,
    )
    obj = json.loads(_strip_json_fences(resp.choices[0].message.content or "{}"))
    return obj


# ---------- 2. Expand Next N Chapter Outlines ----------


def generate_next_outlines(
    book: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    skill_rules: str = "",
    count: int = 8,
    direction_hint: str = "",
    timeline_events: Optional[List[Dict[str, Any]]] = None,
    factions: Optional[List[Dict[str, Any]]] = None,
    volumes: Optional[List[Dict[str, Any]]] = None,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Plan the next N chapter outlines seamlessly continuing from the latest chapter."""
    last_no = max((int(c["chapter_no"]) for c in chapters), default=0)
    last_vol_no = int(chapters[-1]["volume_no"]) if chapters else 1
    last_vol_title = str(chapters[-1]["volume_title"]) if chapters else "第一卷"
    start_no = last_no + 1
    end_no = last_no + max(1, min(20, count))

    memory_ctx = build_memory_context(
        book,
        chapters,
        characters,
        foreshadows,
        target_chapter_no=start_no,
        timeline_events=timeline_events,
        factions=factions,
        volumes=volumes,
        target_volume_no=last_vol_no,
    )
    sys_prompt = f"""你是番茄小说金牌剧情策划。请基于当前书稿记忆与未回收伏笔，紧接第 {last_no} 章继续规划第 {start_no}~{end_no} 章的高能细纲。
{skill_rules}

要求：
1. 节奏紧凑、真实压迫与智斗反转递进（每 5~8 章安排一次大高潮；负分受压章必须体现真实危机与被动处境，禁止“假负分+一招清屏”）。
2. 自然推进或回收「未回收伏笔账本」里的线索，绝不吃书；仅对每大卷 1~2 位重量级核心角色（如幕后Boss/隐藏强力盟友）提前 5~20 章埋暗线伏笔（匿名助力/背后截胡/极小信物特征），其余常规配角与反派必须自然正面登场，严禁全员神秘人套路化。
3. 标题句式严禁模板化：轮换使用「4~6字反差短钩子 / 人物原话金句 / 干脆动作白描」，严禁连续出现逗号二分句（X，Y）、冒号句（X：Y）或反复用「和/与/顺手/竟」。
4. 仅输出合法 JSON 数组，每个元素格式：
{{
  "volume_no": {last_vol_no},
  "volume_title": "{last_vol_title}",
  "chapter_no": {start_no},
  "title": "吸睛章名（不含第X章前缀，14字以内，注意长短轮换）",
  "scene_tags": ["从 {json.dumps(CHAPTER_SCENES, ensure_ascii=False)} 中选 1~2 个"],
  "meme_density": "根据本章情绪自主选择：none / light / medium / heavy",
  "outline": "弹性细纲（120~200字，突出智斗博弈与人物互动切片）",
  "hook_plan": "章尾断章强钩子（30~60字）"
}}"""

    hint_block = f"\n\n【作者指定的后续剧情走向】\n{direction_hint.strip()}" if direction_hint.strip() else ""
    client, model = _get_client("outline", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": memory_ctx + hint_block},
        ],
        temperature=0.78,
    )
    raw = json.loads(_strip_json_fences(resp.choices[0].message.content or "[]"))
    if isinstance(raw, dict):
        for k in ("chapters", "items", "outlines", "data"):
            if isinstance(raw.get(k), list):
                raw = raw[k]
                break
    out: List[Dict[str, Any]] = []
    if isinstance(raw, list):
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            out.append(
                {
                    "volume_no": int(item.get("volume_no") or last_vol_no),
                    "volume_title": str(item.get("volume_title") or last_vol_title),
                    "chapter_no": int(item.get("chapter_no") or (start_no + idx)),
                    "title": str(item.get("title") or f"新章 {start_no + idx}").strip()[:60],
                    "scene_tags": [s for s in (item.get("scene_tags") or []) if s in CHAPTER_SCENES][:2],
                    "outline": str(item.get("outline") or "").strip(),
                    "hook_plan": str(item.get("hook_plan") or "").strip(),
                }
            )
    return out


# ---------- 3. Chapter Prose Writer (Anti-AI-Flavor + Meme Fusion) ----------


def build_chapter_writing_prompts(
    book: Dict[str, Any],
    chapter: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    skill_rules: str = "",
    memes: Optional[List[Dict[str, Any]]] = None,
    timeline_events: Optional[List[Dict[str, Any]]] = None,
    factions: Optional[List[Dict[str, Any]]] = None,
    volumes: Optional[List[Dict[str, Any]]] = None,
    extra_instruction: str = "",
    memory_summaries: Optional[List[Dict[str, Any]]] = None,
    implicit_recall_fn: Optional[Callable[[str, List[Dict[str, Any]], List[Dict[str, Any]]], Dict[str, List[int]]]] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Build reusable system & user prompts used by BOTH built-in DeepSeek and external Server Writing Agents."""
    target_words = int(book.get("target_words_per_chapter") or 2300)
    book_density = normalize_meme_density(book.get("meme_density") or book.get("meme_intensity"), default="medium")
    ch_density_raw = str(chapter.get("meme_density") or "").strip().lower()
    eff_density = normalize_meme_density(ch_density_raw, default=book_density) if ch_density_raw else book_density
    density_meta = MEME_INTENSITY_MAP.get(eff_density, MEME_INTENSITY_MAP["medium"])
    intensity_guide = density_meta["guide"]
    ctx_cfg = get_runtime_context_config(db_path=db_path)
    memory_ctx, memory_stats = build_memory_context_v3(
        book=book,
        chapters=chapters,
        characters=characters,
        foreshadows=foreshadows,
        target_chapter_no=int(chapter["chapter_no"]),
        timeline_events=timeline_events,
        factions=factions,
        volumes=volumes,
        target_volume_no=int(chapter.get("volume_no") or 1),
        memory_summaries=memory_summaries,
        target_chapter=chapter,
        implicit_recall_fn=implicit_recall_fn,
        max_total_chars=ctx_cfg["memory_context_max_chars"],
        db_path=db_path,
    )

    meme_block = ""
    planned_terms = [str(t or "").strip() for t in (chapter.get("planned_meme_terms") or []) if str(t or "").strip()]
    if planned_terms and memes:
        m_lines = []
        for idx, m in enumerate(memes[:5], 1):
            desc = f"：{m.get('meaning', '')}" if m.get("meaning") else ""
            ex = f"｜例句：{m['example_dialogue']}" if m.get("example_dialogue") else ""
            m_lines.append(f"- 「{m['term']}」{desc}{ex}")
        meme_block = (
            "\n\n【🎯 作者为本章亲挑的指定热梗（仅参考以下几条，绝不额外乱塞陌生梗！）】\n"
            "- 融梗铁律：将作者指定的梗**化于无形**地藏进对话或主角内心 OS，严禁加引号硬念或生硬转折；若某条实在贴不进当前桥段可省略不用。\n"
            "- 题材防出戏红线：古风/历史/年代/修仙/规则悬疑中的本土土著角色严禁说现代软件/主播/大厂黑话（仅限穿越主角内心 OS、系统提示或天幕弹幕使用）。\n"
            + "\n".join(m_lines)
        )
    elif eff_density != "none":
        m_lines = []
        if memes:
            prompt_cap = PROMPT_MEME_MAX_BY_INTENSITY.get(eff_density, 5)
            for m in memes[:prompt_cap]:
                ex = f"｜例句：{m['example_dialogue']}" if m.get("example_dialogue") else ""
                m_lines.append(f"- 「{m['term']}」：{m.get('meaning', '')}{ex}")
        meme_block = (
            f"\n\n【🎭 软浓度融梗指引（全书总基调：{book_density} ｜ 本章建议：{density_meta['name']}）】\n"
            f"- 软浓度原则：{intensity_guide}\n"
            "- 自主把控：不设硬性条数 KPI，也不强制只用梗库词；写稿 Agent 可自由融合「作者置顶新梗（GET /api/agent/memes?pinned_only=true 或 05_pinned_memes.md）+ 自身积累热梗 + 剧情自然幽默」，提交时如实回传本章实际 meme_density 即可。\n"
            "- 题材防出戏红线：古风/历史/年代/修仙/规则悬疑中的本土土著角色严禁说现代软件/主播/大厂黑话（仅限穿越主角内心 OS、系统提示或天幕弹幕在合适处使用）。"
            + ("\n" + "\n".join(m_lines) if m_lines else "")
        )

    banned_sample = "、".join(AI_WEBNOVEL_CLICHES[:22])
    banned_names_sample = "、".join(BANNED_OVERUSED_NAMES[:14])
    sys_prompt = f"""你是番茄小说月入十万的顶级爆款职业网文作者，擅长把故事写得极有画面感、活人感拉满、让人一章接一章根本停不下来。

{skill_rules}

【绝对禁止的网文 AI 味黑名单与起名红线（出现即算失败！）】
1. 严禁出现：{banned_sample} 等套话！
2. 严禁写「总而言之 / 值得注意的是 / 空气仿佛凝固 / 嘴角勾起一抹弧度 / 眼中闪过一丝 / 缓缓开口 / 不禁倒吸一口凉气」等机器腔！
3. 本章如新出场配角，严禁起「{banned_names_sample}」等网文菜市场撞车名！
4. 多用具体动作、接地气的短句、带情绪张力的对话和细腻感官细节来推进剧情。

【字数与番茄手机端排版硬要求】
1. 本章正文务必写足 **{target_words - 150}~{target_words + 250} 字**（不能缩水敷衍！把核心冲突、打脸反应、人物微表情和心理活动写饱满）。
2. 纯文本输出，**绝对不要出现** `#`、`**`、`>` 等 Markdown 符号，正文开头不要重复写「第X章 标题」。
3. 每段严格控制在 **35~110 字**，人物对话必须单独成段，读起来极度丝滑。

【情绪值 emotion_score 严格打分标尺（严防分数通胀，保持长篇波浪节奏）】
- `-5 ~ -4`：极端绝境 / 至亲遇险 / 灭顶之灾；
- `-3 ~ -1`：高压危机 / 绝境倒计时 / 沉重黑幕揭露（高能蓄力，绝不降智憋屈）；
- `0 ~ +1`：轻松日常 / 情报推进 / 过渡铺垫；
- `+2 ~ +3`：常规小打脸 / 阶段收获 / 爽点释放；
- `+4 ~ +5`：仅保留给单元大反转或卷末核爆级总爆发（禁止章章都打 `+4/+5`）。

请只输出一个合法 JSON 对象，格式如下：
{{
  "title": "润色后更有点击欲的本章标题（不含第X章前缀，15字以内）",
  "content": "完整章节纯文本正文（段落之间用 \\n\\n 分隔）",
  "used_meme_terms": ["仅填本章真正自然用到的梗词；若本章不适合玩梗直接填 []，严禁硬塞"]
}}"""

    user_prompt = (
        f"{memory_ctx}\n\n"
        f"【本章写作任务】\n"
        f"- 章节号：第 {chapter['chapter_no']} 章（{chapter.get('volume_title', '第一卷')}）\n"
        f"- 暂定章名：{chapter.get('title', '')}\n"
        f"- 本章冲突场景：{', '.join(chapter.get('scene_tags') or []) or '自由发挥'}\n"
        f"- 本章细纲：{chapter.get('outline') or '顺接上一章自然推进高能剧情'}\n"
        f"- 章尾钩子计划：{chapter.get('hook_plan') or '在冲突反转或突发异变瞬间断章'}"
        f"{meme_block}"
        + (f"\n\n【作者本轮特别指示】\n{extra_instruction.strip()}" if extra_instruction.strip() else "")
    )
    return {"memory_context": memory_ctx, "memory_stats": memory_stats, "system_prompt": sys_prompt, "user_prompt": user_prompt}


def write_chapter_with_memory(
    book: Dict[str, Any],
    chapter: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    skill_rules: str = "",
    memes: Optional[List[Dict[str, Any]]] = None,
    timeline_events: Optional[List[Dict[str, Any]]] = None,
    factions: Optional[List[Dict[str, Any]]] = None,
    volumes: Optional[List[Dict[str, Any]]] = None,
    extra_instruction: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate full mobile-optimized Fanqie chapter prose grounded in Story Bible, memory & meme-kb."""
    prompts = build_chapter_writing_prompts(
        book=book,
        chapter=chapter,
        chapters=chapters,
        characters=characters,
        foreshadows=foreshadows,
        skill_rules=skill_rules,
        memes=memes,
        timeline_events=timeline_events,
        factions=factions,
        volumes=volumes,
        extra_instruction=extra_instruction,
        db_path=db_path,
    )
    client, model = _get_client("write", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": prompts["system_prompt"]},
            {"role": "user", "content": prompts["user_prompt"]},
        ],
        temperature=0.85,
    )
    obj = json.loads(_strip_json_fences(resp.choices[0].message.content or "{}"))
    content = normalize_fanqie_mobile_paragraphs(obj.get("content") or "")
    title = str(obj.get("title") or chapter.get("title") or f"第{chapter['chapter_no']}章").strip()[:60]
    used_memes = [str(t).strip() for t in (obj.get("used_meme_terms") or []) if str(t).strip()][:10]
    return {"title": title, "content": content, "used_meme_terms": used_memes}


# ---------- 4. Post-Chapter State Diff Extraction & DB Writeback ----------


def extract_chapter_state_diff(
    book: Dict[str, Any],
    chapter: Dict[str, Any],
    content: str,
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract chapter summary, character state updates, and foreshadowing changes for long-term consistency."""
    known_chars = [c["name"] for c in characters[:20]]
    open_fs = [f["title"] for f in foreshadows if f.get("status") == "open"][:15]

    sys_prompt = """你是严谨的网文连贯性校验编辑。请阅读刚刚写完的这一章正文，提取结构化的状态变更与情绪爽点值，防止后续章节吃书或节奏平淡。
仅输出一个合法 JSON 对象：
{
  "summary": "60~120字精准剧情摘要（交代发生了什么、关键结果、时间/地点变化）",
  "emotion_score": 3,
  "emotion_note": "15字以内概括本章情绪走向（如：先抑后扬·当众打脸破防）",
  "character_updates": [
    {
      "name": "人物姓名（已有人物必须完全一致，新出场重要人物可新增）",
      "role": "主角/女主/重要配角/反派/配角",
      "realm_or_level": "如有突破或变化则填写，无变化留空字符串",
      "location": "本章结束时所在位置，无变化留空字符串",
      "items_or_abilities": "新获得或消耗的道具/能力，无变化留空字符串",
      "relationships": "关系变化，无变化留空字符串",
      "status": "活跃/受伤/退场/死亡，无变化留空字符串"
    }
  ],
  "new_foreshadows": [
    {"title": "本章新埋下的重要伏笔标题", "details": "简述线索", "priority": "high 或 normal"}
  ],
  "resolved_foreshadows": ["本章已经揭晓/回收的旧伏笔标题（需匹配未回收清单）"]
}"""

    read_cap = get_runtime_context_config(db_path=db_path)["deepseek_chapter_read_chars"]
    user_prompt = (
        f"书名：《{book.get('title', '')}》｜第 {chapter['chapter_no']} 章《{chapter.get('title', '')}》\n"
        f"已知人物清单：{json.dumps(known_chars, ensure_ascii=False)}\n"
        f"当前未回收伏笔清单：{json.dumps(open_fs, ensure_ascii=False)}\n\n"
        f"【本章正文】\n{content[:read_cap]}"
    )

    client, model = _get_client("outline", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
    )
    return json.loads(_strip_json_fences(resp.choices[0].message.content or "{}"))


def apply_state_diff_to_db(
    book_id: int,
    chapter_no: int,
    state_diff: Dict[str, Any],
    db_path: Optional[str] = None,
    chapter_content: str = "",
) -> Dict[str, Any]:
    """Persist extracted character updates (incl. stats_patch/milestones/aliases) and foreshadow changes into SQLite."""
    chars_updated = 0
    fs_added = 0
    fs_resolved = 0
    stats_diff: List[Dict[str, Any]] = []

    for cu in (state_diff.get("character_updates") or []):
        if isinstance(cu, dict) and str(cu.get("name") or "").strip():
            ch_obj, diffs = upsert_character_with_diff(book_id, cu, chapter_no=chapter_no, db_path=db_path)
            chars_updated += 1
            for d in diffs:
                stats_diff.append({"character": ch_obj["name"], **d})

    # Automatically refresh last_seen_chapter for living/active characters mentioned in prose (skip dead/retired per #14)
    if chapter_content and chapter_no > 0:
        for c in list_characters(book_id, db_path=db_path):
            if c.get("status") in ("dead", "retired"):
                continue
            if int(c.get("last_seen_chapter") or 0) >= chapter_no:
                continue
            terms = _valid_recall_terms(c)
            if terms and any(t in chapter_content for t in terms):
                update_character(int(c["id"]), {"last_seen_chapter": chapter_no}, db_path=db_path)

    for nf in (state_diff.get("new_foreshadows") or []):
        if isinstance(nf, dict) and str(nf.get("title") or "").strip():
            create_foreshadow(
                book_id,
                {
                    "title": nf["title"],
                    "details": nf.get("details", ""),
                    "planted_chapter": chapter_no,
                    "last_touched_chapter": chapter_no,
                    "planned_resolve_chapter": int(nf.get("planned_resolve_chapter") or 0),
                    "priority": nf.get("priority", "normal"),
                    "status": "open",
                },
                db_path=db_path,
            )
            fs_added += 1

    fs_progressed = 0
    prog_list = state_diff.get("progressed_foreshadows") or []
    if prog_list:
        existing_open_for_prog = list_foreshadows(book_id, status="open", db_path=db_path)
        for item in prog_list:
            target_id = None
            target_title = ""
            note = ""
            if isinstance(item, dict):
                target_id = item.get("foreshadow_id") or item.get("id")
                target_title = str(item.get("title") or "").strip()
                note = str(item.get("note") or item.get("progress") or "").strip()
            elif isinstance(item, int):
                target_id = item
            elif isinstance(item, str):
                s = item.strip()
                if s.isdigit():
                    target_id = int(s)
                else:
                    target_title = s
            matched = None
            if target_id:
                matched = next((f for f in existing_open_for_prog if int(f["id"]) == int(target_id)), None)
            if not matched and target_title:
                matched = next((f for f in existing_open_for_prog if target_title in f["title"] or f["title"] in target_title), None)
            if matched:
                touch_foreshadow(int(matched["id"]), chapter_no, note=note, db_path=db_path)
                fs_progressed += 1

    # #8 Support resolving foreshadows by integer foreshadow_id, numeric string, dict, OR title string
    resolved_items = state_diff.get("resolved_foreshadows") or []
    if resolved_items:
        existing_open = list_foreshadows(book_id, status="open", db_path=db_path)
        resolved_ids_done: Set[int] = set()
        for item in resolved_items:
            target_id = None
            target_title = ""
            if isinstance(item, dict):
                target_id = item.get("foreshadow_id") or item.get("id")
                target_title = str(item.get("title") or "").strip()
            elif isinstance(item, int):
                target_id = item
            elif isinstance(item, str):
                s = item.strip()
                if s.isdigit():
                    target_id = int(s)
                else:
                    target_title = s
            matched = None
            if target_id:
                matched = next((f for f in existing_open if int(f["id"]) == int(target_id)), None)
            if not matched and target_title:
                matched = next((f for f in existing_open if target_title in f["title"] or f["title"] in target_title), None)
            if matched and int(matched["id"]) not in resolved_ids_done:
                update_foreshadow(
                    int(matched["id"]),
                    {"status": "resolved", "resolved_chapter": chapter_no, "last_touched_chapter": chapter_no},
                    db_path=db_path,
                )
                resolved_ids_done.add(int(matched["id"]))
                fs_resolved += 1

    timeline_added = 0
    te_list: List[Dict[str, Any]] = []
    if isinstance(state_diff.get("timeline_event"), dict):
        te_list.append(state_diff["timeline_event"])
    for te_item in (state_diff.get("timeline_events") or []):
        if isinstance(te_item, dict):
            te_list.append(te_item)
    for te in te_list:
        if str(te.get("author_truth") or "").strip():
            create_timeline_event(
                book_id,
                {
                    "chapter_no": int(te.get("chapter_no") or chapter_no),
                    "in_world_time": te.get("in_world_time") or te.get("story_time") or "",
                    "author_truth": te["author_truth"],
                    "reader_known": te.get("reader_known", ""),
                    "revealed": bool(te.get("revealed", False)),
                },
                db_path=db_path,
            )
            timeline_added += 1

    factions_updated = 0
    for fu in (state_diff.get("faction_updates") or []):
        if isinstance(fu, dict) and str(fu.get("name") or "").strip():
            upsert_faction(book_id, fu, db_path=db_path)
            factions_updated += 1

    return {
        "chars_updated": chars_updated,
        "fs_added": fs_added,
        "fs_progressed": fs_progressed,
        "fs_resolved": fs_resolved,
        "timeline_added": timeline_added,
        "factions_updated": factions_updated,
        "stats_diff": stats_diff,
    }


# ---------- 6. 3-Guard Deep Review (oh-story Multi-Role Audit) ----------


def deep_review_chapter(
    book: Dict[str, Any],
    chapter: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    characters: List[Dict[str, Any]],
    foreshadows: List[Dict[str, Any]],
    timeline_events: Optional[List[Dict[str, Any]]] = None,
    factions: Optional[List[Dict[str, Any]]] = None,
    volumes: Optional[List[Dict[str, Any]]] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Run a 3-guard AI review: Consistency Guard + Fanqie Retention Editor + Anti-AI-Flavor Critic."""
    content = str(chapter.get("content") or "").strip()
    if not content:
        raise ValueError("本章尚未有正文，无法深度审稿。")

    memory_ctx = build_memory_context(
        book,
        chapters,
        characters,
        foreshadows,
        int(chapter["chapter_no"]),
        timeline_events=timeline_events,
        factions=factions,
        volumes=volumes,
        target_volume_no=int(chapter.get("volume_no") or 1),
        db_path=db_path,
    )
    sys_prompt = """你是由 3 位资深番茄小说主编组成的联合审稿守卫团：
1. 【防吃书一致性守卫】：检查是否违背设定圣经、人物姓名/境界/地点/道具是否前后冲突、是否提前剧透了未揭晓的幕后真相。
2. 【番茄留存节奏主编】：检查前 300 字是否抓人、爽点起伏密度、手机短段读感、章尾断章钩子够不够强。
3. 【去 AI 味毒舌校对】：抓出任何书面腔、机器味比喻、说教感，并给出可直接替换的改写建议。

严格只输出一个合法 JSON 对象：
{
  "overall_score": 88,
  "verdict": "建议放行 / 建议精修后再发",
  "consistency_issues": ["一致性问题1（无则空数组）"],
  "pacing_feedback": "节奏与钩子点评（60~120字）",
  "ai_flavor_fixes": ["原句问题 -> 改写建议"],
  "rewrite_instruction": "给一键精修用的 1 句精准修改指令"
}"""

    read_cap = get_runtime_context_config(db_path=db_path)["deepseek_chapter_read_chars"]
    client, model = _get_client("outline", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"{memory_ctx}\n\n【待审稿章节：第 {chapter['chapter_no']} 章《{chapter.get('title','')}》】\n{content[:read_cap]}"},
        ],
        temperature=0.3,
    )
    return json.loads(_strip_json_fences(resp.choices[0].message.content or "{}"))


# ---------- 7. Fanqie Hit Novel Deconstructor (Sample Chapters -> Custom Skill) ----------


def deconstruct_reference_to_skill(
    sample_text: str,
    skill_name: str = "",
    genre_hint: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, str]:
    """Analyze 1~3 hit Fanqie chapters and distill their pacing, hooks, dialogue rhythm & prose style into a reusable Skill."""
    sys_prompt = """你是番茄小说顶级爆款拆书师。请深度拆解用户提供的参考爆款样章，提炼出一套可直接给 AI 复用、复刻其爆款手感的【网文写作 Skill 规则】（注意：只提炼节奏、叙事技法、视角、对话密度、爽点结构和语言质感，绝不照抄原书人物名或剧情！）。

严格只输出一个合法 JSON 对象：
{
  "name": "简短有辨识度的 Skill 名称（如：🔥 拆书模板 · 快节奏反差系统流）",
  "desc": "一句话概括这套文风的核心卖点与适用题材",
  "rules_markdown": "结构化的 Markdown 写作铁律（包含：1.开篇抓人套路 2.段落与对话节奏 3.爽点铺垫与爆发手法 4.情绪与语言质感特征 5.章尾钩子模板，400~700字）"
}"""

    user_prompt = (
        (f"指定模板名：{skill_name}\n" if skill_name.strip() else "")
        + (f"题材方向：{genre_hint}\n" if genre_hint.strip() else "")
        + f"\n【爆款参考样章】\n{sample_text.strip()[:9000]}"
    )
    client, model = _get_client("outline", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.5,
    )
    obj = json.loads(_strip_json_fences(resp.choices[0].message.content or "{}"))
    return {
        "name": str(obj.get("name") or skill_name or "🔥 爆款拆书自定义模板").strip()[:60],
        "desc": str(obj.get("desc") or "从爆款样章自动拆解提炼的写作规则").strip()[:160],
        "rules_markdown": str(obj.get("rules_markdown") or "").strip(),
    }


# ---------- 5. Precision One-Click Revision (Polish / Expand / Hook) ----------


def revise_chapter_content(
    book: Dict[str, Any],
    chapter: Dict[str, Any],
    action: str = "polish",  # "polish" | "expand" | "hook"
    skill_rules: str = "",
    extra_instruction: str = "",
    db_path: Optional[str] = None,
) -> str:
    """Perform targeted revision on an existing chapter without losing plot continuity."""
    content = str(chapter.get("content") or "").strip()
    if not content:
        raise ValueError("本章尚未生成正文，无法润色或扩写。")

    target_words = int(book.get("target_words_per_chapter") or 2300)
    q = evaluate_chapter_quality(chapter, book)

    action_prompts = {
        "polish": (
            "任务：【去 AI 味深度精修】\n"
            f"- 必须彻底清除以下 AI 套话：{', '.join(q.get('ai_cliches_found') or AI_WEBNOVEL_CLICHES[:12])}\n"
            "- 把超过 140 字的长段落拆成手机端好读的短段（35~100字），对话独立成行；\n"
            "- 把空洞总结改成具体动作、表情、声音和带活人感的吐槽；\n"
            "- 保持原有剧情、人物姓名与大约字数不变。"
        ),
        "expand": (
            f"任务：【高密度细节扩写至 {target_words} 字左右】\n"
            f"- 当前字数 {q['word_count']} 字偏短，请在保持原有剧情主线不变的前提下，把最精彩的冲突/打脸/对话/微表情/围观反应写透写爽；\n"
            "- 严禁注水废话或重复车轱辘话，严格遵守手机端短段排版。"
        ),
        "hook": (
            "任务：【强化章尾断章强钩子】\n"
            "- 完整保留前 85% 正文不动，重点重写最后 250~350 字；\n"
            "- 在突发异变、身份即将暴露、致命危机或神级反转的那一瞬间干脆断章，让读者恨不得立刻点下一章！"
        ),
    }
    guide = action_prompts.get(action, action_prompts["polish"])

    sys_prompt = f"""你是番茄小说金牌精修编辑。请直接输出修改后的完整纯文本正文（不要 JSON、不要 Markdown 符号、不要开场说明或解释）。
{skill_rules}

{guide}"""

    user_prompt = (
        f"第 {chapter['chapter_no']} 章《{chapter.get('title', '')}》\n"
        + (f"作者补充要求：{extra_instruction.strip()}\n" if extra_instruction.strip() else "")
        + f"\n【当前正文】\n{content}"
    )

    client, model = _get_client("write", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.75,
    )
    return normalize_fanqie_mobile_paragraphs(resp.choices[0].message.content or content)
