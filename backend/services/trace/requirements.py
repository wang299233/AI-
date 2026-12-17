"""每个方案独立编号。需求变更只追加修订记录，保留确认时的原文。"""
import json
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from db.database import _now_iso, get_connection, transaction
from services.document_version_service import VALID_DOC_TYPES, get_current_version
from services.delivery_guards import baseline_valid, content_hash
from services.session_service import get_session

CATEGORIES = ["功能需求", "业务规则", "权限控制", "数据约束", "异常处理", "非功能需求", "页面交互"]
Doc = Literal["prd", "api-docs", "prompts"]


class Edit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    description: str = Field(min_length=1, max_length=8000)
    title: str = ""
    category: str = ""
    priority: str = "P1"
    acceptance_criteria: list[str] = Field(default_factory=list)
    applicable_documents: list[Doc] | None = Field(None, min_length=1)


class Change(BaseModel):
    action: Literal["add", "edit", "confirm", "disable", "split", "merge", "import"]
    targets: dict[str, int] = Field(default_factory=dict)
    items: list[Edit] = Field(default_factory=list)
    source: Literal["summary", "clarification", "baseline", "imported"] | None = None


def read(sid, history=False):
    with get_connection() as db:
        rows = db.execute("""
            SELECT body FROM requirement_revisions r WHERE session_id=? AND
              (? OR revision=(SELECT max(revision) FROM requirement_revisions
                  WHERE session_id=r.session_id AND number=r.number))
            ORDER BY number, revision
        """, (sid, history))
        return [json.loads(x[0]) for x in rows]


def infer(text):
    for pattern, category in [
        ("权限|管理员|角色|鉴权", "权限控制"), ("失败|报错|异常|错误", "异常处理"),
        ("颜色|样式|按钮|弹窗|页面|交互|布局", "页面交互"), ("性能|并发|延迟|可用性", "非功能需求"),
        ("字段|必填|枚举|类型|格式", "数据约束"), ("必须|仅|禁止|最多|不得|只能", "业务规则"),
    ]:
        if re.search(pattern, text):
            return category
    return "功能需求"


def fields(item):
    d = item.model_dump()
    text = item.description
    if not re.search(r"\w", text):
        raise ValueError("请填写有效的需求描述")
    d["title"] = item.title or text[:32]
    d["category"] = item.category or infer(text)
    if d["category"] not in CATEGORIES:
        raise ValueError("未知需求类型")
    # 纯页面交互默认只检查 PRD 和开发提示词，用户指定的适用范围优先。
    ui = d["category"] == "页面交互" and not re.search("接口|请求|权限|字段|保存|提交", text)
    d["applicable_documents"] = list(dict.fromkeys(item.applicable_documents or
        (["prd", "prompts"] if ui else VALID_DOC_TYPES)))
    return d


def candidates(data, sid, source):
    if source == "summary":
        def flatten(value, path):
            if isinstance(value, dict):
                for k, v in value.items():
                    # 摘要里的假设和待确认问题不作为候选规则导入。
                    if k not in ("product_name", "unconfirmed", "open_questions", "assumptions"):
                        yield from flatten(v, f"{path}/{k}")
            elif isinstance(value, list):
                for i, v in enumerate(value):
                    yield from flatten(v, f"{path}/{i}")
            elif isinstance(value, str) and value.strip():
                yield path, value.strip()
        yield from flatten(data.get("requirementsSummary"), "summary")
    elif source == "clarification":
        for i, msg in enumerate(data.get("messages") or []):
            if msg.get("role") in ("user", "human") and isinstance(msg.get("content"), str):
                yield f"messages/{i}", msg["content"].strip()
    else:
        v = get_current_version(sid, "prd")
        if source == "baseline" and not baseline_valid(data, v):
            raise ValueError("请先确认当前 PRD 基线")
        body = v["content"] if source == "baseline" else data.get("manualPrdInput") or ""
        if not body.strip():
            raise ValueError("当前方案没有导入的 PRD")
        for i, line in enumerate(body.splitlines(), 1):
            if line.strip() and not re.match(r"^\s*(#|\x60{3}|\|[-: |]+\|)", line):
                yield f"{source}/{content_hash(body)}/L{i}", line.strip()


@transaction()
def change(sid, request):
    data = get_session(sid)["session_data"]
    current = {x["requirement_id"]: x for x in read(sid)}
    action, targets, items = request.action, request.targets, request.items
    parents = []
    # 拆分或合并前逐条核对修订号，防止旧页面停用别人刚改过的需求。
    for key, rev in targets.items():
        old = current.get(key)
        if not old or old["revision"] != rev or old["confirmation_status"] == "disabled":
            raise ValueError("需求已变更或停用，请刷新")
        parents.append(old)
    n, m = len(parents), len(items)
    valid = {"add": n == 0 and m == 1, "edit": n == m == 1,
             "split": n == 1 and m >= 2, "merge": n >= 2 and m == 1,
             "confirm": n > 0 and not m, "disable": n > 0 and not m,
             "import": not n and not m and request.source}
    if not valid[action]:
        raise ValueError("请选择正确的需求数量并填写内容")
    now = _now_iso()
    updates = []
    for old in parents:
        if action == "edit":
            old.update(fields(items[0]))
        # 编辑后需要重新确认。拆分、合并会停用原条目，新条目保留来源编号。
        state = {"edit": "pending", "confirm": "confirmed"}.get(action, "disabled")
        updates.append(dict(old, confirmation_status=state, revision=old["revision"]+1,
                            updated_at=now, action=action))
    new = []
    if action == "import":
        # 去重时也查历史版本，避免再次导入已停用的原文。
        seen = {(x["source"], x["source_evidence"]) for x in read(sid, True)}
        for path, text in candidates(data, sid, request.source):
            pair = request.source, text
            if re.search(r"\w", text) and pair not in seen:
                new.append((Edit(description=text), request.source, path, text))
                seen.add(pair)
    elif action != "edit":
        for item in items:
            new.append((item, action if parents else "manual", "",
                        "\n".join(p["description"] for p in parents) or item.description))
    for i, (item, source, path, evidence) in enumerate(new, len(current)+1):
        updates.append(dict(**fields(item), requirement_id=f"REQ-{i:03}", revision=1,
            confirmation_status="pending", source=source, source_path=path, source_evidence=evidence,
            parents=targets, action=action, created_at=now, updated_at=now))
    with get_connection() as db:
        db.executemany("INSERT INTO requirement_revisions VALUES(?,?,?,?)", [
            (sid, int(d["requirement_id"][4:]), d["revision"], json.dumps(d, ensure_ascii=False))
            for d in updates])
    return updates
