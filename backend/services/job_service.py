"""管理任务状态，将正式版本、会话正文和完成状态放在同一事务中更新。"""

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from db.database import get_connection, transaction
from services.delivery_guards import assert_can_create_job, content_hash
from services.document_version_service import (
    ARTIFACT_TO_DOC_TYPE, DOC_TYPE_TO_SESSION_FIELD, get_current_version,
    migrate_session_documents_if_needed, sync_from_job,
)
from services.session_service import (
    GENERATING_VIEW_BY_ARTIFACT, REVIEW_VIEW_BY_ARTIFACT, _clear_prd_baseline,
    load_session_data_raw, normalize_session_view_state, write_session_state,
)

VALID_ARTIFACTS = {
    "trace",
    "prd",
    "api-docs",
    "prompts",
    "optimize-prd",
    "optimize-api-docs",
    "optimize-prompts",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_job(row) -> Dict[str, Any]:
    review = json.loads(row["review_json"]) if row["review_json"] else None
    result = json.loads(row["result_json"]) if row["result_json"] else None
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "artifact": row["artifact"],
        "status": row["status"],
        "phase": row["phase"],
        "payload_json": row["payload_json"],
        "draft_content": row["draft_content"] or "",
        "previous_draft": row["previous_draft"] or "",
        "review_json": row["review_json"],
        "review": review,
        "result_json": row["result_json"],
        "result": result,
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class JobConflictError(Exception):
    def __init__(self, job_id: str):
        super().__init__("Job already running")
        self.job_id = job_id


# 同一方案的生成、优化和一致性检查共用一个任务名额。
def get_conflicting_running_job(session_id: str, artifact: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute("""
            SELECT * FROM generation_jobs
            WHERE session_id=? AND status IN ('pending','running') LIMIT 1
        """, (session_id,)).fetchone()
    return _row_to_job(row) if row else None


def get_running_job(session_id: str, artifact: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT * FROM generation_jobs
            WHERE session_id = ? AND artifact = ? AND status IN ('pending','running')
            ORDER BY created_at DESC LIMIT 1
            """,
            (session_id, artifact),
        ).fetchone()
    return _row_to_job(row) if row else None


def _identity(version):
    if version is None:
        return None
    return [version["id"], content_hash(version["content"])]


def _freeze(session_id, data, artifact, payload):
    doc_type = ARTIFACT_TO_DOC_TYPE[artifact]
    target = get_current_version(session_id, doc_type)
    prd = get_current_version(session_id, "prd")
    api = get_current_version(session_id, "api-docs")
    for key in ("prd_content", "api_docs_content", "current_content", "instruction", "context"):
        if key in payload and not isinstance(payload[key], str):
            raise ValueError(f"{key} 必须是字符串")
    assert_can_create_job(data, artifact, payload, prd)
    derived = {}

    # 只有请求正文与当前版本一致，才能把该版本记为生成依据。
    def bind(key, version, body):
        if not version or version["content"] != body:
            raise ValueError("来源正文与当前版本不一致，请刷新")
        derived[key + "_version_id"] = version["id"]
        derived[key + "_version_no"] = version["version_no"]
        derived[key + "_content_hash"] = content_hash(body)

    if artifact == "prd":
        payload["requirements_summary"] = payload.get("requirements_summary") or data.get("requirementsSummary")
        if not isinstance(payload["requirements_summary"], dict):
            raise ValueError("需求摘要必须是对象")
    elif artifact.startswith("optimize-"):
        if payload.get("doc_type") != doc_type or not target or payload.get("current_content") != target["content"]:
            raise ValueError("待优化文档已变化，请刷新")
        if not (payload.get("instruction") or "").strip():
            raise ValueError("缺少优化指令")
        derived.update(target["metadata"].get("derived_from") or {})
        bind("target", target, payload["current_content"])
        context = payload.get("context") or ""
        if context and doc_type != "prd":
            body = prd["content"] if prd else ""
            if doc_type == "prompts" and context != body:
                if not context.startswith(body + "\n\n"):
                    raise ValueError("优化来源文档已变化")
                api_body = context[len(body)+2:]
                if api_body:
                    bind("api_docs", api, api_body)
                    derived.pop("api_docs_skipped", None)
                    payload["api_docs_content"] = api_body
            elif context != body:
                raise ValueError("优化来源文档已变化")
            bind("prd", prd, body)
            payload["prd_content"] = body
    else:
        bind("prd", prd, payload["prd_content"])
        if artifact == "prompts":
            if (payload.get("api_docs_content") or "").strip():
                bind("api_docs", api, payload["api_docs_content"])
            else:
                derived["api_docs_skipped"] = True
    # 重试会带回原目标。目标变更后需重新发起生成，避免覆盖新内容。
    if "_target" in payload and payload["_target"] != _identity(target):
        raise ValueError("文档已变化，请从当前版本重新生成")
    payload["_target"] = _identity(target)
    payload["_derived"] = derived
    return payload


@transaction()
def create_job(session_id: str, artifact: str, payload: dict) -> str:
    if artifact not in VALID_ARTIFACTS:
        raise ValueError(f"Unsupported artifact: {artifact}")

    existing = get_conflicting_running_job(session_id, artifact)
    if existing:
        raise JobConflictError(existing["id"])

    data = load_session_data_raw(session_id)
    migrate_session_documents_if_needed(session_id, data)
    if artifact == "trace":
        from services.trace.runs import freeze
        payload = freeze(session_id, full=payload.get("full") is True)
        if not any(d and d["content"].strip() for d in payload["documents"].values()):
            raise ValueError("请先保存至少一份文档")
    else:
        payload = _freeze(session_id, data, artifact, dict(payload))
    job_id = str(uuid.uuid4())
    now = _now_iso()
    if artifact == "prd":
        initial_phase = "writing"
    else:
        initial_phase = "generating"
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO generation_jobs (
                id, session_id, artifact, status, phase, payload_json,
                draft_content, previous_draft, review_json, result_json, error,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'pending', ?, ?, '', '', NULL, NULL, NULL, ?, ?)
            """,
            (
                job_id,
                session_id,
                artifact,
                initial_phase,
                json.dumps(payload, ensure_ascii=False),
                now,
                now,
            ),
        )
    if artifact == "trace":
        return job_id
    data.update(activeJobId=job_id, failedJobId=None)
    if artifact in GENERATING_VIEW_BY_ARTIFACT:
        data["viewState"] = GENERATING_VIEW_BY_ARTIFACT[artifact]
    write_session_state(session_id, data)
    return job_id


def get_job(job_id: str) -> Dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM generation_jobs WHERE id = ?", (job_id,)
        ).fetchone()
    if not row:
        raise KeyError(job_id)
    return _row_to_job(row)


def claim_job(job_id: str) -> bool:
    with get_connection() as conn:
        return conn.execute("""
            UPDATE generation_jobs SET status='running', updated_at=?
            WHERE id=? AND status='pending'
        """, (_now_iso(), job_id)).rowcount == 1


def update_job(job_id: str, **fields) -> None:
    if not fields.keys() <= {"phase", "draft_content", "previous_draft", "review_json"}:
        raise ValueError("不允许直接修改任务状态")
    fields["updated_at"] = _now_iso()
    columns = ", ".join(f"{key} = ?" for key in fields)
    with get_connection() as conn:
        if not conn.execute(
            f"UPDATE generation_jobs SET {columns} WHERE id=? AND status='running'",
            [*fields.values(), job_id],
        ).rowcount:
            raise ValueError("任务已终止")


@transaction()
def fail_job(job_id, error, draft=None):
    with get_connection() as conn:
        changed = conn.execute("""
            UPDATE generation_jobs SET status='failed', error=?, updated_at=?,
                draft_content=COALESCE(NULLIF(?, ''), NULLIF(draft_content, ''), previous_draft)
            WHERE id=? AND status IN ('pending','running')
        """, (error, _now_iso(), draft, job_id)).rowcount
        if not changed:
            return
        row = conn.execute("""
            SELECT s.* FROM project_sessions s JOIN generation_jobs j ON s.id=j.session_id
            WHERE j.id=?
        """, (job_id,)).fetchone()
        if row:
            data = json.loads(row["session_data"])
            if data.get("activeJobId") == job_id:
                data.update(activeJobId=None, failedJobId=job_id)
                write_session_state(row["id"], normalize_session_view_state(data))


@transaction()
def complete_job(job_id, result, summary, gate):
    job = get_job(job_id)
    if job["status"] != "running":
        raise ValueError("任务已终止")
    sid, artifact = job["session_id"], job["artifact"]
    data = load_session_data_raw(sid)
    payload = json.loads(job["payload_json"])
    doc_type = ARTIFACT_TO_DOC_TYPE[artifact]
    # 目标文档被编辑后不能覆盖。上游变化则保留任务创建时的依赖，供交付时提示。
    if data.get("activeJobId") != job_id or _identity(get_current_version(sid, doc_type)) != payload["_target"]:
        raise ValueError("生成期间目标文档已更新，结果仅作为草稿保留")
    content = result["final_prd" if artifact == "prd" else "content"]
    if not content.strip():
        raise ValueError("模型返回空文档")
    review = result.get("review")
    meta = {"quality_gate": gate}
    if payload["_derived"]:
        meta["derived_from"] = payload["_derived"]
    sync_from_job(sid, artifact, content, review=review, run_summary=summary,
                  source_job_id=job_id, extra_metadata=meta)
    data.update(activeJobId=None, failedJobId=None, viewState=REVIEW_VIEW_BY_ARTIFACT[doc_type])
    data[DOC_TYPE_TO_SESSION_FIELD[doc_type]] = content
    if doc_type == "prd":
        _clear_prd_baseline(data)
        data["prdReviewResult"] = review
    write_session_state(sid, data)
    with get_connection() as conn:
        conn.execute("""
            UPDATE generation_jobs SET status='completed', phase='done', draft_content=?,
                review_json=?, result_json=?, updated_at=? WHERE id=?
        """, (content, json.dumps(review) if review else None,
              json.dumps(result, ensure_ascii=False), _now_iso(), job_id))
