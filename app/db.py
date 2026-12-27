"""SQLite WAL persistence layer for Fanqie AI Webnovel Studio.

Tables:
- books: Book metadata, Story Bible, mode (serial/short_story), genre, meme intensity, cover_url
- characters: Structured character state cards (realm, location, traits, status, relationships, items)
- foreshadows: Foreshadowing ledger (clue, planted_chapter, target_chapter, status: open/resolved)
- chapters: Volume/chapter outlines, full text, summary, used_meme_terms, quality_report, status (outline/draft/ready/published)
- skill_presets: Customizable Fanqie writing Skill templates (seeded from DEFAULT_SKILL_PRESETS)
- task_logs: Background task audit trail (Asia/Shanghai timestamps)
- app_settings: Online configuration (Dual LLM keys/models, meme-kb bridge, API_KEY, image gen)
"""

import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.config import (
    DEFAULT_SKILL_PRESETS,
    VALID_COMBAT_MODES,
    VALID_MEME_DENSITIES,
    density_to_legacy_intensity,
    infer_default_combat_mode,
    infer_default_min_emotion,
    normalize_meme_density,
    normalize_scene_tags,
    now_iso,
    settings,
    shanghai_today,
)


@contextmanager
def get_conn(db_path: Optional[str] = None):
    conn = sqlite3.connect(db_path or settings.DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[str] = None) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                alt_titles TEXT NOT NULL DEFAULT '[]',
                mode TEXT NOT NULL DEFAULT 'serial',
                genre TEXT NOT NULL DEFAULT '都市脑洞',
                skill_preset_id TEXT NOT NULL DEFAULT 'fanqie_brainhole',
                meme_intensity TEXT NOT NULL DEFAULT 'medium',
                meme_cooldown_chapters INTEGER NOT NULL DEFAULT 15,
                target_words_per_chapter INTEGER NOT NULL DEFAULT 2300,
                blurb TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                premise TEXT NOT NULL DEFAULT '',
                story_bible TEXT NOT NULL DEFAULT '',
                golden_three_eval TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                cover_style TEXT NOT NULL DEFAULT 'urban_neon',
                status TEXT NOT NULL DEFAULT 'writing',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT '配角',
                personality TEXT NOT NULL DEFAULT '',
                appearance TEXT NOT NULL DEFAULT '',
                realm_or_level TEXT NOT NULL DEFAULT '',
                location TEXT NOT NULL DEFAULT '',
                relationships TEXT NOT NULL DEFAULT '',
                items_or_abilities TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '活跃',
                notes TEXT NOT NULL DEFAULT '',
                affinity INTEGER NOT NULL DEFAULT -1,
                affinity_type TEXT NOT NULL DEFAULT 'romance',
                affinity_stage TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS foreshadows (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                planted_chapter INTEGER NOT NULL DEFAULT 1,
                resolved_chapter INTEGER NOT NULL DEFAULT 0,
                priority TEXT NOT NULL DEFAULT 'normal',
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                volume_no INTEGER NOT NULL DEFAULT 1,
                volume_title TEXT NOT NULL DEFAULT '第一卷',
                chapter_no INTEGER NOT NULL,
                title TEXT NOT NULL,
                scene_tags TEXT NOT NULL DEFAULT '[]',
                outline TEXT NOT NULL DEFAULT '',
                hook_plan TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                word_count INTEGER NOT NULL DEFAULT 0,
                planned_meme_terms TEXT NOT NULL DEFAULT '[]',
                used_meme_terms TEXT NOT NULL DEFAULT '[]',
                state_diff TEXT NOT NULL DEFAULT '{}',
                quality_report TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'outline',
                published_at TEXT NOT NULL DEFAULT '',
                published_url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(book_id, chapter_no),
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS skill_presets (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                desc TEXT NOT NULL DEFAULT '',
                rules_markdown TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS timeline_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                chapter_no INTEGER NOT NULL DEFAULT 1,
                in_world_time TEXT NOT NULL DEFAULT '',
                author_truth TEXT NOT NULL,
                reader_known TEXT NOT NULL DEFAULT '',
                revealed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS factions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT '宗门/组织',
                leaders TEXT NOT NULL DEFAULT '',
                territory TEXT NOT NULL DEFAULT '',
                resources TEXT NOT NULL DEFAULT '',
                relation TEXT NOT NULL DEFAULT '中立',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS volumes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                volume_no INTEGER NOT NULL DEFAULT 1,
                title TEXT NOT NULL,
                target_words INTEGER NOT NULL DEFAULT 100000,
                main_map TEXT NOT NULL DEFAULT '',
                main_boss TEXT NOT NULL DEFAULT '',
                goal TEXT NOT NULL DEFAULT '',
                climax TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(book_id, volume_no),
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS chapter_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id INTEGER NOT NULL,
                book_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                word_count INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'manual',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(chapter_id) REFERENCES chapters(id) ON DELETE CASCADE,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS task_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_name TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS memory_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                scope TEXT NOT NULL DEFAULT 'arc',
                volume_no INTEGER NOT NULL DEFAULT 1,
                start_chapter INTEGER NOT NULL,
                end_chapter INTEGER NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                key_changes_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(book_id, scope, start_chapter, end_chapter),
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS memory_change_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                chapter_id INTEGER NOT NULL DEFAULT 0,
                chapter_no INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'deepseek_auto',
                summary TEXT NOT NULL DEFAULT '',
                before_json TEXT NOT NULL DEFAULT '{}',
                after_json TEXT NOT NULL DEFAULT '{}',
                reverted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS book_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                record_date TEXT NOT NULL,
                readers_active INTEGER NOT NULL DEFAULT 0,
                shelf_count INTEGER NOT NULL DEFAULT 0,
                completion_ch1 REAL NOT NULL DEFAULT 0,
                completion_ch3 REAL NOT NULL DEFAULT 0,
                completion_ch10 REAL NOT NULL DEFAULT 0,
                daily_revenue REAL NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(book_id, record_date),
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS packaging_experiments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL,
                changed_at TEXT NOT NULL,
                title_used TEXT NOT NULL DEFAULT '',
                cover_style TEXT NOT NULL DEFAULT '',
                blurb_version TEXT NOT NULL DEFAULT '',
                ctr_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_chars_book ON characters(book_id);
            CREATE INDEX IF NOT EXISTS idx_foreshadows_book ON foreshadows(book_id, status);
            CREATE INDEX IF NOT EXISTS idx_timeline_book ON timeline_events(book_id, chapter_no);
            CREATE INDEX IF NOT EXISTS idx_factions_book ON factions(book_id);
            CREATE INDEX IF NOT EXISTS idx_volumes_book ON volumes(book_id, volume_no);
            CREATE INDEX IF NOT EXISTS idx_chapters_book ON chapters(book_id, chapter_no);
            CREATE INDEX IF NOT EXISTS idx_chapters_status ON chapters(status, id DESC);
            CREATE INDEX IF NOT EXISTS idx_revisions_chapter ON chapter_revisions(chapter_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_mem_summaries_book ON memory_summaries(book_id, scope, start_chapter);
            CREATE INDEX IF NOT EXISTS idx_mem_logs_book ON memory_change_logs(book_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_book_metrics_book ON book_metrics(book_id, record_date DESC);
            CREATE INDEX IF NOT EXISTS idx_packaging_book ON packaging_experiments(book_id, id DESC);
            """
        )

        # Safe online migrations for existing DBs
        ch_cols = {r[1] for r in conn.execute("PRAGMA table_info(chapters)").fetchall()}
        if "deep_review" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN deep_review TEXT NOT NULL DEFAULT '{}'")
        if "emotion_score" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN emotion_score INTEGER NOT NULL DEFAULT 0")
        if "emotion_note" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN emotion_note TEXT NOT NULL DEFAULT ''")
        if "locked_for_edit" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN locked_for_edit INTEGER NOT NULL DEFAULT 0")
        if "publish_error" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN publish_error TEXT NOT NULL DEFAULT ''")
        if "publish_attempts" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN publish_attempts INTEGER NOT NULL DEFAULT 0")
        if "ai_audit_json" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN ai_audit_json TEXT NOT NULL DEFAULT '{}'")
        if "memory_synced_hash" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN memory_synced_hash TEXT NOT NULL DEFAULT ''")
        if "planned_meme_terms" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN planned_meme_terms TEXT NOT NULL DEFAULT '[]'")
        if "meme_density" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN meme_density TEXT NOT NULL DEFAULT ''")
        if "is_climax" not in ch_cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN is_climax INTEGER NOT NULL DEFAULT 0")

        bk_cols = {r[1] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
        if "priority" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN priority INTEGER NOT NULL DEFAULT 5")
        if "daily_target_chapters" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN daily_target_chapters INTEGER NOT NULL DEFAULT 2")
        if "min_buffer_chapters" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN min_buffer_chapters INTEGER NOT NULL DEFAULT 6")
        if "paused" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
        if "min_words_per_chapter" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN min_words_per_chapter INTEGER NOT NULL DEFAULT 0")
        if "max_words_per_chapter" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN max_words_per_chapter INTEGER NOT NULL DEFAULT 0")
        if "climax_max_words_bonus" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN climax_max_words_bonus INTEGER NOT NULL DEFAULT 150")
        if "extra_skill_ids" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN extra_skill_ids TEXT NOT NULL DEFAULT '[]'")
        if "style_anchor" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN style_anchor TEXT NOT NULL DEFAULT ''")
        if "signing_target_words" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN signing_target_words INTEGER NOT NULL DEFAULT 150000")
        added_combat_mode = "combat_mode" not in bk_cols
        added_min_emotion = "min_emotion" not in bk_cols
        if added_combat_mode:
            conn.execute("ALTER TABLE books ADD COLUMN combat_mode TEXT NOT NULL DEFAULT ''")
        if added_min_emotion:
            conn.execute("ALTER TABLE books ADD COLUMN min_emotion INTEGER NOT NULL DEFAULT -2")
        if added_combat_mode or added_min_emotion:
            for br in conn.execute("SELECT id, genre, combat_mode FROM books").fetchall():
                g = str(br["genre"] or "")
                if added_combat_mode and not str(br["combat_mode"] or "").strip():
                    conn.execute("UPDATE books SET combat_mode = ? WHERE id = ?", (infer_default_combat_mode(g), int(br["id"])))
                if added_min_emotion:
                    conn.execute("UPDATE books SET min_emotion = ? WHERE id = ?", (infer_default_min_emotion(g), int(br["id"])))

        char_cols = {r[1] for r in conn.execute("PRAGMA table_info(characters)").fetchall()}
        added_char_tier = "tier" not in char_cols
        added_char_last_seen = "last_seen_chapter" not in char_cols
        if added_char_tier:
            conn.execute("ALTER TABLE characters ADD COLUMN tier TEXT NOT NULL DEFAULT 'supporting'")
        if "aliases" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN aliases TEXT NOT NULL DEFAULT '[]'")
        if "stats_json" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN stats_json TEXT NOT NULL DEFAULT '{}'")
        if "milestones" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN milestones TEXT NOT NULL DEFAULT '[]'")
        if added_char_last_seen:
            conn.execute("ALTER TABLE characters ADD COLUMN last_seen_chapter INTEGER NOT NULL DEFAULT 0")
        if "affinity" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN affinity INTEGER NOT NULL DEFAULT -1")
        if "affinity_type" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN affinity_type TEXT NOT NULL DEFAULT 'romance'")
        if "affinity_stage" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN affinity_stage TEXT NOT NULL DEFAULT ''")
        if "is_protagonist" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN is_protagonist INTEGER NOT NULL DEFAULT 0")
            # Backfill explicit protagonist flag ONLY for exact protagonist self-roles (never fuzzy '%男主%')
            for cr in conn.execute("SELECT id, role FROM characters").fetchall():
                if is_protagonist_role(cr["role"] or ""):
                    conn.execute("UPDATE characters SET is_protagonist = 1 WHERE id = ?", (int(cr["id"]),))

        if added_char_tier or added_char_last_seen:
            _backfill_characters_in_conn(conn, promote_core=added_char_tier, scan_chapters=added_char_last_seen)
        # Idempotently normalize legacy Chinese character.status values (e.g. '活跃') to canonical English enum
        _normalize_existing_character_statuses_in_conn(conn)
        # Idempotently clear any erroneously stored affinity ONLY on true protagonist characters
        # (never fuzzy-match '%男主%' so female-lead love interests & their friends/relatives keep affinity!)
        for cr in conn.execute(
            "SELECT id, role, is_protagonist FROM characters WHERE affinity >= 0 OR affinity_stage != ''"
        ).fetchall():
            if bool(cr["is_protagonist"]) or is_protagonist_role(cr["role"] or ""):
                conn.execute(
                    "UPDATE characters SET affinity = -1, affinity_stage = '', is_protagonist = 1 WHERE id = ?",
                    (int(cr["id"]),),
                )
        # Idempotently normalize any non-standard chapter scene_tags to canonical 10 CHAPTER_SCENES
        _normalize_existing_chapter_scene_tags_in_conn(conn)

        fac_cols = {r[1] for r in conn.execute("PRAGMA table_info(factions)").fetchall()}
        if "status" not in fac_cols:
            conn.execute("ALTER TABLE factions ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")

        sk_cols = {r[1] for r in conn.execute("PRAGMA table_info(skill_presets)").fetchall()}
        if "genres" not in sk_cols:
            conn.execute("ALTER TABLE skill_presets ADD COLUMN genres TEXT NOT NULL DEFAULT '[]'")
        if "tags" not in sk_cols:
            conn.execute("ALTER TABLE skill_presets ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
        if "category" not in sk_cols:
            conn.execute("ALTER TABLE skill_presets ADD COLUMN category TEXT NOT NULL DEFAULT 'primary'")
            for preset in DEFAULT_SKILL_PRESETS:
                cat = str(preset.get("category") or "primary")
                if cat != "primary":
                    conn.execute("UPDATE skill_presets SET category = ? WHERE id = ?", (cat, preset["id"]))

        fs_cols = {r[1] for r in conn.execute("PRAGMA table_info(foreshadows)").fetchall()}
        if "last_touched_chapter" not in fs_cols:
            conn.execute("ALTER TABLE foreshadows ADD COLUMN last_touched_chapter INTEGER NOT NULL DEFAULT 0")
        if "planned_resolve_chapter" not in fs_cols:
            conn.execute("ALTER TABLE foreshadows ADD COLUMN planned_resolve_chapter INTEGER NOT NULL DEFAULT 0")
        if "progress_notes" not in fs_cols:
            conn.execute("ALTER TABLE foreshadows ADD COLUMN progress_notes TEXT NOT NULL DEFAULT ''")

        vol_cols = {r[1] for r in conn.execute("PRAGMA table_info(volumes)").fetchall()}
        if "start_chapter" not in vol_cols:
            conn.execute("ALTER TABLE volumes ADD COLUMN start_chapter INTEGER NOT NULL DEFAULT 0")
        if "end_chapter" not in vol_cols:
            conn.execute("ALTER TABLE volumes ADD COLUMN end_chapter INTEGER NOT NULL DEFAULT 0")

        # Backfill missing volume chapter bounds from volume title like "第一卷 ...（第1~10章）"
        for vr in conn.execute(
            "SELECT id, title, start_chapter, end_chapter FROM volumes WHERE start_chapter <= 0 OR end_chapter <= 0"
        ).fetchall():
            ps, pe = parse_volume_chapter_range_from_title(vr["title"] or "")
            if ps > 0 and pe >= ps:
                ns = int(vr["start_chapter"] or 0) or ps
                ne = int(vr["end_chapter"] or 0) or pe
                if ne >= ns:
                    conn.execute(
                        "UPDATE volumes SET start_chapter = ?, end_chapter = ? WHERE id = ?",
                        (ns, ne, int(vr["id"])),
                    )

        # Seed default Fanqie Skill presets if not present
        ts = now_iso()
        for preset in DEFAULT_SKILL_PRESETS:
            exists = conn.execute("SELECT 1 FROM skill_presets WHERE id = ?", (preset["id"],)).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO skill_presets (id, name, desc, rules_markdown, genres, tags, category, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        preset["id"],
                        preset["name"],
                        preset["desc"],
                        preset["rules_markdown"],
                        json.dumps(preset.get("genres") or [], ensure_ascii=False),
                        json.dumps(preset.get("tags") or [], ensure_ascii=False),
                        str(preset.get("category") or "primary"),
                        ts,
                    ),
                )


def _json_loads(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return default


# ---------- App Settings & Logs ----------


def get_all_app_settings(db_path: Optional[str] = None) -> Dict[str, str]:
    try:
        with get_conn(db_path) as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
            return {r["key"]: r["value"] for r in rows}
    except sqlite3.OperationalError:
        return {}


def set_app_settings(updates: Dict[str, str], db_path: Optional[str] = None) -> None:
    ts = now_iso()
    with get_conn(db_path) as conn:
        for k, v in updates.items():
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (k, str(v), ts),
            )


def delete_app_setting(key: str, db_path: Optional[str] = None) -> None:
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM app_settings WHERE key = ?", (str(key),))


def add_task_log(
    task_name: str,
    status: str,
    summary: str,
    details: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    ts = now_iso()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO task_logs (task_name, status, summary, details, created_at) VALUES (?, ?, ?, ?, ?)",
            (task_name, status, summary, details, ts),
        )
        row = conn.execute("SELECT * FROM task_logs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def list_task_logs(limit: int = 30, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM task_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


# ---------- Skill Presets ----------


def _skill_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["genres"] = _json_loads(d.get("genres"), [])
    d["tags"] = _json_loads(d.get("tags"), [])
    cat = str(d.get("category") or "primary").strip().lower()
    d["category"] = "addon" if cat == "addon" else "primary"
    return d


def list_skill_presets(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM skill_presets ORDER BY rowid ASC").fetchall()
        return [_skill_row(r) for r in rows]


def get_skill_preset(preset_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM skill_presets WHERE id = ?", (preset_id,)).fetchone()
        return _skill_row(row) if row else None


def upsert_skill_preset(data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    ts = now_iso()
    pid = str(data["id"]).strip()
    genres = [str(g).strip() for g in (data.get("genres") or []) if str(g).strip()]
    tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()]
    cat = "addon" if str(data.get("category") or "primary").strip().lower() == "addon" else "primary"
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO skill_presets (id, name, desc, rules_markdown, genres, tags, category, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                desc = excluded.desc,
                rules_markdown = excluded.rules_markdown,
                genres = excluded.genres,
                tags = excluded.tags,
                category = excluded.category,
                updated_at = excluded.updated_at
            """,
            (
                pid,
                str(data.get("name") or pid).strip(),
                str(data.get("desc") or "").strip(),
                str(data.get("rules_markdown") or "").strip(),
                json.dumps(genres, ensure_ascii=False),
                json.dumps(tags, ensure_ascii=False),
                cat,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM skill_presets WHERE id = ?", (pid,)).fetchone()
        return _skill_row(row)


def delete_skill_preset(preset_id: str, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM skill_presets WHERE id = ?", (preset_id,)).rowcount > 0


def upgrade_default_skill_presets(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Refresh/insert all built-in official Fanqie 2.0 skill presets (including genres, tags & category) while keeping custom skills intact."""
    ts = now_iso()
    with get_conn(db_path) as conn:
        for preset in DEFAULT_SKILL_PRESETS:
            conn.execute(
                """
                INSERT INTO skill_presets (id, name, desc, rules_markdown, genres, tags, category, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    desc = excluded.desc,
                    rules_markdown = excluded.rules_markdown,
                    genres = excluded.genres,
                    tags = excluded.tags,
                    category = excluded.category,
                    updated_at = excluded.updated_at
                """,
                (
                    preset["id"],
                    preset["name"],
                    preset["desc"],
                    preset["rules_markdown"],
                    json.dumps(preset.get("genres") or [], ensure_ascii=False),
                    json.dumps(preset.get("tags") or [], ensure_ascii=False),
                    str(preset.get("category") or "primary"),
                    ts,
                ),
            )
    return list_skill_presets(db_path=db_path)


# ---------- Books CRUD ----------


def _book_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["alt_titles"] = _json_loads(d.get("alt_titles"), [])
    d["tags"] = _json_loads(d.get("tags"), [])
    d["extra_skill_ids"] = _json_loads(d.get("extra_skill_ids"), [])
    d["paused"] = bool(d.get("paused", 0))
    d["priority"] = int(d.get("priority") or 5)
    d["daily_target_chapters"] = int(d.get("daily_target_chapters") or 2)
    d["min_buffer_chapters"] = int(d.get("min_buffer_chapters") or 6)
    d["min_words_per_chapter"] = int(d.get("min_words_per_chapter") or 0)
    d["max_words_per_chapter"] = int(d.get("max_words_per_chapter") or 0)
    raw_cb = d.get("climax_max_words_bonus")
    d["climax_max_words_bonus"] = max(0, int(raw_cb)) if raw_cb is not None else 150
    d["signing_target_words"] = int(d.get("signing_target_words") or 150000)
    d["style_anchor"] = str(d.get("style_anchor") or "")
    cm = str(d.get("combat_mode") or "").strip().lower()
    d["combat_mode"] = cm if cm in VALID_COMBAT_MODES else infer_default_combat_mode(str(d.get("genre") or ""))
    raw_me = d.get("min_emotion")
    d["min_emotion"] = max(-5, min(-1, int(raw_me))) if raw_me is not None else infer_default_min_emotion(str(d.get("genre") or ""))
    density = normalize_meme_density(d.get("meme_intensity"), default="medium")
    d["meme_density"] = density
    d["meme_intensity"] = density_to_legacy_intensity(density)
    return d


def create_book(data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    ts = now_iso()
    extra_skills = [str(x).strip() for x in (data.get("extra_skill_ids") or []) if str(x).strip()][:5]
    genre_val = str(data.get("genre") or "都市脑洞")
    raw_cm = str(data.get("combat_mode") or "").strip().lower()
    cm_val = raw_cm if raw_cm in VALID_COMBAT_MODES else infer_default_combat_mode(genre_val)
    raw_me = data.get("min_emotion")
    me_val = max(-5, min(-1, int(raw_me))) if raw_me is not None else infer_default_min_emotion(genre_val)
    raw_dens = data.get("meme_density") if data.get("meme_density") is not None else data.get("meme_intensity")
    dens_val = normalize_meme_density(raw_dens, default="medium")
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO books (
                title, alt_titles, mode, genre, skill_preset_id, extra_skill_ids, meme_intensity,
                meme_cooldown_chapters, target_words_per_chapter, min_words_per_chapter, max_words_per_chapter, climax_max_words_bonus,
                signing_target_words, combat_mode, min_emotion, blurb, tags, premise, story_bible, style_anchor, golden_three_eval, cover_url, cover_style,
                status, priority, daily_target_chapters, min_buffer_chapters, paused,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(data.get("title") or "未命名新作").strip()[:60],
                json.dumps(data.get("alt_titles") or [], ensure_ascii=False),
                str(data.get("mode") or "serial"),
                genre_val,
                str(data.get("skill_preset_id") or "fanqie_brainhole"),
                json.dumps(extra_skills, ensure_ascii=False),
                density_to_legacy_intensity(dens_val),
                max(0, min(100, int(data.get("meme_cooldown_chapters", 15)))),
                max(500, min(10000, int(data.get("target_words_per_chapter", 2300)))),
                max(0, min(10000, int(data.get("min_words_per_chapter", 0)))),
                max(0, min(15000, int(data.get("max_words_per_chapter", 0)))),
                max(0, min(1000, int(data.get("climax_max_words_bonus", 150) if data.get("climax_max_words_bonus") is not None else 150))),
                max(10000, min(5000000, int(data.get("signing_target_words", 150000)))),
                cm_val,
                me_val,
                str(data.get("blurb") or "").strip(),
                json.dumps(data.get("tags") or [], ensure_ascii=False),
                str(data.get("premise") or "").strip(),
                str(data.get("story_bible") or "").strip(),
                str(data.get("style_anchor") or "").strip()[:1200],
                str(data.get("golden_three_eval") or "").strip(),
                str(data.get("cover_url") or "").strip(),
                str(data.get("cover_style") or "urban_neon"),
                str(data.get("status") or "writing"),
                max(1, min(10, int(data.get("priority", 5)))),
                max(1, min(10, int(data.get("daily_target_chapters", 2)))),
                max(0, min(100, int(data.get("min_buffer_chapters", 6)))),
                1 if data.get("paused") else 0,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM books WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _book_row(row)


def list_books(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM books ORDER BY updated_at DESC, id DESC").fetchall()
        out = []
        for r in rows:
            b = _book_row(r)
            stats = conn.execute(
                """
                SELECT COUNT(*) AS ch_total,
                       SUM(CASE WHEN content != '' THEN 1 ELSE 0 END) AS ch_written,
                       COALESCE(SUM(word_count), 0) AS total_words,
                       SUM(CASE WHEN status = 'ready' THEN 1 ELSE 0 END) AS ch_ready,
                       SUM(CASE WHEN status = 'published' THEN 1 ELSE 0 END) AS ch_published
                FROM chapters WHERE book_id = ?
                """,
                (b["id"],),
            ).fetchone()
            b["chapters_total"] = stats["ch_total"] or 0
            b["chapters_written"] = stats["ch_written"] or 0
            b["chapters_ready"] = stats["ch_ready"] or 0
            b["chapters_published"] = stats["ch_published"] or 0
            b["total_words"] = stats["total_words"] or 0
            out.append(b)
        return out


def get_book(book_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if not row:
            return None
        b = _book_row(row)
        stats = conn.execute(
            """
            SELECT COUNT(*) AS ch_total,
                   SUM(CASE WHEN content != '' THEN 1 ELSE 0 END) AS ch_written,
                   COALESCE(SUM(word_count), 0) AS total_words,
                   SUM(CASE WHEN status = 'ready' THEN 1 ELSE 0 END) AS ch_ready,
                   SUM(CASE WHEN status = 'published' THEN 1 ELSE 0 END) AS ch_published
            FROM chapters WHERE book_id = ?
            """,
            (book_id,),
        ).fetchone()
        b["chapters_total"] = stats["ch_total"] or 0
        b["chapters_written"] = stats["ch_written"] or 0
        b["chapters_ready"] = stats["ch_ready"] or 0
        b["chapters_published"] = stats["ch_published"] or 0
        b["total_words"] = stats["total_words"] or 0
        return b


def update_book(book_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    norm = dict(patch)
    # Keep `status` (writing/paused/completed/dropped) and `paused` cleanly synchronized
    if "status" in norm and norm["status"] is not None:
        st_val = str(norm["status"]).strip().lower()
        if st_val in ("writing", "paused", "completed", "dropped"):
            norm["status"] = st_val
            norm["paused"] = st_val != "writing"
    elif "paused" in norm and norm["paused"] is not None:
        cur = get_book(book_id, db_path=db_path)
        if norm["paused"]:
            if not cur or cur.get("status") == "writing":
                norm["status"] = "paused"
        else:
            norm["status"] = "writing"

    if "meme_density" in norm and norm["meme_density"] is not None:
        norm["meme_intensity"] = density_to_legacy_intensity(norm["meme_density"])
    elif "meme_intensity" in norm and norm["meme_intensity"] is not None:
        norm["meme_intensity"] = density_to_legacy_intensity(norm["meme_intensity"])
    if "combat_mode" in norm and norm["combat_mode"] is not None:
        cm_in = str(norm["combat_mode"]).strip().lower()
        norm["combat_mode"] = cm_in if cm_in in VALID_COMBAT_MODES else None
    if "min_emotion" in norm and norm["min_emotion"] is not None:
        norm["min_emotion"] = max(-5, min(-1, int(norm["min_emotion"])))

    allowed = {
        "title", "alt_titles", "mode", "genre", "skill_preset_id", "extra_skill_ids", "meme_intensity",
        "meme_cooldown_chapters", "target_words_per_chapter", "min_words_per_chapter", "max_words_per_chapter", "climax_max_words_bonus",
        "signing_target_words", "combat_mode", "min_emotion", "blurb", "tags", "premise", "story_bible", "style_anchor", "golden_three_eval",
        "cover_url", "cover_style", "status", "priority", "daily_target_chapters", "min_buffer_chapters", "paused",
    }
    sets: List[str] = []
    vals: List[Any] = []
    for k, v in norm.items():
        if k not in allowed or v is None:
            continue
        if k in ("alt_titles", "tags", "extra_skill_ids"):
            v = json.dumps(v, ensure_ascii=False)
        elif k == "paused":
            v = 1 if v else 0
        sets.append(f"{k} = ?")
        vals.append(v)
    if not sets:
        return get_book(book_id, db_path)
    sets.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(book_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE books SET {', '.join(sets)} WHERE id = ?", vals)
    return get_book(book_id, db_path)


def delete_book(book_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM books WHERE id = ?", (book_id,)).rowcount > 0


# ---------- Characters CRUD & V3 State Ledger Helpers ----------

VALID_CHAR_TIERS = {"core", "supporting", "archived"}
VALID_CHAR_STATUSES = {"active", "dormant", "injured", "jailed", "dead", "retired"}
CHAR_STATUS_NORMALIZE_MAP: Dict[str, str] = {
    "active": "active", "活跃": "active", "正常": "active", "在场": "active",
    "dormant": "dormant", "隐匿": "dormant", "休眠": "dormant", "失踪": "dormant", "闭关": "dormant", "蛰伏": "dormant",
    "injured": "injured", "受伤": "injured", "重伤": "injured", "残废": "injured",
    "jailed": "jailed", "被囚": "jailed", "关押": "jailed", "死牢": "jailed", "囚禁": "jailed", "入狱": "jailed", "被俘": "jailed",
    "dead": "dead", "已死": "dead", "阵亡": "dead", "身亡": "dead", "死亡": "dead", "已故": "dead",
    "retired": "retired", "退场": "retired", "失势": "retired", "流放": "retired", "离队": "retired", "归档": "retired",
}
INACTIVE_STATUS_KEYWORDS = ("dead", "jailed", "retired", "dormant", "已死", "阵亡", "身亡", "死牢", "关押", "被囚", "囚禁", "退场", "隐匿", "失势", "流放")


def normalize_char_status(status: Optional[str]) -> str:
    """Normalize Chinese/English character status to canonical English enum (active/dormant/injured/jailed/dead/retired)."""
    raw = str(status or "").strip()
    if not raw:
        return "active"
    low = raw.lower()
    if low in CHAR_STATUS_NORMALIZE_MAP:
        return CHAR_STATUS_NORMALIZE_MAP[low]
    for kw, target in (
        (("已死", "阵亡", "身亡", "死亡", "已故", "dead"), "dead"),
        (("死牢", "关押", "被囚", "囚禁", "入狱", "被俘", "jail"), "jailed"),
        (("重伤", "受伤", "残废", "injur"), "injured"),
        (("隐匿", "休眠", "失踪", "闭关", "蛰伏", "dormant"), "dormant"),
        (("退场", "失势", "流放", "离队", "归档", "retir"), "retired"),
        (("活跃", "正常", "在场", "active"), "active"),
    ):
        if any(k in low for k in kw):
            return target
    return "active"


def _normalize_existing_character_statuses_in_conn(conn: sqlite3.Connection) -> int:
    rows = conn.execute("SELECT id, status FROM characters").fetchall()
    changed = 0
    for r in rows:
        cur = str(r["status"] or "")
        norm = normalize_char_status(cur)
        if cur != norm:
            conn.execute("UPDATE characters SET status = ? WHERE id = ?", (norm, int(r["id"])))
            changed += 1
    return changed


def _is_core_role(role: str) -> bool:
    r = str(role or "").strip().lower()
    return any(k in r for k in ("主角", "男主", "女主", "核心", "protagonist", "main"))


_PROTAGONIST_EXACT_TOKENS = frozenset({"主角", "第一主角", "男主角", "女主角", "protagonist"})
_PROTAGONIST_RELATION_SUFFIXES = (
    "好友", "死党", "闺蜜", "亲友", "妹妹", "弟弟", "哥哥", "姐姐", "父亲", "母亲", "父母",
    "舍友", "室友", "情敌", "助手", "跟班", "师父", "师尊", "徒弟", "上司", "下属", "邻居", "宿敌", "前任",
)


def is_protagonist_role(role: str) -> bool:
    """Exact protagonist detection: matches explicit protagonist self-roles (主角/主角·男主/主角·女主/男主角/女主角),
    NEVER fuzzy-matches female-lead love interests (男主/男主·校草) or relatives/friends (男主好友/主角死党)."""
    r = str(role or "").strip()
    if not r:
        return False
    if any(sfx in r for sfx in _PROTAGONIST_RELATION_SUFFIXES):
        return False
    tokens = [t.strip().lower() for t in re.split(r"[/／|｜·、,，\s()（）【】\[\]]+", r) if t.strip()]
    return any(t in _PROTAGONIST_EXACT_TOKENS for t in tokens)


def _is_love_interest_role(role: str) -> bool:
    r = str(role or "").strip()
    if not r or is_protagonist_role(r) or any(sfx in r for sfx in _PROTAGONIST_RELATION_SUFFIXES):
        return False
    return any(k in r for k in ("女主", "男主", "后宫", "红颜", "道侣", "青梅", "竹马", "官配", "恋爱对象"))


def is_heroine_or_core_bond_role(role: str) -> bool:
    r = str(role or "").strip()
    if is_protagonist_role(r):
        return False
    if _is_love_interest_role(r):
        return True
    return any(k in r for k in ("核心羁绊", "羁绊"))


def is_inactive_char_status(status: str) -> bool:
    s = normalize_char_status(status)
    return s in ("dead", "jailed", "retired", "dormant")


def normalize_char_tier(tier: Optional[str], role: str = "") -> str:
    t = str(tier or "").strip().lower()
    if t in VALID_CHAR_TIERS:
        return t
    return "core" if _is_core_role(role) else "supporting"


VALID_AFFINITY_TYPES = {"romance", "bond", "rivalry"}


def infer_affinity_type(role: str) -> str:
    r = str(role or "")
    if any(k in r for k in ("反派", "敌", "死敌", "宿敌", "boss", "BOSS")):
        return "rivalry"
    if _is_love_interest_role(r):
        return "romance"
    return "bond"


def default_affinity_stage(score: int, affinity_type: str = "romance") -> str:
    if score < 0:
        return ""
    atype = affinity_type if affinity_type in VALID_AFFINITY_TYPES else "romance"
    if atype == "bond":
        if score <= 20:
            return "点头之交"
        if score <= 45:
            return "利益搭档"
        if score <= 65:
            return "并肩战友"
        if score <= 85:
            return "过命交情"
        return "死忠心腹"
    if atype == "rivalry":
        if score <= 20:
            return "略有摩擦"
        if score <= 45:
            return "结下梁子"
        if score <= 65:
            return "势同水火"
        if score <= 85:
            return "不死不休"
        return "彻底破防·死敌"
    if score <= 20:
        return "针锋试探"
    if score <= 45:
        return "嘴硬破防"
    if score <= 65:
        return "暧昧升温"
    if score <= 85:
        return "暗中吃醋·修罗场"
    return "双向拿捏·死心塌地"


def _character_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["tier"] = str(d.get("tier") or ("core" if _is_core_role(d.get("role", "")) else "supporting"))
    d["status"] = normalize_char_status(d.get("status"))
    d["aliases"] = _json_loads(d.get("aliases"), [])
    if not isinstance(d["aliases"], list):
        d["aliases"] = []
    d["stats_json"] = _json_loads(d.get("stats_json"), {})
    if not isinstance(d["stats_json"], dict):
        d["stats_json"] = {}
    d["milestones"] = _json_loads(d.get("milestones"), [])
    if not isinstance(d["milestones"], list):
        d["milestones"] = []
    d["last_seen_chapter"] = int(d.get("last_seen_chapter") or 0)
    raw_aff = d.get("affinity")
    aff = -1 if raw_aff is None else int(raw_aff)
    is_protag = bool(d.get("is_protagonist")) or is_protagonist_role(d.get("role", ""))
    d["is_protagonist"] = is_protag
    if is_protag:
        d["affinity"] = -1
        d["affinity_type"] = "bond"
        d["affinity_stage"] = ""
    else:
        d["affinity"] = -1 if aff < 0 else min(100, aff)
        raw_type = str(d.get("affinity_type") or "").strip().lower()
        d["affinity_type"] = raw_type if raw_type in VALID_AFFINITY_TYPES else infer_affinity_type(d.get("role", ""))
        raw_stage = str(d.get("affinity_stage") or "").strip()
        d["affinity_stage"] = raw_stage or (default_affinity_stage(d["affinity"], d["affinity_type"]) if d["affinity"] >= 0 else "")
    return d


def merge_stats_json(existing: Dict[str, Any], patch: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Shallow-merge structured hard stats; null deletes a consumed key. Returns (merged_stats, diff_list)."""
    merged = dict(existing or {})
    diffs: List[Dict[str, Any]] = []
    if not isinstance(patch, dict):
        return merged, diffs
    for k, v in patch.items():
        key = str(k).strip()[:60]
        if not key:
            continue
        old_val = merged.get(key)
        if v is None:
            if key in merged:
                del merged[key]
                diffs.append({"key": key, "old": old_val, "new": None, "action": "removed"})
            continue
        if old_val != v:
            entry: Dict[str, Any] = {"key": key, "old": old_val, "new": v, "action": "updated" if key in merged else "added"}
            if isinstance(old_val, (int, float)) and isinstance(v, (int, float)) and not isinstance(old_val, bool) and not isinstance(v, bool):
                entry["delta"] = round(v - old_val, 4)
            diffs.append(entry)
        merged[key] = v
    return merged, diffs


def merge_milestones(existing: List[str], additions: List[str], chapter_no: int = 0, max_items: int = 5) -> List[str]:
    """Append concise milestones deduplicated by chapter prefix or normalized content, keeping latest max_items."""
    out: List[str] = [str(x).strip()[:60] for x in (existing or []) if str(x).strip()]
    for raw in (additions or []):
        item = str(raw or "").strip()[:60]
        if not item:
            continue
        if chapter_no > 0 and not re.match(r"^第\d+章", item):
            item = f"第{chapter_no}章：{item}"[:60]
        ch_m = re.match(r"^(第\d+章)[：:\s]*(.*)$", item)
        if ch_m:
            prefix = ch_m.group(1)
            out = [x for x in out if not (x.startswith(prefix) and (x == item or ch_m.group(2)[:8] in x))]
        elif item in out:
            continue
        out.append(item)
    return out[-max_items:]


def _backfill_characters_in_conn(conn: sqlite3.Connection, promote_core: bool = True, scan_chapters: bool = True) -> Dict[str, int]:
    """Cold-start migration helper: promotes protagonists to tier='core' & backfills last_seen_chapter from written chapters."""
    promoted = 0
    backfilled = 0
    rows = conn.execute("SELECT id, book_id, name, role, tier, aliases, last_seen_chapter FROM characters").fetchall()
    if not rows:
        return {"promoted": 0, "backfilled": 0}
    books_chapters: Dict[int, List[Tuple[int, str]]] = {}
    if scan_chapters:
        ch_rows = conn.execute(
            "SELECT book_id, chapter_no, content, summary FROM chapters WHERE content != '' OR summary != '' ORDER BY chapter_no DESC"
        ).fetchall()
        for cr in ch_rows:
            books_chapters.setdefault(int(cr["book_id"]), []).append(
                (int(cr["chapter_no"]), f"{cr['content'] or ''}\n{cr['summary'] or ''}")
            )
    for r in rows:
        cid = int(r["id"])
        bid = int(r["book_id"])
        new_tier = r["tier"]
        new_last = int(r["last_seen_chapter"] or 0)
        changed = False
        if promote_core and r["tier"] == "supporting" and _is_core_role(r["role"]):
            new_tier = "core"
            promoted += 1
            changed = True
        if scan_chapters and new_last == 0:
            ch_list = books_chapters.get(bid) or []
            if ch_list:
                aliases = _json_loads(r["aliases"], [])
                names = [str(r["name"] or "").strip()] + [str(a).strip() for a in aliases if len(str(a).strip()) >= 2]
                names = [n for n in names if len(n) >= 2]
                found_no = 0
                for ch_no, text in ch_list:
                    if any(n in text for n in names):
                        found_no = ch_no
                        break
                if found_no == 0:
                    found_no = ch_list[0][0] if new_tier == "core" else ch_list[-1][0]
                new_last = found_no
                backfilled += 1
                changed = True
        if changed:
            conn.execute(
                "UPDATE characters SET tier = ?, last_seen_chapter = ? WHERE id = ?",
                (new_tier, new_last, cid),
            )
    return {"promoted": promoted, "backfilled": backfilled}


def backfill_book_character_memory(book_id: Optional[int] = None, db_path: Optional[str] = None) -> Dict[str, int]:
    """Public helper to backfill tier & last_seen_chapter for existing books (idempotent)."""
    with get_conn(db_path) as conn:
        if book_id is None:
            return _backfill_characters_in_conn(conn, promote_core=True, scan_chapters=True)
        rows = conn.execute(
            "SELECT id, name, role, tier, aliases, last_seen_chapter FROM characters WHERE book_id = ?",
            (book_id,),
        ).fetchall()
        ch_rows = conn.execute(
            "SELECT chapter_no, content, summary FROM chapters WHERE book_id = ? AND (content != '' OR summary != '') ORDER BY chapter_no DESC",
            (book_id,),
        ).fetchall()
        ch_list = [(int(cr["chapter_no"]), f"{cr['content'] or ''}\n{cr['summary'] or ''}") for cr in ch_rows]
        promoted, backfilled = 0, 0
        for r in rows:
            new_tier = r["tier"]
            new_last = int(r["last_seen_chapter"] or 0)
            changed = False
            if new_tier == "supporting" and _is_core_role(r["role"]):
                new_tier = "core"
                promoted += 1
                changed = True
            if new_last == 0 and ch_list:
                aliases = _json_loads(r["aliases"], [])
                names = [str(r["name"] or "").strip()] + [str(a).strip() for a in aliases if len(str(a).strip()) >= 2]
                names = [n for n in names if len(n) >= 2]
                found_no = 0
                for ch_no, text in ch_list:
                    if any(n in text for n in names):
                        found_no = ch_no
                        break
                if found_no == 0:
                    found_no = ch_list[0][0] if new_tier == "core" else ch_list[-1][0]
                new_last = found_no
                backfilled += 1
                changed = True
            if changed:
                conn.execute("UPDATE characters SET tier = ?, last_seen_chapter = ? WHERE id = ?", (new_tier, new_last, r["id"]))
        return {"promoted": promoted, "backfilled": backfilled}


def list_characters(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM characters WHERE book_id = ?
            ORDER BY CASE tier WHEN 'core' THEN 0 WHEN 'supporting' THEN 1 ELSE 2 END,
                     CASE role WHEN '主角' THEN 0 WHEN '女主' THEN 1 WHEN '重要配角' THEN 2 WHEN '反派' THEN 3 ELSE 4 END,
                     id ASC
            """,
            (book_id,),
        ).fetchall()
        return [_character_row(r) for r in rows]


def get_character(char_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        return _character_row(row) if row else None


def find_character_by_name_or_alias(book_id: int, query_name: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Find an existing character by exact name or any alias (prevents duplicate clone creation)."""
    q = str(query_name or "").strip()
    if not q:
        return None
    chars = list_characters(book_id, db_path=db_path)
    for c in chars:
        if c["name"].strip() == q:
            return c
    for c in chars:
        for a in (c.get("aliases") or []):
            if str(a).strip() == q:
                return c
    return None


def upsert_character_with_diff(
    book_id: int,
    data: Dict[str, Any],
    chapter_no: int = 0,
    db_path: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Upsert character (matching by name OR alias), merging aliases/stats_patch/milestones & tracking last_seen_chapter."""
    name = str(data.get("name") or "").strip()[:40]
    ts = now_iso()
    stats_diffs: List[Dict[str, Any]] = []
    with get_conn(db_path) as conn:
        existing_row = conn.execute(
            "SELECT * FROM characters WHERE book_id = ? AND name = ?",
            (book_id, name),
        ).fetchone()
        if not existing_row and name:
            all_rows = conn.execute("SELECT * FROM characters WHERE book_id = ?", (book_id,)).fetchall()
            for r in all_rows:
                al = _json_loads(r["aliases"], [])
                if isinstance(al, list) and any(str(a).strip() == name for a in al):
                    existing_row = r
                    break

        if existing_row:
            ex = _character_row(existing_row)
            new_aliases = list(ex["aliases"])
            incoming_aliases = data.get("aliases")
            if isinstance(incoming_aliases, list):
                for a in incoming_aliases:
                    s = str(a or "").strip()[:30]
                    if s and s != ex["name"] and s not in new_aliases:
                        new_aliases.append(s)
            if name and name != ex["name"] and name not in new_aliases:
                new_aliases.append(name)

            merged_stats = dict(ex["stats_json"])
            if isinstance(data.get("stats_json"), dict):
                merged_stats, d1 = merge_stats_json(merged_stats, data["stats_json"])
                stats_diffs.extend(d1)
            if isinstance(data.get("stats_patch"), dict):
                merged_stats, d2 = merge_stats_json(merged_stats, data["stats_patch"])
                stats_diffs.extend(d2)

            new_milestones = list(ex["milestones"])
            if isinstance(data.get("milestones"), list):
                new_milestones = merge_milestones([], data["milestones"], chapter_no=0)
            if isinstance(data.get("milestones_add"), list) and data["milestones_add"]:
                new_milestones = merge_milestones(new_milestones, data["milestones_add"], chapter_no=chapter_no)
            elif isinstance(data.get("milestone"), str) and data["milestone"].strip():
                new_milestones = merge_milestones(new_milestones, [data["milestone"]], chapter_no=chapter_no)

            tier_in = str(data.get("tier") or "").strip().lower()
            final_tier = tier_in if tier_in in VALID_CHAR_TIERS else ex["tier"]
            in_last_seen = int(data.get("last_seen_chapter") or 0)
            final_last_seen = max(ex["last_seen_chapter"], in_last_seen, chapter_no)

            norm_status_in = normalize_char_status(data.get("status")) if str(data.get("status") or "").strip() else ""
            # #14 Anti-zombie lock: dead/retired characters cannot be reverted to active or have realm overwritten unless allow_revive=True
            allow_revive = bool(data.get("allow_revive", False))
            realm_in = str(data.get("realm_or_level") or "")
            if ex.get("status") in ("dead", "retired") and not allow_revive:
                if norm_status_in and norm_status_in not in ("dead", "retired"):
                    norm_status_in = ""
                realm_in = ""
            eff_role = str(data.get("role") or ex.get("role") or "")
            if data.get("is_protagonist") is not None:
                is_protag = bool(data.get("is_protagonist")) or is_protagonist_role(eff_role)
            else:
                is_protag = bool(ex.get("is_protagonist")) or is_protagonist_role(eff_role)
            old_aff = int(ex.get("affinity", -1))
            in_atype = str(data.get("affinity_type") or "").strip().lower()
            final_atype = in_atype if in_atype in VALID_AFFINITY_TYPES else str(ex.get("affinity_type") or infer_affinity_type(eff_role))
            if is_protag:
                final_aff = -1
                final_stage = ""
            else:
                final_aff = old_aff
                raw_in_aff = data.get("affinity")
                if raw_in_aff is not None and str(raw_in_aff).strip() != "":
                    v_aff = int(raw_in_aff)
                    # #22 Avoid noisy None -> 0 initialization on untracked rivalry characters when no explicit stage is set
                    if final_atype == "rivalry" and old_aff < 0 and v_aff == 0 and not str(data.get("affinity_stage") or "").strip():
                        final_aff = old_aff
                    else:
                        final_aff = -1 if v_aff < 0 else min(100, v_aff)
                elif data.get("affinity_delta") is not None:
                    delta_aff = max(-20, min(20, int(data["affinity_delta"])))
                    if delta_aff != 0:
                        base_aff = old_aff if old_aff >= 0 else 15
                        final_aff = max(0, min(100, base_aff + delta_aff))
                if final_aff != old_aff and not (final_atype == "rivalry" and old_aff < 0 and final_aff <= 0):
                    diff_lbl = {"romance": "亲密度", "bond": "羁绊忠诚", "rivalry": "仇恨敌意"}.get(final_atype, "亲密度")
                    stats_diffs.append({"key": diff_lbl, "old": old_aff if old_aff >= 0 else None, "new": final_aff if final_aff >= 0 else None, "action": "updated"})
                in_stage = str(data.get("affinity_stage") or "").strip()[:30]
                if final_aff < 0:
                    final_stage = ""
                elif in_stage:
                    final_stage = in_stage
                elif final_aff != old_aff or final_atype != ex.get("affinity_type"):
                    final_stage = default_affinity_stage(final_aff, final_atype)
                else:
                    final_stage = str(ex.get("affinity_stage") or "") or default_affinity_stage(final_aff, final_atype)

            conn.execute(
                """
                UPDATE characters
                SET role = CASE WHEN ? != '' THEN ? ELSE role END,
                    personality = CASE WHEN ? != '' THEN ? ELSE personality END,
                    appearance = CASE WHEN ? != '' THEN ? ELSE appearance END,
                    realm_or_level = CASE WHEN ? != '' THEN ? ELSE realm_or_level END,
                    location = CASE WHEN ? != '' THEN ? ELSE location END,
                    relationships = CASE WHEN ? != '' THEN ? ELSE relationships END,
                    items_or_abilities = CASE WHEN ? != '' THEN ? ELSE items_or_abilities END,
                    status = CASE WHEN ? != '' THEN ? ELSE status END,
                    notes = CASE WHEN ? != '' THEN ? ELSE notes END,
                    tier = ?,
                    aliases = ?,
                    stats_json = ?,
                    milestones = ?,
                    last_seen_chapter = ?,
                    affinity = ?,
                    affinity_type = ?,
                    affinity_stage = ?,
                    is_protagonist = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    str(data.get("role") or ""), str(data.get("role") or ""),
                    str(data.get("personality") or ""), str(data.get("personality") or ""),
                    str(data.get("appearance") or ""), str(data.get("appearance") or ""),
                    realm_in, realm_in,
                    str(data.get("location") or ""), str(data.get("location") or ""),
                    str(data.get("relationships") or ""), str(data.get("relationships") or ""),
                    str(data.get("items_or_abilities") or ""), str(data.get("items_or_abilities") or ""),
                    norm_status_in, norm_status_in,
                    str(data.get("notes") or ""), str(data.get("notes") or ""),
                    final_tier,
                    json.dumps(new_aliases[:10], ensure_ascii=False),
                    json.dumps(merged_stats, ensure_ascii=False),
                    json.dumps(new_milestones, ensure_ascii=False),
                    final_last_seen,
                    final_aff,
                    final_atype,
                    final_stage,
                    1 if is_protag else 0,
                    ts,
                    existing_row["id"],
                ),
            )
            row = conn.execute("SELECT * FROM characters WHERE id = ?", (existing_row["id"],)).fetchone()
            return _character_row(row), stats_diffs

        role_val = str(data.get("role") or "配角")
        tier_val = normalize_char_tier(data.get("tier"), role_val)
        aliases_val = [str(a).strip()[:30] for a in (data.get("aliases") or []) if str(a).strip() and str(a).strip() != name][:10]
        stats_init: Dict[str, Any] = {}
        if isinstance(data.get("stats_json"), dict):
            stats_init, d1 = merge_stats_json({}, data["stats_json"])
            stats_diffs.extend(d1)
        if isinstance(data.get("stats_patch"), dict):
            stats_init, d2 = merge_stats_json(stats_init, data["stats_patch"])
            stats_diffs.extend(d2)
        milestones_init = merge_milestones(
            data.get("milestones") if isinstance(data.get("milestones"), list) else [],
            data.get("milestones_add") if isinstance(data.get("milestones_add"), list) else ([data["milestone"]] if isinstance(data.get("milestone"), str) and data["milestone"].strip() else []),
            chapter_no=chapter_no,
        )
        last_seen_val = max(int(data.get("last_seen_chapter") or 0), chapter_no)
        raw_atype_in = str(data.get("affinity_type") or "").strip().lower()
        atype_init = raw_atype_in if raw_atype_in in VALID_AFFINITY_TYPES else infer_affinity_type(role_val)
        is_protag_init = is_protagonist_role(role_val) or bool(data.get("is_protagonist"))
        if is_protag_init:
            aff_init = -1
            stage_init = ""
        else:
            if data.get("affinity") is not None and str(data.get("affinity")).strip() != "":
                v_aff = int(data["affinity"])
                if atype_init == "rivalry" and v_aff == 0 and not str(data.get("affinity_stage") or "").strip():
                    aff_init = -1
                else:
                    aff_init = -1 if v_aff < 0 else min(100, v_aff)
            elif data.get("affinity_delta") is not None and int(data["affinity_delta"]) != 0:
                aff_init = max(0, min(100, 15 + max(-20, min(20, int(data["affinity_delta"])))))
            elif _is_love_interest_role(role_val):
                aff_init = 20
            else:
                aff_init = -1
            stage_init = str(data.get("affinity_stage") or "").strip()[:30] or (default_affinity_stage(aff_init, atype_init) if aff_init >= 0 else "")

        cur = conn.execute(
            """
            INSERT INTO characters (
                book_id, name, role, personality, appearance, realm_or_level,
                location, relationships, items_or_abilities, status, notes,
                tier, aliases, stats_json, milestones, last_seen_chapter,
                affinity, affinity_type, affinity_stage, is_protagonist, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                name,
                role_val,
                str(data.get("personality") or ""),
                str(data.get("appearance") or ""),
                str(data.get("realm_or_level") or ""),
                str(data.get("location") or ""),
                str(data.get("relationships") or ""),
                str(data.get("items_or_abilities") or ""),
                normalize_char_status(data.get("status")),
                str(data.get("notes") or ""),
                tier_val,
                json.dumps(aliases_val, ensure_ascii=False),
                json.dumps(stats_init, ensure_ascii=False),
                json.dumps(milestones_init, ensure_ascii=False),
                last_seen_val,
                aff_init,
                atype_init,
                stage_init,
                1 if is_protag_init else 0,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _character_row(row), stats_diffs


def upsert_character(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None, chapter_no: int = 0) -> Dict[str, Any]:
    char, _ = upsert_character_with_diff(book_id, data, chapter_no=chapter_no, db_path=db_path)
    return char


def update_character(char_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    existing = get_character(char_id, db_path=db_path)
    if not existing:
        return None
    patch = dict(patch)
    if patch.get("abilities") is not None and patch.get("items_or_abilities") is None:
        patch["items_or_abilities"] = patch["abilities"]
    str_allowed = {
        "name", "role", "personality", "appearance", "realm_or_level",
        "location", "relationships", "items_or_abilities", "status", "notes",
    }
    allow_revive = bool(patch.get("allow_revive", False))
    is_zombie_locked = existing.get("status") in ("dead", "retired") and not allow_revive
    sets, vals = [], []
    for k, v in patch.items():
        if k in str_allowed and v is not None:
            if is_zombie_locked:
                if k == "status":
                    ns = normalize_char_status(v)
                    if ns not in ("dead", "retired"):
                        continue
                elif k == "realm_or_level":
                    continue
            sets.append(f"{k} = ?")
            vals.append(normalize_char_status(v) if k == "status" else str(v).strip())
    if patch.get("tier") is not None:
        t = str(patch["tier"]).strip().lower()
        if t in VALID_CHAR_TIERS:
            sets.append("tier = ?")
            vals.append(t)
    if patch.get("aliases") is not None and isinstance(patch["aliases"], list):
        clean_al = [str(a).strip()[:30] for a in patch["aliases"] if str(a).strip()][:10]
        sets.append("aliases = ?")
        vals.append(json.dumps(clean_al, ensure_ascii=False))
    if patch.get("stats_json") is not None and isinstance(patch["stats_json"], dict):
        sets.append("stats_json = ?")
        vals.append(json.dumps(patch["stats_json"], ensure_ascii=False))
    elif patch.get("stats_patch") is not None and isinstance(patch["stats_patch"], dict):
        merged, _ = merge_stats_json(existing.get("stats_json") or {}, patch["stats_patch"])
        sets.append("stats_json = ?")
        vals.append(json.dumps(merged, ensure_ascii=False))
    if patch.get("milestones") is not None and isinstance(patch["milestones"], list):
        clean_ms = [str(m).strip()[:60] for m in patch["milestones"] if str(m).strip()][-5:]
        sets.append("milestones = ?")
        vals.append(json.dumps(clean_ms, ensure_ascii=False))
    elif patch.get("milestones_add") is not None and isinstance(patch["milestones_add"], list):
        merged_ms = merge_milestones(existing.get("milestones") or [], patch["milestones_add"])
        sets.append("milestones = ?")
        vals.append(json.dumps(merged_ms, ensure_ascii=False))
    if patch.get("last_seen_chapter") is not None:
        sets.append("last_seen_chapter = ?")
        vals.append(max(0, int(patch["last_seen_chapter"])))
    eff_role = str(patch.get("role") if patch.get("role") is not None else existing.get("role") or "").strip()
    if patch.get("is_protagonist") is not None:
        eff_is_protag = bool(patch.get("is_protagonist")) or is_protagonist_role(eff_role)
        sets.append("is_protagonist = ?")
        vals.append(1 if eff_is_protag else 0)
    else:
        eff_is_protag = bool(existing.get("is_protagonist")) or is_protagonist_role(eff_role)
    if eff_is_protag:
        if int(existing.get("affinity", -1)) >= 0 or str(existing.get("affinity_stage") or "") or any(
            patch.get(k) is not None for k in ("affinity", "affinity_delta", "affinity_stage")
        ):
            sets.append("affinity = ?")
            vals.append(-1)
            sets.append("affinity_stage = ?")
            vals.append("")
    else:
        eff_atype = str(existing.get("affinity_type") or infer_affinity_type(eff_role))
        atype_changed = False
        if patch.get("affinity_type") is not None:
            t_in = str(patch["affinity_type"]).strip().lower()
            if t_in in VALID_AFFINITY_TYPES:
                eff_atype = t_in
                atype_changed = True
                sets.append("affinity_type = ?")
                vals.append(eff_atype)
        new_aff_val = None
        if patch.get("affinity") is not None:
            v_aff = int(patch["affinity"])
            new_aff_val = -1 if v_aff < 0 else min(100, v_aff)
            sets.append("affinity = ?")
            vals.append(new_aff_val)
        elif patch.get("affinity_delta") is not None:
            delta_aff = max(-30, min(30, int(patch["affinity_delta"])))
            base_aff = int(existing.get("affinity", -1))
            if base_aff < 0:
                base_aff = 15
            new_aff_val = max(0, min(100, base_aff + delta_aff))
            sets.append("affinity = ?")
            vals.append(new_aff_val)
        if patch.get("affinity_stage") is not None:
            st_in = str(patch["affinity_stage"]).strip()[:30]
            eff_aff = new_aff_val if new_aff_val is not None else int(existing.get("affinity", -1))
            sets.append("affinity_stage = ?")
            vals.append(st_in or (default_affinity_stage(eff_aff, eff_atype) if eff_aff >= 0 else ""))
        elif new_aff_val is not None or atype_changed:
            eff_aff = new_aff_val if new_aff_val is not None else int(existing.get("affinity", -1))
            sets.append("affinity_stage = ?")
            vals.append(default_affinity_stage(eff_aff, eff_atype) if eff_aff >= 0 else "")

    if not sets:
        return existing
    sets.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(char_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE characters SET {', '.join(sets)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        return _character_row(row) if row else None


def delete_character(char_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM characters WHERE id = ?", (char_id,)).rowcount > 0


# ---------- Foreshadows CRUD ----------


def list_foreshadows(book_id: int, status: str = "", db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    where = ["book_id = ?"]
    params: List[Any] = [book_id]
    if status:
        where.append("status = ?")
        params.append(status)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM foreshadows WHERE {' AND '.join(where)} ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, planted_chapter ASC, id ASC",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


def create_foreshadow(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    ts = now_iso()
    title = str(data.get("title") or "").strip()[:120]
    planted = max(1, int(data.get("planted_chapter", 1)))
    last_touched = int(data.get("last_touched_chapter") or planted)
    planned_resolve = max(0, int(data.get("planned_resolve_chapter") or 0))
    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM foreshadows WHERE book_id = ? AND title = ?",
            (book_id, title),
        ).fetchone()
        if existing:
            return dict(existing)
        cur = conn.execute(
            """
            INSERT INTO foreshadows (
                book_id, title, details, planted_chapter, resolved_chapter,
                last_touched_chapter, planned_resolve_chapter, progress_notes,
                priority, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                title,
                str(data.get("details") or "").strip(),
                planted,
                int(data.get("resolved_chapter", 0)),
                last_touched,
                planned_resolve,
                str(data.get("progress_notes") or "").strip(),
                str(data.get("priority") or "normal"),
                str(data.get("status") or "open"),
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM foreshadows WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_foreshadow(fs_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {
        "title", "details", "planted_chapter", "resolved_chapter",
        "last_touched_chapter", "planned_resolve_chapter", "progress_notes",
        "priority", "status",
    }
    sets, vals = [], []
    for k, v in patch.items():
        if k in allowed and v is not None:
            sets.append(f"{k} = ?")
            vals.append(v)
    if not sets:
        return None
    sets.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(fs_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE foreshadows SET {', '.join(sets)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM foreshadows WHERE id = ?", (fs_id,)).fetchone()
        return dict(row) if row else None


def touch_foreshadow(fs_id: int, chapter_no: int, note: str = "", db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Record a foreshadow progression touchpoint at chapter_no so overdue cooldown resets cleanly."""
    ts = now_iso()
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM foreshadows WHERE id = ?", (fs_id,)).fetchone()
        if not row:
            return None
        old_notes = str(row["progress_notes"] or "").strip()
        entry = f"[第{chapter_no}章] {note.strip()}" if note.strip() else f"[第{chapter_no}章推进]"
        if entry not in old_notes:
            new_notes = f"{old_notes}\n{entry}".strip() if old_notes else entry
        else:
            new_notes = old_notes
        new_touch = max(int(row["last_touched_chapter"] or 0), int(chapter_no))
        conn.execute(
            "UPDATE foreshadows SET last_touched_chapter = ?, progress_notes = ?, updated_at = ? WHERE id = ?",
            (new_touch, new_notes[:1200], ts, fs_id),
        )
        updated = conn.execute("SELECT * FROM foreshadows WHERE id = ?", (fs_id,)).fetchone()
        return dict(updated) if updated else None


def delete_foreshadow(fs_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM foreshadows WHERE id = ?", (fs_id,)).rowcount > 0


# ---------- Dual Timeline (Author Truth vs Reader Known — oh-story style) ----------


def list_timeline_events(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM timeline_events WHERE book_id = ? ORDER BY chapter_no ASC, id ASC",
            (book_id,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["revealed"] = bool(d.get("revealed"))
            out.append(d)
        return out


def create_timeline_event(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    ts = now_iso()
    truth = str(data.get("author_truth") or "").strip()[:300]
    in_world_time = str(data.get("in_world_time") or data.get("story_time") or "").strip()[:60]
    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM timeline_events WHERE book_id = ? AND author_truth = ?",
            (book_id, truth),
        ).fetchone()
        if existing:
            d = dict(existing)
            d["revealed"] = bool(d.get("revealed"))
            return d
        cur = conn.execute(
            """
            INSERT INTO timeline_events (
                book_id, chapter_no, in_world_time, author_truth, reader_known, revealed, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                int(data.get("chapter_no", 1)),
                in_world_time,
                truth,
                str(data.get("reader_known") or "").strip()[:300],
                1 if data.get("revealed") else 0,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM timeline_events WHERE id = ?", (cur.lastrowid,)).fetchone()
        d = dict(row)
        d["revealed"] = bool(d.get("revealed"))
        return d


def update_timeline_event(ev_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    norm_patch = dict(patch)
    if not norm_patch.get("in_world_time") and norm_patch.get("story_time"):
        norm_patch["in_world_time"] = norm_patch["story_time"]
    allowed = {"chapter_no", "in_world_time", "author_truth", "reader_known", "revealed"}
    sets, vals = [], []
    for k, v in norm_patch.items():
        if k in allowed and v is not None:
            if k == "revealed":
                v = 1 if v else 0
            sets.append(f"{k} = ?")
            vals.append(v)
    if not sets:
        return None
    sets.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(ev_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE timeline_events SET {', '.join(sets)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM timeline_events WHERE id = ?", (ev_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["revealed"] = bool(d.get("revealed"))
        return d


def delete_timeline_event(ev_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM timeline_events WHERE id = ?", (ev_id,)).rowcount > 0


# ---------- Factions & World Map CRUD ----------


def list_factions(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM factions WHERE book_id = ? ORDER BY id ASC",
            (book_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_faction(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    name = str(data.get("name") or "").strip()[:60]
    ts = now_iso()
    fac_status = str(data.get("status") or "").strip().lower()
    if fac_status not in ("active", "dormant", "dissolved"):
        fac_status = ""
    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM factions WHERE book_id = ? AND name = ?",
            (book_id, name),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE factions
                SET kind = CASE WHEN ? != '' THEN ? ELSE kind END,
                    leaders = CASE WHEN ? != '' THEN ? ELSE leaders END,
                    territory = CASE WHEN ? != '' THEN ? ELSE territory END,
                    resources = CASE WHEN ? != '' THEN ? ELSE resources END,
                    relation = CASE WHEN ? != '' THEN ? ELSE relation END,
                    status = CASE WHEN ? != '' THEN ? ELSE status END,
                    notes = CASE WHEN ? != '' THEN ? ELSE notes END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    str(data.get("kind") or ""), str(data.get("kind") or ""),
                    str(data.get("leaders") or ""), str(data.get("leaders") or ""),
                    str(data.get("territory") or ""), str(data.get("territory") or ""),
                    str(data.get("resources") or ""), str(data.get("resources") or ""),
                    str(data.get("relation") or ""), str(data.get("relation") or ""),
                    fac_status, fac_status,
                    str(data.get("notes") or ""), str(data.get("notes") or ""),
                    ts,
                    existing["id"],
                ),
            )
            row = conn.execute("SELECT * FROM factions WHERE id = ?", (existing["id"],)).fetchone()
            return dict(row)

        cur = conn.execute(
            """
            INSERT INTO factions (
                book_id, name, kind, leaders, territory, resources, relation, status, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                name,
                str(data.get("kind") or "宗门/组织").strip()[:40],
                str(data.get("leaders") or "").strip()[:160],
                str(data.get("territory") or "").strip()[:160],
                str(data.get("resources") or "").strip()[:200],
                str(data.get("relation") or "中立").strip()[:40],
                fac_status or "active",
                str(data.get("notes") or "").strip()[:400],
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM factions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_faction(faction_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {"name", "kind", "leaders", "territory", "resources", "relation", "status", "notes"}
    sets, vals = [], []
    for k, v in patch.items():
        if k in allowed and v is not None:
            val = str(v).strip()
            if k == "status" and val.lower() not in ("active", "dormant", "dissolved"):
                continue
            sets.append(f"{k} = ?")
            vals.append(val.lower() if k == "status" else val)
    if not sets:
        return None
    sets.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(faction_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE factions SET {', '.join(sets)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM factions WHERE id = ?", (faction_id,)).fetchone()
        return dict(row) if row else None


def delete_faction(faction_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM factions WHERE id = ?", (faction_id,)).rowcount > 0


# ---------- Volumes (Volume-Level Arc Planner) CRUD ----------


def parse_volume_chapter_range_from_title(title: str) -> Tuple[int, int]:
    """Parse (start_chapter, end_chapter) from titles like '第一卷 ...（第1~10章）' or '(11-28章)'."""
    s = str(title or "")
    m = re.search(
        r"(?:[（(\[【]\s*)?(?:第\s*)?(\d{1,5})\s*(?:章\s*)?[~\-～—–至到]+\s*(?:第\s*)?(\d{1,5})\s*章(?:\s*[）)\]】])?",
        s,
    )
    if not m:
        m = re.search(
            r"[（(\[【]\s*(?:第\s*)?(\d{1,5})\s*[~\-～—–至到]+\s*(?:第\s*)?(\d{1,5})\s*[）)\]】]",
            s,
        )
    if not m:
        return 0, 0
    a, b = int(m.group(1)), int(m.group(2))
    if 1 <= a <= b:
        return a, b
    return 0, 0


def list_volumes(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM volumes WHERE book_id = ? ORDER BY volume_no ASC, id ASC",
            (book_id,),
        ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if int(d.get("start_chapter") or 0) <= 0 or int(d.get("end_chapter") or 0) <= 0:
                ps, pe = parse_volume_chapter_range_from_title(str(d.get("title") or ""))
                if ps > 0 and pe >= ps:
                    d["start_chapter"] = int(d.get("start_chapter") or 0) or ps
                    d["end_chapter"] = int(d.get("end_chapter") or 0) or pe
            out.append(d)
        return out


def upsert_volume(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    vol_no = max(1, int(data.get("volume_no", 1)))
    start_ch = max(0, int(data.get("start_chapter") or 0))
    end_ch = max(0, int(data.get("end_chapter") or 0))
    if start_ch <= 0 or end_ch <= 0:
        ps, pe = parse_volume_chapter_range_from_title(str(data.get("title") or ""))
        if ps > 0 and pe >= ps:
            start_ch = start_ch or ps
            end_ch = end_ch or pe
    ts = now_iso()
    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM volumes WHERE book_id = ? AND volume_no = ?",
            (book_id, vol_no),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE volumes
                SET title = CASE WHEN ? != '' THEN ? ELSE title END,
                    target_words = CASE WHEN ? > 0 THEN ? ELSE target_words END,
                    main_map = CASE WHEN ? != '' THEN ? ELSE main_map END,
                    main_boss = CASE WHEN ? != '' THEN ? ELSE main_boss END,
                    goal = CASE WHEN ? != '' THEN ? ELSE goal END,
                    climax = CASE WHEN ? != '' THEN ? ELSE climax END,
                    status = CASE WHEN ? != '' THEN ? ELSE status END,
                    start_chapter = CASE WHEN ? > 0 THEN ? ELSE start_chapter END,
                    end_chapter = CASE WHEN ? > 0 THEN ? ELSE end_chapter END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    str(data.get("title") or ""), str(data.get("title") or ""),
                    int(data.get("target_words") or 0), int(data.get("target_words") or 0),
                    str(data.get("main_map") or ""), str(data.get("main_map") or ""),
                    str(data.get("main_boss") or ""), str(data.get("main_boss") or ""),
                    str(data.get("goal") or ""), str(data.get("goal") or ""),
                    str(data.get("climax") or ""), str(data.get("climax") or ""),
                    str(data.get("status") or ""), str(data.get("status") or ""),
                    start_ch, start_ch,
                    end_ch, end_ch,
                    ts,
                    existing["id"],
                ),
            )
            row = conn.execute("SELECT * FROM volumes WHERE id = ?", (existing["id"],)).fetchone()
            return dict(row)

        cur = conn.execute(
            """
            INSERT INTO volumes (
                book_id, volume_no, title, target_words, main_map, main_boss, goal, climax, status, start_chapter, end_chapter, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                vol_no,
                str(data.get("title") or f"第{vol_no}卷").strip()[:80],
                max(5000, int(data.get("target_words") or 100000)),
                str(data.get("main_map") or "").strip()[:160],
                str(data.get("main_boss") or "").strip()[:160],
                str(data.get("goal") or "").strip()[:400],
                str(data.get("climax") or "").strip()[:400],
                str(data.get("status") or ("active" if vol_no == 1 else "planned")).strip()[:20],
                start_ch,
                end_ch,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM volumes WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_volume(vol_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {"volume_no", "title", "target_words", "main_map", "main_boss", "goal", "climax", "status", "start_chapter", "end_chapter"}
    sets, vals = [], []
    for k, v in patch.items():
        if k in allowed and v is not None:
            sets.append(f"{k} = ?")
            vals.append(v)
    if not sets:
        return None
    sets.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(vol_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE volumes SET {', '.join(sets)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM volumes WHERE id = ?", (vol_id,)).fetchone()
        return dict(row) if row else None


def update_volume_by_no(book_id: int, volume_no: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """#9 Dynamically adjust a volume's start_chapter / end_chapter / title by (book_id, volume_no)."""
    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM volumes WHERE book_id = ? AND volume_no = ?",
            (book_id, int(volume_no)),
        ).fetchone()
    if not existing:
        return upsert_volume(book_id, {"volume_no": int(volume_no), **patch}, db_path=db_path)
    return update_volume(int(existing["id"]), patch, db_path=db_path)


def delete_volume(vol_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM volumes WHERE id = ?", (vol_id,)).rowcount > 0


# ---------- Chapters CRUD & Publishing Queue ----------


def _chapter_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["scene_tags"] = _json_loads(d.get("scene_tags"), [])
    d["planned_meme_terms"] = _json_loads(d.get("planned_meme_terms"), [])
    d["used_meme_terms"] = _json_loads(d.get("used_meme_terms"), [])
    d["state_diff"] = _json_loads(d.get("state_diff"), {})
    d["quality_report"] = _json_loads(d.get("quality_report"), {})
    d["deep_review"] = _json_loads(d.get("deep_review"), {})
    d["ai_audit_json"] = _json_loads(d.get("ai_audit_json"), {})
    d["locked_for_edit"] = bool(d.get("locked_for_edit", 0))
    d["publish_error"] = str(d.get("publish_error") or "")
    d["publish_attempts"] = int(d.get("publish_attempts") or 0)
    d["memory_synced_hash"] = str(d.get("memory_synced_hash") or "")
    raw_cd = str(d.get("meme_density") or "").strip().lower()
    d["meme_density"] = normalize_meme_density(raw_cd, default="") if raw_cd else ""
    d["is_climax"] = bool(d.get("is_climax", 0))
    return d


def count_chinese_words(text: str) -> int:
    """Count non-whitespace characters (matches Fanqie Novel word counter)."""
    return len("".join(str(text or "").split()))


def list_chapters(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM chapters WHERE book_id = ? ORDER BY chapter_no ASC",
            (book_id,),
        ).fetchall()
        return [_chapter_row(r) for r in rows]


def get_chapter(chapter_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM chapters WHERE id = ?", (chapter_id,)).fetchone()
        return _chapter_row(row) if row else None


def _normalize_existing_chapter_scene_tags_in_conn(conn: sqlite3.Connection) -> int:
    rows = conn.execute("SELECT id, scene_tags FROM chapters WHERE scene_tags != '[]' AND scene_tags != ''").fetchall()
    changed = 0
    for r in rows:
        raw_list = _json_loads(r["scene_tags"], [])
        if not isinstance(raw_list, list) or not raw_list:
            continue
        norm = normalize_scene_tags(raw_list, max_tags=3)
        if norm != raw_list:
            conn.execute("UPDATE chapters SET scene_tags = ? WHERE id = ?", (json.dumps(norm, ensure_ascii=False), int(r["id"])))
            changed += 1
    return changed


def upsert_chapter(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    ts = now_iso()
    ch_no = int(data["chapter_no"])
    content = str(data.get("content") or "").strip()
    word_count = count_chinese_words(content)
    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM chapters WHERE book_id = ? AND chapter_no = ?",
            (book_id, ch_no),
        ).fetchone()
        if existing:
            raw_scenes = data.get("scene_tags") if data.get("scene_tags") is not None else _json_loads(existing["scene_tags"], [])
            norm_scenes = normalize_scene_tags(raw_scenes, max_tags=3)
            raw_md = str(data.get("meme_density") or "").strip().lower()
            md_val = normalize_meme_density(raw_md, default="") if raw_md else ""
            has_em = data.get("emotion_score") is not None
            em_val = max(-5, min(5, int(data["emotion_score"]))) if has_em else 0
            em_note = str(data.get("emotion_note") or "").strip()
            has_used_memes = "used_meme_terms" in data and data.get("used_meme_terms") is not None
            used_memes_json = json.dumps(data.get("used_meme_terms") or [], ensure_ascii=False) if has_used_memes else ""
            conn.execute(
                """
                UPDATE chapters
                SET volume_no = ?,
                    volume_title = ?,
                    title = ?,
                    scene_tags = ?,
                    outline = ?,
                    hook_plan = ?,
                    meme_density = CASE WHEN ? != '' THEN ? ELSE meme_density END,
                    emotion_score = CASE WHEN ? = 1 THEN ? ELSE emotion_score END,
                    emotion_note = CASE WHEN ? != '' THEN ? ELSE emotion_note END,
                    content = CASE WHEN ? != '' THEN ? ELSE content END,
                    word_count = CASE WHEN ? != '' THEN ? ELSE word_count END,
                    summary = CASE WHEN ? != '' THEN ? ELSE summary END,
                    used_meme_terms = CASE WHEN ? = 1 THEN ? ELSE used_meme_terms END,
                    status = CASE WHEN ? != '' THEN ? ELSE status END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    int(data.get("volume_no", existing["volume_no"])),
                    str(data.get("volume_title") or existing["volume_title"]),
                    str(data.get("title") or existing["title"]).strip()[:80],
                    json.dumps(norm_scenes, ensure_ascii=False),
                    str(data.get("outline") or existing["outline"]).strip(),
                    str(data.get("hook_plan") or existing["hook_plan"]).strip(),
                    md_val, md_val,
                    1 if has_em else 0, em_val,
                    em_note, em_note,
                    content, content,
                    content, word_count,
                    str(data.get("summary") or ""), str(data.get("summary") or ""),
                    1 if has_used_memes else 0, used_memes_json,
                    str(data.get("status") or ""), str(data.get("status") or ""),
                    ts,
                    existing["id"],
                ),
            )
            conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (ts, book_id))
            row = conn.execute("SELECT * FROM chapters WHERE id = ?", (existing["id"],)).fetchone()
            return _chapter_row(row)

        norm_scenes_new = normalize_scene_tags(data.get("scene_tags") or [], max_tags=3)
        raw_md_new = str(data.get("meme_density") or "").strip().lower()
        md_new = normalize_meme_density(raw_md_new, default="") if raw_md_new else ""
        em_new = max(-5, min(5, int(data["emotion_score"]))) if data.get("emotion_score") is not None else 0
        em_note_new = str(data.get("emotion_note") or "").strip()
        cur = conn.execute(
            """
            INSERT INTO chapters (
                book_id, volume_no, volume_title, chapter_no, title, scene_tags,
                outline, hook_plan, meme_density, emotion_score, emotion_note, content, summary, word_count, used_meme_terms,
                state_diff, quality_report, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                int(data.get("volume_no", 1)),
                str(data.get("volume_title") or "第一卷"),
                ch_no,
                str(data.get("title") or f"第{ch_no}章").strip()[:80],
                json.dumps(norm_scenes_new, ensure_ascii=False),
                str(data.get("outline") or "").strip(),
                str(data.get("hook_plan") or "").strip(),
                md_new,
                em_new,
                em_note_new,
                content,
                str(data.get("summary") or "").strip(),
                word_count,
                json.dumps(data.get("used_meme_terms") or [], ensure_ascii=False),
                json.dumps(data.get("state_diff") or {}, ensure_ascii=False),
                json.dumps(data.get("quality_report") or {}, ensure_ascii=False),
                str(data.get("status") or ("draft" if content else "outline")),
                ts,
                ts,
            ),
        )
        conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (ts, book_id))
        row = conn.execute("SELECT * FROM chapters WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _chapter_row(row)


def update_chapter(chapter_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {
        "volume_no", "volume_title", "chapter_no", "title", "scene_tags",
        "outline", "hook_plan", "meme_density", "content", "summary", "planned_meme_terms", "used_meme_terms",
        "state_diff", "quality_report", "deep_review", "ai_audit_json",
        "status", "published_at", "published_url",
        "emotion_score", "emotion_note", "is_climax",
        "locked_for_edit", "publish_error", "publish_attempts", "memory_synced_hash",
    }
    sets, vals = [], []
    for k, v in patch.items():
        if k not in allowed or v is None:
            continue
        if k == "scene_tags":
            v = json.dumps(normalize_scene_tags(v, max_tags=3), ensure_ascii=False)
        elif k == "meme_density":
            raw_d = str(v).strip().lower()
            v = normalize_meme_density(raw_d, default="") if raw_d else ""
        elif k in ("planned_meme_terms", "used_meme_terms", "state_diff", "quality_report", "deep_review", "ai_audit_json"):
            v = json.dumps(v, ensure_ascii=False)
        elif k == "emotion_score":
            v = max(-5, min(5, int(v)))
        elif k in ("locked_for_edit", "is_climax"):
            v = 1 if v else 0
        elif k == "publish_attempts":
            v = max(0, int(v))
        sets.append(f"{k} = ?")
        vals.append(v)
        if k == "content":
            sets.append("word_count = ?")
            vals.append(count_chinese_words(str(v)))
    if not sets:
        return get_chapter(chapter_id, db_path)
    ts = now_iso()
    sets.append("updated_at = ?")
    vals.append(ts)
    vals.append(chapter_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE chapters SET {', '.join(sets)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM chapters WHERE id = ?", (chapter_id,)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (ts, row["book_id"]))
        return _chapter_row(row)


def delete_chapter(chapter_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM chapters WHERE id = ?", (chapter_id,)).rowcount > 0


def get_book_meme_last_used_chapters(book_id: int, db_path: Optional[str] = None) -> Dict[str, int]:
    """Return {term: latest_chapter_no} reference map for a book (advisory only, never blocks)."""
    out: Dict[str, int] = {}
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT chapter_no, used_meme_terms FROM chapters WHERE book_id = ? AND used_meme_terms != '[]' ORDER BY chapter_no ASC",
            (book_id,),
        ).fetchall()
        for r in rows:
            ch_no = int(r["chapter_no"] or 0)
            for term in _json_loads(r["used_meme_terms"], []):
                t = str(term or "").strip()
                if t:
                    out[t] = max(out.get(t, 0), ch_no)
    return out


def get_book_recent_used_memes(
    book_id: int,
    last_n_chapters: int = 15,
    exclude_chapter_no: int = 0,
    db_path: Optional[str] = None,
) -> Set[str]:
    """Return meme terms used in the last N chapters of this book so protagonists don't repeat jokes."""
    if last_n_chapters <= 0:
        return set()
    used: Set[str] = set()
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT used_meme_terms FROM chapters
            WHERE book_id = ? AND chapter_no != ? AND content != ''
            ORDER BY chapter_no DESC
            LIMIT ?
            """,
            (book_id, exclude_chapter_no, last_n_chapters),
        ).fetchall()
    for r in rows:
        for t in _json_loads(r["used_meme_terms"], []):
            ts = str(t or "").strip()
            if ts:
                used.add(ts)
    return used


def get_matrix_recent_used_memes(
    exclude_book_id: int,
    days: int = 4,
    db_path: Optional[str] = None,
) -> Set[str]:
    """Return meme terms used in OTHER books over the last N days for matrix-wide soft cooldown."""
    if days <= 0:
        return set()
    from datetime import timedelta
    from app.config import shanghai_now

    cutoff = (shanghai_now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    used: Set[str] = set()
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT used_meme_terms FROM chapters
            WHERE book_id != ? AND content != '' AND updated_at >= ?
            ORDER BY updated_at DESC
            LIMIT 80
            """,
            (exclude_book_id, cutoff),
        ).fetchall()
    for r in rows:
        for t in _json_loads(r["used_meme_terms"], []):
            ts = str(t or "").strip()
            if ts:
                used.add(ts)
    return used


# ---------- Chapter Revisions (Version Snapshots & Rollback) ----------


def save_chapter_revision(
    chapter: Dict[str, Any],
    source: str = "manual",
    note: str = "",
    keep_last: int = 20,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Persist a snapshot of a chapter's content before overwriting (no-op if empty)."""
    content = str(chapter.get("content") or "").strip()
    if not content:
        return None
    ts = now_iso()
    ch_id = int(chapter["id"])
    book_id = int(chapter["book_id"])
    wc = count_chinese_words(content)
    with get_conn(db_path) as conn:
        # Avoid back-to-back duplicate identical snapshots
        latest = conn.execute(
            "SELECT content FROM chapter_revisions WHERE chapter_id = ? ORDER BY id DESC LIMIT 1",
            (ch_id,),
        ).fetchone()
        if latest and str(latest["content"] or "").strip() == content:
            return None
        cur = conn.execute(
            """
            INSERT INTO chapter_revisions (chapter_id, book_id, title, content, word_count, source, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ch_id, book_id, str(chapter.get("title") or ""), content, wc, source[:30], note[:160], ts),
        )
        # Prune older revisions beyond keep_last
        conn.execute(
            """
            DELETE FROM chapter_revisions
            WHERE chapter_id = ? AND id NOT IN (
                SELECT id FROM chapter_revisions WHERE chapter_id = ? ORDER BY id DESC LIMIT ?
            )
            """,
            (ch_id, ch_id, max(1, keep_last)),
        )
        row = conn.execute("SELECT * FROM chapter_revisions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row) if row else None


def list_chapter_revisions(chapter_id: int, limit: int = 20, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM chapter_revisions WHERE chapter_id = ? ORDER BY id DESC LIMIT ?",
            (chapter_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def get_chapter_revision(rev_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM chapter_revisions WHERE id = ?", (rev_id,)).fetchone()
        return dict(row) if row else None


# ---------- Multi-Book Matrix Overview & Smart Buffer-Aware Dispatch ----------


def get_matrix_overview(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Compute stockpile buffer health, urgency score & milestone progress across all books in the matrix."""
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM books ORDER BY id ASC").fetchall()
        items: List[Dict[str, Any]] = []
        for r in rows:
            b = _book_row(r)
            stats = conn.execute(
                """
                SELECT COUNT(*) AS ch_total,
                       SUM(CASE WHEN content != '' THEN 1 ELSE 0 END) AS ch_written,
                       COALESCE(SUM(word_count), 0) AS total_words,
                       SUM(CASE WHEN status = 'ready' AND COALESCE(locked_for_edit, 0) = 0 THEN 1 ELSE 0 END) AS ch_ready,
                       SUM(CASE WHEN status = 'published' THEN 1 ELSE 0 END) AS ch_published,
                       SUM(CASE WHEN (status = 'outline' OR content = '') THEN 1 ELSE 0 END) AS ch_outline,
                       SUM(CASE WHEN COALESCE(publish_error, '') != '' THEN 1 ELSE 0 END) AS ch_pub_errors
                FROM chapters WHERE book_id = ?
                """,
                (b["id"],),
            ).fetchone()
            nxt = conn.execute(
                "SELECT id, chapter_no, title FROM chapters WHERE book_id = ? AND (status = 'outline' OR content = '') ORDER BY chapter_no ASC LIMIT 1",
                (b["id"],),
            ).fetchone()
            latest_metric_row = conn.execute(
                "SELECT * FROM book_metrics WHERE book_id = ? ORDER BY record_date DESC LIMIT 1",
                (b["id"],),
            ).fetchone()
            latest_metrics = dict(latest_metric_row) if latest_metric_row else None
            retention_badge = ""
            retention_hint = ""
            if latest_metrics:
                c3 = float(latest_metrics.get("completion_ch3") or 0)
                c10 = float(latest_metrics.get("completion_ch10") or 0)
                readers = int(latest_metrics.get("readers_active") or 0)
                if (c10 >= 25.0 and c3 >= 48.0) or readers >= 10000:
                    retention_badge = "🔥 建议提权加更"
                    retention_hint = f"在读 {readers} / 3章完读 {c3:.1f}% / 10章完读 {c10:.1f}%，势头强劲建议提至 P9~P10 日更 4 章"
                elif (c3 > 0 and c3 < 35.0) or (c10 > 0 and c10 < 15.0):
                    retention_badge = "⚠️ 调优黄金三章"
                    retention_hint = f"3章完读 {c3:.1f}% / 10章完读 {c10:.1f}% 偏低，建议点「AI 留存诊断」优化开篇与包装"

            ready_cnt = int(stats["ch_ready"] or 0)
            outline_cnt = int(stats["ch_outline"] or 0)
            total_words = int(stats["total_words"] or 0)
            pub_err_cnt = int(stats["ch_pub_errors"] or 0)
            daily = max(1, int(b["daily_target_chapters"] or 2))
            min_buf = max(0, int(b["min_buffer_chapters"] or 6))
            book_status = str(b.get("status") or "writing")
            if bool(b["paused"]) and book_status == "writing":
                book_status = "paused"
            inactive = bool(b["paused"]) or book_status in ("paused", "completed", "dropped")
            deficit = max(0, min_buf - ready_cnt) if not inactive else 0

            if book_status == "completed":
                alert = "completed"
            elif book_status == "dropped":
                alert = "dropped"
            elif inactive:
                alert = "paused"
            elif ready_cnt == 0:
                alert = "critical"
            elif ready_cnt < min_buf:
                alert = "low"
            else:
                alert = "ok"

            urgency = 0 if (inactive or not nxt) else ((1000 if deficit > 0 else 0) + deficit * 25 + int(b["priority"]) * 10 - ready_cnt)
            outline_alert = (not inactive) and (outline_cnt <= 2)
            outline_alert_msg = f"🟠 仅剩 {outline_cnt} 章待写细纲，建议自动续写下 8 章" if outline_alert else ""
            missing_comp = _detect_missing_compressions_in_conn(conn, b["id"]) if not inactive else []
            items.append(
                {
                    **b,
                    "status": book_status,
                    "paused": inactive,
                    "chapters_total": int(stats["ch_total"] or 0),
                    "chapters_written": int(stats["ch_written"] or 0),
                    "chapters_ready": ready_cnt,
                    "chapters_published": int(stats["ch_published"] or 0),
                    "chapters_outline": outline_cnt,
                    "publish_error_count": pub_err_cnt,
                    "outline_alert": outline_alert,
                    "outline_alert_msg": outline_alert_msg,
                    "compression_alerts": missing_comp,
                    "latest_metrics": latest_metrics,
                    "retention_badge": retention_badge,
                    "retention_hint": retention_hint,
                    "total_words": total_words,
                    "days_of_buffer": round(ready_cnt / daily, 1),
                    "buffer_deficit": deficit,
                    "buffer_alert": alert,
                    "urgency_score": urgency,
                    "next_unwritten_chapter_id": nxt["id"] if nxt else None,
                    "next_unwritten_chapter_no": nxt["chapter_no"] if nxt else None,
                    "next_unwritten_title": nxt["title"] if nxt else "",
                    "signing_target_words": max(10000, int(b.get("signing_target_words") or 150000)),
                    "milestone_pct_signing": min(100, round(total_words * 100 / max(10000, int(b.get("signing_target_words") or 150000)))),
                    "milestone_pct_150k": min(100, round(total_words / 1500)),
                    "milestone_pct_20k": min(100, round(total_words / 200)),
                    "milestone_pct_100k": min(100, round(total_words / 1000)),
                }
            )
        status_rank = {"writing": 0, "paused": 1, "completed": 2, "dropped": 3}
        items.sort(key=lambda x: (status_rank.get(x["status"], 1), -x["urgency_score"], -x["priority"], x["id"]))
        return items


def get_next_unwritten_chapter(book_id: Optional[int] = None, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Smart Matrix Dispatcher: picks the most urgent active book (lowest stockpile buffer vs min_buffer_chapters + priority)."""
    if book_id:
        with get_conn(db_path) as conn:
            row = conn.execute(
                """
                SELECT * FROM chapters
                WHERE book_id = ? AND (status = 'outline' OR content = '')
                ORDER BY chapter_no ASC LIMIT 1
                """,
                (book_id,),
            ).fetchone()
            if not row:
                return None
            ch = _chapter_row(row)
            ch["dispatch_reason"] = f"指定书稿 book_id={book_id} 的下一待写章"
            return ch

    matrix = get_matrix_overview(db_path=db_path)
    candidates = [b for b in matrix if not b["paused"] and b["next_unwritten_chapter_id"]]
    if not candidates:
        return None
    top = candidates[0]
    ch = get_chapter(int(top["next_unwritten_chapter_id"]), db_path=db_path)
    if not ch:
        return None
    if top["buffer_deficit"] > 0:
        ch["dispatch_reason"] = (
            f"矩阵存稿告急优先派单：《{top['title']}》待发仅 {top['chapters_ready']} 章"
            f"（警戒线 {top['min_buffer_chapters']} 章，缺口 {top['buffer_deficit']} 章｜优先级 P{top['priority']}）"
        )
    else:
        ch["dispatch_reason"] = (
            f"矩阵优先级派单：《{top['title']}》（优先级 P{top['priority']}｜待发存稿 {top['chapters_ready']} 章）"
        )
    return ch


def query_publish_queue(
    status: str = "ready",
    book_id: Optional[int] = None,
    limit: int = 10,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Publishing Agent queue: returns chapters ordered by chapter_no ASC with calibrated volume bounds, book metadata, and META-stripped content."""
    where = ["c.content != ''"]
    params: List[Any] = []
    if status:
        where.append("c.status = ?")
        params.append(status)
        if status == "ready":
            where.append("COALESCE(c.locked_for_edit, 0) = 0")
    if book_id:
        where.append("c.book_id = ?")
        params.append(book_id)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT c.*,
                   b.title AS book_title,
                   b.genre AS book_genre,
                   b.mode AS book_mode,
                   b.status AS book_status,
                   b.paused AS book_paused,
                   b.blurb AS book_blurb,
                   b.tags AS book_tags,
                   b.signing_target_words AS book_signing_target_words,
                   b.cover_url AS book_cover_url
            FROM chapters c
            JOIN books b ON b.id = c.book_id
            WHERE {' AND '.join(where)}
            ORDER BY c.book_id ASC, c.chapter_no ASC
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()
        book_vols: Dict[int, List[Dict[str, Any]]] = {}
        bids = sorted({int(r["book_id"]) for r in rows})
        for bid in bids:
            vrows = conn.execute(
                "SELECT volume_no, title, start_chapter, end_chapter FROM volumes WHERE book_id = ? ORDER BY volume_no ASC, id ASC",
                (bid,),
            ).fetchall()
            vlist: List[Dict[str, Any]] = []
            for vr in vrows:
                vd = dict(vr)
                if int(vd.get("start_chapter") or 0) <= 0 or int(vd.get("end_chapter") or 0) <= 0:
                    ps, pe = parse_volume_chapter_range_from_title(str(vd.get("title") or ""))
                    if ps > 0 and pe >= ps:
                        vd["start_chapter"] = int(vd.get("start_chapter") or 0) or ps
                        vd["end_chapter"] = int(vd.get("end_chapter") or 0) or pe
                vlist.append(vd)
            book_vols[bid] = vlist

        out = []
        for r in rows:
            d = _chapter_row(r)
            bid = int(d["book_id"])
            ch_no = int(d.get("chapter_no") or 1)
            vols = book_vols.get(bid) or []
            vols_meta = {int(v["volume_no"]): str(v.get("title") or f"第{v['volume_no']}卷") for v in vols}
            resolved_vno = 0
            for v in vols:
                s_ch = int(v.get("start_chapter") or 0)
                e_ch = int(v.get("end_chapter") or 0)
                if s_ch > 0 and e_ch >= s_ch and s_ch <= ch_no <= e_ch:
                    resolved_vno = int(v["volume_no"])
                    break
            if resolved_vno > 0:
                d["volume_no"] = resolved_vno
                d["volume_title"] = vols_meta.get(resolved_vno) or d.get("volume_title") or f"第{resolved_vno}卷"
            elif int(d.get("volume_no") or 1) in vols_meta:
                d["volume_title"] = vols_meta[int(d["volume_no"])]

            raw_content = str(d.get("content") or "")
            clean_content = re.sub(r"^<!--\s*META\s*\{[\s\S]*?\}\s*-->\s*", "", raw_content).strip()
            if clean_content != raw_content:
                d["content"] = clean_content
                d["word_count"] = count_chinese_words(clean_content)

            d["book_tags"] = _json_loads(d.get("book_tags"), [])
            d["book_paused"] = bool(d.get("book_paused", 0))
            out.append(d)
        return out


def mark_chapters_published_batch(
    book_id: int,
    chapter_ids: Optional[List[int]] = None,
    chapter_nos: Optional[List[int]] = None,
    published_url: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Batch mark non-empty chapters of a book as published (idempotently skips already-published and empty outline chapters)."""
    ts = now_iso()
    url_val = str(published_url or "").strip()
    id_set = [int(x) for x in (chapter_ids or []) if int(x) > 0]
    no_set = [int(x) for x in (chapter_nos or []) if int(x) > 0]
    updated_ids: List[int] = []
    already_published_count = 0
    skipped_empty_nos: List[int] = []

    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT id, chapter_no, content, status, published_url FROM chapters WHERE book_id = ? ORDER BY chapter_no ASC",
            (int(book_id),),
        ).fetchall()
        for r in rows:
            cid = int(r["id"])
            cno = int(r["chapter_no"])
            if id_set and cid not in id_set:
                continue
            if no_set and cno not in no_set:
                continue
            if not str(r["content"] or "").strip():
                skipped_empty_nos.append(cno)
                continue
            if r["status"] == "published":
                already_published_count += 1
                if url_val and not str(r["published_url"] or "").strip():
                    conn.execute("UPDATE chapters SET published_url = ?, updated_at = ? WHERE id = ?", (url_val, ts, cid))
                continue
            conn.execute(
                """
                UPDATE chapters
                SET status = 'published',
                    published_at = ?,
                    published_url = CASE WHEN ? != '' THEN ? ELSE published_url END,
                    publish_error = '',
                    locked_for_edit = 0,
                    updated_at = ?
                WHERE id = ?
                """,
                (ts, url_val, url_val, ts, cid),
            )
            updated_ids.append(cid)
        if updated_ids:
            conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (ts, int(book_id)))

    return {
        "ok": True,
        "updated_count": len(updated_ids),
        "updated_ids": updated_ids,
        "already_published_count": already_published_count,
        "skipped_empty_chapter_nos": skipped_empty_nos,
    }


# ---------- V3 Pyramid Memory Summaries CRUD ----------


def _memory_summary_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["key_changes_json"] = _json_loads(d.get("key_changes_json"), {})
    return d


def list_memory_summaries(book_id: int, scope: Optional[str] = None, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        if scope:
            rows = conn.execute(
                "SELECT * FROM memory_summaries WHERE book_id = ? AND scope = ? ORDER BY start_chapter ASC, id ASC",
                (book_id, scope),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM memory_summaries WHERE book_id = ? ORDER BY CASE scope WHEN 'volume' THEN 0 ELSE 1 END, start_chapter ASC, id ASC",
                (book_id,),
            ).fetchall()
        return [_memory_summary_row(r) for r in rows]


def upsert_memory_summary(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    scope = str(data.get("scope") or "arc").strip().lower()
    if scope not in ("arc", "volume"):
        scope = "arc"
    start_ch = max(1, int(data.get("start_chapter") or 1))
    end_ch = max(start_ch, int(data.get("end_chapter") or start_ch))
    raw_vol = data.get("volume_no")
    summary = str(data.get("summary") or "").strip()[:1200]
    kc = data.get("key_changes_json") if isinstance(data.get("key_changes_json"), dict) else {}
    ts = now_iso()
    with get_conn(db_path) as conn:
        if raw_vol is not None and int(raw_vol) >= 1:
            vol_no = int(raw_vol)
        else:
            # Infer volume_no from chapters at start_ch when omitted so volume alerts always clear cleanly (#9)
            ch_v = conn.execute(
                "SELECT volume_no FROM chapters WHERE book_id = ? AND chapter_no BETWEEN ? AND ? ORDER BY chapter_no ASC LIMIT 1",
                (book_id, start_ch, end_ch),
            ).fetchone()
            vol_no = max(1, int(ch_v["volume_no"])) if ch_v else 1
        if scope == "volume":
            # Keep one authoritative volume summary per (book_id, volume_no) when boundaries are adjusted
            conn.execute(
                "DELETE FROM memory_summaries WHERE book_id = ? AND scope = 'volume' AND volume_no = ? AND NOT (start_chapter = ? AND end_chapter = ?)",
                (book_id, vol_no, start_ch, end_ch),
            )
        conn.execute(
            """
            INSERT INTO memory_summaries (
                book_id, scope, volume_no, start_chapter, end_chapter, summary, key_changes_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id, scope, start_chapter, end_chapter) DO UPDATE SET
                volume_no = excluded.volume_no,
                summary = excluded.summary,
                key_changes_json = excluded.key_changes_json,
                updated_at = excluded.updated_at
            """,
            (book_id, scope, vol_no, start_ch, end_ch, summary, json.dumps(kc, ensure_ascii=False), ts, ts),
        )
        row = conn.execute(
            "SELECT * FROM memory_summaries WHERE book_id = ? AND scope = ? AND start_chapter = ? AND end_chapter = ?",
            (book_id, scope, start_ch, end_ch),
        ).fetchone()
        return _memory_summary_row(row)


def update_memory_summary(
    book_id: int,
    summary_id: int,
    patch: Dict[str, Any],
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """#17 Patch an existing memory summary's scope, volume_no, chapter range, or summary text."""
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM memory_summaries WHERE id = ? AND book_id = ?",
            (summary_id, book_id),
        ).fetchone()
        if not row:
            return None
        cur = _memory_summary_row(row)
        new_scope = str(patch.get("scope") if patch.get("scope") is not None else cur["scope"]).strip().lower()
        if new_scope not in ("arc", "volume"):
            new_scope = cur["scope"]
        new_start = max(1, int(patch["start_chapter"])) if patch.get("start_chapter") is not None else int(cur["start_chapter"])
        new_end = max(new_start, int(patch["end_chapter"])) if patch.get("end_chapter") is not None else max(new_start, int(cur["end_chapter"]))
        if "volume_no" in patch:
            raw_v = patch["volume_no"]
            new_vol = max(1, int(raw_v)) if raw_v is not None else max(1, int(cur.get("volume_no") or 1))
        else:
            new_vol = max(1, int(cur.get("volume_no") or 1))
        new_summary = str(patch["summary"]).strip()[:1200] if patch.get("summary") is not None else cur["summary"]
        ts = now_iso()
        # Avoid UNIQUE(book_id, scope, start_chapter, end_chapter) collision with another stale row
        conn.execute(
            "DELETE FROM memory_summaries WHERE book_id = ? AND scope = ? AND start_chapter = ? AND end_chapter = ? AND id != ?",
            (book_id, new_scope, new_start, new_end, summary_id),
        )
        if new_scope == "volume":
            conn.execute(
                "DELETE FROM memory_summaries WHERE book_id = ? AND scope = 'volume' AND volume_no = ? AND id != ?",
                (book_id, new_vol, summary_id),
            )
        conn.execute(
            """
            UPDATE memory_summaries
            SET scope = ?, volume_no = ?, start_chapter = ?, end_chapter = ?, summary = ?, updated_at = ?
            WHERE id = ? AND book_id = ?
            """,
            (new_scope, new_vol, new_start, new_end, new_summary, ts, summary_id, book_id),
        )
        updated = conn.execute("SELECT * FROM memory_summaries WHERE id = ?", (summary_id,)).fetchone()
        return _memory_summary_row(updated) if updated else None


def delete_memory_summary(summary_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM memory_summaries WHERE id = ?", (summary_id,)).rowcount > 0


def _detect_missing_compressions_in_conn(conn: sqlite3.Connection, book_id: int) -> List[Dict[str, Any]]:
    """#17 Detect completed 10-chapter arcs (via >=80% chapter coverage set) or completed volumes lacking a pyramid summary."""
    alerts: List[Dict[str, Any]] = []
    ch_rows = conn.execute(
        "SELECT chapter_no, volume_no FROM chapters WHERE book_id = ? AND content != '' ORDER BY chapter_no ASC",
        (book_id,),
    ).fetchall()
    if not ch_rows:
        return alerts
    written_nos = [int(r["chapter_no"]) for r in ch_rows]
    max_written = max(written_nos)
    existing = conn.execute(
        "SELECT scope, volume_no, start_chapter, end_chapter FROM memory_summaries WHERE book_id = ?",
        (book_id,),
    ).fetchall()
    covered_chapters = set()
    for r in existing:
        if r["scope"] in ("arc", "volume"):
            covered_chapters.update(range(int(r["start_chapter"]), int(r["end_chapter"]) + 1))
    vol_covered = {int(r["volume_no"]) for r in existing if r["scope"] == "volume"}
    vol_ranges = [(int(r["start_chapter"]), int(r["end_chapter"])) for r in existing if r["scope"] == "volume"]

    max_block = (max_written // 10) * 10
    for end_ch in range(10, max_block + 1, 10):
        start_ch = end_ch - 9
        window_set = set(range(start_ch, end_ch + 1))
        if len(window_set & covered_chapters) < 8:
            vol_no = next((int(r["volume_no"]) for r in ch_rows if int(r["chapter_no"]) == end_ch), 1)
            alerts.append(
                {
                    "scope": "arc",
                    "volume_no": vol_no,
                    "start_chapter": start_ch,
                    "end_chapter": end_ch,
                    "message": f"📦 [建议记忆压缩] 第 {start_ch}~{end_ch} 章尚未生成 Arc 单元摘要",
                }
            )

    # Check completed volumes from BOTH volumes table and prior written chapter volume transitions
    vol_candidates: Dict[int, Tuple[int, int]] = {}
    vols_seen = sorted({int(r["volume_no"]) for r in ch_rows})
    if len(vols_seen) >= 2:
        for prev_vol in vols_seen[:-1]:
            v_chs = [int(r["chapter_no"]) for r in ch_rows if int(r["volume_no"]) == prev_vol]
            if v_chs:
                vol_candidates[prev_vol] = (min(v_chs), max(v_chs))
    for vr in conn.execute(
        "SELECT volume_no, start_chapter, end_chapter, status FROM volumes WHERE book_id = ? ORDER BY volume_no ASC",
        (book_id,),
    ).fetchall():
        vno = int(vr["volume_no"] or 0)
        vs = int(vr["start_chapter"] or 0)
        ve = int(vr["end_chapter"] or 0)
        vst = str(vr["status"] or "").strip().lower()
        if vno >= 1 and vs > 0 and ve >= vs and (vst == "completed" or max_written >= ve):
            vol_candidates[vno] = (vs, ve)

    for prev_vol in sorted(vol_candidates.keys()):
        vmin, vmax = vol_candidates[prev_vol]
        range_covered = any(s <= vmin and e >= vmax for s, e in vol_ranges)
        if prev_vol not in vol_covered and not range_covered:
            alerts.append(
                {
                    "scope": "volume",
                    "volume_no": prev_vol,
                    "start_chapter": vmin,
                    "end_chapter": vmax,
                    "message": f"📦 [建议卷终归档] 第 {prev_vol} 卷（第 {vmin}~{vmax} 章）尚未生成卷终遗产摘要",
                }
            )
    return alerts


def detect_missing_compressions(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        return _detect_missing_compressions_in_conn(conn, book_id)


# ---------- V3 Memory Change Logs (DeepSeek Auto-Memory Audit & 1-Click Revert) ----------


def _memory_log_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["before_json"] = _json_loads(d.get("before_json"), {})
    d["after_json"] = _json_loads(d.get("after_json"), {})
    d["reverted"] = bool(d.get("reverted", 0))
    return d


def add_memory_change_log(
    book_id: int,
    chapter_id: int,
    chapter_no: int,
    source: str,
    summary: str,
    before_snapshot: Dict[str, Any],
    after_snapshot: Dict[str, Any],
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    ts = now_iso()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO memory_change_logs (
                book_id, chapter_id, chapter_no, source, summary, before_json, after_json, reverted, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                book_id,
                int(chapter_id or 0),
                int(chapter_no or 0),
                str(source or "deepseek_auto")[:40],
                str(summary or "")[:400],
                json.dumps(before_snapshot or {}, ensure_ascii=False),
                json.dumps(after_snapshot or {}, ensure_ascii=False),
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM memory_change_logs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _memory_log_row(row)


def list_memory_change_logs(book_id: int, limit: int = 30, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM memory_change_logs WHERE book_id = ? ORDER BY id DESC LIMIT ?",
            (book_id, max(1, min(100, int(limit)))),
        ).fetchall()
        return [_memory_log_row(r) for r in rows]


def get_memory_change_log(log_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM memory_change_logs WHERE id = ?", (log_id,)).fetchone()
        return _memory_log_row(row) if row else None


def revert_memory_change_log(book_id: int, log_id: int, db_path: Optional[str] = None) -> Dict[str, Any]:
    """Revert a single DeepSeek auto-memory change log cleanly (idempotent: rejects double-revert)."""
    log = get_memory_change_log(log_id, db_path=db_path)
    if not log or int(log["book_id"]) != int(book_id):
        raise ValueError("未找到该记忆变更日志")
    if log["reverted"]:
        raise ValueError("该变更日志已经撤销过，不可重复撤销")

    before = log.get("before_json") or {}
    after = log.get("after_json") or {}
    restored_chars = 0
    deleted_chars = 0
    deleted_summaries = 0
    ts = now_iso()

    with get_conn(db_path) as conn:
        for prev_char in (before.get("updated_characters") or []):
            cid = prev_char.get("id")
            if not cid:
                continue
            conn.execute(
                """
                UPDATE characters
                SET role = ?, personality = ?, appearance = ?, realm_or_level = ?,
                    location = ?, relationships = ?, items_or_abilities = ?, status = ?, notes = ?,
                    tier = ?, aliases = ?, stats_json = ?, milestones = ?, last_seen_chapter = ?,
                    affinity = ?, affinity_type = ?, affinity_stage = ?,
                    updated_at = ?
                WHERE id = ? AND book_id = ?
                """,
                (
                    str(prev_char.get("role") or "配角"),
                    str(prev_char.get("personality") or ""),
                    str(prev_char.get("appearance") or ""),
                    str(prev_char.get("realm_or_level") or ""),
                    str(prev_char.get("location") or ""),
                    str(prev_char.get("relationships") or ""),
                    str(prev_char.get("items_or_abilities") or ""),
                    str(prev_char.get("status") or "活跃"),
                    str(prev_char.get("notes") or ""),
                    str(prev_char.get("tier") or "supporting"),
                    json.dumps(prev_char.get("aliases") or [], ensure_ascii=False),
                    json.dumps(prev_char.get("stats_json") or {}, ensure_ascii=False),
                    json.dumps(prev_char.get("milestones") or [], ensure_ascii=False),
                    int(prev_char.get("last_seen_chapter") or 0),
                    int(prev_char.get("affinity", -1)),
                    str(prev_char.get("affinity_type") or "romance"),
                    str(prev_char.get("affinity_stage") or ""),
                    ts,
                    int(cid),
                    int(book_id),
                ),
            )
            restored_chars += 1

        for new_cid in (after.get("created_char_ids") or []):
            cur = conn.execute("DELETE FROM characters WHERE id = ? AND book_id = ?", (int(new_cid), int(book_id)))
            deleted_chars += cur.rowcount

        for new_sid in (after.get("created_summary_ids") or []):
            cur = conn.execute("DELETE FROM memory_summaries WHERE id = ? AND book_id = ?", (int(new_sid), int(book_id)))
            deleted_summaries += cur.rowcount

        conn.execute("UPDATE memory_change_logs SET reverted = 1 WHERE id = ?", (int(log_id),))

    return {
        "ok": True,
        "log_id": log_id,
        "restored_chars": restored_chars,
        "deleted_chars": deleted_chars,
        "deleted_summaries": deleted_summaries,
        "summary": f"已撤销变更 #{log_id}：恢复 {restored_chars} 个角色、移除 {deleted_chars} 个自动新建角色、移除 {deleted_summaries} 条自动摘要",
    }


# ---------- V3 Book Metrics & Packaging Experiments (Publishing Agent Feedback Loop) ----------


def upsert_book_metrics(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    record_date = str(data.get("record_date") or shanghai_today()).strip()[:20]
    ts = now_iso()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO book_metrics (
                book_id, record_date, readers_active, shelf_count,
                completion_ch1, completion_ch3, completion_ch10, daily_revenue, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id, record_date) DO UPDATE SET
                readers_active = excluded.readers_active,
                shelf_count = excluded.shelf_count,
                completion_ch1 = excluded.completion_ch1,
                completion_ch3 = excluded.completion_ch3,
                completion_ch10 = excluded.completion_ch10,
                daily_revenue = excluded.daily_revenue,
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE book_metrics.notes END,
                updated_at = excluded.updated_at
            """,
            (
                book_id,
                record_date,
                max(0, int(data.get("readers_active") or 0)),
                max(0, int(data.get("shelf_count") or 0)),
                max(0.0, min(100.0, float(data.get("completion_ch1") or 0))),
                max(0.0, min(100.0, float(data.get("completion_ch3") or 0))),
                max(0.0, min(100.0, float(data.get("completion_ch10") or 0))),
                max(0.0, float(data.get("daily_revenue") or 0)),
                str(data.get("notes") or "").strip()[:500],
                ts,
                ts,
            ),
        )
        row = conn.execute(
            "SELECT * FROM book_metrics WHERE book_id = ? AND record_date = ?",
            (book_id, record_date),
        ).fetchone()
        return dict(row)


def list_book_metrics(book_id: int, limit: int = 30, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM book_metrics WHERE book_id = ? ORDER BY record_date DESC LIMIT ?",
            (book_id, max(1, min(120, int(limit)))),
        ).fetchall()
        return [dict(r) for r in rows]


def get_latest_book_metrics(book_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    rows = list_book_metrics(book_id, limit=1, db_path=db_path)
    return rows[0] if rows else None


def add_packaging_experiment(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    ts = now_iso()
    changed_at = str(data.get("changed_at") or shanghai_today()).strip()[:30]
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO packaging_experiments (
                book_id, changed_at, title_used, cover_style, blurb_version, ctr_note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                changed_at,
                str(data.get("title_used") or "").strip()[:100],
                str(data.get("cover_style") or "").strip()[:60],
                str(data.get("blurb_version") or "").strip()[:800],
                str(data.get("ctr_note") or "").strip()[:500],
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM packaging_experiments WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def list_packaging_experiments(book_id: int, limit: int = 20, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM packaging_experiments WHERE book_id = ? ORDER BY id DESC LIMIT ?",
            (book_id, max(1, min(100, int(limit)))),
        ).fetchall()
        return [dict(r) for r in rows]


def backup_database(keep_last: int = 7, db_path: Optional[str] = None) -> Dict[str, Any]:
    """WAL-safe online SQLite backup into data/backups/."""
    src_path = Path(db_path or settings.DB_PATH)
    bdir = src_path.parent / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    dst_path = bdir / f"novel_studio_{shanghai_today()}.db"

    src_conn = sqlite3.connect(str(src_path))
    dst_conn = sqlite3.connect(str(dst_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    backups = sorted(bdir.glob("novel_studio_*.db"), key=lambda p: p.name, reverse=True)
    for old in backups[max(1, keep_last) :]:
        try:
            old.unlink()
        except Exception:
            continue
    return {
        "backup_file": dst_path.name,
        "backup_size_kb": round(dst_path.stat().st_size / 1024, 1) if dst_path.exists() else 0.0,
        "kept_count": min(len(backups), max(1, keep_last)),
    }
