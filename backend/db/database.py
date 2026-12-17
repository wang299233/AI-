"""SQLite 数据库连接与表初始化"""

from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path

import sqlite3

DB_DIR = Path(__file__).resolve().parents[1] / "data"
DB_PATH = DB_DIR / "sessions.db"

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS project_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    entry_mode TEXT,
    current_stage TEXT,
    status TEXT,
    session_data TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_CREATE_GENERATION_JOBS_SQL = """
CREATE TABLE IF NOT EXISTS generation_jobs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    artifact TEXT NOT NULL,
    status TEXT NOT NULL,
    phase TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    draft_content TEXT DEFAULT '',
    previous_draft TEXT DEFAULT '',
    review_json TEXT,
    result_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_CREATE_GENERATION_JOBS_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_generation_jobs_session ON generation_jobs(session_id)
"""

_CREATE_DOCUMENTS_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    current_version_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(session_id, doc_type)
)
"""

_CREATE_DOCUMENT_VERSIONS_SQL = """
CREATE TABLE IF NOT EXISTS document_versions (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    source_kind TEXT NOT NULL,
    source_job_id TEXT,
    parent_version_id TEXT,
    metadata_json TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(document_id, version_no)
)
"""

_CREATE_DOCUMENTS_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_documents_session ON documents(session_id)
"""

_CREATE_DOCUMENT_VERSIONS_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_document_versions_document ON document_versions(document_id)
"""


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    with transaction() as conn:
        conn.execute(_CREATE_TABLE_SQL)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS requirement_revisions (
                session_id TEXT NOT NULL, number INTEGER NOT NULL,
                revision INTEGER NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(session_id, number, revision)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS trace_previews (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL, body TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS delete_trace_data AFTER DELETE ON project_sessions
            BEGIN
                DELETE FROM requirement_revisions WHERE session_id=OLD.id;
                DELETE FROM trace_previews WHERE session_id=OLD.id;
                DELETE FROM generation_jobs WHERE session_id=OLD.id AND artifact='trace';
            END
        """)
        conn.execute(_CREATE_GENERATION_JOBS_SQL)
        conn.execute(_CREATE_GENERATION_JOBS_INDEX_SQL)
        conn.execute(_CREATE_DOCUMENTS_SQL)
        conn.execute(_CREATE_DOCUMENT_VERSIONS_SQL)
        conn.execute(_CREATE_DOCUMENTS_INDEX_SQL)
        conn.execute(_CREATE_DOCUMENT_VERSIONS_INDEX_SQL)
        conn.execute(
            """
            UPDATE generation_jobs
            SET status = 'failed',
                error = COALESCE(error, '服务重启，任务中断'),
                updated_at = ?
            WHERE status IN ('pending', 'running')
            """,
            (_now_iso(),),
        )
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_job_per_session
            ON generation_jobs(session_id) WHERE status IN ('pending','running')
        """)
        # 单进程 runner 重启后没有可接管的任务。也修复旧版遗留的空指针。
        from services.session_service import normalize_session_view_state, write_session_state
        for row in conn.execute("""
            SELECT id, session_data FROM project_sessions
            WHERE status = '生成中' OR session_data LIKE '%activeJobId%'
        """).fetchall():
            try:
                data = json.loads(row["session_data"])
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            job_id = data.get("activeJobId")
            if job_id or str(data.get("viewState")).startswith("generating-"):
                if job_id and conn.execute(
                    "SELECT 1 FROM generation_jobs WHERE id=? AND session_id=? AND status='failed'",
                    (job_id, row["id"]),
                ).fetchone():
                    data["failedJobId"] = job_id
                data["activeJobId"] = None
                write_session_state(row["id"], normalize_session_view_state(data))


_transaction = ContextVar("sqlite_transaction", default=None)


@contextmanager
def get_connection():
    existing = _transaction.get()
    if existing is not None:
        yield existing
        return
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


@contextmanager
def transaction():
    """同步服务共享外层事务。事务内不跨 await，也不调模型。"""
    with get_connection() as conn:
        if _transaction.get() is not None:
            yield conn
            return
        conn.execute("BEGIN IMMEDIATE")
        token = _transaction.set(conn)
        try:
            yield conn
        finally:
            _transaction.reset(token)
