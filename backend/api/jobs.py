"""任务创建、失败重试和 SSE 订阅。"""

import asyncio
import json
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from api.schemas import CreateJobRequest, JobDetailResponse, CreateJobResponse
from services.job_bus import subscribe, unsubscribe, live_drafts, drain
from services.job_service import JobConflictError, create_job, get_job, fail_job
from services.job_runner import schedule_job

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 12.0

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}


def _job_to_response(job: Dict[str, Any]) -> JobDetailResponse:
    return JobDetailResponse(
        id=job["id"],
        session_id=job["session_id"],
        artifact=job["artifact"],
        status=job["status"],
        phase=job["phase"],
        draft_content=job.get("draft_content") or "",
        review=job.get("review"),
        result=job.get("result"),
        error=job.get("error"),
    )


def _build_snapshot_event(job: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "type": "snapshot",
        "status": job["status"],
        "phase": job["phase"],
        "artifact": job["artifact"],
        "draft_content": job.get("draft_content") or "",
        "review": job.get("review"),
    }


def _sse_line(event: Dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("", response_model=CreateJobResponse)
async def api_create_job(request: CreateJobRequest):
    try:
        job_id = create_job(request.session_id, request.artifact, request.payload)
    except JobConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": "该方案已有进行中的任务", "job_id": exc.job_id, "artifact": get_job(exc.job_id)["artifact"]},
        ) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="方案不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        schedule_job(job_id, request.artifact)
    except Exception as exc:
        fail_job(job_id, "调度失败")
        raise HTTPException(status_code=503, detail="调度失败，请重试") from exc
    return CreateJobResponse(job_id=job_id)


@router.post("/{job_id}/retry", response_model=CreateJobResponse)
async def retry_job(job_id: str):
    try:
        job = get_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    if job["status"] != "failed":
        raise HTTPException(status_code=400, detail="仅允许重试失败任务")
    payload = json.loads(job["payload_json"])
    # 重试检查时按最新内容重新取快照，文档生成则带回原任务的目标版本。
    if job["artifact"] == "trace":
        return await api_create_job(CreateJobRequest(session_id=job["session_id"], artifact="trace",
                                                     payload={"full":payload.get("full",False)}))
    if "_target" not in payload:
        raise HTTPException(status_code=400, detail="文档已变化，请从当前版本重新生成")
    return await api_create_job(CreateJobRequest(
        session_id=job["session_id"], artifact=job["artifact"], payload=payload))


@router.get("/{job_id}", response_model=JobDetailResponse)
async def api_get_job(job_id: str):
    try:
        return _job_to_response(get_job(job_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@router.get("/{job_id}/stream")
async def api_stream_job(job_id: str):
    try:
        get_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc

    async def generate():
        queue = subscribe(job_id)
        try:
            while True:
                # 先订阅再取快照。清空队列和读取草稿之间不能让出事件循环，否则增量可能重复或丢失。
                drain(queue)
                current = get_job(job_id)
                status = current["status"]
                if status == "running":
                    current["draft_content"] = live_drafts.get(job_id, current["draft_content"])
                yield _sse_line(_build_snapshot_event(current))
                if status == "completed":
                    result = current["result"] or {"type": "done", "content": current["draft_content"]}
                    yield _sse_line(result)
                    break
                if status in ("failed", "cancelled"):
                    yield _sse_line({"type": "error", "message": current["error"] or "生成失败"})
                    break
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                    except asyncio.TimeoutError:
                        if get_job(job_id)["status"] not in ("running", "pending"):
                            break
                        yield ": heartbeat\n\n"
                        continue
                    # 订阅队列溢出后回到外层循环，用完整草稿替换客户端已有内容。
                    if event["type"] == "resync":
                        break
                    yield _sse_line(event)
                    if event["type"] in ("done", "error"):
                        yield "data: [DONE]\n\n"
                        return
            yield "data: [DONE]\n\n"
        finally:
            unsubscribe(job_id, queue)

    return StreamingResponse(generate(), media_type="text/event-stream", headers=SSE_HEADERS)
