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
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from app.config import DEFAULT_SKILL_PRESETS, now_iso, settings, shanghai_today


@contextmanager
def get_conn(db_path: Optional[str] = None):
    conn = sqlite3.connect(db_path or settings.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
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

            CREATE INDEX IF NOT EXISTS idx_chars_book ON characters(book_id);
            CREATE INDEX IF NOT EXISTS idx_foreshadows_book ON foreshadows(book_id, status);
            CREATE INDEX IF NOT EXISTS idx_timeline_book ON timeline_events(book_id, chapter_no);
            CREATE INDEX IF NOT EXISTS idx_factions_book ON factions(book_id);
            CREATE INDEX IF NOT EXISTS idx_volumes_book ON volumes(book_id, volume_no);
            CREATE INDEX IF NOT EXISTS idx_chapters_book ON chapters(book_id, chapter_no);
            CREATE INDEX IF NOT EXISTS idx_chapters_status ON chapters(status, id DESC);
            CREATE INDEX IF NOT EXISTS idx_revisions_chapter ON chapter_revisions(chapter_id, id DESC);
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
        if "extra_skill_ids" not in bk_cols:
            conn.execute("ALTER TABLE books ADD COLUMN extra_skill_ids TEXT NOT NULL DEFAULT '[]'")

        sk_cols = {r[1] for r in conn.execute("PRAGMA table_info(skill_presets)").fetchall()}
        if "genres" not in sk_cols:
            conn.execute("ALTER TABLE skill_presets ADD COLUMN genres TEXT NOT NULL DEFAULT '[]'")
        if "tags" not in sk_cols:
            conn.execute("ALTER TABLE skill_presets ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")

        fs_cols = {r[1] for r in conn.execute("PRAGMA table_info(foreshadows)").fetchall()}
        if "last_touched_chapter" not in fs_cols:
            conn.execute("ALTER TABLE foreshadows ADD COLUMN last_touched_chapter INTEGER NOT NULL DEFAULT 0")
        if "planned_resolve_chapter" not in fs_cols:
            conn.execute("ALTER TABLE foreshadows ADD COLUMN planned_resolve_chapter INTEGER NOT NULL DEFAULT 0")
        if "progress_notes" not in fs_cols:
            conn.execute("ALTER TABLE foreshadows ADD COLUMN progress_notes TEXT NOT NULL DEFAULT ''")

        # Seed default Fanqie Skill presets if not present
        ts = now_iso()
        for preset in DEFAULT_SKILL_PRESETS:
            exists = conn.execute("SELECT 1 FROM skill_presets WHERE id = ?", (preset["id"],)).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO skill_presets (id, name, desc, rules_markdown, genres, tags, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        preset["id"],
                        preset["name"],
                        preset["desc"],
                        preset["rules_markdown"],
                        json.dumps(preset.get("genres") or [], ensure_ascii=False),
                        json.dumps(preset.get("tags") or [], ensure_ascii=False),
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
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO skill_presets (id, name, desc, rules_markdown, genres, tags, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                desc = excluded.desc,
                rules_markdown = excluded.rules_markdown,
                genres = excluded.genres,
                tags = excluded.tags,
                updated_at = excluded.updated_at
            """,
            (
                pid,
                str(data.get("name") or pid).strip(),
                str(data.get("desc") or "").strip(),
                str(data.get("rules_markdown") or "").strip(),
                json.dumps(genres, ensure_ascii=False),
                json.dumps(tags, ensure_ascii=False),
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM skill_presets WHERE id = ?", (pid,)).fetchone()
        return _skill_row(row)


def delete_skill_preset(preset_id: str, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM skill_presets WHERE id = ?", (preset_id,)).rowcount > 0


def upgrade_default_skill_presets(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Refresh/insert all built-in official Fanqie 2.0 skill presets (including genres & tags) while keeping custom skills intact."""
    ts = now_iso()
    with get_conn(db_path) as conn:
        for preset in DEFAULT_SKILL_PRESETS:
            conn.execute(
                """
                INSERT INTO skill_presets (id, name, desc, rules_markdown, genres, tags, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    desc = excluded.desc,
                    rules_markdown = excluded.rules_markdown,
                    genres = excluded.genres,
                    tags = excluded.tags,
                    updated_at = excluded.updated_at
                """,
                (
                    preset["id"],
                    preset["name"],
                    preset["desc"],
                    preset["rules_markdown"],
                    json.dumps(preset.get("genres") or [], ensure_ascii=False),
                    json.dumps(preset.get("tags") or [], ensure_ascii=False),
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
    return d


def create_book(data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    ts = now_iso()
    extra_skills = [str(x).strip() for x in (data.get("extra_skill_ids") or []) if str(x).strip()][:5]
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO books (
                title, alt_titles, mode, genre, skill_preset_id, extra_skill_ids, meme_intensity,
                meme_cooldown_chapters, target_words_per_chapter, min_words_per_chapter, max_words_per_chapter,
                blurb, tags, premise, story_bible, golden_three_eval, cover_url, cover_style,
                status, priority, daily_target_chapters, min_buffer_chapters, paused,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(data.get("title") or "未命名新作").strip()[:60],
                json.dumps(data.get("alt_titles") or [], ensure_ascii=False),
                str(data.get("mode") or "serial"),
                str(data.get("genre") or "都市脑洞"),
                str(data.get("skill_preset_id") or "fanqie_brainhole"),
                json.dumps(extra_skills, ensure_ascii=False),
                str(data.get("meme_intensity") or "medium"),
                max(0, min(100, int(data.get("meme_cooldown_chapters", 15)))),
                max(800, min(8000, int(data.get("target_words_per_chapter", 2300)))),
                max(0, min(8000, int(data.get("min_words_per_chapter", 0)))),
                max(0, min(10000, int(data.get("max_words_per_chapter", 0)))),
                str(data.get("blurb") or "").strip(),
                json.dumps(data.get("tags") or [], ensure_ascii=False),
                str(data.get("premise") or "").strip(),
                str(data.get("story_bible") or "").strip(),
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
                       SUM(CASE WHEN status = 'ready' THEN 1 ELSE 0 END) AS ch_ready
                FROM chapters WHERE book_id = ?
                """,
                (b["id"],),
            ).fetchone()
            b["chapters_total"] = stats["ch_total"] or 0
            b["chapters_written"] = stats["ch_written"] or 0
            b["chapters_ready"] = stats["ch_ready"] or 0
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
                   SUM(CASE WHEN status = 'ready' THEN 1 ELSE 0 END) AS ch_ready
            FROM chapters WHERE book_id = ?
            """,
            (book_id,),
        ).fetchone()
        b["chapters_total"] = stats["ch_total"] or 0
        b["chapters_written"] = stats["ch_written"] or 0
        b["chapters_ready"] = stats["ch_ready"] or 0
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

    allowed = {
        "title", "alt_titles", "mode", "genre", "skill_preset_id", "extra_skill_ids", "meme_intensity",
        "meme_cooldown_chapters", "target_words_per_chapter", "min_words_per_chapter", "max_words_per_chapter",
        "blurb", "tags", "premise", "story_bible", "golden_three_eval", "cover_url", "cover_style", "status",
        "priority", "daily_target_chapters", "min_buffer_chapters", "paused",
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


# ---------- Characters CRUD ----------


def list_characters(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM characters WHERE book_id = ? ORDER BY CASE role WHEN '主角' THEN 0 WHEN '女主' THEN 1 WHEN '重要配角' THEN 2 WHEN '反派' THEN 3 ELSE 4 END, id ASC",
            (book_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_character(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    name = str(data.get("name") or "").strip()[:40]
    ts = now_iso()
    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM characters WHERE book_id = ? AND name = ?",
            (book_id, name),
        ).fetchone()
        if existing:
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
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    str(data.get("role") or ""), str(data.get("role") or ""),
                    str(data.get("personality") or ""), str(data.get("personality") or ""),
                    str(data.get("appearance") or ""), str(data.get("appearance") or ""),
                    str(data.get("realm_or_level") or ""), str(data.get("realm_or_level") or ""),
                    str(data.get("location") or ""), str(data.get("location") or ""),
                    str(data.get("relationships") or ""), str(data.get("relationships") or ""),
                    str(data.get("items_or_abilities") or ""), str(data.get("items_or_abilities") or ""),
                    str(data.get("status") or ""), str(data.get("status") or ""),
                    str(data.get("notes") or ""), str(data.get("notes") or ""),
                    ts,
                    existing["id"],
                ),
            )
            row = conn.execute("SELECT * FROM characters WHERE id = ?", (existing["id"],)).fetchone()
            return dict(row)

        cur = conn.execute(
            """
            INSERT INTO characters (
                book_id, name, role, personality, appearance, realm_or_level,
                location, relationships, items_or_abilities, status, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                name,
                str(data.get("role") or "配角"),
                str(data.get("personality") or ""),
                str(data.get("appearance") or ""),
                str(data.get("realm_or_level") or ""),
                str(data.get("location") or ""),
                str(data.get("relationships") or ""),
                str(data.get("items_or_abilities") or ""),
                str(data.get("status") or "活跃"),
                str(data.get("notes") or ""),
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_character(char_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {
        "name", "role", "personality", "appearance", "realm_or_level",
        "location", "relationships", "items_or_abilities", "status", "notes",
    }
    sets, vals = [], []
    for k, v in patch.items():
        if k in allowed and v is not None:
            sets.append(f"{k} = ?")
            vals.append(str(v).strip())
    if not sets:
        return None
    sets.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(char_id)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE characters SET {', '.join(sets)} WHERE id = ?", vals)
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        return dict(row) if row else None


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
                book_id, name, kind, leaders, territory, resources, relation, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                name,
                str(data.get("kind") or "宗门/组织").strip()[:40],
                str(data.get("leaders") or "").strip()[:160],
                str(data.get("territory") or "").strip()[:160],
                str(data.get("resources") or "").strip()[:200],
                str(data.get("relation") or "中立").strip()[:40],
                str(data.get("notes") or "").strip()[:400],
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM factions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_faction(faction_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {"name", "kind", "leaders", "territory", "resources", "relation", "notes"}
    sets, vals = [], []
    for k, v in patch.items():
        if k in allowed and v is not None:
            sets.append(f"{k} = ?")
            vals.append(str(v).strip())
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


def list_volumes(book_id: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM volumes WHERE book_id = ? ORDER BY volume_no ASC, id ASC",
            (book_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_volume(book_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    vol_no = max(1, int(data.get("volume_no", 1)))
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
                    ts,
                    existing["id"],
                ),
            )
            row = conn.execute("SELECT * FROM volumes WHERE id = ?", (existing["id"],)).fetchone()
            return dict(row)

        cur = conn.execute(
            """
            INSERT INTO volumes (
                book_id, volume_no, title, target_words, main_map, main_boss, goal, climax, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM volumes WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_volume(vol_id: int, patch: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {"volume_no", "title", "target_words", "main_map", "main_boss", "goal", "climax", "status"}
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


def delete_volume(vol_id: int, db_path: Optional[str] = None) -> bool:
    with get_conn(db_path) as conn:
        return conn.execute("DELETE FROM volumes WHERE id = ?", (vol_id,)).rowcount > 0


# ---------- Chapters CRUD & Publishing Queue ----------


def _chapter_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["scene_tags"] = _json_loads(d.get("scene_tags"), [])
    d["used_meme_terms"] = _json_loads(d.get("used_meme_terms"), [])
    d["state_diff"] = _json_loads(d.get("state_diff"), {})
    d["quality_report"] = _json_loads(d.get("quality_report"), {})
    d["deep_review"] = _json_loads(d.get("deep_review"), {})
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
            conn.execute(
                """
                UPDATE chapters
                SET volume_no = ?,
                    volume_title = ?,
                    title = ?,
                    scene_tags = ?,
                    outline = ?,
                    hook_plan = ?,
                    content = CASE WHEN ? != '' THEN ? ELSE content END,
                    word_count = CASE WHEN ? != '' THEN ? ELSE word_count END,
                    summary = CASE WHEN ? != '' THEN ? ELSE summary END,
                    status = CASE WHEN ? != '' THEN ? ELSE status END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    int(data.get("volume_no", existing["volume_no"])),
                    str(data.get("volume_title") or existing["volume_title"]),
                    str(data.get("title") or existing["title"]).strip()[:80],
                    json.dumps(data.get("scene_tags") or _json_loads(existing["scene_tags"], []), ensure_ascii=False),
                    str(data.get("outline") or existing["outline"]).strip(),
                    str(data.get("hook_plan") or existing["hook_plan"]).strip(),
                    content, content,
                    content, word_count,
                    str(data.get("summary") or ""), str(data.get("summary") or ""),
                    str(data.get("status") or ""), str(data.get("status") or ""),
                    ts,
                    existing["id"],
                ),
            )
            conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (ts, book_id))
            row = conn.execute("SELECT * FROM chapters WHERE id = ?", (existing["id"],)).fetchone()
            return _chapter_row(row)

        cur = conn.execute(
            """
            INSERT INTO chapters (
                book_id, volume_no, volume_title, chapter_no, title, scene_tags,
                outline, hook_plan, content, summary, word_count, used_meme_terms,
                state_diff, quality_report, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                int(data.get("volume_no", 1)),
                str(data.get("volume_title") or "第一卷"),
                ch_no,
                str(data.get("title") or f"第{ch_no}章").strip()[:80],
                json.dumps(data.get("scene_tags") or [], ensure_ascii=False),
                str(data.get("outline") or "").strip(),
                str(data.get("hook_plan") or "").strip(),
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
        "outline", "hook_plan", "content", "summary", "used_meme_terms",
        "state_diff", "quality_report", "deep_review", "status", "published_at", "published_url",
        "emotion_score", "emotion_note",
    }
    sets, vals = [], []
    for k, v in patch.items():
        if k not in allowed or v is None:
            continue
        if k in ("scene_tags", "used_meme_terms", "state_diff", "quality_report", "deep_review"):
            v = json.dumps(v, ensure_ascii=False)
        elif k == "emotion_score":
            v = max(-5, min(5, int(v)))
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
                       SUM(CASE WHEN status = 'ready' THEN 1 ELSE 0 END) AS ch_ready,
                       SUM(CASE WHEN status = 'published' THEN 1 ELSE 0 END) AS ch_published,
                       SUM(CASE WHEN (status = 'outline' OR content = '') THEN 1 ELSE 0 END) AS ch_outline
                FROM chapters WHERE book_id = ?
                """,
                (b["id"],),
            ).fetchone()
            nxt = conn.execute(
                "SELECT id, chapter_no, title FROM chapters WHERE book_id = ? AND (status = 'outline' OR content = '') ORDER BY chapter_no ASC LIMIT 1",
                (b["id"],),
            ).fetchone()
            ready_cnt = int(stats["ch_ready"] or 0)
            outline_cnt = int(stats["ch_outline"] or 0)
            total_words = int(stats["total_words"] or 0)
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
                    "outline_alert": outline_alert,
                    "outline_alert_msg": outline_alert_msg,
                    "total_words": total_words,
                    "days_of_buffer": round(ready_cnt / daily, 1),
                    "buffer_deficit": deficit,
                    "buffer_alert": alert,
                    "urgency_score": urgency,
                    "next_unwritten_chapter_id": nxt["id"] if nxt else None,
                    "next_unwritten_chapter_no": nxt["chapter_no"] if nxt else None,
                    "next_unwritten_title": nxt["title"] if nxt else "",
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
    """Publishing Agent queue: returns chapters ordered by chapter_no ASC with parent book metadata."""
    where = ["c.content != ''"]
    params: List[Any] = []
    if status:
        where.append("c.status = ?")
        params.append(status)
    if book_id:
        where.append("c.book_id = ?")
        params.append(book_id)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT c.*, b.title AS book_title, b.genre AS book_genre, b.mode AS book_mode, b.cover_url AS book_cover_url
            FROM chapters c
            JOIN books b ON b.id = c.book_id
            WHERE {' AND '.join(where)}
            ORDER BY c.book_id ASC, c.chapter_no ASC
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()
        out = []
        for r in rows:
            d = _chapter_row(r)
            out.append(d)
        return out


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
