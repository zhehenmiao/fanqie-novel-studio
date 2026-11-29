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
from typing import Any, Dict, List, Optional
from openai import OpenAI

from app.config import (
    AI_WEBNOVEL_CLICHES,
    BANNED_OVERUSED_NAMES,
    BOOK_MODES,
    CHAPTER_SCENES,
    CROSS_CHAPTER_TICS,
    FANQIE_SENSITIVE_PATTERNS,
    MEME_INTENSITY_MAP,
    settings,
)
from app.db import (
    count_chinese_words,
    create_foreshadow,
    create_timeline_event,
    get_all_app_settings,
    list_foreshadows,
    touch_foreshadow,
    update_foreshadow,
    upsert_character,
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
) -> Dict[str, Any]:
    """Build full-book emotion/quality/foreshadow timeline and detect flat pacing streaks & smart foreshadow reminders."""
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

    overdue_foreshadows: List[Dict[str, Any]] = []
    for f in foreshadows:
        if f.get("status") != "open" or ref_for_foreshadow <= 0:
            continue
        planted = max(1, int(f.get("planted_chapter") or 1))
        last_touch = max(planted, int(f.get("last_touched_chapter") or 0))
        planned = max(0, int(f.get("planned_resolve_chapter") or 0))
        since_touch = ref_for_foreshadow - last_touch
        prio = str(f.get("priority") or "normal")
        threshold = 10 if prio == "high" else 18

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
                f"【伏笔临近回收】「{f.get('title','')}」（第{planted}章埋下，预计第{planned}章回收）——即将到期，请准备自然收网回收！"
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
                    f"【伏笔推进提醒】「{f.get('title','')}」（第{planted}章埋下，上次推进第{last_touch}章，预计第{planned}章回收）——距上次推进已隔 {since_touch} 章，建议自然露出一条小线索刷新读者记忆，严禁提前揭晓真相！"
                )
            else:
                pacing_alerts.append(
                    f"【伏笔超时提醒】「{f.get('title','')}」（第{planted}章埋下，上次推进第{last_touch}章，已隔 {since_touch} 章未推进，优先级:{prio}）——请在本章或下章推进线索或回收填坑！"
                )

    return {
        "emotion_curve": emotion_curve,
        "pacing_alerts": pacing_alerts,
        "overdue_foreshadows": overdue_foreshadows,
    }


