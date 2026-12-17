"""生成链路的离线回归。所有写入都隔离在临时目录。"""
import asyncio
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import jobs
from api.schemas import CreateJobRequest
from db import database
from services import (
    api_docs_review_agent, document_service, job_bus, job_runner, job_service,
    prd_review_agent, prompts_review_agent, session_service,
)
from services.delivery_export_service import build_delivery_zip
from services.delivery_guards import content_hash
from services.document_version_service import (
    checkpoint, get_current_version, list_versions, restore_version,
)
from services.review_result_utils import ReviewExecutionError, extract_review

PRD = "# 原文档\n保留完整内容"
SUMMARY = {"product_name": "工单", "constraints": ["只能查看本部门"]}
OPT = dict(doc_type="prd", current_content=PRD, instruction="补充权限")
REJECT = json.dumps({"passed": "false", "summary": "遗漏", "issues": []})


@pytest.fixture
def sid(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_DIR", tmp_path)
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "sessions.db")
    database.init_db()
    return session_service.save_session({
        "viewState": "review-prd", "prdContent": PRD, "requirementsSummary": SUMMARY,
    })["id"]


def confirm(sid, **overrides):
    version = get_current_version(sid, "prd")
    data = session_service.load_session_data_raw(sid)
    data.update(prdBaselineConfirmed=True, prdBaselineVersionId=version["id"],
                prdBaselineVersionNo=version["version_no"], prdBaselineContentHash=content_hash(PRD))
    data.update(overrides)
    session_service.save_session(data, sid)
    return version


@pytest.mark.parametrize("raw", [
    "broken", "{}", '{"passed":true}', '{"summary":"ok","issues":[]}',
    '{"passed":1,"summary":"ok","issues":[]}', '{"passed":"yes","summary":"ok","issues":[]}',
    '{"passed":true,"passed":false,"summary":"ok","issues":[]}',
    '{"passed":true,"summary":"ok","issues":[{"severity":"critical","section":"x","problem":"x","suggestion":"x"}]}',
    '{"passed":true,"summary":"ok","issues":null}', "[" + REJECT + "]", REJECT + REJECT,
])
def test_invalid_review(raw):
    with pytest.raises(ValueError):
        extract_review(raw, "PRD")


@pytest.mark.parametrize("module,agent,args", [
    (prd_review_agent, prd_review_agent.PrdReviewAgent, ([], PRD)),
    (prompts_review_agent, prompts_review_agent.PromptsReviewAgent, (PRD, "提示")),
    (api_docs_review_agent, api_docs_review_agent.ApiDocsReviewAgent, (PRD, "API")),
])
def test_three_reviewers(monkeypatch, module, agent, args):
    responses = iter(["\x60\x60\x60json\n" + REJECT + "\n\x60\x60\x60", "{}", REJECT, "bad", "{}", "bad"])
    async def invoke(_):
        return SimpleNamespace(content=next(responses))
    monkeypatch.setattr(module, "get_tracked_llm", lambda *a, **k: SimpleNamespace(ainvoke=invoke))
    for _ in range(2):
        result = asyncio.run(agent().review(*args))
        assert result["passed"] is False and not result.get("execution_failed")
    result = asyncio.run(agent().review(*args))
    assert result["execution_failed"] and result["passed"] is False


def test_prd_one_rewrite_and_no_duplicate_context(monkeypatch):
    calls = []
    responses = iter(["broken", "{}", REJECT, "{}", "{}", "{}"])

    class Fake:
        async def ainvoke(self, messages):
            if not calls or "草稿正文" in str(messages):
                assert str(messages).count("修正为主管审批") == 1
            calls.append("invoke")
            return SimpleNamespace(content=next(responses))

        async def astream(self, messages):
            assert "修正为主管审批" in str(messages) and "只能查看本部门" in str(messages)
            calls.append("stream")
            yield SimpleNamespace(content="草稿正文")

    for module in (document_service, prd_review_agent):
        monkeypatch.setattr(module, "get_tracked_llm", lambda *a, **k: Fake())

    async def run():
        return [e async for e in document_service.DocumentService().generate_prd_from_summary_stream(
            SUMMARY, [{"role": "user", "content": "修正为主管审批"}])]

    assert asyncio.run(run())[-1]["revision_applied"] is True
    assert calls.count("stream") == 2
    with pytest.raises(ReviewExecutionError):
        asyncio.run(run())
    assert calls.count("stream") == 3


