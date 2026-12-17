"""三类文档共用评审结果校验，区分内容未通过和评审执行失败。"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Literal

from pydantic import BaseModel, ConfigDict, field_validator


class ReviewExecutionError(RuntimeError):
    """评审没有得到有效结论，不能启动修订。"""


class _Issue(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True)
    severity: Literal["high", "medium", "low"]
    section: str
    problem: str
    suggestion: str


class _Review(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True)
    passed: bool
    summary: str
    issues: list[_Issue]

    @field_validator("passed", mode="before")
    @classmethod
    def parse_bool(cls, value):
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        return value


def _unique_keys(pairs):
    # 默认的 JSON 解析会保留最后一个同名字段，可能掩盖互相矛盾的评审结论。
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("评审字段重复")
    return data


def extract_review(text: str, section: str) -> dict:
    # 允许 Markdown 围栏和前后说明，不从损坏的外层对象中挑选子对象。
    fence = r"```(?:json)?\s*(.*?)```"
    blocks = re.findall(fence, text, re.I | re.S)
    outside = re.sub(fence, "", text, flags=re.I | re.S)
    if len(blocks) > 1 or (blocks and re.search(r"[{}]", outside)):
        raise ValueError("评审结果不唯一")
    body = (blocks or [text])[0].strip()
    start = body.find("{")
    if start < 0 or "[" in body[:start]:
        raise ValueError("评审缺少 JSON 对象")
    parsed, end = json.JSONDecoder(object_pairs_hook=_unique_keys).raw_decode(body, start)
    if re.search(r"[{}\[\]]", body[end:]):
        raise ValueError("评审结果不唯一")
    return normalize_document_review(parsed, section)


def normalize_document_review(parsed: Dict[str, Any], default_section: str) -> Dict[str, Any]:
    review = _Review.model_validate(parsed)
    issues = []
    for item in review.issues:
        if not item.problem and not item.suggestion:
            if review.passed:
                raise ValueError("通过的评审包含空问题")
            continue
        issue = item.model_dump()
        issue["section"] = item.section or default_section
        issue["problem"] = item.problem or item.suggestion
        issues.append(issue)
    summary = review.summary
    if review.passed and not summary:
        raise ValueError("评审结论为空")
    # 模型有时会同时给出通过结论和高风险问题，此时优先保留风险。
    passed = review.passed and not any(i["severity"] == "high" for i in issues)

    if not passed and not issues:
        if not summary:
            summary = "审查未通过，但未返回具体问题。"
        issues.append(
            {
                "severity": "medium",
                "section": default_section,
                "problem": summary,
                "suggestion": "请通读文档与质量报告，或使用「优化文档」补充修订。",
            }
        )

    return {
        "passed": passed,
        "summary": summary,
        "issues": issues,
    }


def build_parse_failed_review(default_section: str) -> Dict[str, Any]:
    summary = "Review 结果解析失败"
    return {
        "passed": False,
        "execution_failed": True,
        "summary": summary,
        "issues": [
            {
                "severity": "medium",
                "section": default_section,
                "problem": summary,
                "suggestion": "请重新生成，或使用「优化文档」手动修订。",
            }
        ],
    }
