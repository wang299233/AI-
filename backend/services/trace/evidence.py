"""按章节检索文档，定位原文证据，并比对可直接提取的字段和业务约束。"""
import re
from collections import defaultdict
from itertools import combinations
from types import SimpleNamespace

from evaluation.coverage import normalize_for_quote_match, quote_in_document, summarize_judgements
from services.delivery_guards import content_hash


def terms(text):
    text = normalize_for_quote_match(text).lower()
    return set(re.findall(r"(?=([\u4e00-\u9fff]{2}))", text)) | set(
        re.findall(r"[a-z0-9]+", text))


def sections(text):
    parts, headings = [], []
    for line in text.splitlines(keepends=True):
        match = re.match(r"^(#{1,6})\s+(.+)", line)
        if match:
            level = len(match[1])
            headings = [h for h in headings if h[0] < level] + [(level, match[2])]
        path = " / ".join(h[1] for h in headings)
        for i in range(0, len(line), 1200):
            span = line[i:i+1200]
            if match or not parts or len(parts[-1][1])+len(span) > 1200:
                parts.append([path, ""])
            parts[-1][1] += span
    return [(p, s, terms(p+s)) for p, s in parts]


def select(parts, query, limit):
    # 按关键词重合度选片段，再按原文顺序交给模型。返回值同时标明是否看过全文。
    ranked = sorted(range(len(parts)), key=lambda i: -len(query & parts[i][2]))
    chosen, size = [], 0
    for i in ranked:
        if size+len(parts[i][1]) <= limit:
            chosen.append(i)
            size += len(parts[i][1])
    return [parts[i][1] for i in sorted(chosen)], len(chosen) == len(parts)


def verify(sources, name, quote):
    if name not in sources or not normalize_for_quote_match(quote):
        return None
    source = sources[name]
    text = source["content"]
    # 局部修订依赖原文偏移量。相同引文出现多次时，这里只定位到第一处。
    start = text.find(quote)
    if start < 0 or (len(normalize_for_quote_match(quote)) >= 6 and not quote_in_document(quote, text)):
        return None
    line = text[:start].count("\n")+1
    return dict(document_type=name, document_version_id=source["id"], document_content_hash=source["hash"],
                evidence_quote=quote, evidence_location=f"L{line}", start=start, end=start+len(quote))


def issue(ids, kind, docs, evidence, description, expected, fix, severity="high"):
    key = str((sorted(ids), kind, sorted(docs), sorted((v["document_type"], v["evidence_quote"]) for v in evidence)))
    return dict(issue_id="ISS-"+content_hash(key), requirement_ids=sorted(ids), issue_type=kind,
                severity=severity, affected_documents=sorted(docs), evidence=evidence, description=description,
                expected_behavior=expected, suggested_fix=fix, resolution_status="open")


def facts(line):
    # 示例、问句和部分否定表述容易被当成业务约束，先排除这些行。
    if re.search(r"例如|示例|假设|不支持|禁止|不得|无法|不可|不允许|[?？]", line):
        return
    method = re.search(r"\b(GET|POST|PUT|DELETE|PATCH)\s+(/[a-zA-Z0-9_/{\}.-]+)", line)
    if method:
        yield "请求方式", method[2], method[1]
    action = re.search("导出|下载|查询|审批|上传|保留", line)
    if action:
        objects = re.findall("订单|用户列表|报表|日志|客户|商品|账单|工单|考勤|发票|合同|审批单",line)
        if len(set(objects))>1:
            return
        key = action[0] + (objects[0] if objects else "")
        if re.search(r"仅(?:限|允许|有)?管理员|只有管理员", line):
            yield "权限", key, "仅管理员"
        elif re.search(r"(?:普通|所有|任意)用户(?:也|均|都)?(?:可以|可|允许|能)|允许普通用户", line):
            yield "权限", key, "普通用户可用"
        for n in re.findall(r"(?:最近|近|最多|限于?)\s*([0-9]+|[一二三四五六七八九十])\s*个?月", line):
            yield "时间范围", key, int(n) if n.isdigit() else " 一二三四五六七八九十".index(n)
        if re.search(r"仅(?:支持|允许|可)?|格式(?:为|是|限定为)",line):
            formats = set(re.findall(r"\b(?:csv|xlsx|pdf|json)\b",line.lower(),re.ASCII))
            if len(formats)==1:
                yield "导出格式", key, next(iter(formats))
    field = re.match(r"^[\s|*~-]*([a-zA-Z_]\w*)[\s:：|]+(string|integer|int|boolean|bool|number)\b(.*)", line, re.I)
    if field:
        name, typ, rest = field.groups()
        typ = typ.lower()
        yield "字段类型", name, {"int": "integer", "bool": "boolean"}.get(typ, typ)
        if re.search("可选|非必填|选填|optional", rest, re.I):
            yield "必填性", name, "可选"
        elif re.search("必填|required", rest, re.I):
            yield "必填性", name, "必填"


def comparisons(sources, reqs):
    groups = defaultdict(dict)
    for name, src in sources.items():
        for line in src["content"].splitlines():
            for kind, subject, value in facts(line):
                groups[kind, subject].setdefault(name, {})[value] = line
    for (kind, key), group in groups.items():
        for a, b in combinations(group, 2):
            ids = [n for n in (a, b) if n in reqs]
            docs = [n for n in (a, b) if n not in reqs]
            if any(d not in reqs[r]["applicable_documents"] for r in ids for d in docs):
                continue
            # 同一来源给出多个值时，可能分别适用于不同场景，跳过这组规则比对。
            if len(group[a]) != 1 or len(group[b]) != 1 or group[a].keys() == group[b].keys():
                continue
            evidence = [verify(sources, n, next(iter(group[n].values()))) for n in (a,b)]
            decision = len(ids) == 2
            yield issue(ids, "decision" if decision else "conflict", docs, evidence,
                        f"{key}的{kind}存在不同约定",
                        sources[ids[0]]["content"] if len(ids)==1 else "请用户确认最终规则",
                        "先调整并确认需求" if decision else f"核对并统一{key}的{kind}")


def aggregate(rows, issues, pending):
    complete = []
    counts = dict(covered=0, partial=0, missing=0, conflict=0, unchecked=0, unknown=0, not_applicable=0)
    for rid, row in rows.items():
        states = {c["coverage_status"] for c in row["cells"].values()} - {"not_applicable"}
        blocked = any(rid in i["requirement_ids"] and i["issue_type"] in ("conflict","decision") for i in issues)
        if blocked and states:
            states.add("conflict")
        state = next((s for s in ("conflict","missing","partial","unknown","unchecked","covered") if s in states),
                     "not_applicable")
        row["status"] = state
        counts[state] += 1
        # 任一适用文档仍待检查或证据不足，整条需求都不进入在线覆盖率的分母。
        if states and not states.intersection({"unknown", "unchecked"}):
            complete.append(SimpleNamespace(status=state))
    total = len(rows)-counts["not_applicable"]
    summary = summarize_judgements(complete)
    # 一条需求可以既有冲突又有未检查项，单看行状态会漏掉后者。
    counts["unchecked"] = sum(any(c["coverage_status"]=="unchecked" for c in row["cells"].values())
                              for row in rows.values())
    return dict(**counts, confirmed=len(rows), pending=pending, completed=len(complete),
                remaining=total-len(complete), completion_rate=len(complete)/total if total else None,
                coverage=summary.coverage, high=sum(i["severity"]=="high" for i in issues))