def test_concurrent_job_and_cross_type_conflict(sid):
    def submit(_):
        try:
            return job_service.create_job(sid, "prd", {}), True
        except job_service.JobConflictError as exc:
            return exc.job_id, False

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(submit, range(16)))
    assert sum(created for _, created in results) == 1
    assert len({jid for jid, _ in results}) == 1
    jid = results[0][0]
    for status in ("pending", "running"):
        if status == "running":
            assert job_service.claim_job(jid)
        assert session_service.get_session(sid)["session_data"]["activeJobId"] == jid
        with pytest.raises(HTTPException) as exc:
            asyncio.run(jobs.api_create_job(CreateJobRequest(session_id=sid, artifact="api-docs", payload={})))
        assert exc.value.status_code == 409 and exc.value.detail["job_id"] == jid


@pytest.mark.parametrize("running", [True, False])
def test_restart(sid, running):
    jid = job_service.create_job(sid, "prd", {})
    if running:
        job_service.claim_job(jid)
        job_service.update_job(jid, draft_content="半篇")
    database.init_db()
    database.init_db()
    assert job_service.get_job(jid)["status"] == "failed"
    data = session_service.load_session_data_raw(sid)
    assert data["activeJobId"] is None and data["viewState"] == "review-prd"
    assert data["prdContent"] == PRD and data["failedJobId"] == jid
    assert job_service.create_job(sid, "prd", {}) != jid


def test_schedule_failure(sid, monkeypatch):
    def broken(*args):
        raise RuntimeError("调度失败")
    monkeypatch.setattr(jobs, "schedule_job", broken)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(jobs.api_create_job(CreateJobRequest(session_id=sid, artifact="prd", payload={})))
    assert exc.value.status_code == 503
    data = session_service.load_session_data_raw(sid)
    assert not data["activeJobId"] and job_service.get_job(data["failedJobId"])["status"] == "failed"


