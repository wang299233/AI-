"""在进程内调度后台任务，将生成事件同步到任务记录和 SSE 订阅者。"""

import asyncio
import json
import logging
import time

from core.request_context import get_request_id
from services.document_service import DocumentService
from services.job_bus import publish, live_drafts
from services.job_service import claim_job, complete_job, fail_job, get_job, update_job
from services.llm_metrics import RunMetricsCollector, log_run_summary
from services.skill_loader import bundle_to_injected_meta, load_skill_bundle
from services.token_estimator import BudgetExceededError
from services.quality_gate import build_gate_context_from_job, run_quality_gate
from services.document_version_service import ARTIFACT_TO_DOC_TYPE

logger = logging.getLogger(__name__)

document_service = DocumentService()

PHASE_FROM_EVENT = {
    "writer_started": "writing",
    "review_started": "reviewing",
    "rewrite_started": "rewriting",
}

PERSIST_INTERVAL_SEC = 0.5


def _map_run_type(artifact: str) -> str:
    return {
        "prd": "generate_prd_from_summary_stream",
        "api-docs": "generate_api_docs_stream",
        "prompts": "generate_prompts_stream",
        "optimize-prd": "optimize_document",
        "optimize-api-docs": "optimize_document",
        "optimize-prompts": "optimize_document",
    }.get(artifact, f"job_{artifact}")


JOB_TIMEOUT_SECONDS = 900
_tasks: set[asyncio.Task] = set()


def _stream(artifact, payload):
    if artifact == "prd":
        return document_service.generate_prd_from_summary_stream(
            payload["requirements_summary"], payload.get("conversation_messages"))
    if artifact == "api-docs":
        return document_service.generate_api_docs_stream(
            payload["prd_content"], payload.get("conversation_messages") or [])
    if artifact == "prompts":
        return document_service.generate_prompts_stream(
            payload["prd_content"], payload.get("api_docs_content") or "")
    return document_service.optimize_document_stream(
        payload["doc_type"], payload["current_content"], payload["instruction"], payload.get("context") or "")


def _finish(run, artifact, revision=None):
    try:
        run.set_injected_skills(bundle_to_injected_meta(load_skill_bundle(artifact)))
    except Exception:
        logger.warning("无法读取技能元数据 %s", artifact)
    summary = run.finish(revision_applied=revision)
    log_run_summary(summary)
    return summary.to_dict()


async def run_job(job_id: str) -> None:
    # 只有成功把待执行任务切换为运行中的调用方才能发起模型请求。
    if not claim_job(job_id):
        return
    job = {}
    draft = ""
    last_persist = 0.0
    run = None
    review = None
    try:
        job = get_job(job_id)
        artifact = job["artifact"]
        payload = json.loads(job["payload_json"])
        if artifact == "trace":
            from services.trace.runs import execute
            async with asyncio.timeout(JOB_TIMEOUT_SECONDS):
                await execute(job, payload)
            return
        run = RunMetricsCollector.start(run_type=_map_run_type(artifact))
        async with asyncio.timeout(JOB_TIMEOUT_SECONDS):
            async for event in _stream(artifact, payload):
                kind = event.get("type")
                if kind in ("chunk", "text_delta"):
                    chunk = event.get("content") or ""
                    draft += chunk
                    # 内存草稿跟随每次增量更新，数据库按间隔写入。重连时优先读取内存草稿。
                    live_drafts[job_id] = draft
                    now = time.monotonic()
                    if now - last_persist >= PERSIST_INTERVAL_SEC:
                        update_job(job_id, draft_content=draft)
                        last_persist = now
                    event = {"type": "text_delta", "content": chunk}
                elif kind == "phase":
                    phase = PHASE_FROM_EVENT[event["phase"]]
                    # 改写输出是一份新全文，保留初稿后从空内容开始接收。
                    if phase == "rewriting":
                        update_job(job_id, phase=phase, previous_draft=draft, draft_content="")
                        draft = live_drafts[job_id] = ""
                    else:
                        update_job(job_id, phase=phase, draft_content=draft)
                elif kind == "review":
                    review = event["content"]
                    update_job(job_id, phase="reviewing", draft_content=draft,
                               review_json=json.dumps(review, ensure_ascii=False))
                elif kind == "error":
                    raise ValueError(event.get("message") or "模型执行失败")
                elif kind == "done":
                    field = "final_prd" if artifact == "prd" else "content"
                    draft = event.get(field, draft)
                    result = {**event, field: draft, "review": event.get("review", review)}
                    summary = _finish(run, artifact, event.get("revision_applied"))
                    run = None
                    gate = run_quality_gate(ARTIFACT_TO_DOC_TYPE[artifact], draft,
                                            build_gate_context_from_job(job))
                    result["run_summary"] = summary
                    complete_job(job_id, result, summary, gate)
                    await publish(job_id, {"type": "run_summary", **summary})
                    await publish(job_id, result)
                    return
                await publish(job_id, event)
        # 仅收到文本不能证明生成成功，缺少完成事件时保留草稿并标记失败。
        raise ValueError("生成流在完成前中断")
    except (Exception, asyncio.CancelledError) as exc:
        if isinstance(exc, BudgetExceededError):
            message = str(exc)
        elif isinstance(exc, TimeoutError):
            message = "生成超时，请重试"
        elif isinstance(exc, asyncio.CancelledError):
            message = "后台任务已中断"
        else:
            message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "模型或任务执行失败"
        if job.get("artifact") == "trace" and not isinstance(exc, (BudgetExceededError, TimeoutError, asyncio.CancelledError)):
            message = "一致性检查失败，请检查模型配置与结构化输出后重试"
        logger.error("任务失败 %s (%s)", job_id, type(exc).__name__)
        fail_job(job_id, message, draft)
        error = {"type": "error", "message": message, "request_id": get_request_id()}
        if isinstance(exc, BudgetExceededError):
            error["code"] = "TOKEN_BUDGET_EXCEEDED"
        await publish(job_id, error)
        if isinstance(exc, asyncio.CancelledError):
            raise
    finally:
        live_drafts.pop(job_id, None)
        if run is not None:
            _finish(run, artifact)


# 兼容原有调用入口，实际任务类型从已保存的任务中读取。
run_prd_job = run_api_docs_job = run_prompts_job = run_optimize_job = run_job


def schedule_job(job_id: str, artifact: str) -> None:
    def finished(task):
        _tasks.discard(task)
        if task.cancelled() or task.exception() is not None:
            fail_job(job_id, "后台任务异常中断")

    coro = run_job(job_id)
    try:
        task = asyncio.create_task(coro)
    except Exception:
        coro.close()
        fail_job(job_id, "调度失败")
        raise
    _tasks.add(task)
    task.add_done_callback(finished)
