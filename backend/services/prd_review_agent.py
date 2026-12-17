"""评审 PRD 初稿，返回结构化意见供生成流程决定是否改写。"""

from typing import Any, Dict, List

from langchain_core.messages import HumanMessage, SystemMessage

from services.conversation_service import _build_lc_messages
from services.llm_factory import get_tracked_llm
from services.llm_metrics import LlmStep
from services.prompts import PRD_REVIEW_PROMPT_TEMPLATE, PRD_REVIEWER_SYSTEM_PROMPT
from services.review_result_utils import extract_review, build_parse_failed_review


def _build_review_repair_prompt(raw_text: str) -> str:
    return "\n".join([
        "请把下面这段审查结果修复为一个合法 JSON 对象。",
        "要求：",
        "1. 只输出 JSON 对象本身。",
        "2. 不要输出解释，不要输出 Markdown 代码块。",
        "3. 必须包含 passed、summary、issues 字段。",
        "4. issues 中每项需包含 severity、section、problem、suggestion。",
        "",
        "待修复内容：",
        raw_text,
    ])


def _build_review_regeneration_prompt(review_context: str, prd_draft: str) -> str:
    return "\n".join([
        "请重新审查以下 PRD 草稿，并只输出一个合法 JSON 对象。",
        "这是一次失败后的重试，请务必严格遵守格式。",
        "JSON 结构必须如下：",
        "{",
        '  "passed": true,',
        '  "summary": "一句话总结审查结论",',
        '  "issues": [',
        "    {",
        '      "severity": "high",',
        '      "section": "MVP 功能",',
        '      "problem": "问题描述",',
        '      "suggestion": "修改建议"',
        "    }",
        "  ]",
        "}",
        "如果没有明显问题，issues 返回空数组。",
        "",
        "补充上下文：",
        review_context.strip() or "（无额外上下文）",
        "",
        "待审查的 PRD 草稿：",
        prd_draft,
    ])


class PrdReviewAgent:
    async def review(
        self,
        conversation_messages: List[Dict[str, str]],
        prd_draft: str,
        review_context: str = "",
    ) -> Dict[str, Any]:
        llm = get_tracked_llm(LlmStep.PRD_REVIEW.value, temperature=0)
        lc_messages = [SystemMessage(content=PRD_REVIEWER_SYSTEM_PROMPT)]
        lc_messages.extend(_build_lc_messages(conversation_messages))
        lc_messages.append(
            HumanMessage(
                content=PRD_REVIEW_PROMPT_TEMPLATE.format(
                    review_context=review_context.strip() or "（无额外上下文）",
                    prd_draft=prd_draft,
                )
            )
        )

        response = await llm.ainvoke(lc_messages)
        raw_content = str(response.content).strip()
        try:
            return extract_review(raw_content, "PRD")
        except ValueError:
            # 先尝试修复评审格式。仍无法解析时，重新评审原稿，避免把解析失败当作内容问题。
            repair_messages = [
                SystemMessage(
                    content="你是一位严格的 JSON 修复助手。你的唯一任务是输出合法 JSON 对象。"
                ),
                HumanMessage(content=_build_review_repair_prompt(raw_content)),
            ]
            repair_llm = get_tracked_llm(LlmStep.JSON_REPAIR.value, temperature=0)
            repair_response = await repair_llm.ainvoke(repair_messages)
            repaired_content = str(repair_response.content).strip()
            try:
                return extract_review(repaired_content, "PRD")
            except ValueError:
                regenerate_messages = [
                    *lc_messages[:-1],
                    HumanMessage(
                        content=_build_review_regeneration_prompt(
                            review_context=review_context,
                            prd_draft=prd_draft,
                        )
                    ),
                ]
                regenerate_llm = get_tracked_llm(LlmStep.JSON_REGENERATE.value, temperature=0)
                regenerate_response = await regenerate_llm.ainvoke(regenerate_messages)
                regenerated_content = str(regenerate_response.content).strip()
                try:
                    return extract_review(regenerated_content, "PRD")
                except ValueError:
                    return build_parse_failed_review("PRD")