@pytest.mark.parametrize("failure", ["raise", "timeout", "cancel", "eof", "rollback", "error"])
def test_failed_optimize_isolated(sid, monkeypatch, failure):
    before = confirm(sid)
    jid = job_service.create_job(sid, "optimize-prd", OPT)

    async def stream(*_):
        yield {"type": "chunk", "content": "临时草稿"}
        assert session_service.get_session(sid)["session_data"]["prdContent"] == PRD
        if failure == "raise":
            raise RuntimeError("模拟异常")
        if failure == "cancel":
            raise asyncio.CancelledError
        if failure == "timeout":
            await asyncio.sleep(2)
        if failure == "error":
            yield {"type": "error", "message": "失败"}
        if failure == "rollback":
            yield {"type": "done"}

    if failure == "rollback":
        original = job_service.sync_from_job
        def broken(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("模拟版本写入后异常")
        monkeypatch.setattr(job_service, "sync_from_job", broken)
    monkeypatch.setattr(job_runner, "_stream", stream)
    monkeypatch.setattr(job_runner, "JOB_TIMEOUT_SECONDS", 0.1)
    if failure == "cancel":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(job_runner.run_job(jid))
    else:
        asyncio.run(job_runner.run_job(jid))
    job = job_service.get_job(jid)
    assert job["status"] == "failed" and job["draft_content"] == "临时草稿"
    assert get_current_version(sid, "prd") == before
    data = session_service.load_session_data_raw(sid)
    assert data["prdContent"] == PRD and data["prdBaselineConfirmed"] and not data["activeJobId"]


@pytest.mark.parametrize("override", [
    {"prdBaselineContentHash": "fake"}, {"prdBaselineVersionNo": 88}, {"prdBaselineVersionId": "wrong"},
])
def test_tampered_baseline(sid, override):
    confirm(sid, **override)
    with pytest.raises(HTTPException):
        job_service.create_job(sid, "api-docs", {"prd_content": PRD})


async def success(*args):
    yield {"type": "chunk", "content": "新正文"}
    yield {"type": "done"}


def test_source_change_restore_export_and_idempotence(sid, monkeypatch):
    before = confirm(sid)
    with pytest.raises(HTTPException):
        job_service.create_job(sid, "api-docs", {"prd_content": "篡改"})
    jid = job_service.create_job(sid, "api-docs", {"prd_content": PRD})
    data = session_service.load_session_data_raw(sid)
    data.update(prdContent="改过的 PRD")
    session_service.save_session(data, sid)
    monkeypatch.setattr(job_runner, "_stream", success)
    asyncio.run(job_runner.run_job(jid))
    asyncio.run(job_runner.run_job(jid))
    assert job_service.get_job(jid)["status"] == "completed"
    assert len(list_versions(sid, "api-docs")["versions"]) == 1
    version = get_current_version(sid, "api-docs")
    assert version["metadata"]["derived_from"]["prd_version_id"] == before["id"]
    assert not session_service.load_session_data_raw(sid)["prdBaselineConfirmed"]
    with zipfile.ZipFile(io.BytesIO(build_delivery_zip(sid)[0])) as package:
        assert package.read("API-Docs.md").decode() == "新正文"
        assert json.loads(package.read("manifest.json"))["stale_warnings"]
    restore_version(sid, "prd", before["id"])
    assert session_service.load_session_data_raw(sid)["prdContent"] == PRD
    assert get_current_version(sid, "prd")["version_no"] == 3


def test_target_change_blocks_publish(sid, monkeypatch):
    confirm(sid)
    jid = job_service.create_job(sid, "optimize-prd", OPT)
    checkpoint(sid, "prd", "用户新编辑")
    monkeypatch.setattr(job_runner, "_stream", success)
    asyncio.run(job_runner.run_job(jid))
    assert job_service.get_job(jid)["status"] == "failed"
    assert get_current_version(sid, "prd")["content"] == "用户新编辑"
    assert not session_service.load_session_data_raw(sid)["prdBaselineConfirmed"]


def test_stream_subscribe_snapshot_overflow_and_lost_done(sid, monkeypatch):
    jid = job_service.create_job(sid, "prd", {})
    job_service.claim_job(jid)
    monkeypatch.setattr(jobs, "HEARTBEAT_SECONDS", 0.01)

    async def run():
        job_bus.live_drafts[jid] = "未落盘"
        stream = (await jobs.api_stream_job(jid)).body_iterator
        assert "未落盘" in await anext(stream)
        await job_bus.publish(jid, {"type": "text_delta", "content": "增量"})
        assert "增量" in await anext(stream)
        assert "heartbeat" in await anext(stream)
        for _ in range(180):
            await job_bus.publish(jid, {"type": "text_delta", "content": "片"})
        assert job_bus._subscribers[jid][0].qsize() <= 128
        job_bus.live_drafts[jid] = "全量"
        assert "全量" in await anext(stream)
        await stream.aclose()
        assert jid not in job_bus._subscribers
        stream = (await jobs.api_stream_job(jid)).body_iterator
        assert "全量" in await anext(stream)
        job_service.complete_job(jid, {"type": "done", "final_prd": "最终"}, {}, {})
        lines = [line async for line in stream]
        assert any('"final_prd": "最终"' in line for line in lines)
        assert jid not in job_bus._subscribers
        job_bus.live_drafts.pop(jid)

    asyncio.run(asyncio.wait_for(run(), 3))


def test_autosaves_coalesce_until_reference(sid):
    for body in ("第一步", "第二步"):
        data = session_service.load_session_data_raw(sid)
        session_service.save_session({**data, "prdContent": body}, sid)
    source = get_current_version(sid, "prd")
    assert source["version_no"] == 2 and source["content"] == "第二步"
    data = session_service.load_session_data_raw(sid)
    session_service.save_session(dict(data, prdBaselineConfirmed=True,
                                     prdBaselineVersionId=source["id"], prdBaselineVersionNo=2,
                                     prdBaselineContentHash=content_hash("第二步")), sid)
    job_service.create_job(sid, "api-docs", {"prd_content": "第二步"})
    data = session_service.load_session_data_raw(sid)
    session_service.save_session({**data, "prdContent": "新需求"}, sid)
    assert get_current_version(sid, "prd")["version_no"] == 3
    assert not session_service.load_session_data_raw(sid)["prdBaselineConfirmed"]


def test_legacy_stream_save_and_retry(sid, monkeypatch):
    jid = job_service.create_job(sid, "optimize-prd", OPT)
    data = session_service.load_session_data_raw(sid)
    session_service.save_session(dict(data, prdContent="流式草稿"), sid)
    job_service.fail_job(jid, "中断", "流式草稿")
    assert get_current_version(sid, "prd")["content"] == PRD
    monkeypatch.setattr(jobs, "schedule_job", lambda *_: None)
    monkeypatch.setattr(job_runner, "_stream", success)
    retry = asyncio.run(jobs.retry_job(jid))
    asyncio.run(job_runner.run_job(retry.job_id))
    assert get_current_version(sid, "prd")["content"] == "新正文"
    assert job_service.get_job(jid)["draft_content"] == "流式草稿"
    with pytest.raises(HTTPException):
        asyncio.run(jobs.retry_job(jid))


def test_prompts_freeze_both_sources_and_skip(sid, monkeypatch):
    initial = confirm(sid)
    api = checkpoint(sid, "api-docs", "API v1")
    payload = {"prd_content": PRD, "api_docs_content": "API v1"}
    jid = job_service.create_job(sid, "prompts", payload)
    checkpoint(sid, "api-docs", "API v2")
    monkeypatch.setattr(job_runner, "_stream", success)
    asyncio.run(job_runner.run_job(jid))
    meta = get_current_version(sid, "prompts")["metadata"]["derived_from"]
    assert meta["api_docs_version_id"] == api["version_id"]
    assert meta["prd_version_id"] == initial["id"]
    jid = job_service.create_job(sid, "prompts", {"prd_content": PRD})
    asyncio.run(job_runner.run_job(jid))
    meta = get_current_version(sid, "prompts")["metadata"]["derived_from"]
    assert meta["api_docs_skipped"] and "api_docs_version_id" not in meta


def test_review_rejects_high_and_accepts_explicit_true():
    assert extract_review('{"passed":" TRUE ","summary":"通过","issues":[]}', "PRD")["passed"] is True
    raw = dict(passed=True, summary="矛盾", issues=[
        dict(severity="high", section="导出", problem="遗漏", suggestion="修正")])
    assert extract_review(json.dumps(raw), "PRD")["passed"] is False


def test_legacy_db_migration_and_repeated_init(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_DIR", tmp_path)
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "old.db")
    with database.get_connection() as conn:
        conn.execute(database._CREATE_TABLE_SQL)
        conn.execute(database._CREATE_GENERATION_JOBS_SQL)
        conn.execute("INSERT INTO project_sessions VALUES ('s','旧方案',NULL,NULL,'生成中',?,'a','a')",
                     (json.dumps(dict(prdContent=PRD, activeJobId="j", viewState="generating-prd")),))
        for i, status in enumerate(("pending", "running")):
            conn.execute("""INSERT INTO generation_jobs(id,session_id,artifact,status,phase,
                         payload_json,created_at,updated_at) VALUES (?,'s','prd',?,'writing','{}','a','a')""",
                         ("j" if not i else "other", status))
    database.init_db()
    database.init_db()
    assert session_service.get_session("s")["session_data"]["prdContent"] == PRD
    assert get_current_version("s", "prd")["content"] == PRD
    for jid in ("j", "other"):
        assert job_service.get_job(jid)["status"] == "failed"
