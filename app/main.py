"""FastAPI application for Fanqie AI Webnovel Writing Studio (fanqie-novel-studio)."""

import copy
import hashlib
import hmac
import io
import json
import re
import threading
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import (
    AGENT_PERMISSION_CATALOG,
    AI_WEBNOVEL_CLICHES,
    BANNED_OVERUSED_NAMES,
    BOOK_MODES,
    CHAPTER_SCENES,
    COMBAT_MODES,
    COMIC_ONOMATOPOEIA_LINE_PATTERN,
    COVER_STYLES,
    CROSS_CHAPTER_TICS,
    DEFAULT_GLOBAL_WRITING_RULES,
    ELONGATED_DASH_PATTERN,
    GLOBAL_COMBAT_TRACK_RULES,
    GLOBAL_NON_COMBAT_TRACK_RULES,
    MEME_DENSITY_LEVELS,
    MEME_INTENSITY_LEVELS,
    NOVEL_GENRES,
    ONOMATOPOEIA_DASH_PATTERN,
    REPEATED_BANG_SFX_PATTERN,
    infer_default_combat_mode,
    now_iso,
    settings,
)
from app import cover as cover_mod
from app.cover import generate_ai_cover, render_book_cover, save_uploaded_book_cover
from app.db import (
    add_packaging_experiment,
    add_task_log,
    backfill_book_character_memory,
    backup_database,
    create_book,
    create_foreshadow,
    create_timeline_event,
    delete_book,
    delete_chapter,
    delete_character,
    delete_faction,
    delete_foreshadow,
    delete_memory_summary,
    delete_skill_preset,
    delete_timeline_event,
    delete_volume,
    detect_missing_compressions,
    get_all_app_settings,
    get_book,
    get_chapter,
    get_chapter_revision,
    get_matrix_overview,
    get_next_unwritten_chapter,
    get_skill_preset,
    init_db,
    list_book_metrics,
    list_books,
    list_chapter_revisions,
    list_chapters,
    list_characters,
    list_factions,
    list_foreshadows,
    list_memory_change_logs,
    list_memory_summaries,
    list_packaging_experiments,
    list_skill_presets,
    list_task_logs,
    list_timeline_events,
    list_volumes,
    mark_chapters_published_batch,
    query_publish_queue,
    revert_memory_change_log,
    save_chapter_revision,
    delete_app_setting,
    set_app_settings,
    update_book,
    update_chapter,
    update_character,
    update_faction,
    update_foreshadow,
    update_memory_summary,
    update_timeline_event,
    update_volume,
    update_volume_by_no,
    upgrade_default_skill_presets,
    upsert_book_metrics,
    upsert_chapter,
    upsert_character,
    upsert_faction,
    upsert_memory_summary,
    upsert_skill_preset,
    upsert_volume,
)
from app.memory_daemon import (
    extract_book_style_anchor,
    generate_retention_diagnosis,
    get_deepseek_daemon_flags,
    has_llm_configured,
    run_implicit_entity_recall,
    run_post_submit_maintenance,
)
from app.meme_bridge import (
    fetch_memes_for_chapter,
    fetch_pinned_memes_for_agent,
    get_runtime_meme_kb_config,
    test_meme_kb_connection,
    update_meme_study_note_via_bridge,
)
from app.writer import (
    SKIP_LEAD_CHARS,
    STYLE_RADAR_ANNOUNCER_ENDING_PATTERN,
    STYLE_RADAR_CONTRAST_PATTERNS,
    STYLE_RADAR_CORP_JARGON_WORDS,
    STYLE_RADAR_GROUP_WORDS,
    STYLE_RADAR_HYPERBOLE_WORDS,
    STYLE_RADAR_MEME_CLICHE_WORDS,
    STYLE_RADAR_OPENING_WEATHER_PATTERN,
    analyze_pacing_and_foreshadows,
    apply_state_diff_to_db,
    build_chapter_writing_prompts,
    check_title_pattern_warnings,
    compute_book_word_bounds,
    deconstruct_reference_to_skill,
    deep_review_chapter,
    detect_markdown_artifacts,
    estimate_chapter_emotion,
    evaluate_chapter_quality,
    extract_chapter_opening,
    extract_chapter_state_diff,
    generate_book_blueprint,
    generate_next_outlines,
    get_runtime_context_config,
    get_runtime_llm_config,
    normalize_fanqie_mobile_paragraphs,
    revise_chapter_content,
    test_llm_connection,
    write_chapter_with_memory,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _make_admin_token(password: str) -> str:
    return hmac.new(password.encode("utf-8"), b"fanqie-novel-studio-v1", hashlib.sha256).hexdigest()


def _get_runtime_keys() -> Dict[str, str]:
    saved = get_all_app_settings()
    legacy = (saved.get("api_key") or settings.API_KEY or "").strip()
    writer = (saved.get("writer_api_key") or settings.WRITER_API_KEY or "").strip()
    publisher = (saved.get("publisher_api_key") or settings.PUBLISHER_API_KEY or "").strip()
    return {"legacy": legacy, "writer": writer, "publisher": publisher}


def _mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "*" * len(val)
    return f"{val[:4]}****{val[-4:]}"


def _is_admin_credentials(x_admin_token: Optional[str], authorization: Optional[str]) -> bool:
    if not settings.ADMIN_PASSWORD:
        return True
    expected = _make_admin_token(settings.ADMIN_PASSWORD)
    if x_admin_token and hmac.compare_digest(x_admin_token, expected):
        return True
    if authorization and authorization.startswith("Bearer "):
        bearer = authorization[7:].strip()
        if hmac.compare_digest(bearer, settings.ADMIN_PASSWORD) or hmac.compare_digest(bearer, expected):
            return True
    return False


def _extract_bearer(authorization: Optional[str]) -> str:
    if authorization and authorization.startswith("Bearer "):
        return authorization[7:].strip()
    return ""


def verify_read_auth(
    x_admin_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> None:
    """Safe read-only access: Admin OR Writing Agent OR Publishing Agent OR legacy API key."""
    if _is_admin_credentials(x_admin_token, authorization):
        return
    bearer = _extract_bearer(authorization)
    if bearer:
        keys = _get_runtime_keys()
        for k in (keys["writer"], keys["publisher"], keys["legacy"]):
            if k and hmac.compare_digest(bearer, k):
                return
    raise HTTPException(status_code=401, detail="未登录或 API 凭证无效")


def verify_writer_auth(
    x_admin_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> None:
    """Least-privilege auth for Server Writing Agent: Admin OR writer_api_key (falls back to legacy api_key only if writer_api_key is unset)."""
    if _is_admin_credentials(x_admin_token, authorization):
        return
    bearer = _extract_bearer(authorization)
    if bearer:
        keys = _get_runtime_keys()
        effective_writer = keys["writer"] or keys["legacy"]
        if effective_writer and hmac.compare_digest(bearer, effective_writer):
            return
    raise HTTPException(status_code=401, detail="需要管理员或写稿 Agent 专用凭证 (writer_api_key)")


def verify_publisher_auth(
    x_admin_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> None:
    """Least-privilege auth for Fanqie Publishing Agent: Admin OR publisher_api_key (falls back to legacy api_key only if publisher_api_key is unset)."""
    if _is_admin_credentials(x_admin_token, authorization):
        return
    bearer = _extract_bearer(authorization)
    if bearer:
        keys = _get_runtime_keys()
        effective_pub = keys["publisher"] or keys["legacy"]
        if effective_pub and hmac.compare_digest(bearer, effective_pub):
            return
    raise HTTPException(status_code=401, detail="需要管理员或番茄发布 Agent 专用凭证 (publisher_api_key)")


def get_effective_agent_permissions() -> Dict[str, bool]:
    perms: Dict[str, bool] = {str(p["id"]): bool(p["default"]) for p in AGENT_PERMISSION_CATALOG}
    saved = get_all_app_settings()
    raw = saved.get("agent_permissions")
    if raw:
        try:
            overrides = json.loads(raw)
            if isinstance(overrides, dict):
                for k, v in overrides.items():
                    if k in perms:
                        perms[k] = bool(v)
        except Exception:
            pass
    return perms


def require_writer_perm(perm_id: str):
    """Granular permission guard for Writing Agent: Admin always passes; valid writer_api_key checks toggleable perm_id."""

    def _dep(
        x_admin_token: Optional[str] = Header(default=None),
        authorization: Optional[str] = Header(default=None),
    ) -> None:
        if _is_admin_credentials(x_admin_token, authorization):
            return
        bearer = _extract_bearer(authorization)
        if bearer:
            keys = _get_runtime_keys()
            effective_writer = keys["writer"] or keys["legacy"]
            if effective_writer and hmac.compare_digest(bearer, effective_writer):
                if get_effective_agent_permissions().get(perm_id, False):
                    return
                raise HTTPException(
                    status_code=403,
                    detail=f"写稿 Agent 权限「{perm_id}」未开启，请管理员在「⚙️ 设置」中勾选放行",
                )
        raise HTTPException(status_code=401, detail="需要管理员或写稿 Agent 专用凭证 (writer_api_key)")

    return _dep


def require_publisher_perm(perm_id: str):
    """Granular permission guard for Publishing Agent: Admin always passes; valid publisher_api_key checks toggleable perm_id."""

    def _dep(
        x_admin_token: Optional[str] = Header(default=None),
        authorization: Optional[str] = Header(default=None),
    ) -> None:
        if _is_admin_credentials(x_admin_token, authorization):
            return
        bearer = _extract_bearer(authorization)
        if bearer:
            keys = _get_runtime_keys()
            effective_pub = keys["publisher"] or keys["legacy"]
            if effective_pub and hmac.compare_digest(bearer, effective_pub):
                if get_effective_agent_permissions().get(perm_id, False):
                    return
                raise HTTPException(
                    status_code=403,
                    detail=f"发布 Agent 权限「{perm_id}」未开启，请管理员在「⚙️ 设置」中勾选放行",
                )
        raise HTTPException(status_code=401, detail="需要管理员或番茄发布 Agent 专用凭证 (publisher_api_key)")

    return _dep


def verify_admin_auth(
    x_admin_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
) -> None:
    if _is_admin_credentials(x_admin_token, authorization):
        return
    raise HTTPException(status_code=401, detail="需要管理员权限，请先登录")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="番茄 AI 网文创作工作台",
    description="专为番茄小说打造的 AI 网文 IDE：联动 meme-kb 热梗中台 + 防吃书长程记忆 + 去 AI 味质检门禁 + 发布队列 API。",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Background Job Runner (Prevents Cloudflare 524 Timeout) ----------

_jobs_lock = threading.Lock()
_jobs: Dict[str, Dict[str, Any]] = {}


def _run_job(job_id: str, kind: str, fn: Callable[[], Dict[str, Any]]) -> None:
    try:
        res = fn()
        ok = bool(res.get("ok", True))
        with _jobs_lock:
            _jobs[job_id] = {
                "job_id": job_id,
                "kind": kind,
                "status": "success" if ok else "failed",
                "summary": res.get("summary") or ("执行完成" if ok else "执行失败"),
                "result": res,
            }
    except Exception as e:
        with _jobs_lock:
            _jobs[job_id] = {
                "job_id": job_id,
                "kind": kind,
                "status": "failed",
                "summary": f"任务执行失败：{e}",
                "result": {"ok": False, "error": str(e)},
            }


def _enqueue_job(bg: BackgroundTasks, kind: str, start_summary: str, fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    with _jobs_lock:
        _jobs[job_id] = {
            "job_id": job_id,
            "kind": kind,
            "status": "running",
            "summary": start_summary,
            "result": None,
        }
        if len(_jobs) > 80:
            oldest = next(iter(_jobs))
            if oldest != job_id:
                _jobs.pop(oldest, None)
    bg.add_task(_run_job, job_id, kind, fn)
    return {"ok": True, "accepted": True, "job_id": job_id, "status": "running", "summary": start_summary}


# ---------- Pydantic Schemas ----------


class LoginReq(BaseModel):
    password: str


class SettingsUpdateReq(BaseModel):
    llm_api_key: Optional[str] = None
    llm_base_url: Optional[str] = None
    llm_outline_model: Optional[str] = None
    llm_write_model: Optional[str] = None
    memory_context_max_chars: Optional[int] = None
    deepseek_chapter_read_chars: Optional[int] = None
    deepseek_max_output_tokens: Optional[int] = None
    meme_kb_url: Optional[str] = None
    meme_kb_api_key: Optional[str] = None
    meme_curated_only: Optional[bool] = None
    writer_api_key: Optional[str] = None
    publisher_api_key: Optional[str] = None
    api_key: Optional[str] = None
    author_name: Optional[str] = None
    public_domain: Optional[str] = None
    image_api_key: Optional[str] = None
    image_base_url: Optional[str] = None
    image_model: Optional[str] = None
    agent_permissions: Optional[Dict[str, bool]] = None
    deepseek_daemon_flags: Optional[Dict[str, bool]] = None


class GlobalRulesReq(BaseModel):
    global_writing_rules: str = ""


class SkillUpsertReq(BaseModel):
    id: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=60)
    desc: str = ""
    rules_markdown: str = ""
    genres: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)
    category: str = "primary"  # "primary" (通用/主赛道) | "addon" (附加叠加)


def _get_global_writing_rules() -> str:
    saved = get_all_app_settings()
    if "global_writing_rules" in saved:
        return str(saved["global_writing_rules"] or "").strip()
    return DEFAULT_GLOBAL_WRITING_RULES.strip()


def _is_custom_global_writing_rules() -> bool:
    saved = get_all_app_settings()
    if "global_writing_rules" not in saved:
        return False
    return str(saved.get("global_writing_rules") or "").strip() != DEFAULT_GLOBAL_WRITING_RULES.strip()


def _compose_book_skill_rules(
    skill_preset_id: str,
    extra_skill_ids: Optional[List[str]] = None,
    combat_mode: str = "combat",
) -> str:
    """Per-book dynamic Skill layers ONLY (Dual-Track + Primary Book Skill + Extra Stacked Skills)."""
    parts: List[str] = []
    track_rules = GLOBAL_COMBAT_TRACK_RULES if str(combat_mode or "combat").strip().lower() == "combat" else GLOBAL_NON_COMBAT_TRACK_RULES
    parts.append(track_rules.strip())

    ordered_ids: List[str] = []
    for sid in [skill_preset_id, *(extra_skill_ids or [])]:
        s = str(sid or "").strip()
        if s and s not in ordered_ids:
            ordered_ids.append(s)

    for idx, sid in enumerate(ordered_ids):
        preset = get_skill_preset(sid)
        if preset and str(preset.get("rules_markdown") or "").strip():
            prefix = "【主赛道 Skill】" if idx == 0 else f"【附加叠加 Skill #{idx}：{preset.get('name', sid)}】"
            parts.append(f"{prefix}\n{preset['rules_markdown'].strip()}")
    return "\n\n".join(parts)


def _compose_skill_rules(
    skill_preset_id: str,
    extra_skill_ids: Optional[List[str]] = None,
    combat_mode: str = "combat",
) -> str:
    """4-layer non-overwriting Skill composition: Universal Global Rules + Dual-Track Global Rules + Primary Book Skill + Extra Stacked Skills."""
    parts: List[str] = []
    global_rules = _get_global_writing_rules()
    if global_rules:
        parts.append(global_rules)
    book_rules = _compose_book_skill_rules(skill_preset_id, extra_skill_ids, combat_mode=combat_mode)
    if book_rules:
        parts.append(book_rules)
    return "\n\n".join(parts)


class BookWizardReq(BaseModel):
    premise: str = Field(..., min_length=5, max_length=2000)
    mode: str = "serial"  # serial | short_story
    genre: str = "都市脑洞"
    skill_preset_id: str = "fanqie_brainhole"
    extra_skill_ids: List[str] = Field(default_factory=list)
    combat_mode: Optional[str] = None
    min_emotion: Optional[int] = Field(default=None, ge=-5, le=-1)
    meme_intensity: str = "medium"
    meme_density: Optional[str] = None
    target_words_per_chapter: int = Field(default=2300, ge=500, le=10000)
    min_words_per_chapter: int = Field(default=0, ge=0, le=10000)
    max_words_per_chapter: int = Field(default=0, ge=0, le=15000)
    climax_max_words_bonus: int = Field(default=150, ge=0, le=1000)
    signing_target_words: int = Field(default=150000, ge=10000, le=5000000)
    cover_style: str = "urban_neon"


class BookCreateReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=60)
    mode: str = "serial"
    genre: str = "都市脑洞"
    skill_preset_id: str = "fanqie_brainhole"
    extra_skill_ids: List[str] = Field(default_factory=list)
    combat_mode: Optional[str] = None
    min_emotion: Optional[int] = Field(default=None, ge=-5, le=-1)
    meme_intensity: str = "medium"
    meme_density: Optional[str] = None
    meme_cooldown_chapters: int = Field(default=15, ge=0, le=100)
    target_words_per_chapter: int = Field(default=2300, ge=500, le=10000)
    min_words_per_chapter: int = Field(default=0, ge=0, le=10000)
    max_words_per_chapter: int = Field(default=0, ge=0, le=15000)
    climax_max_words_bonus: int = Field(default=150, ge=0, le=1000)
    signing_target_words: int = Field(default=150000, ge=10000, le=5000000)
    blurb: str = ""
    tags: List[str] = Field(default_factory=list)
    premise: str = ""
    story_bible: str = ""
    style_anchor: str = ""
    cover_style: str = "urban_neon"
    priority: int = Field(default=5, ge=1, le=10)
    daily_target_chapters: int = Field(default=2, ge=1, le=10)
    min_buffer_chapters: int = Field(default=6, ge=0, le=100)
    paused: bool = False


class BookUpdateReq(BaseModel):
    title: Optional[str] = None
    alt_titles: Optional[List[str]] = None
    mode: Optional[str] = None
    genre: Optional[str] = None
    skill_preset_id: Optional[str] = None
    extra_skill_ids: Optional[List[str]] = None
    combat_mode: Optional[str] = None
    min_emotion: Optional[int] = Field(default=None, ge=-5, le=-1)
    meme_intensity: Optional[str] = None
    meme_density: Optional[str] = None
    meme_cooldown_chapters: Optional[int] = Field(default=None, ge=0, le=100)
    target_words_per_chapter: Optional[int] = Field(default=None, ge=500, le=10000)
    min_words_per_chapter: Optional[int] = Field(default=None, ge=0, le=10000)
    max_words_per_chapter: Optional[int] = Field(default=None, ge=0, le=15000)
    climax_max_words_bonus: Optional[int] = Field(default=None, ge=0, le=1000)
    signing_target_words: Optional[int] = Field(default=None, ge=10000, le=5000000)
    blurb: Optional[str] = None
    tags: Optional[List[str]] = None
    premise: Optional[str] = None
    story_bible: Optional[str] = None
    style_anchor: Optional[str] = None
    golden_three_eval: Optional[str] = None
    cover_style: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[int] = Field(default=None, ge=1, le=10)
    daily_target_chapters: Optional[int] = Field(default=None, ge=1, le=10)
    min_buffer_chapters: Optional[int] = Field(default=None, ge=0, le=100)
    paused: Optional[bool] = None


class CharacterReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    role: str = "配角"
    personality: str = ""
    appearance: str = ""
    realm_or_level: str = ""
    location: str = ""
    relationships: str = ""
    items_or_abilities: str = ""
    status: str = "活跃"
    notes: str = ""
    tier: Optional[str] = None
    aliases: Optional[List[str]] = None
    stats_json: Optional[Dict[str, Any]] = None
    stats_patch: Optional[Dict[str, Any]] = None
    milestones: Optional[List[str]] = None
    milestones_add: Optional[List[str]] = None
    last_seen_chapter: Optional[int] = None
    affinity: Optional[int] = Field(default=None, ge=-1, le=100)
    affinity_type: Optional[str] = None
    affinity_delta: Optional[int] = Field(default=None, ge=-30, le=30)
    affinity_stage: Optional[str] = None
    is_protagonist: Optional[bool] = None
    allow_revive: bool = False


class CharacterPatchReq(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    role: Optional[str] = None
    personality: Optional[str] = None
    appearance: Optional[str] = None
    realm_or_level: Optional[str] = None
    location: Optional[str] = None
    relationships: Optional[str] = None
    items_or_abilities: Optional[str] = None
    abilities: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None
    tier: Optional[str] = None
    aliases: Optional[List[str]] = None
    stats_json: Optional[Dict[str, Any]] = None
    stats_patch: Optional[Dict[str, Any]] = None
    milestones: Optional[List[str]] = None
    milestones_add: Optional[List[str]] = None
    last_seen_chapter: Optional[int] = None
    affinity: Optional[int] = Field(default=None, ge=-1, le=100)
    affinity_type: Optional[str] = None
    affinity_delta: Optional[int] = Field(default=None, ge=-30, le=30)
    affinity_stage: Optional[str] = None
    is_protagonist: Optional[bool] = None
    allow_revive: bool = False


class ForeshadowReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    details: str = ""
    planted_chapter: int = 1
    resolved_chapter: int = 0
    last_touched_chapter: int = 0
    planned_resolve_chapter: int = 0
    progress_notes: str = ""
    priority: str = "normal"
    status: str = "open"


class ForeshadowPatchReq(BaseModel):
    title: Optional[str] = None
    details: Optional[str] = None
    planted_chapter: Optional[int] = None
    resolved_chapter: Optional[int] = None
    last_touched_chapter: Optional[int] = None
    planned_resolve_chapter: Optional[int] = None
    progress_notes: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None


class OutlineExpandReq(BaseModel):
    count: int = Field(default=8, ge=1, le=20)
    direction_hint: str = ""


class ChapterCreateReq(BaseModel):
    chapter_no: int = Field(..., ge=1)
    volume_no: int = 1
    volume_title: str = "第一卷"
    title: str = Field(..., min_length=1, max_length=80)
    scene_tags: List[str] = Field(default_factory=list)
    meme_density: Optional[str] = None
    emotion_score: Optional[int] = Field(default=None, ge=-5, le=5)
    emotion_note: str = ""
    outline: str = ""
    hook_plan: str = ""
    content: str = ""


class ChapterUpdateReq(BaseModel):
    volume_no: Optional[int] = None
    volume_title: Optional[str] = None
    title: Optional[str] = None
    scene_tags: Optional[List[str]] = None
    meme_density: Optional[str] = None
    outline: Optional[str] = None
    hook_plan: Optional[str] = None
    content: Optional[str] = None
    summary: Optional[str] = None
    status: Optional[str] = None
    published_url: Optional[str] = None
    planned_meme_terms: Optional[List[str]] = None
    used_meme_terms: Optional[List[str]] = None
    emotion_score: Optional[int] = Field(default=None, ge=-5, le=5)
    emotion_note: Optional[str] = None


class ChapterWriteReq(BaseModel):
    extra_instruction: str = ""
    auto_sync_state: bool = True
    auto_ready: bool = False
    meme_query: str = ""


class ChapterReviseReq(BaseModel):
    action: str = "polish"  # polish | expand | hook
    extra_instruction: str = ""


class CoverRenderReq(BaseModel):
    cover_style: str = "urban_neon"
    ai_prompt: str = ""


class CoverUploadReq(BaseModel):
    image_data: str = Field(..., min_length=20)
    auto_fit: bool = True


class MarkPublishedReq(BaseModel):
    published_url: str = ""


class MarkPublishedBatchReq(BaseModel):
    chapter_ids: List[int] = Field(default_factory=list)
    chapter_nos: List[int] = Field(default_factory=list)
    published_url: str = ""


class TimelineEventReq(BaseModel):
    chapter_no: int = 1
    in_world_time: str = ""
    story_time: str = ""
    author_truth: str = Field(..., min_length=1, max_length=300)
    reader_known: str = ""
    revealed: bool = False


class TimelineEventPatchReq(BaseModel):
    chapter_no: Optional[int] = None
    in_world_time: Optional[str] = None
    story_time: Optional[str] = None
    author_truth: Optional[str] = None
    reader_known: Optional[str] = None
    revealed: Optional[bool] = None


class FactionReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    kind: str = "宗门/组织"
    leaders: str = ""
    territory: str = ""
    resources: str = ""
    relation: str = "中立"
    status: str = "active"
    notes: str = ""


class FactionPatchReq(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    kind: Optional[str] = None
    leaders: Optional[str] = None
    territory: Optional[str] = None
    resources: Optional[str] = None
    relation: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class MemorySummaryReq(BaseModel):
    scope: str = "arc"  # arc | volume
    volume_no: Optional[int] = Field(default=None, ge=1)
    start_chapter: int = Field(..., ge=1)
    end_chapter: int = Field(..., ge=1)
    summary: str = Field(..., min_length=10, max_length=1200)
    key_changes_json: Dict[str, Any] = Field(default_factory=dict)


class BookMetricsReq(BaseModel):
    record_date: str = ""
    readers_active: int = Field(default=0, ge=0)
    shelf_count: int = Field(default=0, ge=0)
    completion_ch1: float = Field(default=0.0, ge=0.0, le=100.0)
    completion_ch3: float = Field(default=0.0, ge=0.0, le=100.0)
    completion_ch10: float = Field(default=0.0, ge=0.0, le=100.0)
    daily_revenue: float = Field(default=0.0, ge=0.0)
    notes: str = ""


class PackagingExperimentReq(BaseModel):
    changed_at: str = ""
    title_used: str = ""
    cover_style: str = ""
    blurb_version: str = ""
    ctr_note: str = ""


class PublishFailedReq(BaseModel):
    error: str = Field(..., min_length=1, max_length=500)


class VolumeReq(BaseModel):
    volume_no: int = Field(default=1, ge=1)
    title: str = Field(..., min_length=1, max_length=80)
    target_words: int = Field(default=100000, ge=5000, le=2000000)
    main_map: str = ""
    main_boss: str = ""
    goal: str = ""
    climax: str = ""
    status: str = "active"
    start_chapter: int = Field(default=0, ge=0)
    end_chapter: int = Field(default=0, ge=0)


class VolumePatchReq(BaseModel):
    title: Optional[str] = None
    target_words: Optional[int] = Field(default=None, ge=5000, le=2000000)
    main_map: Optional[str] = None
    main_boss: Optional[str] = None
    goal: Optional[str] = None
    climax: Optional[str] = None
    status: Optional[str] = None
    start_chapter: Optional[int] = Field(default=None, ge=0)
    end_chapter: Optional[int] = Field(default=None, ge=0)


class AgentBookInitReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=60)
    alt_titles: List[str] = Field(default_factory=list)
    mode: str = "serial"
    genre: str = "都市脑洞"
    skill_preset_id: str = "fanqie_brainhole"
    extra_skill_ids: List[str] = Field(default_factory=list)
    combat_mode: Optional[str] = None
    min_emotion: Optional[int] = Field(default=None, ge=-5, le=-1)
    meme_intensity: str = "medium"
    meme_density: Optional[str] = None
    meme_cooldown_chapters: int = Field(default=15, ge=0, le=100)
    target_words_per_chapter: int = Field(default=2300, ge=500, le=10000)
    min_words_per_chapter: int = Field(default=0, ge=0, le=10000)
    max_words_per_chapter: int = Field(default=0, ge=0, le=15000)
    climax_max_words_bonus: int = Field(default=150, ge=0, le=1000)
    signing_target_words: int = Field(default=150000, ge=10000, le=5000000)
    blurb: str = ""
    tags: List[str] = Field(default_factory=list)
    premise: str = ""
    story_bible: str = ""
    style_anchor: str = ""
    golden_three_eval: str = ""
    cover_style: str = "urban_neon"
    priority: int = Field(default=5, ge=1, le=10)
    daily_target_chapters: int = Field(default=2, ge=1, le=10)
    min_buffer_chapters: int = Field(default=6, ge=0, le=100)
    paused: bool = False
    volumes: List[Dict[str, Any]] = Field(default_factory=list)
    factions: List[Dict[str, Any]] = Field(default_factory=list)
    characters: List[Dict[str, Any]] = Field(default_factory=list)
    foreshadows: List[Dict[str, Any]] = Field(default_factory=list)
    timeline_events: List[Dict[str, Any]] = Field(default_factory=list)
    chapters: List[Dict[str, Any]] = Field(default_factory=list)


class DeconstructSkillReq(BaseModel):
    sample_text: str = Field(..., min_length=80, max_length=15000)
    skill_name: str = ""
    genre_hint: str = ""


class MemeStudyNotePatchReq(BaseModel):
    study_note: str = Field(default="", max_length=2000)


class AgentSubmitChapterReq(BaseModel):
    title: Optional[str] = None
    content: str = Field(..., min_length=20)
    meme_density: Optional[str] = None
    used_meme_terms: List[str] = Field(default_factory=list)
    summary: str = ""
    character_updates: List[Dict[str, Any]] = Field(default_factory=list)
    faction_updates: List[Dict[str, Any]] = Field(default_factory=list)
    new_foreshadows: List[Dict[str, Any]] = Field(default_factory=list)
    progressed_foreshadows: List[Any] = Field(default_factory=list)
    resolved_foreshadows: List[Any] = Field(default_factory=list)
    timeline_event: Optional[Dict[str, Any]] = None
    timeline_events: List[Dict[str, Any]] = Field(default_factory=list)
    status: str = "draft"  # draft | ready
    emotion_score: Optional[int] = Field(default=None, ge=-5, le=5)
    emotion_note: str = ""
    is_climax: bool = False  # #19 High-climax chapter elastic word ceiling opt-in
    dry_run: bool = False
    apply_state_on_draft: bool = False
    auto_sync_state: bool = False  # If True and Agent omitted summary/updates, use built-in LLM to extract
    skip_state_update: bool = False  # #10 Plan B: skip all character/faction/foreshadow/timeline state writebacks
    allow_reopen_published: bool = False  # #11 Guard: must be True to allow submit-chapter to overwrite a published chapter
    skip_ai_audit: bool = False  # #13 Skip background DeepSeek daemon when batch-polishing historical chapters


class AgentPolishChapterReq(BaseModel):
    """#10 Plan A: Pure text/title/metadata polish endpoint (strictly zero state writebacks; locks published status)."""
    title: Optional[str] = None
    content: Optional[str] = None
    used_meme_terms: Optional[List[str]] = None
    summary: Optional[str] = None
    emotion_score: Optional[int] = Field(default=None, ge=-5, le=5)
    emotion_note: Optional[str] = None
    is_climax: Optional[bool] = None
    meme_density: Optional[str] = None
    status: Optional[str] = None
    dry_run: bool = False
    skip_ai_audit: bool = True


class AgentBatchOutlinesReq(BaseModel):
    chapters: List[ChapterCreateReq] = Field(..., min_length=1)


# ---------- Core & Meta Routes ----------


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/covers/{filename}", include_in_schema=False)
def serve_cover(filename: str):
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法文件名")
    p = cover_mod.COVER_DIR / filename
    if not p.is_file():
        raise HTTPException(status_code=404, detail="封面不存在")
    return FileResponse(p, media_type="image/png")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "fanqie-novel-studio", "version": "1.0.0"}


@app.post("/api/auth/login")
def login(req: LoginReq):
    if not settings.ADMIN_PASSWORD:
        return {"ok": True, "token": "", "auth_required": False}
    if not hmac.compare_digest(req.password, settings.ADMIN_PASSWORD):
        raise HTTPException(status_code=401, detail="密码错误")
    return {"ok": True, "token": _make_admin_token(settings.ADMIN_PASSWORD), "auth_required": True}


@app.get("/api/meta")
def meta():
    llm_cfg = get_runtime_llm_config()
    mkb_cfg = get_runtime_meme_kb_config()
    return {
        "book_modes": BOOK_MODES,
        "novel_genres": NOVEL_GENRES,
        "combat_modes": COMBAT_MODES,
        "chapter_scenes": CHAPTER_SCENES,
        "meme_intensity_levels": MEME_INTENSITY_LEVELS,
        "meme_density_levels": MEME_DENSITY_LEVELS,
        "cover_styles": COVER_STYLES,
        "skill_presets": list_skill_presets(),
        "auth_required": bool(settings.ADMIN_PASSWORD),
        "llm_configured": bool(llm_cfg["api_key"]),
        "outline_model": llm_cfg["outline_model"],
        "write_model": llm_cfg["write_model"],
        "meme_kb_url": mkb_cfg["url"],
    }


# ---------- Settings & Skills ----------


@app.get("/api/settings", dependencies=[Depends(verify_admin_auth)])
def read_settings():
    saved = get_all_app_settings()
    llm_cfg = get_runtime_llm_config()
    ctx_cfg = get_runtime_context_config()
    mkb_cfg = get_runtime_meme_kb_config()
    keys = _get_runtime_keys()
    return {
        "llm_configured": bool(llm_cfg["api_key"]),
        "llm_api_key_masked": _mask_secret(llm_cfg["api_key"]),
        "llm_base_url": llm_cfg["base_url"],
        "llm_outline_model": llm_cfg["outline_model"],
        "llm_write_model": llm_cfg["write_model"],
        "memory_context_max_chars": ctx_cfg["memory_context_max_chars"],
        "deepseek_chapter_read_chars": ctx_cfg["deepseek_chapter_read_chars"],
        "deepseek_max_output_tokens": ctx_cfg["deepseek_max_output_tokens"],
        "meme_kb_url": mkb_cfg["url"],
        "meme_kb_api_key_masked": _mask_secret(mkb_cfg["api_key"]),
        "meme_curated_only": bool(mkb_cfg.get("curated_only", False)),
        "writer_api_key_configured": bool(keys["writer"]),
        "writer_api_key_masked": _mask_secret(keys["writer"]),
        "publisher_api_key_configured": bool(keys["publisher"]),
        "publisher_api_key_masked": _mask_secret(keys["publisher"]),
        "api_key_configured": bool(keys["legacy"]),
        "api_key_masked": _mask_secret(keys["legacy"]),
        "author_name": saved.get("author_name") or "阿喵冲浪日记",
        "public_domain": saved.get("public_domain") or "novel.cgzhm.top",
        "image_configured": bool(saved.get("image_api_key")),
        "image_base_url": saved.get("image_base_url") or "https://api.siliconflow.cn/v1",
        "image_model": saved.get("image_model") or "Kwai-Kolors/Kolors",
        "agent_permissions": get_effective_agent_permissions(),
        "agent_permission_catalog": AGENT_PERMISSION_CATALOG,
        "deepseek_daemon_flags": get_deepseek_daemon_flags(),
    }


@app.get("/api/agent/permissions", dependencies=[Depends(verify_read_auth)])
def read_agent_permissions():
    """Allow Agents to self-inspect which permissions the administrator currently enabled."""
    return {
        "permissions": get_effective_agent_permissions(),
        "catalog": AGENT_PERMISSION_CATALOG,
    }


@app.put("/api/settings", dependencies=[Depends(verify_admin_auth)])
def update_settings(req: SettingsUpdateReq):
    updates: Dict[str, str] = {}
    for field in (
        "llm_api_key", "llm_base_url", "llm_outline_model", "llm_write_model",
        "meme_kb_url", "meme_kb_api_key", "writer_api_key", "publisher_api_key",
        "api_key", "author_name", "public_domain",
        "image_api_key", "image_base_url", "image_model",
    ):
        val = getattr(req, field)
        if val is not None:
            v = val.strip()
            if field in ("llm_api_key", "meme_kb_api_key", "writer_api_key", "publisher_api_key", "api_key", "image_api_key") and not v:
                continue
            if field in ("llm_base_url", "meme_kb_url", "image_base_url"):
                v = v.rstrip("/")
            updates[field] = v
    if req.memory_context_max_chars is not None:
        updates["memory_context_max_chars"] = str(max(4000, min(32000, int(req.memory_context_max_chars))))
    if req.deepseek_chapter_read_chars is not None:
        updates["deepseek_chapter_read_chars"] = str(max(3000, min(20000, int(req.deepseek_chapter_read_chars))))
    if req.deepseek_max_output_tokens is not None:
        updates["deepseek_max_output_tokens"] = str(max(800, min(8192, int(req.deepseek_max_output_tokens))))
    if req.meme_curated_only is not None:
        updates["meme_curated_only"] = "1" if req.meme_curated_only else "0"
    if req.agent_permissions is not None:
        current = get_effective_agent_permissions()
        for k, v in req.agent_permissions.items():
            if k in current:
                current[k] = bool(v)
        updates["agent_permissions"] = json.dumps(current, ensure_ascii=False)
    if req.deepseek_daemon_flags is not None:
        cur_flags = get_deepseek_daemon_flags()
        for k, v in req.deepseek_daemon_flags.items():
            if k in cur_flags:
                cur_flags[k] = bool(v)
        updates["deepseek_daemon_flags"] = json.dumps(cur_flags, ensure_ascii=False)
    if updates:
        set_app_settings(updates)
    return {"ok": True, "settings": read_settings()}


@app.post("/api/settings/test-llm", dependencies=[Depends(verify_admin_auth)])
def test_llm():
    try:
        res = test_llm_connection()
        return {"ok": True, "message": f"模型 {res['model']} 连通成功！"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"模型连接失败：{e}")


@app.post("/api/settings/test-meme-kb", dependencies=[Depends(verify_admin_auth)])
def test_meme_kb():
    res = test_meme_kb_connection()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "连接失败")
    return res


@app.get("/api/skills", dependencies=[Depends(verify_read_auth)])
def get_skills(
    genre: str = Query(default="", description="可选：按书本题材筛选并优先排序匹配的 Skill"),
    category: str = Query(default="", description="可选：按归属分类筛选 primary（通用/主赛道）或 addon（附加叠加）"),
):
    all_items = list_skill_presets()
    primary_cnt = sum(1 for x in all_items if x.get("category") != "addon")
    addon_cnt = sum(1 for x in all_items if x.get("category") == "addon")
    cat_filter = category.strip().lower()
    items = [x for x in all_items if not cat_filter or x.get("category") == cat_filter]
    g = genre.strip()
    if g:
        for it in items:
            it["matched"] = g in (it.get("genres") or []) or any(g in x or x in g for x in (it.get("genres") or []))
        items.sort(key=lambda x: (not x.get("matched", False)))
    return {
        "items": items,
        "primary_count": primary_cnt,
        "addon_count": addon_cnt,
        "global_writing_rules": _get_global_writing_rules(),
        "is_custom_global_rules": _is_custom_global_writing_rules(),
    }


@app.put("/api/skills/global-rules", dependencies=[Depends(verify_admin_auth)])
def save_global_rules(req: GlobalRulesReq):
    set_app_settings({"global_writing_rules": req.global_writing_rules.strip()})
    return {
        "ok": True,
        "global_writing_rules": _get_global_writing_rules(),
        "is_custom_global_rules": _is_custom_global_writing_rules(),
    }


@app.post("/api/skills/reset-global-rules", dependencies=[Depends(verify_admin_auth)])
def reset_global_rules():
    """Reset global_writing_rules back to the latest built-in official DEFAULT_GLOBAL_WRITING_RULES."""
    delete_app_setting("global_writing_rules")
    rules = _get_global_writing_rules()
    add_task_log("reset_global_rules", "success", "已一键恢复全站通用文风底规为最新官方默认版本")
    return {"ok": True, "global_writing_rules": rules, "is_custom_global_rules": False}


@app.post("/api/skills/upgrade-defaults", dependencies=[Depends(verify_admin_auth)])
def upgrade_official_skills():
    """Upgrade/refresh all built-in official Fanqie 2.0 Skill presets while keeping custom user skills intact."""
    items = upgrade_default_skill_presets()
    add_task_log("upgrade_skills", "success", f"已一键升级全部官方番茄 Skill 2.0 模板（当前共 {len(items)} 套）")
    return {"ok": True, "count": len(items), "items": items}


@app.put("/api/skills", dependencies=[Depends(require_writer_perm("writer.skills_write"))])
def save_skill(req: SkillUpsertReq):
    item = upsert_skill_preset(req.model_dump())
    return {"ok": True, "item": item}


@app.delete("/api/skills/{preset_id}", dependencies=[Depends(verify_admin_auth)])
def remove_skill(preset_id: str):
    if not delete_skill_preset(preset_id):
        raise HTTPException(status_code=404, detail="未找到该 Skill 模板")
    return {"ok": True}


@app.post("/api/skills/deconstruct", dependencies=[Depends(require_writer_perm("writer.ai_tools"))])
def deconstruct_skill_job(req: DeconstructSkillReq, bg: BackgroundTasks):
    """Deconstruct 1~3 hit Fanqie sample chapters into a reusable custom Skill preset."""

    def _job() -> Dict[str, Any]:
        distilled = deconstruct_reference_to_skill(
            sample_text=req.sample_text,
            skill_name=req.skill_name,
            genre_hint=req.genre_hint,
        )
        sid = f"custom_{uuid.uuid4().hex[:6]}"
        saved = upsert_skill_preset({"id": sid, **distilled})
        summary = f"拆书成功！已生成专属 Skill 模板「{saved['name']}」"
        add_task_log("deconstruct_skill", "success", summary)
        return {"ok": True, "summary": summary, "skill": saved}

    return _enqueue_job(bg, "deconstruct_skill", "正在拆解爆款样章节奏、爽点与对话密度并提炼 Skill...", _job)


# ---------- Books, Blueprint Wizard, Bible, Characters, Foreshadows ----------


@app.get("/api/matrix/overview", dependencies=[Depends(verify_read_auth)])
def matrix_overview():
    """Multi-book matrix dashboard: stockpile buffers, outline shortages, urgency scores, and dispatch order."""
    items = get_matrix_overview()
    alert_count = sum(1 for b in items if b["buffer_alert"] in ("critical", "low"))
    outline_alert_count = sum(1 for b in items if b.get("outline_alert"))
    return {
        "items": items,
        "alert_count": alert_count,
        "outline_alert_count": outline_alert_count,
        "total_books": len(items),
    }


@app.get("/api/books", dependencies=[Depends(verify_read_auth)])
def get_books_list():
    return {"items": list_books()}


@app.post("/api/books", dependencies=[Depends(verify_admin_auth)])
def create_book_manual(req: BookCreateReq):
    b = create_book(req.model_dump())
    author = get_all_app_settings().get("author_name") or "阿喵冲浪日记"
    cover_url = render_book_cover(b, style_id=b["cover_style"], author_name=author)
    b = update_book(b["id"], {"cover_url": cover_url}) or b
    return {"ok": True, "item": b}


@app.post("/api/books/init-wizard", dependencies=[Depends(verify_admin_auth)])
def init_book_wizard(req: BookWizardReq, bg: BackgroundTasks):
    """Async AI book launch wizard: creates book + Bible + characters + foreshadows + initial outlines + cover."""

    def _job() -> Dict[str, Any]:
        eff_cm = req.combat_mode or infer_default_combat_mode(req.genre)
        skill_rules = _compose_skill_rules(req.skill_preset_id, req.extra_skill_ids, combat_mode=eff_cm)
        bp = generate_book_blueprint(
            premise=req.premise,
            mode=req.mode,
            genre=req.genre,
            skill_rules=skill_rules,
            meme_intensity=req.meme_density or req.meme_intensity,
            target_words=req.target_words_per_chapter,
        )
        book = create_book(
            {
                "title": bp.get("title") or "番茄新作",
                "alt_titles": bp.get("alt_titles") or [],
                "mode": req.mode,
                "genre": req.genre,
                "skill_preset_id": req.skill_preset_id,
                "extra_skill_ids": req.extra_skill_ids,
                "combat_mode": eff_cm,
                "min_emotion": req.min_emotion,
                "meme_density": req.meme_density or req.meme_intensity,
                "target_words_per_chapter": req.target_words_per_chapter,
                "min_words_per_chapter": req.min_words_per_chapter,
                "max_words_per_chapter": req.max_words_per_chapter,
                "climax_max_words_bonus": req.climax_max_words_bonus,
                "signing_target_words": req.signing_target_words,
                "blurb": bp.get("blurb") or "",
                "tags": bp.get("tags") or [],
                "premise": req.premise,
                "story_bible": bp.get("story_bible") or "",
                "golden_three_eval": bp.get("golden_three_eval") or "",
                "cover_style": req.cover_style,
            }
        )
        author = get_all_app_settings().get("author_name") or "阿喵冲浪日记"
        cover_url = render_book_cover(book, style_id=req.cover_style, author_name=author)
        book = update_book(book["id"], {"cover_url": cover_url}) or book

        for v in (bp.get("volumes") or []):
            if isinstance(v, dict) and v.get("title"):
                upsert_volume(book["id"], v)
        for fac in (bp.get("factions") or []):
            if isinstance(fac, dict) and fac.get("name"):
                upsert_faction(book["id"], fac)
        for c in (bp.get("characters") or []):
            if isinstance(c, dict) and c.get("name"):
                upsert_character(book["id"], c)
        for f in (bp.get("foreshadows") or []):
            if isinstance(f, dict) and f.get("title"):
                create_foreshadow(book["id"], f)
        ch_count = 0
        for idx, ch in enumerate(bp.get("chapters") or [], 1):
            if isinstance(ch, dict):
                upsert_chapter(
                    book["id"],
                    {
                        "volume_no": ch.get("volume_no", 1),
                        "volume_title": ch.get("volume_title", "第一卷"),
                        "chapter_no": ch.get("chapter_no", idx),
                        "title": ch.get("title") or f"第{idx}章",
                        "scene_tags": ch.get("scene_tags") or [],
                        "outline": ch.get("outline") or "",
                        "hook_plan": ch.get("hook_plan") or "",
                        "status": "outline",
                    },
                )
                ch_count += 1

        book = get_book(book["id"]) or book
        summary = f"立项完成：《{book['title']}》（已生成设定圣经、人物卡、伏笔与前 {ch_count} 章细纲 + 番茄封面）"
        add_task_log("book_wizard", "success", summary)
        return {"ok": True, "summary": summary, "book": book}

    return _enqueue_job(bg, "book_wizard", "正在策划番茄爆款书名、设定圣经、人物卡与黄金三章细纲...", _job)


@app.get("/api/books/{book_id}", dependencies=[Depends(verify_read_auth)])
def get_book_detail(book_id: int):
    b = get_book(book_id)
    if not b:
        raise HTTPException(status_code=404, detail="未找到该书")
    chapters = list_chapters(book_id)
    foreshadows = list_foreshadows(book_id)
    pacing = analyze_pacing_and_foreshadows(chapters, foreshadows, min_emotion=int(b.get("min_emotion") or -2))
    return {
        "book": b,
        "volumes": list_volumes(book_id),
        "factions": list_factions(book_id),
        "characters": list_characters(book_id),
        "foreshadows": foreshadows,
        "timeline_events": list_timeline_events(book_id),
        "chapters": chapters,
        "pacing": pacing,
        "memory_summaries": list_memory_summaries(book_id),
        "memory_change_logs": list_memory_change_logs(book_id, limit=25),
        "compression_alerts": detect_missing_compressions(book_id),
        "metrics": list_book_metrics(book_id, limit=30),
        "packaging_experiments": list_packaging_experiments(book_id, limit=20),
    }


VALID_BOOK_STATUSES = {"writing", "paused", "completed", "dropped"}


@app.patch("/api/books/{book_id}", dependencies=[Depends(verify_admin_auth)])
def patch_book(book_id: int, req: BookUpdateReq):
    patch = req.model_dump(exclude_unset=True)
    if "status" in patch and patch["status"] not in VALID_BOOK_STATUSES:
        raise HTTPException(status_code=400, detail="无效状态，仅支持 writing / paused / completed / dropped")
    updated = update_book(book_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到该书")
    return {"ok": True, "item": updated}


@app.delete("/api/books/{book_id}", dependencies=[Depends(verify_admin_auth)])
def remove_book(book_id: int):
    if not delete_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    return {"ok": True}


@app.post("/api/books/{book_id}/cover", dependencies=[Depends(require_writer_perm("writer.cover_render"))])
def render_book_cover_endpoint(book_id: int, req: CoverRenderReq):
    b = get_book(book_id)
    if not b:
        raise HTTPException(status_code=404, detail="未找到该书")
    author = get_all_app_settings().get("author_name") or "阿喵冲浪日记"
    cover_url = None
    if req.ai_prompt.strip():
        cover_url = generate_ai_cover(b, req.ai_prompt.strip())
    if not cover_url:
        cover_url = render_book_cover(b, style_id=req.cover_style, author_name=author)
    updated = update_book(book_id, {"cover_url": cover_url, "cover_style": req.cover_style})
    return {"ok": True, "cover_url": cover_url, "item": updated}


@app.post("/api/books/{book_id}/cover/upload", dependencies=[Depends(require_writer_perm("writer.cover_render"))])
def upload_book_cover_endpoint(book_id: int, req: CoverUploadReq):
    """Upload a custom cover image (PNG/JPG/WEBP via base64/data URL), optionally auto-cropped to Fanqie 600x800 (3:4)."""
    b = get_book(book_id)
    if not b:
        raise HTTPException(status_code=404, detail="未找到该书")
    try:
        cover_url, size = save_uploaded_book_cover(book_id, req.image_data, auto_fit=req.auto_fit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    updated = update_book(book_id, {"cover_url": cover_url, "cover_style": "custom"})
    add_task_log("upload_cover", "success", f"《{b['title']}》已上传自定义封面（{size[0]}×{size[1]}）")
    return {"ok": True, "cover_url": cover_url, "size": list(size), "item": updated}


# Characters & Foreshadows
@app.post("/api/books/{book_id}/characters", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def add_character(book_id: int, req: CharacterReq):
    return {"ok": True, "item": upsert_character(book_id, req.model_dump(exclude_none=True))}


@app.patch("/api/characters/{char_id}", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def edit_character(char_id: int, req: CharacterPatchReq):
    item = update_character(char_id, req.model_dump(exclude_unset=True))
    if not item:
        raise HTTPException(status_code=404, detail="未找到该人物")
    return {"ok": True, "item": item}


@app.delete("/api/characters/{char_id}", dependencies=[Depends(require_writer_perm("writer.delete_items"))])
def remove_character(char_id: int):
    if not delete_character(char_id):
        raise HTTPException(status_code=404, detail="未找到该人物")
    return {"ok": True}


@app.post("/api/books/{book_id}/foreshadows", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def add_foreshadow(book_id: int, req: ForeshadowReq):
    return {"ok": True, "item": create_foreshadow(book_id, req.model_dump())}


@app.patch("/api/foreshadows/{fs_id}", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def edit_foreshadow(fs_id: int, req: ForeshadowPatchReq):
    item = update_foreshadow(fs_id, req.model_dump(exclude_unset=True))
    if not item:
        raise HTTPException(status_code=404, detail="未找到该伏笔")
    return {"ok": True, "item": item}


@app.delete("/api/foreshadows/{fs_id}", dependencies=[Depends(require_writer_perm("writer.delete_items"))])
def remove_foreshadow(fs_id: int):
    if not delete_foreshadow(fs_id):
        raise HTTPException(status_code=404, detail="未找到该伏笔")
    return {"ok": True}


# Dual Timeline (Author Truth vs Reader Known)
@app.post("/api/books/{book_id}/timeline", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def add_timeline_event_endpoint(book_id: int, req: TimelineEventReq):
    return {"ok": True, "item": create_timeline_event(book_id, req.model_dump())}


@app.patch("/api/timeline/{ev_id}", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def edit_timeline_event_endpoint(ev_id: int, req: TimelineEventPatchReq):
    item = update_timeline_event(ev_id, req.model_dump(exclude_unset=True))
    if not item:
        raise HTTPException(status_code=404, detail="未找到该时间线事件")
    return {"ok": True, "item": item}


@app.delete("/api/timeline/{ev_id}", dependencies=[Depends(require_writer_perm("writer.delete_items"))])
def remove_timeline_event_endpoint(ev_id: int):
    if not delete_timeline_event(ev_id):
        raise HTTPException(status_code=404, detail="未找到该时间线事件")
    return {"ok": True}


# Factions & World Map CRUD
@app.post("/api/books/{book_id}/factions", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def add_faction_endpoint(book_id: int, req: FactionReq):
    return {"ok": True, "item": upsert_faction(book_id, req.model_dump())}


@app.patch("/api/factions/{faction_id}", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def edit_faction_endpoint(faction_id: int, req: FactionPatchReq):
    item = update_faction(faction_id, req.model_dump(exclude_unset=True))
    if not item:
        raise HTTPException(status_code=404, detail="未找到该势力")
    return {"ok": True, "item": item}


@app.delete("/api/factions/{faction_id}", dependencies=[Depends(require_writer_perm("writer.delete_items"))])
def remove_faction_endpoint(faction_id: int):
    if not delete_faction(faction_id):
        raise HTTPException(status_code=404, detail="未找到该势力")
    return {"ok": True}


# Volumes (Volume-Level Arc Planner) CRUD
@app.post("/api/books/{book_id}/volumes", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def add_volume_endpoint(book_id: int, req: VolumeReq):
    return {"ok": True, "item": upsert_volume(book_id, req.model_dump())}


@app.patch("/api/volumes/{vol_id}", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def edit_volume_endpoint(vol_id: int, req: VolumeReq):
    item = update_volume(vol_id, req.model_dump(exclude_unset=True))
    if not item:
        raise HTTPException(status_code=404, detail="未找到该卷纲")
    return {"ok": True, "item": item}


@app.delete("/api/volumes/{vol_id}", dependencies=[Depends(require_writer_perm("writer.delete_items"))])
def remove_volume_endpoint(vol_id: int):
    if not delete_volume(vol_id):
        raise HTTPException(status_code=404, detail="未找到该卷纲")
    return {"ok": True}


# ---------- Outlines, Meme Bridge Preview & Chapter Writing ----------


@app.post("/api/books/{book_id}/outlines/generate", dependencies=[Depends(verify_admin_auth)])
def expand_outlines(book_id: int, req: OutlineExpandReq, bg: BackgroundTasks):
    book = get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到该书")

    def _job() -> Dict[str, Any]:
        skill_rules = _compose_skill_rules(
            book["skill_preset_id"], book.get("extra_skill_ids"), combat_mode=book.get("combat_mode", "combat")
        )
        items = generate_next_outlines(
            book=book,
            chapters=list_chapters(book_id),
            characters=list_characters(book_id),
            foreshadows=list_foreshadows(book_id),
            skill_rules=skill_rules,
            count=req.count,
            direction_hint=req.direction_hint,
            timeline_events=list_timeline_events(book_id),
            factions=list_factions(book_id),
            volumes=list_volumes(book_id),
        )
        saved = [upsert_chapter(book_id, {**it, "status": "outline"}) for it in items]
        summary = f"《{book['title']}》已续写 {len(saved)} 章细纲"
        add_task_log("expand_outlines", "success", summary)
        return {"ok": True, "summary": summary, "chapters": saved}

    return _enqueue_job(bg, "expand_outlines", f"正在续写接下来 {req.count} 章番茄爽点细纲...", _job)


@app.get("/api/books/{book_id}/memes/preview", dependencies=[Depends(verify_read_auth)])
def preview_memes_for_book(
    book_id: int,
    scenes: str = Query(default="", description="逗号分隔场景标签"),
    q: str = Query(default=""),
    chapter_no: int = Query(default=0),
):
    book = get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到该书")
    scene_list = [s.strip() for s in scenes.split(",") if s.strip()]
    return fetch_memes_for_chapter(
        book_id=book_id,
        genre=book["genre"],
        scene_tags=scene_list,
        query=q,
        cooldown_chapters=int(book.get("meme_cooldown_chapters", 15)),
        current_chapter_no=chapter_no,
        meme_intensity=str(book.get("meme_intensity") or "medium"),
        book_context_hint=f"{' '.join(book.get('tags') or [])} {book.get('premise') or ''}",
    )


def _evaluate_chapter_with_context(
    ch: Dict[str, Any],
    book: Dict[str, Any],
    raw_content: Optional[str] = None,
) -> Dict[str, Any]:
    bid = int(ch["book_id"])
    recent_chs = [
        c for c in list_chapters(bid)
        if int(c["chapter_no"]) < int(ch["chapter_no"])
        and str(c.get("content") or "").strip()
        and str(c.get("status") or "draft") in ("draft", "ready", "published")
    ]
    known_names = [c["name"] for c in list_characters(bid)]
    # #20 Lazily resolve pinned meme metadata ONLY if a declared used_meme_terms item wasn't literally in prose
    meme_meta: Optional[Dict[str, Dict[str, Any]]] = None
    declared = [str(t).strip() for t in (ch.get("used_meme_terms") or []) if str(t).strip()]
    if declared:
        content_compact = re.sub(r"[\s，。！？、,.!?:：“”\"'（）()—…-]", "", str(ch.get("content") or "")).lower()
        missing_literal = [
            t for t in declared
            if re.sub(r"[\s，。！？、,.!?:：“”\"'（）()—…-]", "", t).lower() not in content_compact
        ]
        if missing_literal:
            try:
                pm = fetch_pinned_memes_for_agent(pinned_only=True, limit=200, book_id=bid)
                meme_meta = {str(it.get("term") or "").strip(): it for it in (pm.get("items") or []) if it.get("term")}
            except Exception:
                meme_meta = None
    return evaluate_chapter_quality(
        ch,
        book,
        recent_chapters=recent_chs,
        known_character_names=known_names,
        raw_content=raw_content,
        meme_metadata=meme_meta,
    )


@app.post("/api/books/{book_id}/chapters", dependencies=[Depends(verify_admin_auth)])
def create_chapter_manual(book_id: int, req: ChapterCreateReq):
    b = get_book(book_id)
    if not b:
        raise HTTPException(status_code=404, detail="未找到该书")
    ch = upsert_chapter(book_id, req.model_dump())
    if ch.get("content"):
        qr = _evaluate_chapter_with_context(ch, b)
        em = estimate_chapter_emotion(ch["content"], ch.get("scene_tags"))
        ch = update_chapter(ch["id"], {"quality_report": qr, "emotion_score": em}) or ch
    return {"ok": True, "item": ch}


@app.patch("/api/chapters/{chapter_id}", dependencies=[Depends(verify_admin_auth)])
def edit_chapter(chapter_id: int, req: ChapterUpdateReq):
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    patch = req.model_dump(exclude_unset=True)
    for m_field, m_cap in (("planned_meme_terms", 5), ("used_meme_terms", 12)):
        if m_field in patch:
            seen_m: set = set()
            cleaned_m: List[str] = []
            for raw_t in (patch.get(m_field) or []):
                ts = str(raw_t or "").strip()[:60]
                if ts and ts not in seen_m:
                    seen_m.add(ts)
                    cleaned_m.append(ts)
            patch[m_field] = cleaned_m[:m_cap]
    if patch.get("status") == "published":
        patch["published_at"] = now_iso()
    if "content" in patch and ch.get("content") and abs(len(str(patch["content"])) - len(str(ch["content"]))) >= 30:
        save_chapter_revision(ch, source="manual", note="手动编辑前自动快照")
    updated = update_chapter(chapter_id, patch)
    if updated and "content" in patch:
        b = get_book(updated["book_id"]) or {}
        qr = _evaluate_chapter_with_context(updated, b)
        extra_patch: Dict[str, Any] = {"quality_report": qr}
        if "emotion_score" not in patch and not updated.get("emotion_score") and updated.get("content"):
            extra_patch["emotion_score"] = estimate_chapter_emotion(updated["content"], updated.get("scene_tags"))
        updated = update_chapter(chapter_id, extra_patch) or updated
    return {"ok": True, "item": updated}


@app.get("/api/chapters/{chapter_id}/revisions", dependencies=[Depends(verify_read_auth)])
def get_chapter_revisions_endpoint(chapter_id: int, limit: int = Query(default=20, ge=1, le=50)):
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    return {"items": list_chapter_revisions(chapter_id, limit=limit)}


@app.post("/api/chapters/{chapter_id}/revisions/{rev_id}/rollback", dependencies=[Depends(require_writer_perm("writer.revisions_rollback"))])
def rollback_chapter_revision(chapter_id: int, rev_id: int):
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    rev = get_chapter_revision(rev_id)
    if not rev or int(rev["chapter_id"]) != int(chapter_id):
        raise HTTPException(status_code=404, detail="未找到该历史版本快照")
    if ch.get("content"):
        save_chapter_revision(ch, source="pre_rollback", note=f"回滚至 #{rev_id} 前备份")
    updated = update_chapter(chapter_id, {"title": rev["title"] or ch["title"], "content": rev["content"]}) or ch
    b = get_book(updated["book_id"]) or {}
    qr = _evaluate_chapter_with_context(updated, b)
    updated = update_chapter(chapter_id, {"quality_report": qr}) or updated
    add_task_log("rollback_chapter", "success", f"第 {updated['chapter_no']} 章已回滚至快照 #{rev_id}（{rev['created_at']}）")
    return {"ok": True, "item": updated, "quality_report": qr}


@app.delete("/api/chapters/{chapter_id}", dependencies=[Depends(require_writer_perm("writer.delete_items"))])
def remove_chapter(chapter_id: int):
    if not delete_chapter(chapter_id):
        raise HTTPException(status_code=404, detail="未找到该章节")
    return {"ok": True}


@app.post("/api/chapters/{chapter_id}/write", dependencies=[Depends(verify_admin_auth)])
def write_chapter_job(chapter_id: int, req: ChapterWriteReq, bg: BackgroundTasks):
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    book = get_book(ch["book_id"])
    if not book:
        raise HTTPException(status_code=404, detail="未找到所属书籍")

    def _job() -> Dict[str, Any]:
        skill_rules = _compose_skill_rules(
            book["skill_preset_id"], book.get("extra_skill_ids"), combat_mode=book.get("combat_mode", "combat")
        )
        chapters = list_chapters(book["id"])
        characters = list_characters(book["id"])
        foreshadows = list_foreshadows(book["id"])
        timeline_events = list_timeline_events(book["id"])
        factions = list_factions(book["id"])
        volumes = list_volumes(book["id"])

        meme_res = fetch_memes_for_chapter(
            book_id=book["id"],
            genre=book["genre"],
            scene_tags=ch.get("scene_tags") or [],
            query=req.meme_query,
            cooldown_chapters=int(book.get("meme_cooldown_chapters", 15)),
            current_chapter_no=int(ch["chapter_no"]),
            meme_intensity=str(book.get("meme_intensity") or "medium"),
            planned_meme_terms=ch.get("planned_meme_terms") or [],
            book_context_hint=f"{' '.join(book.get('tags') or [])} {book.get('premise') or ''}",
        )
        gen = write_chapter_with_memory(
            book=book,
            chapter=ch,
            chapters=chapters,
            characters=characters,
            foreshadows=foreshadows,
            skill_rules=skill_rules,
            memes=meme_res["items"],
            timeline_events=timeline_events,
            factions=factions,
            volumes=volumes,
            extra_instruction=req.extra_instruction,
        )

        if ch.get("content"):
            save_chapter_revision(ch, source="ai_write", note="AI 重写本章前自动快照")
        patch: Dict[str, Any] = {
            "title": gen["title"],
            "content": gen["content"],
            "used_meme_terms": gen["used_meme_terms"],
            "status": "ready" if req.auto_ready else "draft",
        }
        updated = update_chapter(chapter_id, patch) or ch
        qr = _evaluate_chapter_with_context(updated, book)
        sync_note = ""
        state_diff: Dict[str, Any] = {}
        if req.auto_sync_state and gen["content"]:
            try:
                state_diff = extract_chapter_state_diff(
                    book=book,
                    chapter=updated,
                    content=gen["content"],
                    characters=characters,
                    foreshadows=foreshadows,
                )
                applied = apply_state_diff_to_db(book["id"], int(updated["chapter_no"]), state_diff)
                sync_note = f"；记忆回写：人物 {applied['chars_updated']}、新伏笔 {applied['fs_added']}、回收 {applied['fs_resolved']}"
            except Exception as e:
                sync_note = f"（记忆回写跳过：{e}）"

        em_score = state_diff.get("emotion_score")
        if em_score is None:
            em_score = estimate_chapter_emotion(gen["content"], updated.get("scene_tags"))
        updated = update_chapter(
            chapter_id,
            {
                "quality_report": qr,
                "summary": str(state_diff.get("summary") or updated.get("summary") or ""),
                "emotion_score": int(em_score),
                "emotion_note": str(state_diff.get("emotion_note") or updated.get("emotion_note") or ""),
                "state_diff": state_diff,
            },
        ) or updated

        summary = (
            f"第 {updated['chapter_no']} 章《{updated['title']}》成稿（{updated['word_count']} 字｜质检 {qr['score']} 分｜"
            f"融梗 {len(updated.get('used_meme_terms') or [])} 个{sync_note}）"
        )
        add_task_log("write_chapter", "success", summary)
        return {"ok": True, "summary": summary, "chapter": updated, "meme_source": meme_res["source"]}

    return _enqueue_job(bg, "write_chapter", f"正在组装记忆与热梗库撰写第 {ch['chapter_no']} 章...", _job)


@app.post("/api/chapters/{chapter_id}/revise", dependencies=[Depends(verify_admin_auth)])
def revise_chapter_job(chapter_id: int, req: ChapterReviseReq, bg: BackgroundTasks):
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    book = get_book(ch["book_id"]) or {}
    labels = {"polish": "去 AI 味精修", "expand": "细节扩写", "hook": "强化章尾钩子"}

    def _job() -> Dict[str, Any]:
        skill_rules = _compose_skill_rules(
            book.get("skill_preset_id", ""), book.get("extra_skill_ids"), combat_mode=book.get("combat_mode", "combat")
        )
        new_content = revise_chapter_content(
            book=book,
            chapter=ch,
            action=req.action,
            skill_rules=skill_rules,
            extra_instruction=req.extra_instruction,
        )
        if ch.get("content"):
            save_chapter_revision(ch, source="ai_revise", note=f"{labels.get(req.action, req.action)}前自动快照")
        updated = update_chapter(chapter_id, {"content": new_content}) or ch
        qr = _evaluate_chapter_with_context(updated, book)
        updated = update_chapter(chapter_id, {"quality_report": qr}) or updated
        summary = f"第 {updated['chapter_no']} 章{labels.get(req.action, '润色')}完成（{updated['word_count']} 字｜质检 {qr['score']} 分）"
        add_task_log("revise_chapter", "success", summary)
        return {"ok": True, "summary": summary, "chapter": updated}

    return _enqueue_job(bg, "revise_chapter", f"正在对第 {ch['chapter_no']} 章执行「{labels.get(req.action, req.action)}」...", _job)


@app.post("/api/chapters/{chapter_id}/sync-state", dependencies=[Depends(verify_admin_auth)])
def sync_chapter_state_job(chapter_id: int, bg: BackgroundTasks):
    ch = get_chapter(chapter_id)
    if not ch or not ch.get("content"):
        raise HTTPException(status_code=400, detail="章节不存在或尚未有正文")
    book = get_book(ch["book_id"])
    if not book:
        raise HTTPException(status_code=404, detail="未找到所属书籍")

    def _job() -> Dict[str, Any]:
        diff = extract_chapter_state_diff(
            book=book,
            chapter=ch,
            content=ch["content"],
            characters=list_characters(book["id"]),
            foreshadows=list_foreshadows(book["id"]),
        )
        applied = apply_state_diff_to_db(book["id"], int(ch["chapter_no"]), diff)
        updated = update_chapter(
            chapter_id,
            {"summary": str(diff.get("summary") or ch.get("summary") or ""), "state_diff": diff},
        )
        summary = f"第 {ch['chapter_no']} 章记忆已同步：人物 {applied['chars_updated']}、新伏笔 {applied['fs_added']}、回收 {applied['fs_resolved']}"
        add_task_log("sync_state", "success", summary)
        return {"ok": True, "summary": summary, "chapter": updated, "applied": applied}

    return _enqueue_job(bg, "sync_state", f"正在提取第 {ch['chapter_no']} 章人物与伏笔变更...", _job)


@app.post("/api/chapters/{chapter_id}/deep-review", dependencies=[Depends(require_writer_perm("writer.ai_tools"))])
def deep_review_chapter_job(chapter_id: int, bg: BackgroundTasks):
    """Run oh-story 3-Guard Multi-Role Deep Review (Consistency + Fanqie Pacing + Anti-AI Critic)."""
    ch = get_chapter(chapter_id)
    if not ch or not ch.get("content"):
        raise HTTPException(status_code=400, detail="章节不存在或尚未有正文")
    book = get_book(ch["book_id"])
    if not book:
        raise HTTPException(status_code=404, detail="未找到所属书籍")

    def _job() -> Dict[str, Any]:
        review = deep_review_chapter(
            book=book,
            chapter=ch,
            chapters=list_chapters(book["id"]),
            characters=list_characters(book["id"]),
            foreshadows=list_foreshadows(book["id"]),
            timeline_events=list_timeline_events(book["id"]),
            factions=list_factions(book["id"]),
            volumes=list_volumes(book["id"]),
        )
        updated = update_chapter(chapter_id, {"deep_review": review})
        summary = f"三守卫深度审稿完成：第 {ch['chapter_no']} 章综合 {review.get('overall_score', '-')} 分（{review.get('verdict', '已审')}）"
        add_task_log("deep_review", "success", summary)
        return {"ok": True, "summary": summary, "review": review, "chapter": updated}

    return _enqueue_job(bg, "deep_review", f"三守卫联合审稿中（防吃书 + 番茄留存 + 去 AI 味）...", _job)


# ---------- Server Writing Agent Full Protocol (Least-Privilege: verify_writer_auth) ----------


def _assemble_agent_writing_pack(
    ch: Dict[str, Any],
    meme_query: str = "",
    include_prompts: bool = True,
) -> Dict[str, Any]:
    book = get_book(ch["book_id"])
    if not book:
        raise HTTPException(status_code=404, detail="未找到所属书籍")
    extra_sids = book.get("extra_skill_ids") or []
    global_rules = _get_global_writing_rules()
    book_skill_rules = _compose_book_skill_rules(
        book["skill_preset_id"], extra_sids, combat_mode=book.get("combat_mode", "combat")
    )
    skill_rules = "\n\n".join(p for p in (global_rules, book_skill_rules) if p)
    chapters = list_chapters(book["id"])
    characters = list_characters(book["id"])
    foreshadows = list_foreshadows(book["id"])
    timeline_events = list_timeline_events(book["id"])
    factions = list_factions(book["id"])
    volumes = list_volumes(book["id"])
    memory_summaries = list_memory_summaries(book["id"])
    planned_terms = [str(t).strip() for t in (ch.get("planned_meme_terms") or []) if str(t).strip()]
    if planned_terms or str(meme_query or "").strip():
        meme_res = fetch_memes_for_chapter(
            book_id=book["id"],
            genre=book["genre"],
            scene_tags=ch.get("scene_tags") or [],
            query=meme_query,
            cooldown_chapters=int(book.get("meme_cooldown_chapters", 15)),
            current_chapter_no=int(ch["chapter_no"]),
            meme_intensity=str(book.get("meme_intensity") or "medium"),
            planned_meme_terms=planned_terms,
            book_context_hint=f"{' '.join(book.get('tags') or [])} {book.get('premise') or ''}",
        )
    else:
        # #7 + #26 Soft-density optional-reference mode: do NOT auto-stuff memes or imply per-chapter quota!
        meme_res = {
            "source": "optional_reference_only",
            "items": [],
            "matrix_soft_cooled_count": 0,
            "inflight_demoted_count": 0,
        }
    prompts = build_chapter_writing_prompts(
        book=book,
        chapter=ch,
        chapters=chapters,
        characters=characters,
        foreshadows=foreshadows,
        skill_rules=skill_rules,
        memes=meme_res["items"],
        timeline_events=timeline_events,
        factions=factions,
        volumes=volumes,
        memory_summaries=memory_summaries,
        implicit_recall_fn=run_implicit_entity_recall,
    )
    pacing = analyze_pacing_and_foreshadows(
        chapters, foreshadows, target_chapter_no=int(ch["chapter_no"]), min_emotion=int(book.get("min_emotion") or -2)
    )
    compression_alerts = detect_missing_compressions(book["id"])
    unwritten_cnt = sum(1 for c in chapters if c.get("status") == "outline" or not str(c.get("content") or "").strip())
    outline_warning = (
        f"🟠 本书仅剩 {unwritten_cnt} 章待写细纲（含本章），写完后请及时调用 push-outlines 续写下 8 章细纲！"
        if unwritten_cnt <= 2
        else ""
    )
    prior_written_openings = [
        {"chapter_no": int(c["chapter_no"]), "opening": extract_chapter_opening(c.get("content") or "")}
        for c in sorted(chapters, key=lambda x: int(x.get("chapter_no") or 0))
        if int(c.get("chapter_no") or 0) < int(ch["chapter_no"])
        and str(c.get("status") or "draft") in ("draft", "ready", "published")
        and extract_chapter_opening(c.get("content") or "")
    ][-4:]
    pack: Dict[str, Any] = {
        "ok": True,
        "has_task": True,
        "dispatch_reason": ch.get("dispatch_reason") or "",
        "outline_warning": outline_warning,
        "compression_alerts": compression_alerts,
        "book": book,
        "chapter": ch,
        "volumes": volumes,
        "factions": factions,
        "applied_skill_ids": [book["skill_preset_id"], *[s for s in extra_sids if s != book["skill_preset_id"]]],
        "global_rules": global_rules,
        "book_skill_rules": book_skill_rules,
        "skill_rules": skill_rules,
        "memory_context": prompts["memory_context"],
        "memory_stats": prompts.get("memory_stats") or {},
        "dormant_core_alerts": (prompts.get("memory_stats") or {}).get("dormant_core_alerts") or [],
        "pacing_alerts": pacing["pacing_alerts"],
        "ecg_stats": pacing.get("ecg_stats") or {},
        "word_bounds": compute_book_word_bounds(book),
        "overdue_foreshadows": pacing["overdue_foreshadows"],
        "upcoming_foreshadows": pacing.get("upcoming_foreshadows") or [],
        "dormant_foreshadows": pacing.get("dormant_foreshadows") or [],
        "memes": meme_res["items"],
        "meme_source": meme_res["source"],
        "meme_policy": "置顶梗仅作补盲参考词典，绝非每章任务；鼓励自由发挥，used_meme_terms 留空完全正常",
        "pinned_memes_endpoint": f"/api/agent/memes?pinned_only=true&limit=50&book_id={book['id']}",
        "recent_openings": prior_written_openings,
        "matrix_soft_cooled_count": meme_res.get("matrix_soft_cooled_count", 0),
        "inflight_demoted_count": meme_res.get("inflight_demoted_count", 0),
        "banned_cliches": AI_WEBNOVEL_CLICHES,
        "banned_names": BANNED_OVERUSED_NAMES,
    }
    if include_prompts:
        pack["system_prompt"] = prompts["system_prompt"]
        pack["user_prompt"] = prompts["user_prompt"]
    return pack


@app.get("/api/agent/lint-rules", dependencies=[Depends(verify_read_auth)])
def agent_get_lint_rules(book_id: Optional[int] = Query(default=None)):
    """#6 + #19 + #21 Return authoritative backend lint rules, climax budget & recent written titles for 100% local/remote sync."""
    recent_tic_counts: Dict[str, int] = {}
    known_character_names: List[str] = []
    recent_titles: List[Dict[str, Any]] = []
    recent_openings: List[Dict[str, Any]] = []
    recent_climax_flags: List[bool] = []
    recent_climax_used_count = 0
    word_bounds: Dict[str, int] = compute_book_word_bounds(None)
    if book_id:
        book = get_book(book_id)
        if book:
            word_bounds = compute_book_word_bounds(book)
            known_character_names = [c["name"] for c in list_characters(book_id)]
            written_chs = [
                c for c in list_chapters(book_id)
                if str(c.get("content") or "").strip()
                and str(c.get("status") or "draft") in ("draft", "ready", "published")
            ]
            recent_written = written_chs[-3:]
            for tic in CROSS_CHAPTER_TICS:
                hits_in_chs = sum(1 for rc in recent_written if tic in str(rc.get("content") or ""))
                if hits_in_chs > 0:
                    recent_tic_counts[tic] = hits_in_chs
            recent_titles = [
                {"chapter_no": int(c["chapter_no"]), "title": str(c.get("title") or "").strip()}
                for c in written_chs[-9:]
                if str(c.get("title") or "").strip()
            ]
            recent_openings = [
                {"chapter_no": int(c["chapter_no"]), "opening": extract_chapter_opening(c.get("content") or "")}
                for c in written_chs[-4:]
                if extract_chapter_opening(c.get("content") or "")
            ]
            base_max_w = int(word_bounds.get("max") or 2450)
            # #32 Only chapters that ACTUALLY exceeded base_max_w consume the trailing-5 climax ceiling budget
            recent_climax_flags = [int(rc.get("word_count") or 0) > base_max_w for rc in written_chs[-5:]]
            recent_climax_used_count = sum(1 for flag in recent_climax_flags if flag)
    return {
        "ok": True,
        "book_id": book_id,
        "ai_cliches": AI_WEBNOVEL_CLICHES,
        "cross_chapter_tics": CROSS_CHAPTER_TICS,
        "banned_names": BANNED_OVERUSED_NAMES,
        "skip_lead_chars": list(SKIP_LEAD_CHARS),
        "onomatopoeia_patterns": {
            "standalone_line": COMIC_ONOMATOPOEIA_LINE_PATTERN,
            "elongated_dash": ELONGATED_DASH_PATTERN,
            "sfx_dash": ONOMATOPOEIA_DASH_PATTERN,
            "repeated_bang_sfx": REPEATED_BANG_SFX_PATTERN,
        },
        "style_radar_hyperbole_words": list(STYLE_RADAR_HYPERBOLE_WORDS),
        "style_radar_group_words": list(STYLE_RADAR_GROUP_WORDS),
        "style_radar_contrast_patterns": list(STYLE_RADAR_CONTRAST_PATTERNS),
        "style_radar_meme_cliche_words": list(STYLE_RADAR_MEME_CLICHE_WORDS),
        "style_radar_corp_jargon_words": list(STYLE_RADAR_CORP_JARGON_WORDS),
        "style_radar_opening_weather_pattern": STYLE_RADAR_OPENING_WEATHER_PATTERN,
        "style_radar_announcer_ending_pattern": STYLE_RADAR_ANNOUNCER_ENDING_PATTERN,
        "recent_chapter_tic_counts": recent_tic_counts,
        "recent_titles": recent_titles,
        "recent_openings": recent_openings,
        "climax_max_words_bonus": int(word_bounds.get("climax_bonus") or 0),
        "recent_climax_flags": recent_climax_flags,
        "recent_climax_used_count": recent_climax_used_count,
        "known_character_names": known_character_names,
        "word_bounds": word_bounds,
    }


@app.get("/api/agent/books/{book_id}/outlines", dependencies=[Depends(verify_read_auth)])
def agent_list_book_outlines(
    book_id: int,
    status: str = Query(default="pending"),
    limit: int = Query(default=30, ge=1, le=200),
):
    """#29 Read-only outlines listing for multi-chapter batch writing (default: outline/draft pending chapters)."""
    book = get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到书籍")
    chs = sorted(list_chapters(book_id), key=lambda c: int(c.get("chapter_no") or 0))
    st_mode = str(status or "pending").strip().lower()
    if st_mode == "pending":
        filtered = [c for c in chs if str(c.get("status") or "outline") in ("outline", "draft")]
    elif st_mode == "all":
        filtered = chs
    else:
        allowed = {s.strip() for s in st_mode.split(",") if s.strip()}
        filtered = [c for c in chs if str(c.get("status") or "outline") in allowed]
    items = [
        {
            "chapter_id": c["id"],
            "chapter_no": int(c["chapter_no"]),
            "volume_no": int(c.get("volume_no") or 1),
            "volume_title": c.get("volume_title") or "",
            "title": c.get("title") or "",
            "status": c.get("status") or "outline",
            "word_count": int(c.get("word_count") or 0),
            "emotion_score": int(c.get("emotion_score") or 0),
            "emotion_note": c.get("emotion_note") or "",
            "meme_density": c.get("meme_density") or "",
            "is_climax": bool(c.get("is_climax")),
            "scene_tags": c.get("scene_tags") or [],
            "hook_plan": c.get("hook_plan") or "",
            "outline": c.get("outline") or "",
        }
        for c in filtered[:limit]
    ]
    return {
        "ok": True,
        "book_id": book_id,
        "book_title": book.get("title") or "",
        "status_filter": st_mode,
        "total_matching": len(filtered),
        "items": items,
    }


@app.get("/api/agent/memes", dependencies=[Depends(verify_read_auth)])
def agent_list_pinned_memes(
    pinned_only: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    book_id: Optional[int] = Query(default=None),
):
    """#7 Lightweight read-only pinned-meme study endpoint for Writing Agents (zero hard blocking)."""
    return fetch_pinned_memes_for_agent(pinned_only=pinned_only, limit=limit, book_id=book_id)


@app.patch("/api/agent/memes/{meme_id}/study-note", dependencies=[Depends(require_writer_perm("writer.chapters_write"))])
def agent_update_meme_study_note(meme_id: int, req: MemeStudyNotePatchReq):
    """#7 Proxy Writing Agent's structured 4-line study_note writeback into meme-kb."""
    try:
        return update_meme_study_note_via_bridge(meme_id=meme_id, study_note=req.study_note)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"回写 meme-kb study_note 失败：{exc}")


@app.post("/api/agent/books", dependencies=[Depends(require_writer_perm("writer.books_write"))])
def agent_create_book(req: AgentBookInitReq):
    """Allow Server Writing Agent to open/initialize a full book (Story Bible + volumes + factions + characters + foreshadows + timeline_events + initial outlines + cover)."""
    book = create_book(
        {
            "title": req.title,
            "alt_titles": req.alt_titles,
            "mode": req.mode,
            "genre": req.genre,
            "skill_preset_id": req.skill_preset_id,
            "extra_skill_ids": req.extra_skill_ids,
            "combat_mode": req.combat_mode,
            "min_emotion": req.min_emotion,
            "meme_density": req.meme_density or req.meme_intensity,
            "meme_intensity": req.meme_intensity,
            "meme_cooldown_chapters": req.meme_cooldown_chapters,
            "target_words_per_chapter": req.target_words_per_chapter,
            "min_words_per_chapter": req.min_words_per_chapter,
            "max_words_per_chapter": req.max_words_per_chapter,
            "climax_max_words_bonus": req.climax_max_words_bonus,
            "signing_target_words": req.signing_target_words,
            "blurb": req.blurb,
            "tags": req.tags,
            "premise": req.premise,
            "story_bible": req.story_bible,
            "style_anchor": req.style_anchor,
            "golden_three_eval": req.golden_three_eval,
            "cover_style": req.cover_style,
            "priority": req.priority,
            "daily_target_chapters": req.daily_target_chapters,
            "min_buffer_chapters": req.min_buffer_chapters,
            "paused": req.paused,
        }
    )
    author = get_all_app_settings().get("author_name") or "阿喵冲浪日记"
    cover_url = render_book_cover(book, style_id=req.cover_style, author_name=author)
    book = update_book(book["id"], {"cover_url": cover_url}) or book

    for v in req.volumes:
        if isinstance(v, dict) and v.get("title"):
            upsert_volume(book["id"], v)
    for fac in req.factions:
        if isinstance(fac, dict) and fac.get("name"):
            upsert_faction(book["id"], fac)
    for c in req.characters:
        if isinstance(c, dict) and c.get("name"):
            upsert_character(book["id"], c)
    for f in req.foreshadows:
        if isinstance(f, dict) and f.get("title"):
            create_foreshadow(book["id"], f)
    for te in req.timeline_events:
        if isinstance(te, dict) and te.get("author_truth"):
            create_timeline_event(book["id"], te)
    for idx, ch in enumerate(req.chapters, 1):
        if isinstance(ch, dict):
            upsert_chapter(
                book["id"],
                {
                    "volume_no": ch.get("volume_no", 1),
                    "volume_title": ch.get("volume_title", "第一卷"),
                    "chapter_no": ch.get("chapter_no", idx),
                    "title": ch.get("title") or f"第{idx}章",
                    "scene_tags": ch.get("scene_tags") or [],
                    "meme_density": ch.get("meme_density") or "",
                    "emotion_score": ch.get("emotion_score"),
                    "emotion_note": ch.get("emotion_note") or "",
                    "outline": ch.get("outline") or "",
                    "hook_plan": ch.get("hook_plan") or "",
                    "status": "outline",
                },
            )
    book = get_book(book["id"]) or book
    add_task_log("agent_create_book", "success", f"[写稿 Agent 立项] 《{book['title']}》")
    return {
        "ok": True,
        "book": book,
        "volumes": list_volumes(book["id"]),
        "factions": list_factions(book["id"]),
        "characters": list_characters(book["id"]),
        "foreshadows": list_foreshadows(book["id"]),
        "timeline_events": list_timeline_events(book["id"]),
        "chapters": list_chapters(book["id"]),
    }


@app.patch("/api/agent/books/{book_id}", dependencies=[Depends(require_writer_perm("writer.books_write"))])
def agent_patch_book(book_id: int, req: BookUpdateReq):
    """Allow Server Writing Agent to update Story Bible, blurb, tags, Skill binding, or book lifecycle status (writing/paused/completed/dropped)."""
    patch = req.model_dump(exclude_unset=True)
    if "status" in patch and patch["status"] not in VALID_BOOK_STATUSES:
        raise HTTPException(status_code=400, detail="无效状态，仅支持 writing / paused / completed / dropped")
    updated = update_book(book_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到该书")
    if "status" in patch:
        labels = {"writing": "恢复连载", "paused": "停更暂停", "completed": "标记完结", "dropped": "弃坑止损"}
        add_task_log("agent_book_status", "success", f"[写稿 Agent] 《{updated['title']}》状态变更为：{labels.get(updated['status'], updated['status'])}")
    return {"ok": True, "item": updated}


@app.post("/api/agent/books/{book_id}/characters", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def agent_upsert_character(book_id: int, req: CharacterReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    return {"ok": True, "item": upsert_character(book_id, req.model_dump())}


@app.post("/api/agent/books/{book_id}/factions", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def agent_upsert_faction(book_id: int, req: FactionReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    return {"ok": True, "item": upsert_faction(book_id, req.model_dump())}


@app.post("/api/agent/books/{book_id}/volumes", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def agent_upsert_volume(book_id: int, req: VolumeReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    return {"ok": True, "item": upsert_volume(book_id, req.model_dump())}


@app.patch("/api/agent/books/{book_id}/volumes/{volume_no}", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def agent_patch_volume_by_no(book_id: int, volume_no: int, req: VolumePatchReq):
    """#9 Dynamically adjust a volume's start_chapter / end_chapter / title during live serialization."""
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    patch = req.model_dump(exclude_unset=True)
    updated = update_volume_by_no(book_id, volume_no, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到该卷")
    add_task_log("agent_patch_volume", "success", f"book_id={book_id} 第{volume_no}卷更新：{list(patch.keys())}")
    return {"ok": True, "item": updated}


@app.post("/api/agent/books/{book_id}/foreshadows", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def agent_add_foreshadow(book_id: int, req: ForeshadowReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    return {"ok": True, "item": create_foreshadow(book_id, req.model_dump())}


@app.post("/api/agent/books/{book_id}/timeline", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def agent_add_timeline(book_id: int, req: TimelineEventReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    return {"ok": True, "item": create_timeline_event(book_id, req.model_dump())}


@app.get("/api/agent/next-task", dependencies=[Depends(require_writer_perm("writer.chapters_write"))])
def agent_next_writing_task(
    book_id: Optional[int] = Query(default=None),
    meme_query: str = Query(default=""),
    include_prompts: bool = Query(default=True),
):
    """Single-call endpoint for external Server Writing Agents: returns the next unwritten chapter + full memory & meme pack."""
    ch = get_next_unwritten_chapter(book_id=book_id)
    if not ch:
        return {"ok": True, "has_task": False, "chapter": None}
    return _assemble_agent_writing_pack(ch, meme_query=meme_query, include_prompts=include_prompts)


@app.get("/api/agent/writing-pack/{chapter_id}", dependencies=[Depends(require_writer_perm("writer.chapters_write"))])
def agent_writing_pack_by_id(
    chapter_id: int,
    meme_query: str = Query(default=""),
    include_prompts: bool = Query(default=True),
):
    """Return full memory + Skill + meme-kb writing pack for a specific chapter ID."""
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    return _assemble_agent_writing_pack(ch, meme_query=meme_query, include_prompts=include_prompts)


_SUBMIT_IDEMPOTENCY_TTL_SEC = 600
_SUBMIT_IDEMPOTENCY_MAX_ENTRIES = 512
_submit_idem_lock = threading.Lock()
_submit_idem_cache: Dict[tuple, tuple] = {}  # (book_id, chapter_id, key) -> (expires_at, response_dict)


def _get_idempotent_submit_replay(book_id: int, chapter_id: int, idem_key: str) -> Optional[Dict[str, Any]]:
    k = str(idem_key or "").strip()
    if not k:
        return None
    now_ts = time.time()
    cache_key = (int(book_id), int(chapter_id), k)
    with _submit_idem_lock:
        expired = [ck for ck, (exp, _) in _submit_idem_cache.items() if exp <= now_ts]
        for ck in expired:
            del _submit_idem_cache[ck]
        entry = _submit_idem_cache.get(cache_key)
        if not entry:
            return None
        return {**copy.deepcopy(entry[1]), "idempotent_replay": True}


def _store_idempotent_submit_response(book_id: int, chapter_id: int, idem_key: str, resp: Dict[str, Any]) -> None:
    k = str(idem_key or "").strip()
    if not k:
        return
    now_ts = time.time()
    cache_key = (int(book_id), int(chapter_id), k)
    with _submit_idem_lock:
        if len(_submit_idem_cache) >= _SUBMIT_IDEMPOTENCY_MAX_ENTRIES:
            oldest = sorted(_submit_idem_cache.items(), key=lambda kv: kv[1][0])[:64]
            for ck, _ in oldest:
                _submit_idem_cache.pop(ck, None)
        _submit_idem_cache[cache_key] = (now_ts + _SUBMIT_IDEMPOTENCY_TTL_SEC, copy.deepcopy(resp))


@app.post("/api/agent/submit-chapter/{chapter_id}", dependencies=[Depends(require_writer_perm("writer.chapters_write"))])
def agent_submit_chapter(
    chapter_id: int,
    req: AgentSubmitChapterReq,
    bg: BackgroundTasks,
    idempotency_key: str = Header(default="", alias="Idempotency-Key"),
):
    """Server Writing Agent submits finished prose + optional state diff -> runs hard quality gate, updates memory DB & triggers unified DeepSeek daemon."""
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    book = get_book(ch["book_id"])
    if not book:
        raise HTTPException(status_code=404, detail="未找到所属书籍")

    # #18 Idempotency replay protection (10-minute TTL; prevents duplicate affinity/stats accumulation on network retry)
    idem_k = str(idempotency_key or "").strip()[:128]
    if idem_k and not req.dry_run:
        replayed = _get_idempotent_submit_replay(int(book["id"]), int(chapter_id), idem_k)
        if replayed is not None:
            return replayed

    # #11 Published chapter anti-overwrite lock (409 Conflict unless dry_run or allow_reopen_published=True)
    if ch.get("status") == "published" and not req.dry_run and not req.allow_reopen_published:
        raise HTTPException(
            status_code=409,
            detail=(
                f"第 {ch['chapter_no']} 章已发布（published），禁止通过 submit-chapter 覆盖或退回 ready/draft 以防重复发布；"
                "如需纯修稿同步归档文本，请改用 PATCH /api/agent/chapters/{id}/polish（锁定维持 published 不变），或显式传 allow_reopen_published=true。"
            ),
        )

    # #6 Check Markdown artifacts BEFORE normalization so stray ** / ## / ``` are explicitly flagged instead of silently stripped
    raw_md_hits = detect_markdown_artifacts(req.content)
    if raw_md_hits:
        cleaned_content = "\n\n".join(line.strip() for line in str(req.content or "").splitlines() if line.strip()).strip()
    else:
        cleaned_content = normalize_fanqie_mobile_paragraphs(req.content)

    cleaned_memes = [str(t).strip() for t in req.used_meme_terms if str(t).strip()][:12]
    preview_ch = {
        **ch,
        "title": (req.title or ch["title"]).strip()[:60],
        "content": cleaned_content,
        "used_meme_terms": cleaned_memes,
        "is_climax": bool(req.is_climax),
        "emotion_score": req.emotion_score if req.emotion_score is not None else ch.get("emotion_score"),
    }
    qr = _evaluate_chapter_with_context(preview_ch, book, raw_content=req.content)

    if req.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "word_count": qr["word_count"],
            "would_pass_ready": qr["level"] == "green",
            "quality_report": qr,
            "title_pattern_warnings": qr.get("title_pattern_warnings") or [],
        }

    if ch.get("content"):
        save_chapter_revision(ch, source="agent_submit", note="写稿 Agent 覆盖提交前自动快照")

    requested_status = req.status if req.status in ("draft", "ready") else "draft"
    downgraded_to_draft = False
    if requested_status == "ready" and qr["level"] != "green":
        effective_status = "draft"
        downgraded_to_draft = True
    else:
        effective_status = requested_status

    em_score = (
        int(req.emotion_score)
        if req.emotion_score is not None
        else estimate_chapter_emotion(cleaned_content, ch.get("scene_tags"))
    )
    ch_update_payload: Dict[str, Any] = {
        "title": preview_ch["title"],
        "content": cleaned_content,
        "used_meme_terms": cleaned_memes,
        "summary": req.summary.strip() if req.summary.strip() else None,
        "emotion_score": em_score,
        "emotion_note": req.emotion_note.strip() if req.emotion_note.strip() else None,
        "is_climax": bool(req.is_climax),
        "status": effective_status,
    }
    if req.meme_density is not None:
        ch_update_payload["meme_density"] = req.meme_density
    if effective_status == "ready":
        ch_update_payload["locked_for_edit"] = False
    updated = update_chapter(chapter_id, ch_update_payload) or ch

    state_diff: Dict[str, Any] = {
        "summary": req.summary.strip(),
        "character_updates": req.character_updates,
        "faction_updates": req.faction_updates,
        "new_foreshadows": req.new_foreshadows,
        "progressed_foreshadows": req.progressed_foreshadows,
        "resolved_foreshadows": req.resolved_foreshadows,
        "timeline_event": req.timeline_event,
        "timeline_events": req.timeline_events,
    }
    has_agent_diff = bool(
        req.character_updates
        or req.faction_updates
        or req.new_foreshadows
        or req.progressed_foreshadows
        or req.resolved_foreshadows
        or req.timeline_event
        or req.timeline_events
    )
    should_apply_state = (not req.skip_state_update) and ((effective_status == "ready") or bool(req.apply_state_on_draft))
    daemon_flags = get_deepseek_daemon_flags()
    daemon_wants_run = (
        (not req.skip_ai_audit)
        and (not req.skip_state_update)
        and effective_status == "ready"
        and has_llm_configured()
        and any(
            daemon_flags.get(k, True)
            for k in ("deepseek_auto_memory", "deepseek_auto_compress", "deepseek_semantic_audit")
        )
    )

    # Legacy blocking fallback ONLY if daemon auto-memory is off
    if should_apply_state and not has_agent_diff and req.auto_sync_state and not (daemon_wants_run and daemon_flags.get("deepseek_auto_memory", True)):
        try:
            state_diff = extract_chapter_state_diff(
                book=book,
                chapter=updated,
                content=cleaned_content,
                characters=list_characters(book["id"]),
                foreshadows=list_foreshadows(book["id"]),
            )
            has_agent_diff = True
        except Exception:
            pass

    empty_applied: Dict[str, Any] = {
        "chars_updated": 0,
        "fs_added": 0,
        "fs_progressed": 0,
        "fs_resolved": 0,
        "timeline_added": 0,
        "factions_updated": 0,
        "stats_diff": [],
    }
    if should_apply_state:
        applied = apply_state_diff_to_db(
            book["id"],
            int(updated["chapter_no"]),
            state_diff if has_agent_diff else {},
            chapter_content=cleaned_content,
        )
    else:
        applied = empty_applied

    updated = update_chapter(
        chapter_id,
        {
            "quality_report": qr,
            "summary": str(state_diff.get("summary") or updated.get("summary") or ""),
            "state_diff": state_diff if not req.skip_state_update else (updated.get("state_diff") or {}),
        },
    ) or updated

    # Unified single-pass async DeepSeek memory maintenance + pyramid compression + semantic audit
    memory_job_id = ""
    if daemon_wants_run:
        agent_updated_names = [
            str(cu.get("name") or "").strip()
            for cu in (req.character_updates or [])
            if isinstance(cu, dict) and str(cu.get("name") or "").strip()
        ]
        bid_cap = int(book["id"])
        cid_cap = int(chapter_id)
        ch_no_cap = int(updated["chapter_no"])

        def _daemon_job():
            return run_post_submit_maintenance(
                book_id=bid_cap,
                chapter_id=cid_cap,
                agent_already_updated_chars=agent_updated_names,
            )

        job_info = _enqueue_job(
            bg,
            "deepseek_memory_daemon",
            f"DeepSeek 记忆管家正在维护《{book['title']}》第{ch_no_cap}章记忆、压缩与语义审计...",
            _daemon_job,
        )
        memory_job_id = job_info["job_id"]

    downgrade_note = "｜⚠️质检非green已强降draft" if downgraded_to_draft else ""
    summary = (
        f"[Server Agent 提交] 第 {updated['chapter_no']} 章《{updated['title']}》"
        f"（{updated['word_count']} 字｜质检 {qr['score']} 分 [{qr['level']}]｜状态 {updated['status']}{downgrade_note}）"
    )
    add_task_log("agent_submit_chapter", "success", summary)
    resp_payload = {
        "ok": True,
        "summary": summary,
        "chapter": updated,
        "quality_report": qr,
        "title_pattern_warnings": qr.get("title_pattern_warnings") or [],
        "downgraded_to_draft": downgraded_to_draft,
        "state_deferred": bool((has_agent_diff and not should_apply_state) or req.skip_state_update),
        "state_applied": applied,
        "stats_diff": applied.get("stats_diff") or [],
        "memory_job_id": memory_job_id,
    }
    if idem_k:
        _store_idempotent_submit_response(int(book["id"]), int(chapter_id), idem_k, resp_payload)
    return resp_payload


@app.patch("/api/agent/chapters/{chapter_id}/polish", dependencies=[Depends(require_writer_perm("writer.chapters_write"))])
def agent_polish_chapter(chapter_id: int, req: AgentPolishChapterReq, bg: BackgroundTasks):
    """#10 Plan A + #11 + #13: Writer-Key pure prose/title polish endpoint (zero state writeback, locks published status)."""
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    book = get_book(ch["book_id"])
    if not book:
        raise HTTPException(status_code=404, detail="未找到所属书籍")

    raw_content = req.content if req.content is not None else str(ch.get("content") or "")
    if req.content is not None:
        raw_md_hits = detect_markdown_artifacts(req.content)
        if raw_md_hits:
            cleaned_content = "\n\n".join(line.strip() for line in str(req.content or "").splitlines() if line.strip()).strip()
        else:
            cleaned_content = normalize_fanqie_mobile_paragraphs(req.content)
    else:
        cleaned_content = str(ch.get("content") or "")

    next_title = (req.title.strip()[:60] if (req.title is not None and req.title.strip()) else ch["title"])
    next_memes = (
        [str(t).strip() for t in req.used_meme_terms if str(t).strip()][:12]
        if req.used_meme_terms is not None
        else (ch.get("used_meme_terms") or [])
    )
    preview_ch = {
        **ch,
        "title": next_title,
        "content": cleaned_content,
        "used_meme_terms": next_memes,
    }
    qr = _evaluate_chapter_with_context(preview_ch, book, raw_content=raw_content)

    if req.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "word_count": qr["word_count"],
            "would_pass_ready": qr["level"] == "green",
            "quality_report": qr,
            "title_pattern_warnings": qr.get("title_pattern_warnings") or [],
            "published_status_locked": ch.get("status") == "published",
        }

    if ch.get("content") and req.content is not None and cleaned_content != ch.get("content"):
        save_chapter_revision(ch, source="agent_polish", note="写稿 Agent 纯修稿 /polish 覆盖前自动快照")

    was_published = ch.get("status") == "published"
    downgraded_to_draft = False
    if was_published:
        effective_status = "published"
    elif req.status in ("draft", "ready"):
        if req.status == "ready" and qr["level"] != "green":
            effective_status = "draft"
            downgraded_to_draft = True
        else:
            effective_status = req.status
    else:
        effective_status = ch.get("status") or "draft"

    patch: Dict[str, Any] = {
        "title": next_title,
        "content": cleaned_content,
        "used_meme_terms": next_memes,
        "quality_report": qr,
        "status": effective_status,
    }
    if req.summary is not None:
        patch["summary"] = req.summary.strip()
    if req.emotion_score is not None:
        patch["emotion_score"] = int(req.emotion_score)
    if req.emotion_note is not None:
        patch["emotion_note"] = req.emotion_note.strip()
    if req.meme_density is not None:
        patch["meme_density"] = req.meme_density

    updated = update_chapter(chapter_id, patch) or ch
    memory_job_id = ""
    if not req.skip_ai_audit and has_llm_configured():
        bid_cap, cid_cap, ch_no_cap = int(book["id"]), int(chapter_id), int(updated["chapter_no"])
        mem_job = _enqueue_job(
            bg,
            "deepseek_memory_daemon",
            f"第 {ch_no_cap} 章纯修稿安全语义审计中...",
            lambda: run_post_submit_maintenance(book_id=bid_cap, chapter_id=cid_cap, force=True),
        )
        memory_job_id = mem_job["job_id"]

    add_task_log(
        "agent_polish",
        "success",
        f"[Server Agent /polish] 纯修稿《{book['title']}》第{updated['chapter_no']}章（{updated['word_count']}字｜质检{qr['score']}分｜状态:{effective_status}｜零状态回写）",
    )
    return {
        "ok": True,
        "polished": True,
        "state_skipped": True,
        "published_status_locked": was_published,
        "downgraded_to_draft": downgraded_to_draft,
        "chapter": updated,
        "quality_report": qr,
        "title_pattern_warnings": qr.get("title_pattern_warnings") or [],
        "memory_job_id": memory_job_id,
    }


@app.post("/api/agent/books/{book_id}/chapters/batch-outlines", dependencies=[Depends(require_writer_perm("writer.chapters_write"))])
def agent_batch_upsert_outlines(book_id: int, req: AgentBatchOutlinesReq):
    """Allow Server Writing Agent to directly upload/update planned chapter outlines with #4 title pattern dedup."""
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    existing_chs = list_chapters(book_id)
    min_new_no = min(int(c.chapter_no) for c in req.chapters)
    prior_titles = [
        str(c.get("title") or "")
        for c in sorted(existing_chs, key=lambda x: int(x.get("chapter_no") or 0))
        if int(c.get("chapter_no") or 0) < min_new_no
    ][-9:]
    batch_titles = [str(c.title or "") for c in sorted(req.chapters, key=lambda x: int(x.chapter_no))]
    title_pattern_warnings = check_title_pattern_warnings(prior_titles, batch_titles)
    saved = [upsert_chapter(book_id, {**c.model_dump(), "status": "outline"}) for c in req.chapters]
    add_task_log("agent_batch_outlines", "success", f"[Server Agent] 写入 {len(saved)} 章细纲")
    return {
        "ok": True,
        "count": len(saved),
        "items": saved,
        "title_pattern_warnings": title_pattern_warnings,
    }


# ---------- Export (TXT / ZIP) & Fanqie Publishing Agent Queue API ----------


@app.get("/api/books/{book_id}/export/txt", dependencies=[Depends(verify_read_auth)], response_class=PlainTextResponse)
def export_book_txt(book_id: int, volume_no: Optional[int] = Query(default=None)):
    """#16 Clean TXT export (whole book or single volume, strips any stray <!-- META --> header)."""
    book = get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到该书")
    chapters = [
        c for c in list_chapters(book_id)
        if c.get("content") and (volume_no is None or int(c.get("volume_no") or 1) == int(volume_no))
    ]
    header = f"《{book['title']}》" + (f" · 第{volume_no}卷" if volume_no is not None else "")
    lines = [header, f"简介：{book.get('blurb', '')}", "", "=" * 40, ""]
    for c in chapters:
        body = re.sub(r"^<!--\s*META\s*\{[\s\S]*?\}\s*-->\s*", "", str(c["content"] or "")).strip()
        lines.append(f"第{c['chapter_no']}章 {c['title']}")
        lines.append("")
        lines.append(body)
        lines.append("")
        lines.append("-" * 30)
        lines.append("")
    return "\n".join(lines)


@app.get("/api/books/{book_id}/export/volumes-zip", dependencies=[Depends(verify_read_auth)])
def export_book_volumes_zip(book_id: int):
    """#16 Clean per-volume TXT ZIP export (strips any <!-- META --> headers, resolves volume ranges for legacy books)."""
    book = get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到该书")
    chapters = [c for c in list_chapters(book_id) if c.get("content")]
    vols = list_volumes(book_id)
    vols_meta = {int(v["volume_no"]): v.get("title") or f"第{v['volume_no']}卷" for v in vols}
    vol_ranges = [
        (int(v["volume_no"]), int(v.get("start_chapter") or 0), int(v.get("end_chapter") or 0))
        for v in vols
        if int(v.get("start_chapter") or 0) > 0 and int(v.get("end_chapter") or 0) >= int(v.get("start_chapter") or 0)
    ]
    vol_map: Dict[int, List[Dict[str, Any]]] = {}
    for c in chapters:
        ch_no = int(c.get("chapter_no") or 1)
        resolved_vno = 0
        for vno_r, s_ch, e_ch in vol_ranges:
            if s_ch <= ch_no <= e_ch:
                resolved_vno = vno_r
                break
        if resolved_vno <= 0:
            resolved_vno = int(c.get("volume_no") or 1)
        vol_map.setdefault(resolved_vno, []).append(c)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for vno in sorted(vol_map.keys()):
            vtitle = vols_meta.get(vno) or str(vol_map[vno][0].get("volume_title") or f"第{vno}卷")
            clean_vt = re.sub(r"[（(\[【]\s*(?:第\s*)?\d+\s*[~\-～—–至到]+\s*(?:第\s*)?\d+\s*章?\s*[）)\]】]", "", vtitle).strip() or vtitle
            safe_vt = "".join(ch for ch in clean_vt if ch not in r'\/:*?"<>|')[:24].rstrip("（([【 _-")
            vlines = [f"《{book['title']}》第{vno}卷 {vtitle}", "", "=" * 40, ""]
            for c in sorted(vol_map[vno], key=lambda x: int(x["chapter_no"])):
                body = re.sub(r"^<!--\s*META\s*\{[\s\S]*?\}\s*-->\s*", "", str(c["content"] or "")).strip()
                vlines.append(f"第{c['chapter_no']}章 {c['title']}")
                vlines.append("")
                vlines.append(body)
                vlines.append("")
                vlines.append("")
            zf.writestr(f"第{vno:02d}卷_{safe_vt}.txt", "\n".join(vlines).strip() + "\n")
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="book_{book_id}_volumes_clean.zip"'},
    )


@app.get("/api/books/{book_id}/export/zip", dependencies=[Depends(verify_read_auth)])
def export_book_zip(book_id: int):
    book = get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到该书")
    chapters = [c for c in list_chapters(book_id) if c.get("content")]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("00_书名简介与设定圣经.txt", f"书名：{book['title']}\n\n简介：\n{book.get('blurb', '')}\n\n设定圣经：\n{book.get('story_bible', '')}")
        for c in chapters:
            safe_title = "".join(ch for ch in c["title"] if ch not in r'\/:*?"<>|')[:30]
            fname = f"第{int(c['chapter_no']):04d}章_{safe_title}.txt"
            zf.writestr(fname, f"第{c['chapter_no']}章 {c['title']}\n\n{c['content']}\n")
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="book_{book_id}_chapters.zip"'},
    )


@app.get("/api/publisher/overview", dependencies=[Depends(require_publisher_perm("publisher.queue_read"))])
def publisher_overview():
    """Publisher Agent single-call book catalog: book metadata, cover, signing readiness, calibrated volumes & queue counts."""
    author = (get_all_app_settings().get("author_name") or "").strip() or "阿喵冲浪日记"
    books_out: List[Dict[str, Any]] = []
    for b in list_books():
        vols = [
            {
                "volume_no": int(v["volume_no"]),
                "title": v.get("title") or f"第{v['volume_no']}卷",
                "start_chapter": int(v.get("start_chapter") or 0),
                "end_chapter": int(v.get("end_chapter") or 0),
                "status": v.get("status") or "active",
            }
            for v in list_volumes(b["id"])
        ]
        target_sig = int(b.get("signing_target_words") or 150000)
        tot_words = int(b.get("total_words") or 0)
        books_out.append(
            {
                "id": b["id"],
                "title": b["title"],
                "alt_titles": b.get("alt_titles") or [],
                "genre": b["genre"],
                "mode": b["mode"],
                "status": b.get("status") or "writing",
                "paused": bool(b.get("paused", False)),
                "blurb": b.get("blurb") or "",
                "tags": b.get("tags") or [],
                "cover_url": b.get("cover_url") or "",
                "signing_target_words": target_sig,
                "total_words": tot_words,
                "ready_for_signing": tot_words >= target_sig,
                "chapters_total": int(b.get("chapters_total") or 0),
                "chapters_written": int(b.get("chapters_written") or 0),
                "chapters_ready": int(b.get("chapters_ready") or 0),
                "chapters_published": int(b.get("chapters_published") or 0),
                "volumes": vols,
            }
        )
    return {"ok": True, "author_name": author, "items": books_out}


@app.get("/api/chapters/queue", dependencies=[Depends(require_publisher_perm("publisher.queue_read"))])
def get_publish_queue(
    status: str = Query(default="ready"),
    book_id: Optional[int] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    return {"items": query_publish_queue(status=status, book_id=book_id, limit=limit)}


@app.get("/api/chapters/latest", dependencies=[Depends(require_publisher_perm("publisher.queue_read"))])
def latest_chapter_for_agent(
    status: str = Query(default="ready", description="默认拉取下一章待发布 (ready) 章节"),
    book_id: Optional[int] = Query(default=None),
):
    """Single-call endpoint for external Fanqie Publishing Agents (pulls lowest chapter_no ready chapter)."""
    items = query_publish_queue(status=status, book_id=book_id, limit=1)
    if not items:
        return {"ok": True, "has_chapter": False, "item": None}
    return {"ok": True, "has_chapter": True, "item": items[0]}


@app.post("/api/chapters/{chapter_id}/mark-published", dependencies=[Depends(require_publisher_perm("publisher.mark_published"))])
def mark_chapter_published(chapter_id: int, req: MarkPublishedReq):
    """Allowed ONLY for Admin or external Publishing Agents using publisher_api_key to close the Fanqie upload loop (idempotent & rejects empty chapters)."""
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    if not str(ch.get("content") or "").strip():
        raise HTTPException(status_code=400, detail="该章节尚无正文内容，禁止标记为已发布")
    url_clean = req.published_url.strip()
    if ch.get("status") == "published":
        if url_clean and not str(ch.get("published_url") or "").strip():
            ch = update_chapter(chapter_id, {"published_url": url_clean}) or ch
        return {"ok": True, "already_published": True, "item": ch}
    updated = update_chapter(
        chapter_id,
        {
            "status": "published",
            "published_at": now_iso(),
            "published_url": url_clean,
            "publish_error": "",
            "locked_for_edit": False,
        },
    )
    add_task_log("mark_published", "success", f"[发布 Agent] 第 {ch['chapter_no']} 章《{ch['title']}》已标记为 published")
    return {"ok": True, "already_published": False, "item": updated}


@app.post("/api/publisher/books/{book_id}/mark-published-batch", dependencies=[Depends(require_publisher_perm("publisher.mark_published"))])
def publisher_mark_published_batch(book_id: int, req: MarkPublishedBatchReq):
    """Batch mark uploaded chapters of a book as published (ideal for whole-book 15w/30w Fanqie upload completion)."""
    book = get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="未找到该书")
    if not req.chapter_ids and not req.chapter_nos:
        raise HTTPException(status_code=400, detail="请至少传入 chapter_ids 或 chapter_nos 列表")
    res = mark_chapters_published_batch(
        book_id=book_id,
        chapter_ids=req.chapter_ids,
        chapter_nos=req.chapter_nos,
        published_url=req.published_url,
    )
    add_task_log(
        "mark_published_batch",
        "success",
        f"[发布 Agent 批量已发] 《{book['title']}》新标已发 {res['updated_count']} 章（已幂等跳过 {res['already_published_count']} 章）",
    )
    return res


@app.post("/api/chapters/{chapter_id}/unready", dependencies=[Depends(require_writer_perm("writer.chapters_write"))])
def unready_chapter_for_edit(chapter_id: int):
    """Safely move an unpublished `ready` chapter back to `draft` and lock it for editing (blocks `published` chapters!)."""
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    if ch.get("status") == "published":
        raise HTTPException(status_code=400, detail="该章节已发布到番茄，严禁退回草稿以防重复发布")
    if ch.get("status") != "ready":
        raise HTTPException(status_code=400, detail=f"仅支持将 ready 状态章节退回修稿（当前状态：{ch.get('status')}）")
    updated = update_chapter(chapter_id, {"status": "draft", "locked_for_edit": True})
    add_task_log("unready_chapter", "success", f"第 {ch['chapter_no']} 章《{ch['title']}》已退回 draft 并加修稿锁")
    return {"ok": True, "item": updated}


@app.post("/api/chapters/{chapter_id}/publish-failed", dependencies=[Depends(require_publisher_perm("publisher.metrics_write"))])
def report_chapter_publish_failed(chapter_id: int, req: PublishFailedReq):
    """Publishing Agent reports upload failure -> records error & attempts for dashboard red alert."""
    ch = get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="未找到该章节")
    attempts = int(ch.get("publish_attempts") or 0) + 1
    updated = update_chapter(
        chapter_id,
        {"publish_error": req.error.strip()[:500], "publish_attempts": attempts},
    )
    add_task_log("publish_failed", "error", f"第 {ch['chapter_no']} 章《{ch['title']}》发布失败(第{attempts}次)：{req.error.strip()[:120]}")
    return {"ok": True, "item": updated}


# ---------- V3 Pyramid Memory, Change Logs, Style Anchor & Retention Advisor ----------


class MemorySummaryPatchReq(BaseModel):
    scope: Optional[str] = None  # "arc" | "volume"
    volume_no: Optional[int] = Field(default=None, ge=1)
    start_chapter: Optional[int] = Field(default=None, ge=1)
    end_chapter: Optional[int] = Field(default=None, ge=1)
    summary: Optional[str] = Field(default=None, max_length=1500)


@app.post("/api/agent/books/{book_id}/summaries", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def upsert_book_memory_summary(book_id: int, req: MemorySummaryReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    if req.end_chapter < req.start_chapter:
        raise HTTPException(status_code=400, detail="end_chapter 不能小于 start_chapter")
    item = upsert_memory_summary(book_id, req.model_dump())
    add_task_log("memory_summary", "success", f"book_id={book_id} 写入 {item['scope']} 摘要（第{item['volume_no']}卷 第{item['start_chapter']}~{item['end_chapter']}章）")
    return {"ok": True, "item": item, "compression_alerts": detect_missing_compressions(book_id)}


@app.patch("/api/agent/books/{book_id}/summaries/{summary_id}", dependencies=[Depends(require_writer_perm("writer.memory_write"))])
def patch_book_memory_summary(book_id: int, summary_id: int, req: MemorySummaryPatchReq):
    """#17 Update an existing summary's scope (arc <-> volume), volume_no, chapter range, or text."""
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    if req.start_chapter is not None and req.end_chapter is not None and req.end_chapter < req.start_chapter:
        raise HTTPException(status_code=400, detail="end_chapter 不能小于 start_chapter")
    item = update_memory_summary(book_id, summary_id, req.model_dump(exclude_unset=True))
    if not item:
        raise HTTPException(status_code=404, detail="未找到该记忆摘要")
    add_task_log("memory_summary_patch", "success", f"book_id={book_id} 修正摘要 #{summary_id} → {item['scope']}（第{item['volume_no']}卷 第{item['start_chapter']}~{item['end_chapter']}章）")
    return {"ok": True, "item": item, "compression_alerts": detect_missing_compressions(book_id)}


@app.delete("/api/summaries/{summary_id}", dependencies=[Depends(require_writer_perm("writer.delete_items"))])
def remove_memory_summary(summary_id: int):
    if not delete_memory_summary(summary_id):
        raise HTTPException(status_code=404, detail="未找到该阶段摘要")
    return {"ok": True}


@app.get("/api/books/{book_id}/memory-logs", dependencies=[Depends(verify_read_auth)])
def read_book_memory_logs(book_id: int, limit: int = Query(default=30, ge=1, le=100)):
    return {
        "items": list_memory_change_logs(book_id, limit=limit),
        "summaries": list_memory_summaries(book_id),
        "compression_alerts": detect_missing_compressions(book_id),
    }


@app.post("/api/books/{book_id}/memory-logs/{log_id}/revert", dependencies=[Depends(verify_admin_auth)])
def revert_book_memory_log(book_id: int, log_id: int):
    try:
        res = revert_memory_change_log(book_id, log_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    add_task_log("memory_log_revert", "success", res["summary"])
    return res


@app.post("/api/books/{book_id}/memory-backfill", dependencies=[Depends(verify_admin_auth)])
def trigger_book_memory_backfill(book_id: int):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    res = backfill_book_character_memory(book_id)
    return {"ok": True, **res}


@app.post("/api/books/{book_id}/extract-style-anchor", dependencies=[Depends(require_writer_perm("writer.books_write"))])
def extract_style_anchor_endpoint(book_id: int):
    try:
        return extract_book_style_anchor(book_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文风锚点提炼失败：{e}")


# ---------- V3 Publishing Agent Metrics Feedback & AI Retention Diagnosis ----------


@app.post("/api/publisher/books/{book_id}/metrics", dependencies=[Depends(require_publisher_perm("publisher.metrics_write"))])
def publisher_upsert_metrics(book_id: int, req: BookMetricsReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    item = upsert_book_metrics(book_id, req.model_dump())
    add_task_log(
        "book_metrics",
        "success",
        f"book_id={book_id} {item['record_date']} 实盘回流：在读 {item['readers_active']}｜3章完读 {item['completion_ch3']}%｜10章完读 {item['completion_ch10']}%",
    )
    return {"ok": True, "item": item}


@app.post("/api/publisher/books/{book_id}/packaging", dependencies=[Depends(require_publisher_perm("publisher.metrics_write"))])
def publisher_add_packaging_experiment(book_id: int, req: PackagingExperimentReq):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    item = add_packaging_experiment(book_id, req.model_dump())
    return {"ok": True, "item": item}


@app.get("/api/books/{book_id}/metrics", dependencies=[Depends(verify_read_auth)])
def get_book_metrics_bundle(book_id: int):
    if not get_book(book_id):
        raise HTTPException(status_code=404, detail="未找到该书")
    return {
        "metrics": list_book_metrics(book_id, limit=30),
        "packaging_experiments": list_packaging_experiments(book_id, limit=20),
    }


@app.post("/api/books/{book_id}/retention-diagnosis", dependencies=[Depends(verify_admin_auth)])
def book_retention_diagnosis_endpoint(book_id: int):
    flags = get_deepseek_daemon_flags()
    if not flags.get("deepseek_retention_advisor", True):
        raise HTTPException(status_code=400, detail="已在「⚙️ 设置」中关闭 AI 留存诊断开关")
    try:
        return generate_retention_diagnosis(book_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI 留存诊断失败：{e}")


# ---------- Jobs, Logs & Backup ----------


@app.get("/api/tasks/status/{job_id}", dependencies=[Depends(verify_read_auth)])
def get_job_status(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")
    return job


@app.get("/api/tasks/logs", dependencies=[Depends(verify_read_auth)])
def get_logs(limit: int = Query(default=30, ge=1, le=100)):
    return {"items": list_task_logs(limit=limit)}


@app.post("/api/maintenance/backup", dependencies=[Depends(verify_admin_auth)])
def trigger_backup():
    bk = backup_database(keep_last=7)
    summary = f"在线热备完成：{bk['backup_file']}（{bk['backup_size_kb']} KB，滚动保留 {bk['kept_count']} 份）"
    add_task_log("backup", "success", summary)
    return {"ok": True, "summary": summary, "backup": bk}
