"""DeepSeek Background Librarian & Chief Editor Daemon (V3).

Capabilities (all toggleable in Settings UI, zero-network fallback when LLM key unset):
1. deepseek_auto_memory: Post-ready incremental character/ledger/milestone maintenance with strict anti-hallucination guardrails & 1-click revert log.
2. deepseek_auto_compress: Automatic 10-chapter Arc & Volume pyramid memory compression into `memory_summaries`.
3. deepseek_implicit_recall: 2nd-stage semantic recall for folded/archived entities not named explicitly in outline (5s timeout fallback).
4. deepseek_semantic_audit: Continuity (dead/ledger contradictions), unrevealed spoiler leak, Fanqie compliance & OOC audit.
5. deepseek_retention_advisor: Actionable retention & Golden-3 / packaging A/B diagnosis from Publishing Agent metrics.
"""

import hashlib
import json
import threading
from typing import Any, Dict, List, Optional

from openai import OpenAI

from app.config import DEEPSEEK_DAEMON_DEFAULTS, GENERIC_EXTRA_CHAR_NAMES
from app.db import (
    add_memory_change_log,
    add_task_log,
    detect_missing_compressions,
    find_character_by_name_or_alias,
    get_all_app_settings,
    get_book,
    get_chapter,
    is_heroine_or_core_bond_role,
    is_inactive_char_status,
    is_protagonist_role,
    list_book_metrics,
    list_chapters,
    list_characters,
    list_packaging_experiments,
    list_timeline_events,
    update_book,
    update_chapter,
    upsert_character_with_diff,
    upsert_memory_summary,
)
from app.writer import _strip_json_fences, get_runtime_context_config, get_runtime_llm_config

_book_locks_guard = threading.Lock()
_book_locks: Dict[int, threading.Lock] = {}


def _get_book_lock(book_id: int) -> threading.Lock:
    with _book_locks_guard:
        if book_id not in _book_locks:
            _book_locks[book_id] = threading.Lock()
        return _book_locks[book_id]


def get_deepseek_daemon_flags(db_path: Optional[str] = None) -> Dict[str, bool]:
    """Return effective boolean flags for all 5 DeepSeek daemon features (default all True)."""
    saved = get_all_app_settings(db_path=db_path)
    flags: Dict[str, bool] = dict(DEEPSEEK_DAEMON_DEFAULTS)
    raw = saved.get("deepseek_daemon_flags")
    if raw:
        try:
            overrides = json.loads(raw)
            if isinstance(overrides, dict):
                for k in flags:
                    if k in overrides:
                        flags[k] = bool(overrides[k])
        except Exception:
            pass
    return flags


def has_llm_configured(db_path: Optional[str] = None) -> bool:
    return bool(get_runtime_llm_config(db_path=db_path).get("api_key"))


