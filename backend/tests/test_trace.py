"""用临时数据库和模拟模型检查证据、版本变更和局部修订。"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from db import database
from services import llm_factory, session_service, job_service, job_runner
from services.document_version_service import get_current_version, list_versions
from services.trace import requirements as req, runs, reviewer


class MockModel:
    calls = 0
    fake = False
    fail = False
    during = None

    async def ainvoke(self, messages):
        self.calls += 1
        if self.fail:
            raise RuntimeError("offline")
        # 在模型返回前插入一次编辑，用来验证过期结果不会成为当前结论。
        if self.during:
            self.during()
        data = json.loads(messages[-1].content)
        cells = []
        for rid, docs in data["targets"].items():
            for doc in docs:
                text = "".join(data["documents"][doc])
                quote = data["requirements"][rid]
                match = quote in text or self.fake
                cells.append(dict(rid=rid, doc=doc, status="covered" if match else "missing",
                                  quote="不存在的伪造证据" if self.fake else quote if match else "",
                                  reason="精确匹配" if match else "未找到完整规则"))
        return SimpleNamespace(content=json.dumps(dict(cells=cells, issues=[])),
                               usage_metadata=dict(input_tokens=20,output_tokens=10,total_tokens=30))


@pytest.fixture
def model(tmp_path, monkeypatch):
    monkeypatch.setattr(database,"DB_DIR",tmp_path)
    monkeypatch.setattr(database,"DB_PATH",tmp_path/"test.db")
    database.init_db()
    database.init_db()
    monkeypatch.setattr("services.token_estimator._get_encoding",lambda *args:None)
    fake = MockModel()
    monkeypatch.setattr(llm_factory,"get_llm",lambda **kwargs:fake)
    return fake


def session(prd,api="",prompts=""):
    return session_service.save_session(dict(viewState="review-prd",prdContent=prd,
        apiDocsContent=api,promptsContent=prompts))["id"]


def add(sid,text,docs=None):
    item = req.Edit(description=text,applicable_documents=docs)
    r = req.change(sid,req.Change(action="add",items=[item]))[0]
    return req.change(sid,req.Change(action="confirm",targets={r["requirement_id"]:1}))[0]


def run(sid,full=False):
    jid = job_service.create_job(sid,"trace",dict(full=full))
    asyncio.run(job_runner.run_job(jid))
    job = job_service.get_job(jid)
    assert job["status"]=="completed", job["error"]
    return runs.view(sid,jid)


@pytest.mark.parametrize("rule,text",[
    ("仅管理员可导出","普通用户可以导出"), ("导出最近3个月","导出最近6个月"),
    ("order_id: string 必填","order_id: int 可选")])
def test_conflict(model,rule,text):
    sid = session(rule,text,rule)
    add(sid,rule)
    result = run(sid)
    assert result["rows"]["REQ-001"]["cells"]["api-docs"]["coverage_status"]=="conflict"
    assert any(set(i["affected_documents"])=={"prd","api-docs"} for i in result["issues"])
    assert result["stats"]["coverage"]==0


def test_wrong_everywhere(model):
    sid = session(*(["导出最近6个月"]*3))
    add(sid,"导出最近3个月")
    assert all(c["coverage_status"]=="conflict" for c in run(sid)["rows"]["REQ-001"]["cells"].values())


def test_omission_ui_and_unknown(model):
    sid = session("导出CSV\n按钮颜色为红色","导出CSV","导出\n按钮颜色为红色")
    add(sid,"导出CSV")
    add(sid,"按钮颜色为红色")
    result = run(sid)
    assert result["rows"]["REQ-001"]["cells"]["prompts"]["coverage_status"]=="missing"
    assert result["rows"]["REQ-002"]["cells"]["api-docs"]["coverage_status"]=="not_applicable"
    assert result["stats"]["coverage"]==.5
    model.fake = True
    assert run(sid,True)["stats"]["unknown"]==2


def test_stale_cache_and_history(model):
    sid = session("规则一\n规则二")
    add(sid,"规则一",["prd"])
    add(sid,"规则二",["prd"])
    assert run(sid)["stats"]["covered"]==2
    calls = model.calls
    hit = run(sid)
    assert model.calls==calls and hit["cache_hits"]==2
    assert hit["run_summary"]["llm_call_count"]==0
    req.change(sid,req.Change(action="edit",targets={"REQ-001":2},items=[req.Edit(description="修改规则")]))
    assert runs.view(sid)["stale"]
    assert req.read(sid)[0]["requirement_id"]=="REQ-001"
    assert run(sid)["cache_hits"]>=1
    assert len(req.read(sid,True))==5


def test_during(model):
    sid = session("原文")
    add(sid,"原文")
    model.during = lambda:session_service.save_session({"prdContent":"新内容"},sid)
    result = run(sid)
    assert result["stale"] and runs.view(sid)["stale"]
    assert get_current_version(sid,"prd")["content"]=="新内容"


def test_absent_truncated_and_decision(model):
    sid = session("测试\n"*3000)
    add(sid,"导出最近3个月")
    add(sid,"导出最近6个月")
    result = run(sid)
    assert result["stats"]["remaining"]==2 and result["stats"]["coverage"] is None
    assert result["rows"]["REQ-001"]["cells"]["prd"]["coverage_status"]=="unknown"
    assert result["rows"]["REQ-001"]["cells"]["api-docs"]["coverage_status"]=="unchecked"
    assert any(i["issue_type"]=="decision" for i in result["issues"])


def test_fixed_corpus(model):
    count = cases = 0
    for path in (Path(__file__).resolve().parents[2]/"evals/cases").glob("*/v1/requirements.json"):
        items = json.loads(path.read_text("utf8"))["requirements"]
        cases += 1
        count += len(items)
        body = "\n".join(x["text"] for x in items)
        sid = session(body,body,body)
        for x in items:
            add(sid,x["text"],x["applicable_docs"])
        assert run(sid)["stats"]["coverage"]==1
        session_service.save_session(dict(prdContent=body+"\n核对字段: string\nGET /case",
                                          apiDocsContent=body+"\nPOST /case"),sid)
        assert any("请求方式" in i["description"] for i in run(sid)["issues"])
        session_service.save_session(dict(prdContent="已移除全部规则",apiDocsContent="已移除",promptsContent="已移除"),sid)
        assert run(sid)["stats"]["missing"]==len(items)
    assert (cases,count)==(4,52)


def client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api import jobs, trace, session as api_session
    app = FastAPI()
    for mod in (jobs,trace,api_session):
        app.include_router(mod.router)
    return TestClient(app)


def test_end_to_end(model, monkeypatch):
    from services.document_service import DocumentService
    import io
    import zipfile
    text = "# 导出\n普通用户可导出\n# 独立章节\n不得改变"
    sid = session(text)
    v = get_current_version(sid,"prd")
    session_service.save_session(dict(prdContent=text,prdBaselineConfirmed=True,prdBaselineVersionId=v["id"],
        prdBaselineVersionNo=v["version_no"],prdBaselineContentHash=v["metadata"].get("hash") or runs.content_hash(text)),sid)
    assert session_service.get_session(sid)["session_data"]["prdBaselineConfirmed"]
    base = "/api/trace/"+sid
    with client() as c:
        def bundle():
            response = c.get(f"/api/session/{sid}/export-delivery")
            assert response.status_code==200
            archive = zipfile.ZipFile(io.BytesIO(response.content))
            assert {"Requirements.md","Traceability-Matrix.md","Consistency-Report.md","traceability.json"} <= set(archive.namelist())
            return json.loads(archive.read("manifest.json"))["traceability"]
        assert bundle()["state"]=="unchecked"
        r = c.post(base+"/requirements",json=dict(action="add",items=[dict(description="仅管理员可导出",applicable_documents=["prd"])]))
        assert r.status_code==200
        c.post(base+"/requirements",json=dict(action="confirm",targets={"REQ-001":1})).raise_for_status()
        jid = c.post("/api/jobs",json=dict(session_id=sid,artifact="trace",payload={})).json()["job_id"]
        response = c.get(f"/api/jobs/{jid}/stream")
        assert '"type": "done"' in response.text and "[DONE]" in response.text
        data = c.get(base).json()
        target = dict(job_id=jid,issue_id=data["issues"][0]["issue_id"])
        assert bundle()["unresolved_conflicts"]
        c.post(base+"/ignore",json=dict(**target,reason="等待确认")).raise_for_status()
        assert c.get(base).json()["stats"]["coverage"]==0
        assert bundle()["unresolved_conflicts"]
        async def fail(*args):
            yield {"type":"chunk","content":"残片"}
            raise RuntimeError()
        async def success(*args):
            yield {"type":"chunk","content":"仅管理员可导出"}
            yield {"type":"done"}
        before = list_versions(sid,"prd")
        monkeypatch.setattr(DocumentService,"optimize_document_stream",fail)
        assert c.post(base+"/preview",json=dict(**target,doc="prd")).status_code==502
        assert list_versions(sid,"prd")==before
        monkeypatch.setattr(DocumentService,"optimize_document_stream",success)
        diff = c.post(base+"/preview",json=dict(**target,doc="prd")).json()
        assert "+仅管理员可导出" in diff["diff"]
        assert get_current_version(sid,"prd")["content"]==text
        c.post(base+"/apply/"+diff["id"]).raise_for_status()
        assert c.post(base+"/apply/"+diff["id"]).status_code==409
        assert get_current_version(sid,"prd")["content"]==text.replace("普通用户可","仅管理员可")
        assert len(list_versions(sid,"prd")["versions"])==2
        assert not session_service.get_session(sid)["session_data"]["prdBaselineConfirmed"]
        assert bundle()["stale"]
        assert run(sid)["stats"]["coverage"]==1


def test_split_merge_and_origins(model):
    sid = session("原文")
    session_service.save_session(dict(requirementsSummary={"mvp_features":["原功能"]},
        messages=[dict(role="assistant",content="推断"),dict(role="user",content="确认规则")],
        manualPrdInput="# 原始\n导入规则"),sid)
    for source in ("summary","clarification","imported"):
        r = req.change(sid,req.Change(action="import",source=source))
        assert len(r)==1 and r[0]["confirmation_status"]=="pending"
        assert not req.change(sid,req.Change(action="import",source=source))
    req.change(sid,req.Change(action="split",targets={"REQ-001":1},
        items=[req.Edit(description="甲"),req.Edit(description="乙")]))
    req.change(sid,req.Change(action="merge",targets={"REQ-004":1,"REQ-005":1},items=[req.Edit(description="甲乙")]))
    assert req.read(sid)[-1]["parents"]=={"REQ-004":1,"REQ-005":1}
    assert add(sid,"不会复用编号")["requirement_id"]=="REQ-007"


def test_retry_and_job_isolation(model):
    sid = session("原稿")
    add(sid,"原稿")
    before = session_service.get_session(sid)
    jid = job_service.create_job(sid,"trace",{})
    with pytest.raises(job_service.JobConflictError):
        job_service.create_job(sid,"trace",{})
    model.fail = True
    asyncio.run(job_runner.run_job(jid))
    assert job_service.get_job(jid)["status"]=="failed"
    model.fail = False
    with client() as c:
        retry = c.post(f"/api/jobs/{jid}/retry").json()["job_id"]
        assert "done" in c.get(f"/api/jobs/{retry}/stream").text
    assert before==session_service.get_session(sid)


def test_skip_and_model_change(model,monkeypatch):
    from services.document_version_service import append_generated_version
    sid = session("规则","旧 API","规则")
    append_generated_version(sid,"prompts","规则",metadata={"derived_from":{"api_docs_skipped":True}})
    add(sid,"规则")
    result = run(sid)
    assert result["rows"]["REQ-001"]["cells"]["api-docs"]["coverage_status"]=="not_applicable"
    assert result["stats"]["coverage"]==1
    monkeypatch.setattr(runs.settings,"default_llm_model","mock-other")
    assert runs.view(sid)["stale"]
    assert run(sid)["cache_hits"]==0


def test_version_drift_after_diff(model,monkeypatch):
    from services.document_service import DocumentService
    async def success(*args):
        yield dict(type="chunk",content="仅管理员可导出")
        yield dict(type="done")
    monkeypatch.setattr(DocumentService,"optimize_document_stream",success)
    sid = session("普通用户可导出")
    add(sid,"仅管理员可导出",["prd"])
    result = run(sid)
    base = "/api/trace/"+sid
    target = dict(job_id=result["job_id"],issue_id=result["issues"][0]["issue_id"],doc="prd")
    with client() as c:
        diff = c.post(base+"/preview",json=target).json()
        session_service.save_session(dict(prdContent="新版本"),sid)
        assert c.post(base+"/apply/"+diff["id"]).status_code==409
        assert get_current_version(sid,"prd")["content"]=="新版本"


def test_checked_semantics_and_partial(model,monkeypatch):
    sid = session("审批完成后归档","完成后删除","按状态处理")
    add(sid,"归档审批记录")
    async def answer(payload):
        cells = [dict(doc=d,rid=r,status="partial",quote=payload["documents"][d][0],reason="少细节")
                 for r,ds in payload["targets"].items() for d in ds]
        finding = dict(ids=["REQ-001"],kind="conflict",severity="high",
                       quotes={"prd":"审批完成后归档","api-docs":"完成后删除"},
                       description="审批行为不一致",expected="归档",fix="保留记录")
        invalid = dict(finding,quotes={"prd":"伪造引文","prompts":"按状态处理"})
        return reviewer.Review(cells=cells,issues=[finding,invalid])
    monkeypatch.setattr(reviewer,"ask",answer)
    data = run(sid)
    assert data["rejected_evidence"]==1
    assert data["rows"]["REQ-001"]["cells"]["prompts"]["coverage_status"]=="partial"
    assert data["stats"]["coverage"]==0
    assert data["stats"]["conflict"]==1
    assert all(e["evidence_quote"]!="伪造引文" for i in data["issues"] for e in i["evidence"])


def test_related_edits_and_complete_recheck(model):
    sid = session("# 主规则\n导出最近3个月\n# 权限\n仅管理员可导出")
    add(sid,"导出最近3个月",["prd"])
    add(sid,"仅管理员可导出",["prd"])
    result = run(sid)
    assert result["run_summary"]["total_input_tokens"]==20
    assert result["run_summary"]["total_output_tokens"]==10
    assert run(sid,True)["run_summary"]["llm_call_count"]>0
    session_service.save_session(dict(prdContent="# 新章节\n允许普通用户导出\n# 主规则\n导出最近3个月"),sid)
    result = run(sid)
    assert result["stats"]["coverage"]==.5
    assert run(sid)["run_summary"]["llm_call_count"]==0
    session_service.save_session(dict(prdContent="# 主规则\n导出最近3个月"),sid)
    result = run(sid)
    assert result["stats"]["missing"]==1
    assert result["stats"]["conflict"]==0


def test_synonyms_and_distinct_operations(model):
    sid = session("订单导出最近三个月\nGET /orders","订单导出最近3个月\nGET /orders","日志导出最近6个月")
    add(sid,"订单导出最近3个月")
    assert not any(i["issue_type"]=="conflict" for i in run(sid)["issues"])
    session_service.save_session(dict(apiDocsContent="POST /orders"),sid)
    assert any("请求方式" in i["description"] for i in run(sid)["issues"])


def test_user_decision_blocks_revision(model):
    sid = session("导出最近3个月")
    for months in (3,6):
        add(sid,f"导出最近{months}个月",["prd"])
    result = run(sid)
    assert result["stats"]["coverage"]==0
    issue = next(i for i in result["issues"] if i["issue_type"]=="conflict")
    with client() as c:
        response = c.post(f"/api/trace/{sid}/preview",json=dict(job_id=result["job_id"],
                          issue_id=issue["issue_id"],doc="prd"))
        assert response.status_code==409

