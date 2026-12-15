"""SQLite schema, overrides, and query helpers for the Editorial Production Queue."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "editorial_queue.db"

STAGE_KEYS: tuple[str, ...] = (
    "1_draft",
    "2_edit",
    "3_illustrate",
    "4_layout",
    "5_cover",
    "6_ship",
    "7_publish_concordia",
)

VALID_STAGE_STATUSES: frozenset[str] = frozenset(
    {"pending", "in_progress", "waiting", "blocked", "done", "skipped"}
)

STAGE_TO_AGENT_ROLE: dict[str, str] = {
    "1_draft": "book-draft",
    "2_edit": "book-edit",
    "3_illustrate": "book-production",
    "4_layout": "book-production",
    "5_cover": "book-production",
    "6_ship": "book-production",
    "7_publish_concordia": "book-publish",
}

VALID_JOB_STATUSES: frozenset[str] = frozenset(
    {"queued", "claimed", "awaiting_review", "done", "failed"}
)

VALID_SCENE_AUDIT_STATUSES: frozenset[str] = frozenset(
    {"awaiting_review", "rejected_auto", "approved", "rejected_human"}
)

DEFAULT_OVERRIDES: tuple[tuple[str, str | None, str | None, str | None, int, str], ...] = (
    (
        "228",
        "Luto e Fé | A História do Bebê Matias",
        "_TERCEIROS/Matias",
        None,
        0,
        "Verified Concordia title mismatch vs Notion title",
    ),
    (
        "63",
        "Entender a oração do Pai-Nosso mudou a minha vida e pode mudar a sua também",
        "_TERCEIROS/Pai Nosso",
        None,
        0,
        "Verified Concordia title in vendas view",
    ),
    (
        "217",
        None,
        "_ILIOS/05. VIRTUDES DO PAI",
        "As_Virtudes_do_Pai",
        1,
        "Prevent false positive with A arte de Educar as crianças nas virtudes",
    ),
    (
        "167",
        None,
        None,
        None,
        1,
        "Prevent false positive with Santa Missa Ilustrada",
    ),
    (
        "80",
        None,
        None,
        None,
        1,
        "Prevent false positive with Catecismo Ilustrado - Gravuras",
    ),
    (
        "170",
        None,
        None,
        None,
        1,
        "Prevent false positive with #63 Pai-Nosso",
    ),
    (
        "169",
        None,
        "_COALA/01. ENCICLOPEDIA ILUSTRADA/19. EMOÇÕES",
        None,
        0,
        "Local folder path hint for Enciclopédia Ilustrada - Emoções",
    ),
    (
        "171",
        None,
        "_COALA/01. ENCICLOPEDIA ILUSTRADA/20. CORPOS CELESTES",
        None,
        0,
        "Local folder path hint for Enciclopédia Ilustrada - Corpos Celestes",
    ),
    (
        "2",
        None,
        "_COALA/01. ENCICLOPEDIA ILUSTRADA/15. MATERIAIS ESCOLARES",
        None,
        0,
        "Local folder path hint for Enciclopédia Ilustrada - Material Escolar",
    ),
    (
        "183",
        None,
        "_COALA/01. ENCICLOPEDIA ILUSTRADA/21. ESPETACULO CELESTE",
        None,
        0,
        "Local folder path hint for Enciclopédia Ilustrada - Espetáculo Celeste",
    ),
    (
        "184",
        None,
        "_COALA/01. ENCICLOPEDIA ILUSTRADA/22. CONHECENDO A GALÁXIA",
        None,
        0,
        "Local folder path hint for Enciclopédia Ilustrada - Conhecendo a Galáxia",
    ),
    (
        "185",
        None,
        "_COALA/01. ENCICLOPEDIA ILUSTRADA/23. EXPLORAÇÃO ESPACIAL",
        None,
        0,
        "Local folder path hint for Enciclopédia Ilustrada - Exploração Espacial",
    ),
    (
        "182",
        None,
        "_COALA/01. ENCICLOPEDIA ILUSTRADA/24. CONSTELAÇÕES",
        None,
        0,
        "Local folder path hint for Enciclopédia Ilustrada - Constelações",
    ),
    (
        "209",
        None,
        "_ELDORIA/02. ECCO",
        None,
        0,
        "Local folder path hint for Coisas que só mães fazem (Ecco)",
    ),
    (
        "216",
        None,
        "_ILIOS/07. O PODER SECRETO DAS EMOCOES",
        "o_poder_secreto_das_emocoes",
        0,
        "Local folder path hint for Murilo Frizanco - Poder das Emoções",
    ),
    (
        "208",
        None,
        "_ILIOS/04. MITOS PARA JOVENS LEITORES/01. HERCULES",
        None,
        0,
        "Local folder path hint for Mitologia - Hércules e a Hidra de Lerna",
    ),
    (
        "219",
        None,
        "_ILIOS/04. MITOS PARA JOVENS LEITORES/06. NARCISO",
        None,
        0,
        "Local folder path hint for Mitologia - Eco e o Reflexo de Narciso",
    ),
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    selo TEXT,
    collection TEXT,
    author TEXT,
    isbn TEXT,
    notion_page_id TEXT UNIQUE,
    notion_code TEXT,
    notion_status TEXT,
    notion_progress_pct REAL,
    notion_tasks_summary TEXT,
    notion_url TEXT,
    notion_last_edited TEXT,
    concordia_uuid TEXT,
    concordia_name TEXT,
    concordia_view TEXT,
    concordia_status TEXT,
    concordia_match_method TEXT,
    is_published_concordia INTEGER NOT NULL DEFAULT 0,
    local_editora_path TEXT,
    hub_input_dir TEXT,
    hub_output_dir TEXT,
    pipeline_status TEXT NOT NULL DEFAULT 'backlog',
    wave TEXT NOT NULL DEFAULT 'backlog',
    priority_score REAL NOT NULL DEFAULT 0.0,
    next_action TEXT,
    blocker_owner TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_books_notion_code ON books(notion_code);
CREATE INDEX IF NOT EXISTS idx_books_pipeline_wave ON books(pipeline_status, wave);
CREATE INDEX IF NOT EXISTS idx_books_concordia ON books(is_published_concordia);

CREATE TABLE IF NOT EXISTS book_stages (
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    stage_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    owner TEXT,
    source_task_name TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (book_id, stage_key)
);

CREATE TABLE IF NOT EXISTS book_artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    source_root TEXT NOT NULL,
    artifact_kind TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 1,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    mtime TEXT,
    UNIQUE (book_id, source_root, rel_path)
);

CREATE TABLE IF NOT EXISTS book_matches_override (
    notion_code TEXT PRIMARY KEY,
    concordia_name_hint TEXT,
    local_editora_subpath TEXT,
    hub_input_slug TEXT,
    force_exclude_concordia INTEGER NOT NULL DEFAULT 0,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    notion_count INTEGER NOT NULL DEFAULT 0,
    concordia_count INTEGER NOT NULL DEFAULT 0,
    editora_dirs_count INTEGER NOT NULL DEFAULT 0,
    published_reconciled INTEGER NOT NULL DEFAULT 0,
    active_queue_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT
);

CREATE VIEW IF NOT EXISTS v_active_queue AS
SELECT *
FROM books
WHERE is_published_concordia = 0
  AND pipeline_status IN ('ready_to_publish', 'in_progress')
ORDER BY priority_score DESC, COALESCE(notion_progress_pct, 0) DESC, title ASC;

CREATE VIEW IF NOT EXISTS v_reconcile_notion_done AS
SELECT *
FROM books
WHERE is_published_concordia = 1
  AND COALESCE(notion_status, '') NOT IN ('Finalizado', 'Publicado', 'Cancelado')
ORDER BY COALESCE(notion_progress_pct, 0) DESC, title ASC;

CREATE VIEW IF NOT EXISTS v_wave_summary AS
SELECT
    wave,
    pipeline_status,
    COUNT(*) AS total_books,
    ROUND(AVG(COALESCE(notion_progress_pct, 0)), 1) AS avg_progress_pct
FROM books
GROUP BY wave, pipeline_status
ORDER BY total_books DESC, wave ASC;

CREATE TABLE IF NOT EXISTS agent_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    stage_key TEXT NOT NULL,
    agent_role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    priority_score REAL NOT NULL DEFAULT 0.0,
    claimed_by TEXT,
    lease_expires_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    input_payload_json TEXT,
    output_artifact_path TEXT,
    summary TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(book_id, stage_key)
);

CREATE INDEX IF NOT EXISTS idx_agent_jobs_status_role_prio
    ON agent_jobs(status, agent_role, priority_score DESC, id ASC);
CREATE INDEX IF NOT EXISTS idx_agent_jobs_book_id
    ON agent_jobs(book_id);

CREATE VIEW IF NOT EXISTS v_agent_jobs_queue AS
SELECT
    j.*,
    b.title,
    b.notion_code,
    b.wave,
    b.local_editora_path,
    b.hub_input_dir
FROM agent_jobs j
JOIN books b ON b.id = j.book_id
WHERE j.status IN ('queued', 'claimed', 'awaiting_review')
ORDER BY j.priority_score DESC, j.id ASC;

CREATE TABLE IF NOT EXISTS scene_audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    book_slug TEXT NOT NULL,
    chapter TEXT NOT NULL,
    scene_id TEXT NOT NULL,
    manifest_path TEXT,
    image_path TEXT,
    text_ref TEXT,
    scene_text TEXT,
    text_zone TEXT,
    gutter_safe_pct REAL NOT NULL DEFAULT 10.0,
    sprites_json TEXT NOT NULL DEFAULT '[]',
    auditor_model TEXT,
    text_matches_scene REAL NOT NULL DEFAULT 0.0,
    character_consistency REAL NOT NULL DEFAULT 0.0,
    environment_prop_consistency REAL NOT NULL DEFAULT 0.0,
    visual_artifacts REAL NOT NULL DEFAULT 0.0,
    composite_score REAL NOT NULL DEFAULT 0.0,
    passed INTEGER NOT NULL DEFAULT 0,
    defects_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'awaiting_review',
    attempts INTEGER NOT NULL DEFAULT 1,
    human_feedback TEXT,
    promote_to_rule INTEGER NOT NULL DEFAULT 0,
    reviewed_by TEXT,
    reviewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(book_id, chapter, scene_id)
);

CREATE INDEX IF NOT EXISTS idx_scene_audits_book_status
    ON scene_audits(book_id, status);
CREATE INDEX IF NOT EXISTS idx_scene_audits_slug_status
    ON scene_audits(book_slug, status);

CREATE VIEW IF NOT EXISTS v_storyboard_queue AS
SELECT
    sa.id,
    sa.book_id,
    sa.book_slug,
    b.title AS book_title,
    b.notion_code,
    b.wave,
    b.hub_input_dir,
    b.hub_output_dir,
    sa.chapter,
    sa.scene_id,
    sa.manifest_path,
    sa.image_path,
    sa.text_ref,
    sa.scene_text,
    sa.text_zone,
    sa.gutter_safe_pct,
    sa.sprites_json,
    sa.auditor_model,
    sa.text_matches_scene,
    sa.character_consistency,
    sa.environment_prop_consistency,
    sa.visual_artifacts,
    sa.composite_score,
    sa.passed,
    sa.defects_json,
    sa.status,
    sa.attempts,
    sa.human_feedback,
    sa.promote_to_rule,
    sa.reviewed_by,
    sa.reviewed_at,
    sa.created_at,
    sa.updated_at
FROM scene_audits sa
JOIN books b ON b.id = sa.book_id
WHERE sa.status IN ('awaiting_review', 'rejected_auto', 'rejected_human', 'approved')
ORDER BY
    CASE sa.status
        WHEN 'awaiting_review' THEN 0
        WHEN 'rejected_auto' THEN 1
        WHEN 'rejected_human' THEN 2
        ELSE 3
    END,
    sa.book_slug ASC,
    sa.chapter ASC,
    sa.scene_id ASC;
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def resolve_queue_db_path(db_path: str | Path | None = None) -> Path:
    if db_path is not None:
        return Path(db_path).expanduser().resolve()
    env_path = os.environ.get("EDITORIAL_QUEUE_DB_PATH")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return DEFAULT_DB_PATH


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug or "livro"


@contextmanager
def connect_db(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    path = resolve_queue_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> Path:
    path = resolve_queue_db_path(db_path)
    with connect_db(path) as conn:
        conn.executescript(SCHEMA_SQL)
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(books)").fetchall()
        }
        if "concordia_status" not in cols:
            conn.execute("ALTER TABLE books ADD COLUMN concordia_status TEXT")
        conn.executemany(
            """
            INSERT OR IGNORE INTO book_matches_override (
                notion_code,
                concordia_name_hint,
                local_editora_subpath,
                hub_input_slug,
                force_exclude_concordia,
                reason
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            DEFAULT_OVERRIDES,
        )
    return path


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def list_books(
    *,
    status: str = "active",
    wave: str | None = None,
    owner: str | None = None,
    limit: int = 100,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []

    if status == "active":
        clauses.append("is_published_concordia = 0")
        clauses.append("pipeline_status IN ('ready_to_publish', 'in_progress')")
    elif status == "published":
        clauses.append("(is_published_concordia = 1 OR pipeline_status = 'published')")
    elif status == "reconcile":
        clauses.append("is_published_concordia = 1")
        clauses.append("COALESCE(notion_status, '') NOT IN ('Finalizado', 'Publicado', 'Cancelado')")
    elif status == "paused":
        clauses.append("pipeline_status = 'paused'")
    elif status == "backlog":
        clauses.append("pipeline_status = 'backlog'")
    elif status == "all":
        pass
    else:
        clauses.append("pipeline_status = ?")
        params.append(status)

    if wave:
        clauses.append("wave = ?")
        params.append(wave)

    if owner:
        clauses.append("LOWER(COALESCE(blocker_owner, '')) LIKE ?")
        params.append(f"%{owner.strip().lower()}%")

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT *
        FROM books
        {where_sql}
        ORDER BY priority_score DESC, COALESCE(notion_progress_pct, 0) DESC, title ASC
        LIMIT ?
    """
    params.append(max(1, int(limit)))

    with connect_db(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(r) for r in rows]


def _resolve_book_row(conn: sqlite3.Connection, query: str) -> sqlite3.Row | None:
    q = query.strip()
    if not q:
        return None
    q_code = q.lstrip("#")
    row = conn.execute(
        """
        SELECT *
        FROM books
        WHERE notion_code = ?
           OR slug = ?
           OR notion_page_id = ?
           OR concordia_uuid = ?
        LIMIT 1
        """,
        (q_code, q, q, q),
    ).fetchone()
    if row is not None:
        return row
    return conn.execute(
        """
        SELECT *
        FROM books
        WHERE LOWER(title) LIKE ? OR LOWER(slug) LIKE ?
        ORDER BY priority_score DESC, title ASC
        LIMIT 1
        """,
        (f"%{q.lower()}%", f"%{q.lower()}%"),
    ).fetchone()


def get_book_detail(query: str, db_path: str | Path | None = None) -> dict[str, Any] | None:
    init_db(db_path)
    with connect_db(db_path) as conn:
        row = _resolve_book_row(conn, query)
        if row is None:
            return None
        book = _row_to_dict(row)
        stages = conn.execute(
            """
            SELECT stage_key, status, owner, source_task_name, updated_at
            FROM book_stages
            WHERE book_id = ?
            ORDER BY stage_key ASC
            """,
            (book["id"],),
        ).fetchall()
        artifacts = conn.execute(
            """
            SELECT source_root, artifact_kind, rel_path, file_count, size_bytes, mtime
            FROM book_artifacts
            WHERE book_id = ?
            ORDER BY source_root ASC, artifact_kind ASC, rel_path ASC
            """,
            (book["id"],),
        ).fetchall()
    book["stages"] = [_row_to_dict(s) for s in stages]
    book["artifacts"] = [_row_to_dict(a) for a in artifacts]
    return book


def get_reconciliation(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect_db(db_path) as conn:
        rows = conn.execute("SELECT * FROM v_reconcile_notion_done").fetchall()
    return [_row_to_dict(r) for r in rows]


def get_wave_summary(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    init_db(db_path)
    with connect_db(db_path) as conn:
        rows = conn.execute("SELECT * FROM v_wave_summary").fetchall()
    return [_row_to_dict(r) for r in rows]


def get_latest_sync_run(db_path: str | Path | None = None) -> dict[str, Any] | None:
    init_db(db_path)
    with connect_db(db_path) as conn:
        row = conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
    return _row_to_dict(row) if row else None


def _upsert_book_stage(
    conn: sqlite3.Connection,
    book_id: int,
    stage_key: str,
    status: str,
    owner: str | None,
    now: str,
) -> None:
    """Upsert a book_stages row and promote the book when 7_publish_concordia is done."""
    existing = conn.execute(
        "SELECT owner, source_task_name FROM book_stages WHERE book_id = ? AND stage_key = ?",
        (book_id, stage_key),
    ).fetchone()
    final_owner = owner if owner is not None else (existing["owner"] if existing else None)
    source_task = existing["source_task_name"] if existing else None

    conn.execute(
        """
        INSERT INTO book_stages (book_id, stage_key, status, owner, source_task_name, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(book_id, stage_key) DO UPDATE SET
            status = excluded.status,
            owner = excluded.owner,
            updated_at = excluded.updated_at
        """,
        (book_id, stage_key, status, final_owner, source_task, now),
    )

    if stage_key == "7_publish_concordia" and status == "done":
        conn.execute(
            """
            UPDATE books
            SET is_published_concordia = 1,
                pipeline_status = 'published',
                wave = 'done_concordia',
                updated_at = ?
            WHERE id = ?
            """,
            (now, book_id),
        )
    else:
        conn.execute("UPDATE books SET updated_at = ? WHERE id = ?", (now, book_id))


def update_stage(
    query: str,
    stage_key: str,
    status: str,
    owner: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    if stage_key not in STAGE_KEYS:
        raise ValueError(f"stage_key inválido: {stage_key}. Use um de: {', '.join(STAGE_KEYS)}")
    if status not in VALID_STAGE_STATUSES:
        raise ValueError(
            f"status inválido: {status}. Use um de: {', '.join(sorted(VALID_STAGE_STATUSES))}"
        )

    init_db(db_path)
    now = utc_now_iso()
    with connect_db(db_path) as conn:
        row = _resolve_book_row(conn, query)
        if row is None:
            raise LookupError(f"Livro não encontrado: {query}")
        _upsert_book_stage(conn, row["id"], stage_key, status, owner, now)

    detail = get_book_detail(str(row["notion_code"] or row["slug"]), db_path=db_path)
    assert detail is not None
    return detail


def _build_job_input_payload(book: sqlite3.Row | dict[str, Any]) -> str:
    """Serialize standard book metadata into agent_jobs.input_payload_json."""
    return json.dumps(
        {
            "notion_code": book["notion_code"],
            "title": book["title"],
            "wave": book["wave"],
            "local_editora_path": book["local_editora_path"],
            "hub_input_dir": book["hub_input_dir"],
            "next_action": book["next_action"],
        },
        ensure_ascii=False,
    )


def _fetch_agent_job(conn: sqlite3.Connection, job_id: int) -> dict[str, Any] | None:
    """Fetch a single agent_job joined with book metadata."""
    row = conn.execute(
        """
        SELECT
            j.*,
            b.title,
            b.notion_code,
            b.wave,
            b.local_editora_path,
            b.hub_input_dir
        FROM agent_jobs j
        JOIN books b ON b.id = j.book_id
        WHERE j.id = ?
        """,
        (job_id,),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def _insert_queued_job(
    conn: sqlite3.Connection,
    book: sqlite3.Row | dict[str, Any],
    stage_key: str,
    now: str,
) -> dict[str, Any] | None:
    """Insert a queued agent_job if not already present; return joined dict if inserted."""
    agent_role = STAGE_TO_AGENT_ROLE[stage_key]
    payload_json = _build_job_input_payload(book)
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO agent_jobs (
            book_id, stage_key, agent_role, status, priority_score,
            input_payload_json, created_at, updated_at
        ) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?)
        """,
        (
            book["id"],
            stage_key,
            agent_role,
            float(book["priority_score"] or 0.0),
            payload_json,
            now,
            now,
        ),
    )
    if cur.rowcount <= 0 or cur.lastrowid is None:
        return None
    return _fetch_agent_job(conn, int(cur.lastrowid))


def enqueue_eligible_jobs(
    *,
    wave: str | None = None,
    limit: int = 50,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Enqueue the next eligible stage job for books in v_active_queue."""
    init_db(db_path)
    now = utc_now_iso()
    safe_limit = max(1, int(limit))
    enqueued_jobs: list[dict[str, Any]] = []

    with connect_db(db_path) as conn:
        if wave:
            books = conn.execute(
                "SELECT * FROM v_active_queue WHERE wave = ? LIMIT ?",
                (wave, safe_limit),
            ).fetchall()
        else:
            books = conn.execute(
                "SELECT * FROM v_active_queue LIMIT ?",
                (safe_limit,),
            ).fetchall()

        for book in books:
            stage_rows = conn.execute(
                "SELECT stage_key, status FROM book_stages WHERE book_id = ?",
                (book["id"],),
            ).fetchall()
            stage_status = {r["stage_key"]: r["status"] for r in stage_rows}
            next_stage = next(
                (s for s in STAGE_KEYS if stage_status.get(s) not in ("done", "skipped")),
                None,
            )
            if next_stage is None:
                continue
            supersede_older_queued_jobs(conn, int(book["id"]), next_stage, now=now)
            inserted = _insert_queued_job(conn, book, next_stage, now)
            if inserted is not None:
                enqueued_jobs.append(inserted)

        total_queued_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM agent_jobs WHERE status = 'queued'"
        ).fetchone()
        total_queued = int(total_queued_row["cnt"]) if total_queued_row else 0

    return {
        "enqueued": len(enqueued_jobs),
        "total_queued": total_queued,
        "jobs": enqueued_jobs,
    }


def supersede_older_queued_jobs(
    conn: sqlite3.Connection,
    book_id: int,
    current_stage_key: str,
    *,
    now: str | None = None,
) -> int:
    """Cancel queued jobs from earlier stages of the same book so a book never shows duplicate open jobs."""
    if current_stage_key not in STAGE_KEYS:
        return 0
    current_idx = STAGE_KEYS.index(current_stage_key)
    earlier_stages = STAGE_KEYS[:current_idx]
    if not earlier_stages:
        return 0
    placeholders = ",".join("?" for _ in earlier_stages)
    ts = now or utc_now_iso()
    cur = conn.execute(
        f"""
        UPDATE agent_jobs
        SET status = 'cancelled',
            summary = COALESCE(summary, '') || CASE WHEN COALESCE(summary, '') = '' THEN '' ELSE ' ' END || ?,
            updated_at = ?
        WHERE book_id = ?
          AND stage_key IN ({placeholders})
          AND status = 'queued'
        """,
        (f"[superseded by {current_stage_key}]", ts, book_id, *earlier_stages),
    )
    return int(cur.rowcount)


def list_agent_jobs(
    *,
    status: str | None = None,
    agent_role: str | None = None,
    wave: str | None = None,
    limit: int = 50,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List agent_jobs joined with books, defaulting to active queue statuses."""
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []

    if status is None:
        clauses.append("j.status IN ('queued', 'claimed', 'awaiting_review')")
    elif status == "all":
        pass
    else:
        clauses.append("j.status = ?")
        params.append(status)

    if agent_role:
        clauses.append("j.agent_role = ?")
        params.append(agent_role)

    if wave:
        clauses.append("b.wave = ?")
        params.append(wave)

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT
            j.*,
            b.title,
            b.notion_code,
            b.wave,
            b.local_editora_path,
            b.hub_input_dir
        FROM agent_jobs j
        JOIN books b ON b.id = j.book_id
        {where_sql}
        ORDER BY j.priority_score DESC, j.id ASC
        LIMIT ?
    """
    params.append(max(1, int(limit)))

    with connect_db(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(r) for r in rows]


def claim_next_job(
    *,
    worker_id: str,
    agent_role: str | None = None,
    wave: str | None = None,
    lease_minutes: int = 30,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Atomically reclaim expired leases and claim the highest-priority queued job."""
    if not worker_id or not worker_id.strip():
        raise ValueError("worker_id não pode ser vazio")

    path = init_db(db_path)
    conn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("BEGIN IMMEDIATE")

        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        now_iso = now_dt.isoformat()
        lease_expires_iso = (now_dt + timedelta(minutes=int(lease_minutes))).isoformat()

        conn.execute(
            """
            UPDATE agent_jobs
            SET status = 'queued',
                claimed_by = NULL,
                lease_expires_at = NULL,
                updated_at = ?
            WHERE status = 'claimed'
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at < ?
            """,
            (now_iso, now_iso),
        )

        clauses = ["j.status = 'queued'"]
        params: list[Any] = []
        if agent_role:
            clauses.append("j.agent_role = ?")
            params.append(agent_role)
        if wave:
            clauses.append("b.wave = ?")
            params.append(wave)

        where_sql = " AND ".join(clauses)
        candidate = conn.execute(
            f"""
            SELECT j.id
            FROM agent_jobs j
            JOIN books b ON b.id = j.book_id
            WHERE {where_sql}
            ORDER BY j.priority_score DESC, j.id ASC
            LIMIT 1
            """,
            params,
        ).fetchone()

        if candidate is None:
            conn.execute("COMMIT")
            return None

        job_id = int(candidate["id"])
        conn.execute(
            """
            UPDATE agent_jobs
            SET status = 'claimed',
                claimed_by = ?,
                lease_expires_at = ?,
                attempts = attempts + 1,
                updated_at = ?
            WHERE id = ?
            """,
            (worker_id, lease_expires_iso, now_iso, job_id),
        )
        claimed = _fetch_agent_job(conn, job_id)
        conn.execute("COMMIT")
        return claimed
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def complete_job(
    job_id: int,
    *,
    output_artifact_path: str | None = None,
    summary: str | None = None,
    require_review: bool = True,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Mark a job as awaiting_review or done and sync its book_stages row."""
    init_db(db_path)
    now = utc_now_iso()
    new_status = "awaiting_review" if require_review else "done"
    stage_status = "waiting" if require_review else "done"

    with connect_db(db_path) as conn:
        job = conn.execute("SELECT * FROM agent_jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            raise LookupError(f"Job não encontrado: {job_id}")

        conn.execute(
            """
            UPDATE agent_jobs
            SET status = ?,
                output_artifact_path = COALESCE(?, output_artifact_path),
                summary = COALESCE(?, summary),
                lease_expires_at = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (new_status, output_artifact_path, summary, now, job_id),
        )
        _upsert_book_stage(
            conn,
            int(job["book_id"]),
            str(job["stage_key"]),
            stage_status,
            job["claimed_by"],
            now,
        )
        updated = _fetch_agent_job(conn, job_id)
        assert updated is not None
        return updated


def _resolve_or_create_book_for_audit(
    conn: sqlite3.Connection,
    book_slug: str,
    now: str,
) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM books WHERE slug = ? OR hub_input_dir LIKE ?",
        (book_slug, f"%/{book_slug}"),
    ).fetchone()
    if row is not None:
        return row
    cur = conn.execute(
        """
        INSERT INTO books (
            slug, title, pipeline_status, wave, priority_score,
            hub_input_dir, created_at, updated_at
        ) VALUES (?, ?, 'in_progress', 'wave_1', 50.0, ?, ?, ?)
        """,
        (book_slug, book_slug, f"inputs/{book_slug}", now, now),
    )
    created = conn.execute("SELECT * FROM books WHERE id = ?", (cur.lastrowid,)).fetchone()
    assert created is not None
    return created


def _requeue_illustrate_job(
    conn: sqlite3.Connection,
    book: sqlite3.Row,
    *,
    payload: dict[str, Any],
    error_message: str,
    now: str,
    mark_failed: bool = False,
) -> None:
    book_id = int(book["id"])
    payload_json = json.dumps(payload, ensure_ascii=False)
    job_status = "failed" if mark_failed else "queued"
    existing_job = conn.execute(
        "SELECT id FROM agent_jobs WHERE book_id = ? AND stage_key = '3_illustrate'",
        (book_id,),
    ).fetchone()
    if existing_job is not None:
        conn.execute(
            """
            UPDATE agent_jobs
            SET status = ?,
                input_payload_json = ?,
                last_error = ?,
                claimed_by = NULL,
                lease_expires_at = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (job_status, payload_json, error_message, now, int(existing_job["id"])),
        )
    else:
        conn.execute(
            """
            INSERT INTO agent_jobs (
                book_id, stage_key, agent_role, status, priority_score,
                input_payload_json, last_error, created_at, updated_at
            ) VALUES (?, '3_illustrate', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                STAGE_TO_AGENT_ROLE["3_illustrate"],
                job_status,
                float(book["priority_score"] or 0.0),
                payload_json,
                error_message,
                now,
                now,
            ),
        )
    _upsert_book_stage(
        conn,
        book_id,
        "3_illustrate",
        "blocked" if mark_failed else "pending",
        None,
        now,
    )


def record_scene_audit(
    *,
    book_slug: str,
    chapter: str,
    scene_id: str,
    manifest_path: str | None = None,
    image_path: str | None = None,
    text_ref: str | None = None,
    scene_text: str | None = None,
    text_zone: str | None = None,
    gutter_safe_pct: float = 10.0,
    sprites: list[dict[str, Any]] | None = None,
    auditor_model: str | None = None,
    text_matches_scene: float = 0.0,
    character_consistency: float = 0.0,
    environment_prop_consistency: float = 0.0,
    visual_artifacts: float = 0.0,
    composite_score: float = 0.0,
    passed: bool = False,
    defects: list[Any] | None = None,
    max_attempts: int = 3,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Upsert a VLM scene audit; auto-reject and requeue 3_illustrate on failure."""
    init_db(db_path)
    now = utc_now_iso()
    sprites_json = json.dumps(sprites or [], ensure_ascii=False)
    defects_list = list(defects or [])
    defects_json = json.dumps(defects_list, ensure_ascii=False)
    new_status = "awaiting_review" if passed else "rejected_auto"

    with connect_db(db_path) as conn:
        book = _resolve_or_create_book_for_audit(conn, book_slug, now)
        book_id = int(book["id"])

        existing = conn.execute(
            """
            SELECT id, attempts FROM scene_audits
            WHERE book_id = ? AND chapter = ? AND scene_id = ?
            """,
            (book_id, chapter, scene_id),
        ).fetchone()

        if existing is not None:
            attempts = int(existing["attempts"]) + (0 if passed else 1)
            conn.execute(
                """
                UPDATE scene_audits
                SET manifest_path = COALESCE(?, manifest_path),
                    image_path = COALESCE(?, image_path),
                    text_ref = COALESCE(?, text_ref),
                    scene_text = COALESCE(?, scene_text),
                    text_zone = COALESCE(?, text_zone),
                    gutter_safe_pct = ?,
                    sprites_json = ?,
                    auditor_model = COALESCE(?, auditor_model),
                    text_matches_scene = ?,
                    character_consistency = ?,
                    environment_prop_consistency = ?,
                    visual_artifacts = ?,
                    composite_score = ?,
                    passed = ?,
                    defects_json = ?,
                    status = ?,
                    attempts = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    manifest_path,
                    image_path,
                    text_ref,
                    scene_text,
                    text_zone,
                    float(gutter_safe_pct),
                    sprites_json,
                    auditor_model,
                    float(text_matches_scene),
                    float(character_consistency),
                    float(environment_prop_consistency),
                    float(visual_artifacts),
                    float(composite_score),
                    1 if passed else 0,
                    defects_json,
                    new_status,
                    attempts,
                    now,
                    int(existing["id"]),
                ),
            )
            audit_id = int(existing["id"])
        else:
            attempts = 1
            cur = conn.execute(
                """
                INSERT INTO scene_audits (
                    book_id, book_slug, chapter, scene_id, manifest_path, image_path,
                    text_ref, scene_text, text_zone, gutter_safe_pct, sprites_json,
                    auditor_model, text_matches_scene, character_consistency,
                    environment_prop_consistency, visual_artifacts, composite_score,
                    passed, defects_json, status, attempts, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    book_id,
                    book_slug,
                    chapter,
                    scene_id,
                    manifest_path,
                    image_path,
                    text_ref,
                    scene_text,
                    text_zone,
                    float(gutter_safe_pct),
                    sprites_json,
                    auditor_model,
                    float(text_matches_scene),
                    float(character_consistency),
                    float(environment_prop_consistency),
                    float(visual_artifacts),
                    float(composite_score),
                    1 if passed else 0,
                    defects_json,
                    new_status,
                    attempts,
                    now,
                    now,
                ),
            )
            assert cur.lastrowid is not None
            audit_id = int(cur.lastrowid)

        if not passed:
            mark_failed = attempts >= max_attempts
            _requeue_illustrate_job(
                conn,
                book,
                payload={
                    "scene_id": scene_id,
                    "chapter": chapter,
                    "composite_score": float(composite_score),
                    "defects": defects_list,
                    "attempts": attempts,
                },
                error_message=(
                    f"Visual Continuity Gate rejected {scene_id} "
                    f"(attempt {attempts}/{max_attempts}): {defects_json}"
                ),
                now=now,
                mark_failed=mark_failed,
            )

        row = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (audit_id,),
        ).fetchone()
        assert row is not None
        return _row_to_dict(row)


def list_storyboard_scenes(
    *,
    book_slug: str | None = None,
    status: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List storyboard cards from v_storyboard_queue."""
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if book_slug:
        clauses.append("book_slug = ?")
        params.append(book_slug)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM v_storyboard_queue {where_sql}",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def approve_scene_review(
    scene_audit_id: int,
    *,
    reviewed_by: str | None = None,
    feedback: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Approve a storyboard scene and unlock 4_layout when all scenes for the book are approved."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        audit = conn.execute(
            "SELECT * FROM scene_audits WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        if audit is None:
            raise LookupError(f"Scene audit não encontrado: {scene_audit_id}")

        book_id = int(audit["book_id"])
        conn.execute(
            """
            UPDATE scene_audits
            SET status = 'approved',
                human_feedback = COALESCE(?, human_feedback),
                reviewed_by = COALESCE(?, reviewed_by),
                reviewed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (feedback, reviewed_by, now, now, scene_audit_id),
        )

        pending_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM scene_audits WHERE book_id = ? AND status != 'approved'",
            (book_id,),
        ).fetchone()
        all_approved = int(pending_row["cnt"]) == 0 if pending_row else False

        layout_enqueued = False
        if all_approved:
            _upsert_book_stage(conn, book_id, "3_illustrate", "done", reviewed_by, now)
            conn.execute(
                """
                UPDATE agent_jobs
                SET status = 'done', lease_expires_at = NULL, updated_at = ?
                WHERE book_id = ? AND stage_key = '3_illustrate'
                """,
                (now, book_id),
            )
            stage_4 = conn.execute(
                "SELECT status FROM book_stages WHERE book_id = ? AND stage_key = '4_layout'",
                (book_id,),
            ).fetchone()
            if stage_4 is None or stage_4["status"] not in ("done", "skipped"):
                book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
                if book is not None:
                    inserted = _insert_queued_job(conn, book, "4_layout", now)
                    layout_enqueued = inserted is not None

        updated = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        assert updated is not None
        result = _row_to_dict(updated)
        result["all_scenes_approved"] = all_approved
        result["layout_enqueued"] = layout_enqueued
        return result


def reject_scene_review(
    scene_audit_id: int,
    *,
    feedback: str,
    promote_to_rule: bool = False,
    reviewed_by: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Reject a storyboard scene with human feedback and requeue 3_illustrate."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        audit = conn.execute(
            "SELECT * FROM scene_audits WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        if audit is None:
            raise LookupError(f"Scene audit não encontrado: {scene_audit_id}")

        book_id = int(audit["book_id"])
        book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        assert book is not None

        conn.execute(
            """
            UPDATE scene_audits
            SET status = 'rejected_human',
                human_feedback = ?,
                promote_to_rule = ?,
                reviewed_by = COALESCE(?, reviewed_by),
                reviewed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (feedback, 1 if promote_to_rule else 0, reviewed_by, now, now, scene_audit_id),
        )

        _requeue_illustrate_job(
            conn,
            book,
            payload={
                "scene_id": audit["scene_id"],
                "chapter": audit["chapter"],
                "human_feedback": feedback,
                "promote_to_rule": bool(promote_to_rule),
            },
            error_message=f"Human storyboard rejection ({audit['scene_id']}): {feedback}",
            now=now,
            mark_failed=False,
        )

        updated = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        assert updated is not None
        return _row_to_dict(updated)


def approve_job(
    job_id: int,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Approve an awaiting_review/claimed job, mark stage done, and enqueue next stage."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        job = conn.execute("SELECT * FROM agent_jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            raise LookupError(f"Job não encontrado: {job_id}")

        book_id = int(job["book_id"])
        stage_key = str(job["stage_key"])

        conn.execute(
            """
            UPDATE agent_jobs
            SET status = 'done',
                lease_expires_at = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (now, job_id),
        )
        _upsert_book_stage(conn, book_id, stage_key, "done", job["claimed_by"], now)

        if stage_key in STAGE_KEYS:
            idx = STAGE_KEYS.index(stage_key)
            remaining_stages = STAGE_KEYS[idx + 1 :]
            if remaining_stages:
                stage_rows = conn.execute(
                    "SELECT stage_key, status FROM book_stages WHERE book_id = ?",
                    (book_id,),
                ).fetchall()
                stage_status = {r["stage_key"]: r["status"] for r in stage_rows}
                next_stage = next(
                    (s for s in remaining_stages if stage_status.get(s) not in ("done", "skipped")),
                    None,
                )
                if next_stage is not None:
                    book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
                    if book is not None:
                        _insert_queued_job(conn, book, next_stage, now)

        updated = _fetch_agent_job(conn, job_id)
        assert updated is not None
        return updated


def _resolve_or_create_book_for_audit(
    conn: sqlite3.Connection,
    book_slug: str,
    now: str,
) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM books WHERE slug = ? OR hub_input_dir LIKE ?",
        (book_slug, f"%/{book_slug}"),
    ).fetchone()
    if row is not None:
        return row
    cur = conn.execute(
        """
        INSERT INTO books (
            slug, title, pipeline_status, wave, priority_score,
            hub_input_dir, created_at, updated_at
        ) VALUES (?, ?, 'in_progress', 'wave_1', 50.0, ?, ?, ?)
        """,
        (book_slug, book_slug, f"inputs/{book_slug}", now, now),
    )
    created = conn.execute("SELECT * FROM books WHERE id = ?", (cur.lastrowid,)).fetchone()
    assert created is not None
    return created


def _requeue_illustrate_job(
    conn: sqlite3.Connection,
    book: sqlite3.Row,
    *,
    payload: dict[str, Any],
    error_message: str,
    now: str,
    mark_failed: bool = False,
) -> None:
    book_id = int(book["id"])
    payload_json = json.dumps(payload, ensure_ascii=False)
    job_status = "failed" if mark_failed else "queued"
    existing_job = conn.execute(
        "SELECT id FROM agent_jobs WHERE book_id = ? AND stage_key = '3_illustrate'",
        (book_id,),
    ).fetchone()
    if existing_job is not None:
        conn.execute(
            """
            UPDATE agent_jobs
            SET status = ?,
                input_payload_json = ?,
                last_error = ?,
                claimed_by = NULL,
                lease_expires_at = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (job_status, payload_json, error_message, now, int(existing_job["id"])),
        )
    else:
        conn.execute(
            """
            INSERT INTO agent_jobs (
                book_id, stage_key, agent_role, status, priority_score,
                input_payload_json, last_error, created_at, updated_at
            ) VALUES (?, '3_illustrate', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                STAGE_TO_AGENT_ROLE["3_illustrate"],
                job_status,
                float(book["priority_score"] or 0.0),
                payload_json,
                error_message,
                now,
                now,
            ),
        )
    _upsert_book_stage(
        conn,
        book_id,
        "3_illustrate",
        "blocked" if mark_failed else "pending",
        None,
        now,
    )


def record_scene_audit(
    *,
    book_slug: str,
    chapter: str,
    scene_id: str,
    manifest_path: str | None = None,
    image_path: str | None = None,
    text_ref: str | None = None,
    scene_text: str | None = None,
    text_zone: str | None = None,
    gutter_safe_pct: float = 10.0,
    sprites: list[dict[str, Any]] | None = None,
    auditor_model: str | None = None,
    text_matches_scene: float = 0.0,
    character_consistency: float = 0.0,
    environment_prop_consistency: float = 0.0,
    visual_artifacts: float = 0.0,
    composite_score: float = 0.0,
    passed: bool = False,
    defects: list[Any] | None = None,
    max_attempts: int = 3,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Upsert a VLM scene audit; auto-reject and requeue 3_illustrate on failure."""
    init_db(db_path)
    now = utc_now_iso()
    sprites_json = json.dumps(sprites or [], ensure_ascii=False)
    defects_list = list(defects or [])
    defects_json = json.dumps(defects_list, ensure_ascii=False)
    new_status = "awaiting_review" if passed else "rejected_auto"

    with connect_db(db_path) as conn:
        book = _resolve_or_create_book_for_audit(conn, book_slug, now)
        book_id = int(book["id"])

        existing = conn.execute(
            """
            SELECT id, attempts FROM scene_audits
            WHERE book_id = ? AND chapter = ? AND scene_id = ?
            """,
            (book_id, chapter, scene_id),
        ).fetchone()

        if existing is not None:
            attempts = int(existing["attempts"]) + (0 if passed else 1)
            conn.execute(
                """
                UPDATE scene_audits
                SET manifest_path = COALESCE(?, manifest_path),
                    image_path = COALESCE(?, image_path),
                    text_ref = COALESCE(?, text_ref),
                    scene_text = COALESCE(?, scene_text),
                    text_zone = COALESCE(?, text_zone),
                    gutter_safe_pct = ?,
                    sprites_json = ?,
                    auditor_model = COALESCE(?, auditor_model),
                    text_matches_scene = ?,
                    character_consistency = ?,
                    environment_prop_consistency = ?,
                    visual_artifacts = ?,
                    composite_score = ?,
                    passed = ?,
                    defects_json = ?,
                    status = ?,
                    attempts = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    manifest_path,
                    image_path,
                    text_ref,
                    scene_text,
                    text_zone,
                    float(gutter_safe_pct),
                    sprites_json,
                    auditor_model,
                    float(text_matches_scene),
                    float(character_consistency),
                    float(environment_prop_consistency),
                    float(visual_artifacts),
                    float(composite_score),
                    1 if passed else 0,
                    defects_json,
                    new_status,
                    attempts,
                    now,
                    int(existing["id"]),
                ),
            )
            audit_id = int(existing["id"])
        else:
            attempts = 1
            cur = conn.execute(
                """
                INSERT INTO scene_audits (
                    book_id, book_slug, chapter, scene_id, manifest_path, image_path,
                    text_ref, scene_text, text_zone, gutter_safe_pct, sprites_json,
                    auditor_model, text_matches_scene, character_consistency,
                    environment_prop_consistency, visual_artifacts, composite_score,
                    passed, defects_json, status, attempts, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    book_id,
                    book_slug,
                    chapter,
                    scene_id,
                    manifest_path,
                    image_path,
                    text_ref,
                    scene_text,
                    text_zone,
                    float(gutter_safe_pct),
                    sprites_json,
                    auditor_model,
                    float(text_matches_scene),
                    float(character_consistency),
                    float(environment_prop_consistency),
                    float(visual_artifacts),
                    float(composite_score),
                    1 if passed else 0,
                    defects_json,
                    new_status,
                    attempts,
                    now,
                    now,
                ),
            )
            assert cur.lastrowid is not None
            audit_id = int(cur.lastrowid)

        if not passed:
            mark_failed = attempts >= max_attempts
            _requeue_illustrate_job(
                conn,
                book,
                payload={
                    "scene_id": scene_id,
                    "chapter": chapter,
                    "composite_score": float(composite_score),
                    "defects": defects_list,
                    "attempts": attempts,
                },
                error_message=(
                    f"Visual Continuity Gate rejected {scene_id} "
                    f"(attempt {attempts}/{max_attempts}): {defects_json}"
                ),
                now=now,
                mark_failed=mark_failed,
            )

        row = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (audit_id,),
        ).fetchone()
        assert row is not None
        return _row_to_dict(row)


def list_storyboard_scenes(
    *,
    book_slug: str | None = None,
    status: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List storyboard cards from v_storyboard_queue."""
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if book_slug:
        clauses.append("book_slug = ?")
        params.append(book_slug)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM v_storyboard_queue {where_sql}",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def approve_scene_review(
    scene_audit_id: int,
    *,
    reviewed_by: str | None = None,
    feedback: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Approve a storyboard scene and unlock 4_layout when all scenes for the book are approved."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        audit = conn.execute(
            "SELECT * FROM scene_audits WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        if audit is None:
            raise LookupError(f"Scene audit não encontrado: {scene_audit_id}")

        book_id = int(audit["book_id"])
        conn.execute(
            """
            UPDATE scene_audits
            SET status = 'approved',
                human_feedback = COALESCE(?, human_feedback),
                reviewed_by = COALESCE(?, reviewed_by),
                reviewed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (feedback, reviewed_by, now, now, scene_audit_id),
        )

        pending_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM scene_audits WHERE book_id = ? AND status != 'approved'",
            (book_id,),
        ).fetchone()
        all_approved = int(pending_row["cnt"]) == 0 if pending_row else False

        layout_enqueued = False
        if all_approved:
            _upsert_book_stage(conn, book_id, "3_illustrate", "done", reviewed_by, now)
            conn.execute(
                """
                UPDATE agent_jobs
                SET status = 'done', lease_expires_at = NULL, updated_at = ?
                WHERE book_id = ? AND stage_key = '3_illustrate'
                """,
                (now, book_id),
            )
            stage_4 = conn.execute(
                "SELECT status FROM book_stages WHERE book_id = ? AND stage_key = '4_layout'",
                (book_id,),
            ).fetchone()
            if stage_4 is None or stage_4["status"] not in ("done", "skipped"):
                book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
                if book is not None:
                    inserted = _insert_queued_job(conn, book, "4_layout", now)
                    layout_enqueued = inserted is not None

        updated = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        assert updated is not None
        result = _row_to_dict(updated)
        result["all_scenes_approved"] = all_approved
        result["layout_enqueued"] = layout_enqueued
        return result


def reject_scene_review(
    scene_audit_id: int,
    *,
    feedback: str,
    promote_to_rule: bool = False,
    reviewed_by: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Reject a storyboard scene with human feedback and requeue 3_illustrate."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        audit = conn.execute(
            "SELECT * FROM scene_audits WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        if audit is None:
            raise LookupError(f"Scene audit não encontrado: {scene_audit_id}")

        book_id = int(audit["book_id"])
        book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        assert book is not None

        conn.execute(
            """
            UPDATE scene_audits
            SET status = 'rejected_human',
                human_feedback = ?,
                promote_to_rule = ?,
                reviewed_by = COALESCE(?, reviewed_by),
                reviewed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (feedback, 1 if promote_to_rule else 0, reviewed_by, now, now, scene_audit_id),
        )

        _requeue_illustrate_job(
            conn,
            book,
            payload={
                "scene_id": audit["scene_id"],
                "chapter": audit["chapter"],
                "human_feedback": feedback,
                "promote_to_rule": bool(promote_to_rule),
            },
            error_message=f"Human storyboard rejection ({audit['scene_id']}): {feedback}",
            now=now,
            mark_failed=False,
        )

        updated = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        assert updated is not None
        return _row_to_dict(updated)


def fail_job(
    job_id: int,
    *,
    error_message: str,
    retry: bool = True,
    max_attempts: int = 3,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Record a job failure, requeuing if retry is enabled and attempts < max_attempts."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        job = conn.execute("SELECT * FROM agent_jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            raise LookupError(f"Job não encontrado: {job_id}")

        attempts = int(job["attempts"])
        new_status = "queued" if (retry and attempts < max_attempts) else "failed"

        conn.execute(
            """
            UPDATE agent_jobs
            SET status = ?,
                last_error = ?,
                claimed_by = NULL,
                lease_expires_at = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (new_status, error_message, now, job_id),
        )
        updated = _fetch_agent_job(conn, job_id)
        assert updated is not None
        return updated


def _resolve_or_create_book_for_audit(
    conn: sqlite3.Connection,
    book_slug: str,
    now: str,
) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM books WHERE slug = ? OR hub_input_dir LIKE ?",
        (book_slug, f"%/{book_slug}"),
    ).fetchone()
    if row is not None:
        return row
    cur = conn.execute(
        """
        INSERT INTO books (
            slug, title, pipeline_status, wave, priority_score,
            hub_input_dir, created_at, updated_at
        ) VALUES (?, ?, 'in_progress', 'wave_1', 50.0, ?, ?, ?)
        """,
        (book_slug, book_slug, f"inputs/{book_slug}", now, now),
    )
    created = conn.execute("SELECT * FROM books WHERE id = ?", (cur.lastrowid,)).fetchone()
    assert created is not None
    return created


def _requeue_illustrate_job(
    conn: sqlite3.Connection,
    book: sqlite3.Row,
    *,
    payload: dict[str, Any],
    error_message: str,
    now: str,
    mark_failed: bool = False,
) -> None:
    book_id = int(book["id"])
    payload_json = json.dumps(payload, ensure_ascii=False)
    job_status = "failed" if mark_failed else "queued"
    existing_job = conn.execute(
        "SELECT id FROM agent_jobs WHERE book_id = ? AND stage_key = '3_illustrate'",
        (book_id,),
    ).fetchone()
    if existing_job is not None:
        conn.execute(
            """
            UPDATE agent_jobs
            SET status = ?,
                input_payload_json = ?,
                last_error = ?,
                claimed_by = NULL,
                lease_expires_at = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (job_status, payload_json, error_message, now, int(existing_job["id"])),
        )
    else:
        conn.execute(
            """
            INSERT INTO agent_jobs (
                book_id, stage_key, agent_role, status, priority_score,
                input_payload_json, last_error, created_at, updated_at
            ) VALUES (?, '3_illustrate', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                STAGE_TO_AGENT_ROLE["3_illustrate"],
                job_status,
                float(book["priority_score"] or 0.0),
                payload_json,
                error_message,
                now,
                now,
            ),
        )
    _upsert_book_stage(
        conn,
        book_id,
        "3_illustrate",
        "blocked" if mark_failed else "pending",
        None,
        now,
    )


def record_scene_audit(
    *,
    book_slug: str,
    chapter: str,
    scene_id: str,
    manifest_path: str | None = None,
    image_path: str | None = None,
    text_ref: str | None = None,
    scene_text: str | None = None,
    text_zone: str | None = None,
    gutter_safe_pct: float = 10.0,
    sprites: list[dict[str, Any]] | None = None,
    auditor_model: str | None = None,
    text_matches_scene: float = 0.0,
    character_consistency: float = 0.0,
    environment_prop_consistency: float = 0.0,
    visual_artifacts: float = 0.0,
    composite_score: float = 0.0,
    passed: bool = False,
    defects: list[Any] | None = None,
    max_attempts: int = 3,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Upsert a VLM scene audit; auto-reject and requeue 3_illustrate on failure."""
    init_db(db_path)
    now = utc_now_iso()
    sprites_json = json.dumps(sprites or [], ensure_ascii=False)
    defects_list = list(defects or [])
    defects_json = json.dumps(defects_list, ensure_ascii=False)
    new_status = "awaiting_review" if passed else "rejected_auto"

    with connect_db(db_path) as conn:
        book = _resolve_or_create_book_for_audit(conn, book_slug, now)
        book_id = int(book["id"])

        existing = conn.execute(
            """
            SELECT id, attempts FROM scene_audits
            WHERE book_id = ? AND chapter = ? AND scene_id = ?
            """,
            (book_id, chapter, scene_id),
        ).fetchone()

        if existing is not None:
            attempts = int(existing["attempts"]) + (0 if passed else 1)
            conn.execute(
                """
                UPDATE scene_audits
                SET manifest_path = COALESCE(?, manifest_path),
                    image_path = COALESCE(?, image_path),
                    text_ref = COALESCE(?, text_ref),
                    scene_text = COALESCE(?, scene_text),
                    text_zone = COALESCE(?, text_zone),
                    gutter_safe_pct = ?,
                    sprites_json = ?,
                    auditor_model = COALESCE(?, auditor_model),
                    text_matches_scene = ?,
                    character_consistency = ?,
                    environment_prop_consistency = ?,
                    visual_artifacts = ?,
                    composite_score = ?,
                    passed = ?,
                    defects_json = ?,
                    status = ?,
                    attempts = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    manifest_path,
                    image_path,
                    text_ref,
                    scene_text,
                    text_zone,
                    float(gutter_safe_pct),
                    sprites_json,
                    auditor_model,
                    float(text_matches_scene),
                    float(character_consistency),
                    float(environment_prop_consistency),
                    float(visual_artifacts),
                    float(composite_score),
                    1 if passed else 0,
                    defects_json,
                    new_status,
                    attempts,
                    now,
                    int(existing["id"]),
                ),
            )
            audit_id = int(existing["id"])
        else:
            attempts = 1
            cur = conn.execute(
                """
                INSERT INTO scene_audits (
                    book_id, book_slug, chapter, scene_id, manifest_path, image_path,
                    text_ref, scene_text, text_zone, gutter_safe_pct, sprites_json,
                    auditor_model, text_matches_scene, character_consistency,
                    environment_prop_consistency, visual_artifacts, composite_score,
                    passed, defects_json, status, attempts, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    book_id,
                    book_slug,
                    chapter,
                    scene_id,
                    manifest_path,
                    image_path,
                    text_ref,
                    scene_text,
                    text_zone,
                    float(gutter_safe_pct),
                    sprites_json,
                    auditor_model,
                    float(text_matches_scene),
                    float(character_consistency),
                    float(environment_prop_consistency),
                    float(visual_artifacts),
                    float(composite_score),
                    1 if passed else 0,
                    defects_json,
                    new_status,
                    attempts,
                    now,
                    now,
                ),
            )
            assert cur.lastrowid is not None
            audit_id = int(cur.lastrowid)

        if not passed:
            mark_failed = attempts >= max_attempts
            _requeue_illustrate_job(
                conn,
                book,
                payload={
                    "scene_id": scene_id,
                    "chapter": chapter,
                    "composite_score": float(composite_score),
                    "defects": defects_list,
                    "attempts": attempts,
                },
                error_message=(
                    f"Visual Continuity Gate rejected {scene_id} "
                    f"(attempt {attempts}/{max_attempts}): {defects_json}"
                ),
                now=now,
                mark_failed=mark_failed,
            )

        row = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (audit_id,),
        ).fetchone()
        assert row is not None
        return _row_to_dict(row)


def list_storyboard_scenes(
    *,
    book_slug: str | None = None,
    status: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List storyboard cards from v_storyboard_queue."""
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if book_slug:
        clauses.append("book_slug = ?")
        params.append(book_slug)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM v_storyboard_queue {where_sql}",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def approve_scene_review(
    scene_audit_id: int,
    *,
    reviewed_by: str | None = None,
    feedback: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Approve a storyboard scene and unlock 4_layout when all scenes for the book are approved."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        audit = conn.execute(
            "SELECT * FROM scene_audits WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        if audit is None:
            raise LookupError(f"Scene audit não encontrado: {scene_audit_id}")

        book_id = int(audit["book_id"])
        conn.execute(
            """
            UPDATE scene_audits
            SET status = 'approved',
                human_feedback = COALESCE(?, human_feedback),
                reviewed_by = COALESCE(?, reviewed_by),
                reviewed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (feedback, reviewed_by, now, now, scene_audit_id),
        )

        pending_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM scene_audits WHERE book_id = ? AND status != 'approved'",
            (book_id,),
        ).fetchone()
        all_approved = int(pending_row["cnt"]) == 0 if pending_row else False

        layout_enqueued = False
        if all_approved:
            _upsert_book_stage(conn, book_id, "3_illustrate", "done", reviewed_by, now)
            conn.execute(
                """
                UPDATE agent_jobs
                SET status = 'done', lease_expires_at = NULL, updated_at = ?
                WHERE book_id = ? AND stage_key = '3_illustrate'
                """,
                (now, book_id),
            )
            stage_4 = conn.execute(
                "SELECT status FROM book_stages WHERE book_id = ? AND stage_key = '4_layout'",
                (book_id,),
            ).fetchone()
            if stage_4 is None or stage_4["status"] not in ("done", "skipped"):
                book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
                if book is not None:
                    inserted = _insert_queued_job(conn, book, "4_layout", now)
                    layout_enqueued = inserted is not None

        updated = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        assert updated is not None
        result = _row_to_dict(updated)
        result["all_scenes_approved"] = all_approved
        result["layout_enqueued"] = layout_enqueued
        return result


def reject_scene_review(
    scene_audit_id: int,
    *,
    feedback: str,
    promote_to_rule: bool = False,
    reviewed_by: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Reject a storyboard scene with human feedback and requeue 3_illustrate."""
    init_db(db_path)
    now = utc_now_iso()

    with connect_db(db_path) as conn:
        audit = conn.execute(
            "SELECT * FROM scene_audits WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        if audit is None:
            raise LookupError(f"Scene audit não encontrado: {scene_audit_id}")

        book_id = int(audit["book_id"])
        book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        assert book is not None

        conn.execute(
            """
            UPDATE scene_audits
            SET status = 'rejected_human',
                human_feedback = ?,
                promote_to_rule = ?,
                reviewed_by = COALESCE(?, reviewed_by),
                reviewed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (feedback, 1 if promote_to_rule else 0, reviewed_by, now, now, scene_audit_id),
        )

        _requeue_illustrate_job(
            conn,
            book,
            payload={
                "scene_id": audit["scene_id"],
                "chapter": audit["chapter"],
                "human_feedback": feedback,
                "promote_to_rule": bool(promote_to_rule),
            },
            error_message=f"Human storyboard rejection ({audit['scene_id']}): {feedback}",
            now=now,
            mark_failed=False,
        )

        updated = conn.execute(
            "SELECT * FROM v_storyboard_queue WHERE id = ?",
            (scene_audit_id,),
        ).fetchone()
        assert updated is not None
        return _row_to_dict(updated)
