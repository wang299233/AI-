"""局部修订分为预览和应用两步，只有应用才会新增文档版本。"""
import difflib
import json
import uuid
from fastapi import HTTPException
from pydantic import BaseModel, Field
from db.database import get_connection, transaction
from services.document_service import DocumentService
from services.document_version_service import append_generated_version, get_current_version, VersionSourceKind
from services.session_service import sync_session_mirror_for_doc_type
from services.job_service import get_conflicting_running_job
from services.llm_metrics import RunMetricsCollector, log_run_summary
from .runs import freeze, trace_job, last
from .requirements import Doc


class Target(BaseModel):
    job_id: str
    issue_id: str


class Ignore(Target):
    reason: str = Field(min_length=1, max_length=2000)


class Preview(Target):
    doc: Doc
    instruction: str = Field("", max_length=2000)


@transaction()
def resolve(sid, target):
    try:
        job = trace_job(sid,target.job_id)
    except KeyError as exc:
        raise HTTPException(404,"找不到该检查任务") from exc
    result = job["result"]
    snap = freeze(sid)
    if (job["phase"]!="done" or not result or result["fingerprint"]!=snap["fingerprint"]
            or last(sid)["id"]!=job["id"]):
        raise HTTPException(409,"检查结果已过期，请重新检查")
    issue = next((i for i in result["issues"] if i["issue_id"]==target.issue_id),None)
    if not issue:
        raise HTTPException(404,"找不到该问题")
    return result, issue, snap


@transaction()
def ignore(sid, target):
    result, issue, _ = resolve(sid,target)
    if not target.reason.strip():
        raise HTTPException(400,"请填写原因")
    issue.update(resolution_status="ignored",ignore_reason=target.reason.strip())
    with get_connection() as db:
        db.execute("UPDATE generation_jobs SET result_json=? WHERE id=?",
                   (json.dumps(result,ensure_ascii=False),target.job_id))
    return issue


async def preview(sid,target):
    result, issue, snap = resolve(sid,target)
    d = target.doc
    if d not in issue["affected_documents"] or not snap["documents"][d]:
        raise HTTPException(400,"请选择受影响的文档")
    decisions = [i for i in result["issues"] if i["issue_type"]=="decision"]
    # 相关需求仍有分歧，或无法判断分歧影响哪些需求时，先阻止自动改稿。
    if any(not i["requirement_ids"] or not issue["requirement_ids"] or
           set(i["requirement_ids"]).intersection(issue["requirement_ids"]) for i in decisions):
        raise HTTPException(409,"请先确认矛盾规则并重新检查")
    if not issue["requirement_ids"] and not target.instruction.strip():
        raise HTTPException(400,"请明确最终规则")
    evidence = next((e for e in issue["evidence"] if e["document_type"]==d),None)
    body = snap["documents"][d]["content"]
    # 有引文就只替换对应片段。没有目标文档引文时，将建议作为新段落追加。
    start, end = (evidence["start"], evidence["end"]) if evidence else (len(body),len(body))
    before = body[start:end]
    context = [r["description"]+"\n"+"\n".join(r["acceptance_criteria"]) for r in snap["requirements"]
               if r["confirmation_status"]=="confirmed" and d in r["applicable_documents"]]
    instruction = ("仅返回可直接替换当前片段的原文，保留无关规则、格式，不要解释或输出整份文档。"
                   + ("只生成缺失段落。" if not before else "") + issue["description"] + "\n"
                   + issue["expected_behavior"] + "\n" + issue["suggested_fix"] + "\n" + target.instruction)
    collector = RunMetricsCollector.start(run_type="trace_revision")
    try:
        parts = []
        done = False
        async for event in DocumentService().optimize_document_stream(
                d,before or "（待新增段落）",instruction,"\n".join(context)):
            if event["type"]=="chunk":
                parts.append(event["content"])
            elif event["type"]=="done":
                done = True
            elif event["type"]=="error":
                raise ValueError()
        after = "".join(parts).strip()
        if not done or not after or after==before.strip() or len(after)>len(before)*3+1600:
            raise ValueError()
    except Exception as exc:
        raise HTTPException(502,"片段修订失败或无有效改动，原文已保留") from exc
    finally:
        summary = collector.finish()
        log_run_summary(summary)
    if not before:
        after = "\n\n"+after
    token = uuid.uuid4().hex
    diff = "\n".join(difflib.unified_diff(before.splitlines(),after.splitlines(),"原文","建议",lineterm=""))
    proposal = dict(target=target.model_dump(),start=start,end=end,before=before,after=after,summary=summary.to_dict())
    # 生成建议时不占用写事务，保存预览前再确认检查结果仍然有效。
    with transaction() as db:
        resolve(sid,target)
        db.execute("INSERT INTO trace_previews VALUES(?,?,?,?)",
                   (token,sid,result["fingerprint"],json.dumps(proposal,ensure_ascii=False)))
    return dict(id=token,diff=diff,before=before,after=after,location=evidence["evidence_location"] if evidence else "末尾追加")


@transaction()
def apply(sid, token):
    with get_connection() as db:
        row = db.execute("SELECT * FROM trace_previews WHERE session_id=? AND id=?",(sid,token)).fetchone()
        if not row:
            raise HTTPException(409,"预览无效，请重新生成")
        # 替换范围和正文取自服务端预览，客户端只提交预览标识。
        p = json.loads(row["body"])
        target = Preview(**p["target"])
        result, _, snap = resolve(sid,target)
        if row["fingerprint"]!=snap["fingerprint"] or get_conflicting_running_job(sid,"trace"):
            raise HTTPException(409,"来源版本变更或存在进行中的任务")
        d = target.doc
        v = get_current_version(sid,d)
        text = v["content"]
        # 即使版本校验通过，也要保证这段原文和用户预览时一致。
        if text[p["start"]:p["end"]]!=p["before"]:
            raise HTTPException(409,"原文已变更")
        body = text[:p["start"]]+p["after"]+text[p["end"]:]
        metadata = dict(derived_from=v["metadata"].get("derived_from") or {},
                        trace_issue=target.issue_id,run_summary=p["summary"])
        version = append_generated_version(sid,d,body,metadata=metadata,source_kind=VersionSourceKind.OPTIMIZE)
        sync_session_mirror_for_doc_type(sid,d,body)
        # 新版本会改变检查来源，同一方案的其他预览也需重新生成。
        db.execute("DELETE FROM trace_previews WHERE session_id=?",(sid,))
        return dict(version_id=version["id"],document_type=d)
