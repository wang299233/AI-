"""创建交付任务前检查生成所需的摘要或 PRD 基线。"""

from __future__ import annotations

from hashlib import sha256
from typing import Any, Dict

from fastapi import HTTPException


def _summary_from_session(session_data: Dict[str, Any]) -> Dict[str, Any] | None:
    summary = session_data.get("requirementsSummary")
    if summary and isinstance(summary, dict):
        return summary
    return None


def content_hash(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()[:16]


def baseline_valid(data, current):
    # 确认标记可能来自旧页面，必须同时核对当前版本、会话正文和确认时的内容哈希。
    if not current or data.get("prdBaselineConfirmed") is not True:
        return False
    return (
        data.get("prdBaselineVersionId") == current["id"]
        and data.get("prdBaselineVersionNo") == current["version_no"]
        and data.get("prdContent") == current["content"]
        and data.get("prdBaselineContentHash") == content_hash(current["content"])
    )


def assert_can_create_job(
    session_data: Dict[str, Any],
    artifact: str,
    payload: Dict[str, Any] | None = None,
    current_prd=None,
) -> None:
    payload = payload or {}

    if artifact == "prd":
        summary = payload.get("requirements_summary") or _summary_from_session(session_data)
        if not summary:
            raise HTTPException(status_code=400, detail="缺少结构化需求摘要")
        return

    if artifact in ("api-docs", "prompts"):
        if not baseline_valid(session_data, current_prd):
            raise HTTPException(status_code=400, detail="请先确认需求基线")
        if payload.get("prd_content") != current_prd["content"]:
            raise HTTPException(status_code=400, detail="PRD 正文与基线不符，请刷新")
        prd = (session_data.get("prdContent") or "").strip()
        if not prd:
            raise HTTPException(status_code=400, detail="PRD 内容为空")
        return

    if artifact.startswith("optimize-"):
        return
