import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from evaluation.coverage import (  # noqa: E402
    quote_in_document,
    recover_quote_from_document,
    summarize_judgements,
)
from evaluation.judge import _select_by_sections, _validate_judgement  # noqa: E402
from evaluation.schemas import RequirementJudgement  # noqa: E402


def test_summarize_partial_not_half():
    items = [
        RequirementJudgement(requirement_id="A", status="covered"),
        RequirementJudgement(requirement_id="B", status="partial"),
        RequirementJudgement(requirement_id="C", status="missing"),
        RequirementJudgement(requirement_id="D", status="conflict"),
        RequirementJudgement(requirement_id="E", status="covered"),
        RequirementJudgement(requirement_id="F", status="covered"),
    ]
    summary = summarize_judgements(items)
    assert summary.covered_count == 3
    assert summary.requirement_count == 6
    assert summary.coverage == 0.5
    assert summary.coverage_display == "3/6 = 50%"


def test_quote_in_document_ignores_whitespace():
    doc = "一次成功返回恰好 3 条彼此不同的文案。"
    assert quote_in_document("恰好 3 条彼此不同", doc)
    assert not quote_in_document("返回2条", doc)


def test_soft_downgrade_keeps_covered_when_each_doc_has_quote():
    req = {
        "id": "COMM-R01",
        "applicable_docs": ["prd", "api-docs", "prompts"],
    }
    documents = {
        "prd": "仅支持邮箱注册，不支持手机号。",
        "api-docs": "使用邮箱 + 密码注册账号。",
        "prompts": "仅支持邮箱 + 密码注册，不支持手机号。",
    }
    raw = {
        "requirement_id": "COMM-R01",
        "status": "covered",
        "checked_documents": ["prd", "api-docs", "prompts"],
        "evidence": [
            {"document": "prd", "quote": "仅支持邮箱注册，不支持手机号"},
            {"document": "api-docs", "quote": "这段完全不存在的引用应被忽略"},
            {"document": "api-docs", "quote": "使用邮箱 + 密码注册账号"},
            {"document": "prompts", "quote": "仅支持邮箱 + 密码注册，不支持手机号"},
        ],
        "reason": "三份文档一致",
    }
    judgement, errors = _validate_judgement(req, raw, documents)
    assert judgement is not None
    assert judgement.model_status == "covered"
    assert judgement.final_status == "covered"
    assert judgement.status == "covered"
    assert any("引用无法在 api-docs 中定位" in e for e in errors)
    assert "不降级" in judgement.reason


def test_soft_downgrade_partial_when_applicable_doc_missing_quote():
    req = {
        "id": "COMM-R08",
        "applicable_docs": ["prd", "prompts"],
    }
    documents = {
        "prd": "后端 Node.js；前端 React + TypeScript。",
        "prompts": "后端：Node.js 20 + TypeScript。",
    }
    raw = {
        "requirement_id": "COMM-R08",
        "status": "covered",
        "checked_documents": ["prd", "prompts"],
        "evidence": [
            {"document": "prd", "quote": "捏造的技术栈句子"},
            {"document": "prompts", "quote": "后端：Node.js 20 + TypeScript"},
        ],
        "reason": "原判 covered",
    }
    judgement, errors = _validate_judgement(req, raw, documents)
    assert judgement is not None
    assert judgement.model_status == "covered"
    assert judgement.final_status == "partial"
    assert judgement.status == "partial"
    assert "缺少可定位引用" in judgement.reason
    assert any("prd" in e for e in errors)


def test_recover_quote_shortens_and_repairs_punctuation():
    doc = "后端 | Node.js（已确认）\n前端 | React + TypeScript（已确认）"
    assert recover_quote_from_document("后端：Node.js（已确认）", doc)
    repaired = recover_quote_from_document(
        "前端 React + TypeScript（已确认）额外多抄的尾巴不会出现",
        doc,
    )
    assert repaired
    assert quote_in_document(repaired, doc)
    assert len(repaired) <= 40


def test_select_by_sections_prefers_matching_heading():
    content = "\n".join(
        [
            "## 前言",
            "无关内容",
            "### 2.15 话题聚合浏览",
            "独立话题页展示该话题下帖子列表，按时间倒序。",
            "### 2.16 作者删除",
            "作者可删除自己的帖子。",
            "### 明确不做",
            "不做直播与电商带货。",
        ]
    )
    excerpt = _select_by_sections(content, ["话题", "聚合", "浏览"], max_chars=2000)
    assert excerpt is not None
    assert "2.15" in excerpt
    assert "话题聚合" in excerpt


def test_section_recall_expands_long_keys_and_backfills():
    from evaluation.judge import _expand_recall_keys, _select_doc_excerpt

    expanded = _expand_recall_keys(["操作日志审计", "敏感字段脱敏展示"])
    assert "审计" in expanded
    assert "脱敏" in expanded

    content = "\n".join(
        [
            "## 概述",
            "当前范围：站内信通知。",
            "## 9. 工程约定",
            "所有写操作落审计日志（submit/approve）。",
            "敏感字段按角色脱敏。",
            "## 其它",
            "无关页面布局说明。" * 50,
        ]
    )
    req = {
        "id": "APPR-R11",
        "text": "操作日志审计；敏感字段脱敏展示",
        "source_quote": "操作日志审计\n敏感字段脱敏展示",
        "coverage_expectation": "安全要求被文档表达",
        "excluded_expectations": [],
    }
    excerpt = _select_doc_excerpt(content, req, max_chars=2000)
    assert "审计日志" in excerpt
    assert "脱敏" in excerpt