def evaluate_chapter_quality(
    chapter: Dict[str, Any],
    book: Dict[str, Any],
    recent_chapters: Optional[List[Dict[str, Any]]] = None,
    known_character_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Audit chapter prose with per-book strict word bounds, pinpoint paragraph diagnostics & meme verification."""
    content = str(chapter.get("content") or "").strip()
    wc = count_chinese_words(content)
    mode_id = str(book.get("mode") or "serial")
    mode_cfg = MODE_MAP.get(mode_id, MODE_MAP["serial"])
    target_w = int(book.get("target_words_per_chapter") or mode_cfg["target_words"])
    custom_min = int(book.get("min_words_per_chapter") or 0)
    custom_max = int(book.get("max_words_per_chapter") or 0)
    if mode_id == "short_story":
        min_w = custom_min if custom_min > 0 else max(1500, target_w - 300)
        max_w = custom_max if custom_max > 0 else (target_w + 600)
    else:
        min_w = custom_min if custom_min > 0 else max(1500, target_w - 200)
        max_w = custom_max if custom_max > 0 else (target_w + 150)

    issues: List[str] = []
    score = 100

    if wc == 0:
        return {
            "level": "yellow",
            "score": 0,
            "word_count": 0,
            "word_bounds": {"min": min_w, "max": max_w, "target": target_w},
            "ai_cliches_found": [],
            "cliche_hits": [],
            "long_paragraphs": [],
            "monotone_starts": [],
            "monotone_runs": [],
            "repeated_tics": [],
            "banned_names_found": [],
            "unverified_memes": [],
            "issues": ["尚未生成正文"],
        }

    # 1. Per-book strict word count bounds with exact delta hint
    if wc < min_w:
        diff = min_w - wc
        issues.append(f"字数偏短（{wc} 字，低于下限 {min_w} 字，差 {diff} 字，请补充冲突或细节）")
        score -= 18 if diff > 250 else 12
    elif wc > max_w:
        diff = wc - max_w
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

    # 4. Monotone paragraph-opening check with exact run localization
    monotone_starts: List[str] = []
    monotone_runs: List[Dict[str, Any]] = []
    narr_entries = [(idx, p) for idx, p in enumerate(paras, 1) if p and p[0] not in ("“", '"', "「", "『", "（", "(")]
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

    # 7. Verify declared used_meme_terms actually appear in prose (prevents fake cooldown padding)
    declared_memes = [str(t).strip() for t in (chapter.get("used_meme_terms") or []) if str(t).strip()]
    unverified_memes: List[str] = []
    content_compact = re.sub(r"[\s，。！？、,.!?:：“”\"'（）()—…-]", "", content).lower()
    for term in declared_memes:
        t_compact = re.sub(r"[\s，。！？、,.!?:：“”\"'（）()—…-]", "", term).lower()
        if t_compact and t_compact not in content_compact:
            unverified_memes.append(term)
    if unverified_memes:
        issues.append(f"申报的 used_meme_terms 未在正文中出现：{'、'.join(unverified_memes[:4])}，请核实后如实填写")
        score -= 6

    # 8. Compliance guardrail
    sens = [w for w in FANQIE_SENSITIVE_PATTERNS if w in content]
    if sens:
        issues.append(f"触发番茄敏感红线词：{'、'.join(sens[:3])}")
        score -= 40

    # 9. Ending hook heuristic (last 180 chars)
    tail = content[-180:]
    hook_signals = ("？", "?", "！", "!", "……", "——", "“", "「", "突然", "就在这时", "下一秒", "竟然", "居然")
    if not any(sig in tail for sig in hook_signals):
        issues.append("章尾悬念/钩子感偏弱，可点「重写钩子」增强断章留存")
        score -= 8

    score = max(0, score)
    level = "red" if sens else ("green" if score >= 85 and not issues else "yellow")
    return {
        "level": level,
        "score": score,
        "word_count": wc,
        "word_bounds": {"min": min_w, "max": max_w, "target": target_w},
        "ai_cliches_found": cliches[:10],
        "cliche_hits": cliche_hits[:10],
        "long_paragraphs": long_paragraphs[:10],
        "monotone_starts": monotone_starts[:4],
        "monotone_runs": monotone_runs[:6],
        "repeated_tics": repeated_tics[:8],
        "banned_names_found": banned_names_found[:6],
        "unverified_memes": unverified_memes[:6],
        "issues": issues,
    }


# ---------- Anti-Amnesia Memory Assembler (~4000 Tokens) ----------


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
) -> str:
    """Assemble compact, structured long-range memory (Story Bible + volume arc + factions + characters + foreshadows + dual timeline + rolling summaries)."""
    parts: List[str] = [
        f"【书名】《{book.get('title', '')}》｜题材：{book.get('genre', '')}｜模式：{book.get('mode', 'serial')}",
    ]
    if book.get("story_bible"):
        parts.append(f"【核心设定圣经（绝对不可违背的铁律）】\n{book['story_bible'][:1800]}")

    if volumes:
        active_vol = None
        if target_volume_no:
            active_vol = next((v for v in volumes if int(v.get("volume_no") or 0) == target_volume_no), None)
        if not active_vol:
            active_vol = next((v for v in volumes if v.get("status") == "active"), volumes[0])
        v_bits = [f"第{active_vol.get('volume_no', 1)}卷《{active_vol.get('title', '')}》（目标 {active_vol.get('target_words', 100000)} 字）"]
        if active_vol.get("main_map"):
            v_bits.append(f"主要地图：{active_vol['main_map']}")
        if active_vol.get("main_boss"):
            v_bits.append(f"核心对手/Boss：{active_vol['main_boss']}")
        if active_vol.get("goal"):
            v_bits.append(f"本卷核心目标：{active_vol['goal']}")
        if active_vol.get("climax"):
            v_bits.append(f"卷末大高潮：{active_vol['climax']}")
        vol_block = "- 当前卷：" + "；".join(v_bits)
        other_vols = [f"第{v.get('volume_no')}卷《{v.get('title')}》" for v in volumes if v.get("id") != active_vol.get("id")][:4]
        if other_vols:
            vol_block += "\n- 后续卷规划：" + " → ".join(other_vols)
        parts.append("【当前卷纲与主线规划（绝不跑偏）】\n" + vol_block)

    if factions:
        fac_lines = []
        for fac in factions[:12]:
            fb = [f"{fac['name']}（{fac.get('kind', '组织')}｜与主角关系:{fac.get('relation', '中立')}）"]
            if fac.get("leaders"):
                fb.append(f"高层:{fac['leaders']}")
            if fac.get("territory"):
                fb.append(f"地盘:{fac['territory']}")
            if fac.get("resources"):
                fb.append(f"核心资源:{fac['resources']}")
            if fac.get("notes"):
                fb.append(f"备注:{fac['notes']}")
            fac_lines.append("- " + "；".join(fb))
        parts.append("【世界势力与地图账本（严守地理与阵营设定）】\n" + "\n".join(fac_lines))

    if characters:
        c_lines = []
        for c in characters[:15]:
            bits = [f"{c['name']}（{c.get('role', '配角')}｜状态:{c.get('status', '活跃')}）"]
            if c.get("realm_or_level"):
                bits.append(f"境界/身份:{c['realm_or_level']}")
            if c.get("location"):
                bits.append(f"当前位置:{c['location']}")
            if c.get("personality"):
                bits.append(f"性格:{c['personality']}")
            if c.get("items_or_abilities"):
                bits.append(f"能力/道具:{c['items_or_abilities']}")
            if c.get("relationships"):
                bits.append(f"关系:{c['relationships']}")
            c_lines.append("- " + "；".join(bits))
        parts.append("【当前出场人物状态卡（严格保持姓名/境界/人设一致）】\n" + "\n".join(c_lines))

    open_fs = [f for f in foreshadows if f.get("status") == "open"][:12]
    if open_fs:
        f_lines = [
            f"- [第{f.get('planted_chapter', 1)}章埋下｜{f.get('priority', 'normal')}] {f['title']}：{f.get('details', '')}"
            for f in open_fs
        ]
        parts.append("【未回收伏笔账本（合适时机推进或回收）】\n" + "\n".join(f_lines))

    # Dual timeline: Author Truth (secret) vs Reader Known (surface) — prevents accidental premature spoilers!
    if timeline_events:
        unrevealed = [e for e in timeline_events if not e.get("revealed")][-10:]
        if unrevealed:
            t_lines = [
                f"- [第{e.get('chapter_no', 1)}章｜{e.get('in_world_time') or '时间线'}] "
                f"读者/主角已知：{e.get('reader_known') or '未知'} ｜ "
                f"幕后真相（未揭晓前严禁提前剧透）：{e.get('author_truth', '')}"
                for e in unrevealed
            ]
            parts.append("【双时间线信息差账本（控制悬念，严禁提前泄底）】\n" + "\n".join(t_lines))

    prev_chapters = [c for c in chapters if int(c["chapter_no"]) < target_chapter_no and (c.get("summary") or c.get("content"))]
    if prev_chapters:
        recent_sums = prev_chapters[-14:]
        s_lines = [
            f"- 第{c['chapter_no']}章《{c['title']}》：{c.get('summary') or c.get('outline', '')[:90]}"
            for c in recent_sums
        ]
        parts.append("【前文剧情大事记（防吃书时间线）】\n" + "\n".join(s_lines))

        last_ch = prev_chapters[-1]
        if last_ch.get("content"):
            tail = last_ch["content"][-680:].strip()
            parts.append(f"【上一章（第{last_ch['chapter_no']}章）结尾原文（本章开头必须自然无缝衔接！）】\n{tail}")

    pacing = analyze_pacing_and_foreshadows(chapters, foreshadows, target_chapter_no=target_chapter_no)
    if pacing["pacing_alerts"]:
        parts.append("【🚨 节奏与伏笔强制预警（本章必须优先响应！）】\n" + "\n".join(f"- {a}" for a in pacing["pacing_alerts"]))

    return "\n\n".join(parts)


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
1. 节奏紧凑、爽点递进（每章至少 1 个小爽点/情绪起伏，每 5~8 章安排一次大高潮）。
2. 自然推进或回收「未回收伏笔账本」里的线索，绝不吃书。
3. 仅输出合法 JSON 数组，每个元素格式：
{{
  "volume_no": {last_vol_no},
  "volume_title": "{last_vol_title}",
  "chapter_no": {start_no},
  "title": "吸睛章名（不含第X章前缀，14字以内）",
  "scene_tags": ["从 {json.dumps(CHAPTER_SCENES, ensure_ascii=False)} 中选 1~2 个"],
  "outline": "四段式细纲（120~200字）",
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
) -> Dict[str, str]:
    """Build reusable system & user prompts used by BOTH built-in DeepSeek and external Server Writing Agents."""
    target_words = int(book.get("target_words_per_chapter") or 2300)
    intensity_id = str(book.get("meme_intensity") or "medium")
    intensity_guide = MEME_INTENSITY_MAP.get(intensity_id, MEME_INTENSITY_MAP["medium"])["guide"]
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
    )

    meme_block = ""
    if intensity_id != "off" and memes:
        m_lines = []
        for idx, m in enumerate(memes[:14], 1):
            ex = f"｜例句：{m['example_dialogue']}" if m.get("example_dialogue") else ""
            m_lines.append(f"{idx}. 「{m['term']}」：{m.get('meaning', '')}{ex}")
        meme_block = (
            f"\n\n【可融入热梗素材库（来自 meme-kb，{MEME_INTENSITY_MAP[intensity_id]['name']}）】\n"
            f"融梗要求：{intensity_guide}\n"
            "注意：绝不生硬堆砌！只挑最贴合本章语境的梗自然化入主角内心 OS、系统提示、弹幕或沙雕配角对话，用完后在 JSON 的 used_meme_terms 中如实列出。\n"
            + "\n".join(m_lines)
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

请只输出一个合法 JSON 对象，格式如下：
{{
  "title": "润色后更有点击欲的本章标题（不含第X章前缀，15字以内）",
  "content": "完整章节纯文本正文（段落之间用 \\n\\n 分隔）",
  "used_meme_terms": ["本章实际自然融入正文的热梗词1", "热梗词2"]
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
    return {"memory_context": memory_ctx, "system_prompt": sys_prompt, "user_prompt": user_prompt}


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

    user_prompt = (
        f"书名：《{book.get('title', '')}》｜第 {chapter['chapter_no']} 章《{chapter.get('title', '')}》\n"
        f"已知人物清单：{json.dumps(known_chars, ensure_ascii=False)}\n"
        f"当前未回收伏笔清单：{json.dumps(open_fs, ensure_ascii=False)}\n\n"
        f"【本章正文】\n{content[:5000]}"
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
) -> Dict[str, int]:
    """Persist extracted character updates and foreshadow changes into SQLite."""
    chars_updated = 0
    fs_added = 0
    fs_resolved = 0

    for cu in (state_diff.get("character_updates") or []):
        if isinstance(cu, dict) and str(cu.get("name") or "").strip():
            upsert_character(book_id, cu, db_path=db_path)
            chars_updated += 1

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
                target_id = item.get("id")
                target_title = str(item.get("title") or "").strip()
                note = str(item.get("note") or item.get("progress") or "").strip()
            elif isinstance(item, int):
                target_id = item
            elif isinstance(item, str):
                target_title = item.strip()
            matched = None
            if target_id:
                matched = next((f for f in existing_open_for_prog if int(f["id"]) == int(target_id)), None)
            if not matched and target_title:
                matched = next((f for f in existing_open_for_prog if target_title in f["title"] or f["title"] in target_title), None)
            if matched:
                touch_foreshadow(int(matched["id"]), chapter_no, note=note, db_path=db_path)
                fs_progressed += 1

    resolved_titles = [str(t).strip() for t in (state_diff.get("resolved_foreshadows") or []) if str(t).strip()]
    if resolved_titles:
        existing_open = list_foreshadows(book_id, status="open", db_path=db_path)
        for f in existing_open:
            if any(rt in f["title"] or f["title"] in rt for rt in resolved_titles):
                update_foreshadow(
                    f["id"],
                    {"status": "resolved", "resolved_chapter": chapter_no, "last_touched_chapter": chapter_no},
                    db_path=db_path,
                )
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

    client, model = _get_client("outline", db_path=db_path)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"{memory_ctx}\n\n【待审稿章节：第 {chapter['chapter_no']} 章《{chapter.get('title','')}》】\n{content[:5500]}"},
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