def _call_deepseek_json(
    system_prompt: str,
    user_prompt: str,
    timeout_sec: float = 25.0,
    max_tokens: int = 1200,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Call configured DeepSeek/OpenAI-compatible endpoint expecting a JSON object."""
    cfg = get_runtime_llm_config(db_path=db_path)
    if not cfg.get("api_key"):
        raise RuntimeError("未配置 DeepSeek/LLM API Key")
    client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"], timeout=timeout_sec)
    model = cfg.get("outline_model") or "deepseek-chat"
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.2,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
    except Exception:
        # Fallback for custom OpenAI-compatible proxies that don't support response_format
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.2,
            max_tokens=max_tokens,
        )
    raw = (resp.choices[0].message.content or "").strip()
    parsed = json.loads(_strip_json_fences(raw))
    return parsed if isinstance(parsed, dict) else {}


def _is_generic_extra_name(name: str) -> bool:
    nm = str(name or "").strip()
    if len(nm) < 2 or len(nm) > 20:
        return True
    if nm in GENERIC_EXTRA_CHAR_NAMES:
        return True
    for bad in ("路人", "群众", "龙套", "保安", "服务员", "黑衣人", "蒙面人", "众人", "某人", "未知"):
        if nm == bad or (bad in nm and len(nm) <= 4):
            return True
    return False


# ---------- 1. Implicit Semantic Entity Recall (5s timeout safe fallback) ----------


def run_implicit_entity_recall(
    probe_text: str,
    folded_chars: List[Dict[str, Any]],
    resolved_foreshadows: List[Dict[str, Any]],
    db_path: Optional[str] = None,
) -> Dict[str, List[int]]:
    """2nd-stage semantic recall for folded/archived entities indirectly referenced in outline/hook."""
    flags = get_deepseek_daemon_flags(db_path=db_path)
    if not flags.get("deepseek_implicit_recall", True) or not has_llm_configured(db_path=db_path):
        return {"char_ids": [], "foreshadow_ids": []}
    if not probe_text.strip() or (not folded_chars and not resolved_foreshadows):
        return {"char_ids": [], "foreshadow_ids": []}

    char_index = [
        f"id={c['id']} {c['name']}({c.get('role','配角')}|{c.get('status','归档')}): "
        f"{'；'.join((c.get('milestones') or [])[-2:]) or str(c.get('relationships') or c.get('notes') or '')[:40]}"
        for c in folded_chars[:30]
    ]
    fs_index = [
        f"id={f['id']} {f['title']}: {str(f.get('details') or '')[:45]}"
        for f in resolved_foreshadows[:15]
    ]
    sys_p = (
        "你是网文记忆路由助手。根据本章细纲/钩子，判断下面被折叠的历史角色或已回收伏笔中，"
        "有哪些虽然没点名但被隐式暗指或剧情直接牵扯，需要解冻召回。"
        "只返回严格 JSON：{\"char_ids\": [int], \"foreshadow_ids\": [int]}。没牵扯就返回空数组，宁缺毋滥，最多选 4 个。"
    )
    user_p = (
        f"【本章细纲与钩子】\n{probe_text[:600]}\n\n"
        + ("【已折叠历史角色目录】\n" + "\n".join(char_index) + "\n\n" if char_index else "")
        + ("【已回收伏笔目录】\n" + "\n".join(fs_index) if fs_index else "")
    )
    try:
        res = _call_deepseek_json(sys_p, user_p, timeout_sec=5.0, max_tokens=200, db_path=db_path)
        valid_cids = {int(c["id"]) for c in folded_chars}
        valid_fids = {int(f["id"]) for f in resolved_foreshadows}
        cids = [int(x) for x in (res.get("char_ids") or []) if str(x).isdigit() and int(x) in valid_cids][:4]
        fids = [int(x) for x in (res.get("foreshadow_ids") or []) if str(x).isdigit() and int(x) in valid_fids][:3]
        return {"char_ids": cids, "foreshadow_ids": fids}
    except Exception:
        return {"char_ids": [], "foreshadow_ids": []}


# ---------- 2. Post-Ready Automatic Memory Maintenance + Semantic Audit + Pyramid Compression ----------


def run_post_submit_maintenance(
    book_id: int,
    chapter_id: int,
    agent_already_updated_chars: Optional[List[str]] = None,
    force: bool = False,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Unified single-pass DeepSeek background maintenance after chapter becomes `ready`."""
    flags = get_deepseek_daemon_flags(db_path=db_path)
    want_memory = bool(flags.get("deepseek_auto_memory", True))
    want_audit = bool(flags.get("deepseek_semantic_audit", True))
    want_compress = bool(flags.get("deepseek_auto_compress", True))
    if not (want_memory or want_audit or want_compress) or not has_llm_configured(db_path=db_path):
        return {"ok": True, "skipped": True, "reason": "disabled_or_no_llm_key"}

    lock = _get_book_lock(book_id)
    with lock:
        book = get_book(book_id, db_path=db_path)
        ch = get_chapter(chapter_id, db_path=db_path)
        if not book or not ch or not str(ch.get("content") or "").strip():
            return {"ok": False, "skipped": True, "reason": "missing_book_or_content"}

        content = str(ch["content"])
        ch_no = int(ch["chapter_no"])
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        all_book_chs = list_chapters(book_id, db_path=db_path)
        max_written_ch_no = max(
            (int(c["chapter_no"]) for c in all_book_chs if str(c.get("content") or "").strip()),
            default=ch_no,
        )
        # #13 Prevent time-travel false positives when re-submitting/polishing historical chapters (ch_no < max_written)
        is_historical_recheck = ch_no < max_written_ch_no
        if is_historical_recheck:
            want_memory = False
        missing_comp = detect_missing_compressions(book_id, db_path=db_path) if want_compress else []

        if (not force) and ch.get("memory_synced_hash") == content_hash and not missing_comp:
            return {"ok": True, "skipped": True, "reason": "unchanged_content_hash"}

        before_snapshot: Dict[str, Any] = {"updated_characters": []}
        after_snapshot: Dict[str, Any] = {"updated_char_ids": [], "created_char_ids": [], "created_summary_ids": [], "stats_diff": []}
        change_notes: List[str] = []
        audit_result: Dict[str, Any] = {}

        # Part A: Single-call Memory Maintenance + Semantic Audit
        ctx_cfg = get_runtime_context_config(db_path=db_path)
        read_chars_cap = ctx_cfg["deepseek_chapter_read_chars"]
        out_tokens_cap = ctx_cfg["deepseek_max_output_tokens"]
        max_char_briefs = min(60, max(35, int(ctx_cfg["memory_context_max_chars"] / 250)))
        if (want_memory or want_audit) and (force or ch.get("memory_synced_hash") != content_hash):
            chars = list_characters(book_id, db_path=db_path)
            tl_unrevealed = [e for e in list_timeline_events(book_id, db_path=db_path) if not e.get("revealed")][-10:]
            if is_historical_recheck:
                # Historical-safe mode: strip terminal death/jailed/retired & future realm from archive snapshot to prevent time-travel false alarms
                char_briefs = [
                    {
                        "id": c["id"],
                        "name": c["name"],
                        "role": c["role"],
                        "tier": c["tier"],
                        "aliases": c["aliases"],
                    }
                    for c in chars[:max_char_briefs]
                ]
            else:
                char_briefs = [
                    {
                        "id": c["id"],
                        "name": c["name"],
                        "role": c["role"],
                        "tier": c["tier"],
                        "status": c["status"],
                        "aliases": c["aliases"],
                        "items_or_abilities": str(c.get("items_or_abilities") or "")[:300],
                        "affinity": c.get("affinity", -1),
                        "affinity_type": c.get("affinity_type", "romance"),
                        "affinity_stage": c.get("affinity_stage", ""),
                        "stats_json": c["stats_json"],
                        "milestones": c["milestones"][-2:],
                    }
                    for c in chars[:max_char_briefs]
                ]
            tl_briefs = [
                {"chapter_no": e["chapter_no"], "reader_known": e["reader_known"][:60], "author_truth": e["author_truth"][:100]}
                for e in tl_unrevealed
            ]
            already_list = [str(x).strip() for x in (agent_already_updated_chars or []) if str(x).strip()]

            combat_mode = str(book.get("combat_mode") or "combat").strip().lower()
            track_audit_hint = (
                "【有打斗战力轨（combat）重点审计】检查是否出现跨大境界零代价轻松秒杀多名强敌、单方面无脑碾压清屏、战斗缺乏紧迫感，或主角因金手指自大张扬装逼 OOC（命中写入 ooc_notes 或 continuity_issues）。"
                if combat_mode == "combat"
                else "【无打斗智斗轨（non_combat）重点审计】检查是否出现金手指一键躺赢无博弈、反派强行降智送脸，或主角因金手指张扬自傲 OOC（命中写入 ooc_notes）。"
            )
            hist_audit_hint = (
                f"\n【⚠️ 历史旧章安全模式（第{ch_no}章 < 当前最新第{max_written_ch_no}章）】"
                "本章属于早期历史章润色重提！严禁拿后期才发生的角色死亡/入狱/退场/境界突破去倒查本章，continuity_issues 必须返回空数组 []，character_updates 返回空数组 []；仅做合规、剧透与人设文风检查。"
                if is_historical_recheck
                else ""
            )
            sys_p = (
                "你是番茄长篇网文的后端「记忆管家 + 质检总编」。请通读本章正文并对照既有档案，输出严格 JSON：\n"
                "{\n"
                '  "chapter_summary": "若原文尚未有摘要，给100字以内客观剧情摘要，否则留空",\n'
                '  "character_updates": [\n'
                '    {"name": "精准人名", "role": "主角/配角/反派", "tier": "supporting或archived(禁止对core降级)", '
                '"status": "严格英文枚举：active/dormant/injured/jailed/dead/retired", "aliases": ["新外号"], '
                '"location": "", "realm_or_level": "", '
                '"items_or_abilities": "若角色原字段冗长(>120字)或道具/能力变更，请去重瘦身仅保留当前有效能力、核心道具与关键身份(严格<=180字，剥离历史过程战绩)，无变化则留空", '
                '"affinity_type": "romance(暧昧亲密)/bond(兄弟师徒盟友羁绊)/rivalry(反派仇恨敌意)，无变化留空", '
                '"affinity_delta": 0, "affinity_stage": "仅当与主角关系有明显升温/吃醋/结义/结仇变化时给 -15~+15 增减与阶段描述，否则填0和空字符串", '
                '"stats_patch": {"key": "新值或null表示已消耗"}, "milestone": "25字以内关键恩怨/变化"}\n'
                "  ],\n"
                '  "audit": {\n'
                '    "status": "clean 或 warning 或 alert",\n'
                '    "continuity_issues": ["死人复活/数值矛盾/设定吃书，无则空数组"],\n'
                '    "spoiler_risks": ["提前剧透了未揭晓幕后真相，无则空数组"],\n'
                '    "compliance_warnings": ["番茄敏感涉政低俗风险，无则空数组"],\n'
                '    "ooc_notes": ["主角或核心角色明显人设崩塌/自大张扬/无脑碾压，无则空数组"]\n'
                "  }\n"
                "}\n"
                "严禁把路人甲/保安/服务员/黑衣人等泛称龙套加入 character_updates；仅提取真正有姓名且有状态变化的角色。\n"
                "【亲密度/关系值铁律】1) 严禁给本书视角核心「主角」本人（is_protagonist=true 或 role=主角）输出 affinity_delta / affinity_stage（恒填 0 与空字符串）；注意女频书的恋爱对象「男主」及其亲友允许正常记录亲密度，切勿误锁！"
                "2) 对于档案中 affinity == -1（未开启追踪）的普通配角或反派，默认保持 affinity_delta: 0 与空 affinity_stage，不自动新开亲密度条；仅对已有亲密度（affinity >= 0）或明确标注为女主/核心羁绊的角色才输出关系增减。\n"
                + track_audit_hint
                + hist_audit_hint
            )
            user_p = (
                f"【书名】《{book['title']}》第{ch_no}章《{ch['title']}》\n"
                f"【写稿Agent已显式更新过的角色（请勿推翻，仅补充遗漏）】{json.dumps(already_list, ensure_ascii=False)}\n"
                f"【既有角色档案】\n{json.dumps(char_briefs, ensure_ascii=False)}\n"
                f"【未揭晓双时间线真相（严禁正文提前剧透）】\n{json.dumps(tl_briefs, ensure_ascii=False)}\n"
                f"【本章正文】\n{content[:read_chars_cap]}"
            )
            try:
                res = _call_deepseek_json(sys_p, user_p, timeout_sec=35.0, max_tokens=out_tokens_cap, db_path=db_path)
            except Exception as exc:
                add_task_log("deepseek_memory_daemon", "error", f"第{ch_no}章记忆管家调用失败（已静默降级）：{exc}")
                return {"ok": False, "error": str(exc)}

            raw_audit = res.get("audit") if isinstance(res.get("audit"), dict) else {}
            audit_result = {
                "status": str(raw_audit.get("status") or "clean"),
                "historical_safe_mode": bool(is_historical_recheck),
                # Deterministically drop terminal-state continuity alarms on historical re-checks (#13)
                "continuity_issues": [] if is_historical_recheck else [str(x)[:160] for x in (raw_audit.get("continuity_issues") or []) if str(x).strip()][:6],
                "spoiler_risks": [str(x)[:160] for x in (raw_audit.get("spoiler_risks") or []) if str(x).strip()][:4],
                "compliance_warnings": [str(x)[:160] for x in (raw_audit.get("compliance_warnings") or []) if str(x).strip()][:4],
                "ooc_notes": [str(x)[:160] for x in (raw_audit.get("ooc_notes") or []) if str(x).strip()][:4],
            }

            if want_memory:
                # Optional summary fill when chapter lacks one
                if not str(ch.get("summary") or "").strip() and str(res.get("chapter_summary") or "").strip():
                    update_chapter(chapter_id, {"summary": str(res["chapter_summary"]).strip()[:240]}, db_path=db_path)

                seen_updated_ids = set()
                for cu in (res.get("character_updates") or []):
                    if not isinstance(cu, dict):
                        continue
                    cname = str(cu.get("name") or "").strip()[:40]
                    if not cname:
                        continue
                    existing = find_character_by_name_or_alias(book_id, cname, db_path=db_path)

                    # Guardrail 1: Filter generic background extras before creating brand-new rows
                    if not existing and _is_generic_extra_name(cname):
                        continue

                    safe_cu = dict(cu)
                    eff_role = str((existing or {}).get("role") or safe_cu.get("role") or "").strip()
                    in_role = str(safe_cu.get("role") or "").strip()

                    # Guardrail 4a: Never write affinity / affinity_stage for the true protagonist (explicit flag or exact protagonist role)
                    if bool((existing or {}).get("is_protagonist")) or is_protagonist_role(eff_role) or is_protagonist_role(in_role):
                        for _ak in ("affinity", "affinity_delta", "affinity_type", "affinity_stage"):
                            safe_cu.pop(_ak, None)
                    # Guardrail 4b: Do NOT auto-open affinity bar on untracked (affinity == -1) ordinary supporting/villain characters;
                    # only update if already tracked (affinity >= 0) or explicitly tagged as heroine / core bond character
                    elif existing:
                        cur_aff = int(existing.get("affinity", -1))
                        if cur_aff < 0 and not (is_heroine_or_core_bond_role(eff_role) or is_heroine_or_core_bond_role(in_role)):
                            for _ak in ("affinity", "affinity_delta", "affinity_type", "affinity_stage"):
                                safe_cu.pop(_ak, None)
                    else:
                        if not is_heroine_or_core_bond_role(in_role):
                            for _ak in ("affinity", "affinity_delta", "affinity_type", "affinity_stage"):
                                safe_cu.pop(_ak, None)

                    if existing:
                        # Guardrail 2: FORBID auto-archiving or marking dead/jailed/retired on tier='core' characters!
                        if existing.get("tier") == "core":
                            req_tier = str(safe_cu.get("tier") or "").strip().lower()
                            req_status = str(safe_cu.get("status") or "").strip()
                            if req_tier == "archived" or is_inactive_char_status(req_status):
                                audit_result["continuity_issues"].append(
                                    f"[已拦截自动改态] AI 疑似判定核心角色「{existing['name']}」状态变为 {req_status or req_tier}，核心角色受保护未自动修改，请人工确认"
                                )
                                audit_result["status"] = "alert"
                                safe_cu.pop("tier", None)
                                safe_cu.pop("status", None)
                            elif req_tier == "supporting":
                                safe_cu.pop("tier", None)

                        # Guardrail 3: Never clobber existing rich non-empty personality/appearance/notes
                        for rich_k in ("personality", "appearance", "notes"):
                            if existing.get(rich_k):
                                safe_cu.pop(rich_k, None)

                        # Enforce <= 180-char slimming cap on items_or_abilities when DeepSeek refreshes it
                        if isinstance(safe_cu.get("items_or_abilities"), str) and safe_cu["items_or_abilities"].strip():
                            safe_cu["items_or_abilities"] = safe_cu["items_or_abilities"].strip()[:180]
                        elif len(str(existing.get("items_or_abilities") or "")) > 240:
                            safe_cu["items_or_abilities"] = str(existing["items_or_abilities"]).strip()[:180]

                        if existing["id"] not in seen_updated_ids:
                            before_snapshot["updated_characters"].append(existing)
                            seen_updated_ids.add(existing["id"])
                        safe_cu["name"] = existing["name"]
                        updated_char, sdiffs = upsert_character_with_diff(book_id, safe_cu, chapter_no=ch_no, db_path=db_path)
                        after_snapshot["updated_char_ids"].append(updated_char["id"])
                        for d in sdiffs:
                            after_snapshot["stats_diff"].append({"character": updated_char["name"], **d})
                        change_notes.append(f"更新角色「{updated_char['name']}」")
                    else:
                        # Brand new character
                        if str(safe_cu.get("tier") or "").strip().lower() == "core":
                            safe_cu["tier"] = "supporting"
                        new_char, sdiffs = upsert_character_with_diff(book_id, safe_cu, chapter_no=ch_no, db_path=db_path)
                        after_snapshot["created_char_ids"].append(new_char["id"])
                        for d in sdiffs:
                            after_snapshot["stats_diff"].append({"character": new_char["name"], **d})
                        change_notes.append(f"新增角色「{new_char['name']}」")

            # Recompute audit status cleanly
            if audit_result["continuity_issues"] or audit_result["spoiler_risks"] or audit_result["compliance_warnings"]:
                audit_result["status"] = "alert"
            elif audit_result["ooc_notes"]:
                audit_result["status"] = "warning"
            else:
                audit_result["status"] = "clean"

            ch_patch: Dict[str, Any] = {"memory_synced_hash": content_hash}
            if want_audit:
                ch_patch["ai_audit_json"] = audit_result
            update_chapter(chapter_id, ch_patch, db_path=db_path)

        # Part B: Automatic 10-Chapter Arc / Volume Pyramid Compression (cap 2 blocks per call)
        compressed_items: List[Dict[str, Any]] = []
        if want_compress and missing_comp:
            all_chs = list_chapters(book_id, db_path=db_path)
            for item in missing_comp[:2]:
                s_ch, e_ch = int(item["start_chapter"]), int(item["end_chapter"])
                scope = item["scope"]
                vol_no = int(item.get("volume_no") or 1)
                slice_chs = [c for c in all_chs if s_ch <= int(c["chapter_no"]) <= e_ch and c.get("content")]
                if not slice_chs:
                    continue
                digest_lines = [
                    f"第{c['chapter_no']}章《{c['title']}》：{c.get('summary') or str(c.get('content') or '')[:180]}"
                    for c in slice_chs
                ]
                comp_sys = (
                    "你是网文长篇记忆压缩专家。请将以下章节压缩为高密度阶段摘要，输出严格 JSON：\n"
                    '{"summary": "200~320字精炼剧情遗产摘要（主线推进、核心胜负、地图/势力变化、永久收获）", '
                    '"key_changes": {"map_changes": "...", "retired_or_dead": [...], "permanent_gains": [...]}}'
                )
                comp_user = (
                    f"【书名】《{book['title']}》｜类型：{scope}（第{vol_no}卷 第{s_ch}~{e_ch}章）\n"
                    + "\n".join(digest_lines)
                )
                try:
                    cres = _call_deepseek_json(comp_sys, comp_user, timeout_sec=25.0, max_tokens=700, db_path=db_path)
                    sum_txt = str(cres.get("summary") or "").strip()
                    if sum_txt:
                        saved_sum = upsert_memory_summary(
                            book_id,
                            {
                                "scope": scope,
                                "volume_no": vol_no,
                                "start_chapter": s_ch,
                                "end_chapter": e_ch,
                                "summary": sum_txt,
                                "key_changes_json": cres.get("key_changes") if isinstance(cres.get("key_changes"), dict) else {},
                            },
                            db_path=db_path,
                        )
                        compressed_items.append(saved_sum)
                        after_snapshot["created_summary_ids"].append(saved_sum["id"])
                        change_notes.append(f"生成 {scope.upper()} 摘要（第{s_ch}~{e_ch}章）")
                except Exception:
                    continue

        log_entry = None
        if change_notes:
            summary_line = f"第{ch_no}章自动维护：" + "；".join(change_notes[:8])
            log_entry = add_memory_change_log(
                book_id=book_id,
                chapter_id=chapter_id,
                chapter_no=ch_no,
                source="deepseek_auto",
                summary=summary_line,
                before_snapshot=before_snapshot,
                after_snapshot=after_snapshot,
                db_path=db_path,
            )
            add_task_log("deepseek_memory_daemon", "success", f"《{book['title']}》{summary_line}")

        return {
            "ok": True,
            "skipped": False,
            "changes": change_notes,
            "log_id": log_entry["id"] if log_entry else None,
            "compressed_count": len(compressed_items),
            "audit": audit_result,
        }


# ---------- 3. Style Anchor Extraction & Retention Diagnosis ----------


def extract_book_style_anchor(book_id: int, db_path: Optional[str] = None) -> Dict[str, Any]:
    """Ask DeepSeek to extract a 350~450 char verbatim native style anchor from top chapters."""
    book = get_book(book_id, db_path=db_path)
    if not book:
        raise ValueError("未找到该书籍")
    chapters = [c for c in list_chapters(book_id, db_path=db_path) if str(c.get("content") or "").strip()]
    if not chapters:
        raise ValueError("该书尚无正文，无法提炼文风锚点")

    # Prefer Golden-3 or highest quality score chapters
    ranked = sorted(
        chapters,
        key=lambda c: (0 if int(c["chapter_no"]) <= 3 else 1, -int((c.get("quality_report") or {}).get("score") or 0), int(c["chapter_no"])),
    )[:3]
    samples = "\n\n---\n\n".join(f"【第{c['chapter_no']}章《{c['title']}》】\n{str(c['content'])[:1800]}" for c in ranked)

    sys_p = (
        "你是番茄小说首席文风总监。请从以下作者原生章节片段中，直接摘选（可微调衔接但保持原汁原味）"
        "最能代表本书主角口癖、对话密度、爽点吐槽节奏和画面感的 350~450 字「原生文风锚点样本」。"
        '返回严格 JSON：{"style_anchor": "350~450字样本正文", "voice_notes": "一句总结本书文风精髓"}'
    )
    res = _call_deepseek_json(sys_p, f"【书名】《{book['title']}》({book['genre']})\n\n{samples}", timeout_sec=25.0, max_tokens=900, db_path=db_path)
    anchor = str(res.get("style_anchor") or "").strip()[:1000]
    if not anchor:
        raise ValueError("未能从正文提炼出有效文风锚点")
    updated = update_book(book_id, {"style_anchor": anchor}, db_path=db_path)
    return {"ok": True, "style_anchor": anchor, "voice_notes": str(res.get("voice_notes") or ""), "book": updated}


def generate_retention_diagnosis(book_id: int, db_path: Optional[str] = None) -> Dict[str, Any]:
    """DeepSeek actionable retention & packaging A/B advisor based on Publishing Agent metrics + Golden-3 prose."""
    book = get_book(book_id, db_path=db_path)
    if not book:
        raise ValueError("未找到该书籍")
    metrics = list_book_metrics(book_id, limit=14, db_path=db_path)
    packaging = list_packaging_experiments(book_id, limit=10, db_path=db_path)
    chapters = [c for c in list_chapters(book_id, db_path=db_path) if str(c.get("content") or "").strip()][:3]
    g3_text = "\n\n".join(f"【第{c['chapter_no']}章《{c['title']}》】\n{str(c['content'])[:1200]}" for c in chapters)

    sys_p = (
        "你是番茄小说金牌运营编辑，精通首秀留存、黄金三章完读率与书名简介转化。请输出严格 JSON：\n"
        "{\n"
        '  "verdict": "建议提权加更 / 保持观察 / 急需调优黄金三章 / 建议止损换题材",\n'
        '  "diagnosis_summary": "150字内核心归因诊断",\n'
        '  "golden_three_fixes": ["具体到第几章前几段的可执行改稿建议（3条）"],\n'
        '  "packaging_proposals": [\n'
        '    {"title": "高点击番茄风书名", "blurb": "120字高转化简介", "angle": "卖点切入角度"}\n'
        "  ]\n"
        "}"
    )
    user_p = (
        f"【书名】《{book['title']}》｜题材：{book['genre']}｜当前简介：{book.get('blurb', '')}\n"
        f"【近14日番茄实盘留存数据】\n{json.dumps(metrics, ensure_ascii=False)}\n"
        f"【历史包装 A/B 记录】\n{json.dumps(packaging, ensure_ascii=False)}\n"
        f"【黄金三章前段抽样】\n{g3_text or '（暂无正文）'}"
    )
    out_cap = max(1500, get_runtime_context_config(db_path=db_path)["deepseek_max_output_tokens"])
    res = _call_deepseek_json(sys_p, user_p, timeout_sec=35.0, max_tokens=out_cap, db_path=db_path)
    return {
        "ok": True,
        "book_id": book_id,
        "verdict": str(res.get("verdict") or "保持观察"),
        "diagnosis_summary": str(res.get("diagnosis_summary") or ""),
        "golden_three_fixes": [str(x) for x in (res.get("golden_three_fixes") or [])][:5],
        "packaging_proposals": res.get("packaging_proposals") if isinstance(res.get("packaging_proposals"), list) else [],
        "metrics_count": len(metrics),
    }
