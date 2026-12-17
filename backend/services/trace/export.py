import json
from .runs import view
from .requirements import read


def clean(text):
    return str(text).replace("|","\\|").replace("\n","<br>")


def build(sid):
    data = view(sid)
    data.pop("documents")
    data.pop("history")
    data["revisions"] = read(sid,True)
    # 忽略只记录处理意见，导出时仍保留冲突，方便交付前复核。
    unresolved = [i["issue_id"] for i in data["issues"] if i["issue_type"] in ("conflict","decision")]
    checked = data["state"] in ("completed","partial")
    meta = {k:data[k] for k in ("state","stale","checked_at","sources","stats")}
    meta.update(unresolved_conflicts=unresolved if checked else None, evaluation="online_self_check",
                checked_sources=data.get("expired_sources",data["sources"] if checked else None),
                last_attempt=data.get("last_attempt"))
    label = {"unchecked":"未检查","partial":"阶段性结果","stale":"已过期，请重新检查","completed":"已完成检查"}[data["state"]]
    stats = data["stats"]
    rate = "暂无" if stats["coverage"] is None else f'{stats["coverage"]:.1%}'
    note = f'在线自检 · {label} · 覆盖率 {rate} · 已完成 {stats["completed"]} · 未完成 {stats["remaining"]}'
    requirements = ["# 需求清单",note]
    matrix = ["# 需求追踪矩阵",note,"","| 编号 | 需求 | PRD | API | Prompts | 综合 |","|---|---|---|---|---|---|"]
    report = ["# 一致性报告",note,"独立离线评测结果请另行查看。"]
    for r in data["requirements"]:
        rid = r["requirement_id"]
        requirements.extend([f'## {rid} · {r["title"]} · v{r["revision"]}',
            f'{r["category"]} / {r["priority"]} / {r["confirmation_status"]} / {", ".join(r["applicable_documents"])}',
            r["description"],"验收条件　"+"、".join(r["acceptance_criteria"]),
            f'来源　{r["source"]} {r["source_path"]}\n\n{r["source_evidence"]}'])
        row = data["rows"].get(rid)
        if row:
            cells = [c["coverage_status"]+" "+c["evidence_location"] for c in row["cells"].values()]
            matrix.append("| "+" | ".join([rid,clean(r["description"]),*cells,row["status"]])+" |")
    for i in data["issues"]:
        report.extend([f'## {i["severity"]} · {i["issue_id"]} · {i["resolution_status"]}',
                       i["description"],i["expected_behavior"],i["suggested_fix"],i.get("ignore_reason","")])
        for e in i["evidence"]:
            report.append(f'{e["document_type"]} · {e["document_version_id"]} · {e["evidence_location"]}\n\n{e["evidence_quote"]}')
    return meta, {"Requirements.md":"\n\n".join(requirements),"Traceability-Matrix.md":"\n".join(matrix),
                  "Consistency-Report.md":"\n\n".join(report),"traceability.json":json.dumps(data,ensure_ascii=False,indent=2)}
