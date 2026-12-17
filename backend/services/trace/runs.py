"""一致性检查复用后台任务，执行前固定输入，写回时重新核对来源。"""
import json
from core.config import settings
from db.database import get_connection, transaction, _now_iso
from services.delivery_guards import content_hash
from services.document_version_service import get_current_version, VALID_DOC_TYPES
from services.session_service import get_session
from services.job_service import get_job, update_job
from services.job_bus import publish
from services.llm_metrics import RunMetricsCollector, log_run_summary
from .requirements import read
from .reviewer import PROMPT, blank, review
from .evidence import aggregate


def digest(obj):
    return content_hash(json.dumps(obj, sort_keys=True,ensure_ascii=False))


def freeze(sid, full=False):
    data = get_session(sid)["session_data"]
    versions = {d:get_current_version(sid,d) for d in VALID_DOC_TYPES}
    docs = {d:v and dict(id=v["id"],hash=content_hash(v["content"]),content=v["content"])
            for d,v in versions.items()}
    derived = (versions["prompts"] or {}).get("metadata",{}).get("derived_from") or {}
    skipped = bool(derived.get("api_docs_skipped"))
    reqs = read(sid)
    config = dict(model=settings.default_llm_model, provider=settings.default_llm_provider,
                  rules="rtm-2.1", prompt=content_hash(PROMPT))
    refs = {d:v and [v["id"],v["hash"]] for d,v in docs.items()}
    # 文档和配置不变时可以按行复用。整次检查是否有效还取决于已确认需求、基线和摘要。
    doc_key = digest([refs,skipped,config])
    requirements = {r["requirement_id"]:r["revision"] for r in reqs if r["confirmation_status"]=="confirmed"}
    sources = dict(documents=refs, requirements=requirements, baseline=data.get("prdBaselineVersionId"),
                   summary_hash=digest(data.get("requirementsSummary")), skipped=skipped, config=config)
    return dict(full=full, documents=docs, skipped=skipped, requirements=reqs, sources=sources,
                document_key=doc_key, pending=sum(r["confirmation_status"]=="pending" for r in reqs),
                fingerprint=digest(sources))


def last(sid):
    with get_connection() as db:
        row = db.execute("""SELECT id FROM generation_jobs WHERE session_id=? AND artifact='trace'
            AND status='completed' AND phase='done' ORDER BY rowid DESC LIMIT 1""",(sid,)).fetchone()
    return get_job(row[0]) if row else None


@transaction()
def finish(job, snap, result):
    # 模型运行期间用户仍可编辑。过期结果保留在历史中，不作为当前检查结论。
    stale = freeze(job["session_id"])["fingerprint"] != snap["fingerprint"]
    now = _now_iso()
    result.update(type="done", stale=stale, checked_at=now, sources=snap["sources"], job_id=job["id"])
    with get_connection() as db:
        if not db.execute("""UPDATE generation_jobs SET status='completed', phase=?, result_json=?, updated_at=?
            WHERE id=? AND status='running'""",
            ("stale" if stale else "done",json.dumps(result,ensure_ascii=False),now,job["id"])).rowcount:
            raise ValueError("任务状态已改变")


async def execute(job, snap):
    async def progress(phase):
        update_job(job["id"], phase=phase)
        await publish(job["id"],dict(type="phase",phase=phase))
    collector = RunMetricsCollector.start(run_type="consistency_review")
    try:
        await progress("匹配章节与核验规则")
        previous = None if snap["full"] else last(job["session_id"])
        prior = previous["result"] if previous else {}
        if prior and prior["sources"]["config"] != snap["sources"]["config"]:
            prior = {}
        result = await review(snap,prior,progress)
    except BaseException:
        summary = collector.finish()
        log_run_summary(summary)
        with get_connection() as db:
            db.execute("UPDATE generation_jobs SET result_json=? WHERE id=?",
                       (json.dumps(dict(run_summary=summary.to_dict())),job["id"]))
        raise
    summary = collector.finish()
    log_run_summary(summary)
    result["run_summary"] = summary.to_dict()
    finish(job,snap,result)
    await publish(job["id"],dict(type="done",stale=result["stale"],run_summary=result["run_summary"]))


def trace_job(sid, jid):
    job = get_job(jid)
    if job["session_id"]!=sid or job["artifact"]!="trace":
        raise KeyError(jid)
    return job


@transaction()
def view(sid, jid=None):
    current = freeze(sid)
    with get_connection() as db:
        history = [dict(r) for r in db.execute("""SELECT id,status,phase,created_at,error FROM generation_jobs
            WHERE session_id=? AND artifact='trace' ORDER BY rowid DESC""",(sid,))]
    job = trace_job(sid,jid) if jid else last(sid)
    result = job["result"] if job and job["status"]=="completed" else None
    snap = json.loads(job["payload_json"]) if jid else current
    stale = bool(result and (result["stale"] or result["fingerprint"]!=current["fingerprint"]))
    # 查看历史任务时保留当时的证据，当前视图则用最新需求重建空矩阵。
    if not result or (stale and not jid):
        rows = blank(current)
        result = dict(rows=rows, issues=[], stats=aggregate(rows,[],current["pending"]),
                      sources=current["sources"], checked_at=result and result["checked_at"],
                      job_id=job and job["id"])
    if stale and not jid and job:
        result["expired_sources"] = job["result"]["sources"]
        result["expired_conflicts"] = [i["issue_id"] for i in job["result"]["issues"]
                                       if i["issue_type"] in ("decision","conflict")]
    result.pop("cache", None)
    result.pop("batch_issues", None)
    result["stats"]["pending"] = snap["pending"]
    state = "stale" if stale else "unchecked" if not result.get("checked_at") else (
        "partial" if result["stats"]["remaining"] or result.get("rejected_evidence") else "completed")
    if not jid and history and history[0]["phase"]=="stale" and not result.get("checked_at"):
        state,stale = "stale",True
    return dict(**{**result,"stale":stale}, state=state, requirements=snap["requirements"],
                last_attempt=history[0] if history else None,
                history=history, documents=snap["documents"], skipped=snap["skipped"])
