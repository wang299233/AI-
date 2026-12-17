"""对照 PRD 评审接口文档，解析失败时尝试一次格式修复。"""

from __future__ import annotations

from typing import Any, Dict

from langchain_core.messages import HumanMessage, SystemMessage

from services.llm_factory import get_tracked_llm
from services.llm_metrics import LlmStep
from services.prompts import get_api_docs_review_prompt
from services.review_result_utils import extract_review, build_parse_failed_review


def _build_review_repair_prompt(raw_text: str) -> str:
    return "\n".join(
        [
            "请把下面这段审查结果修复为一个合法 JSON 对象。",
            "要求：",
            "1. 只输出 JSON 对象本身。",
            "2. 不要输出解释，不要输出 Markdown 代码块。",
            "3. 必须包含 passed、summary、issues 字段。",
            "4. issues 中每项需包含 severity、section、problem、suggestion。",
            "",
            "待修复内容：",
            raw_text,
        ]
    )


class ApiDocsReviewAgent:
    async def review(self, prd_content: str, api_docs_content: str) -> Dict[str, Any]:
        llm = get_tracked_llm(LlmStep.API_DOCS_REVIEW.value, temperature=0)
        messages = [
            SystemMessage(content="你是一位 API 文档质量审查专家，只输出 JSON 审查结果。"),
            HumanMessage(content=get_api_docs_review_prompt(prd_content, api_docs_content)),
        ]
        response = await llm.ainvoke(messages)
        raw_content = str(response.content).strip()
        try:
            return extract_review(raw_content, "接口文档")
        except ValueError:
            repair_llm = get_tracked_llm(LlmStep.JSON_REPAIR.value, temperature=0)
            repair_response = await repair_llm.ainvoke(
                [
                    SystemMessage(content="你是一位严格的 JSON 修复助手。你的唯一任务是输出合法 JSON 对象。"),
                    HumanMessage(content=_build_review_repair_prompt(raw_content)),
                ]
            )
            try:
                return extract_review(str(repair_response.content).strip(), "接口文档")
            except ValueError:
                return build_parse_failed_review("接口文档")
