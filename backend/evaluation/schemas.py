from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

DocId = Literal["prd", "api-docs", "prompts"]
RequirementStatus = Literal["covered", "partial", "missing", "conflict"]
ReviewStatus = Literal["completed", "review_error", "needs_review"]


class EvidenceItem(BaseModel):
    document: DocId
    quote: str


class RequirementJudgement(BaseModel):
    requirement_id: str
    status: RequirementStatus
    """计分用最终状态（= final_status）。"""
    model_status: Optional[RequirementStatus] = None
    """评审模型原始判定；校验前。"""
    final_status: Optional[RequirementStatus] = None
    """程序校验后的最终判定；覆盖率按此汇总。"""
    evidence: list[EvidenceItem] = Field(default_factory=list)
    checked_documents: list[DocId] = Field(default_factory=list)
    reason: str = ""


class CoverageSummary(BaseModel):
    covered_count: int
    partial_count: int = 0
    missing_count: int = 0
    conflict_count: int = 0
    requirement_count: int
    coverage: Optional[float] = None
    coverage_display: Optional[str] = None


class ReviewResult(BaseModel):
    case_id: str
    case_version: str = "v1"
    round: int = 1
    attempt_id: str
    artifact_dir: str
    review_kind: Literal["auto", "human"] = "auto"
    review_status: ReviewStatus
    reviewer: str = "llm-judge"
    reviewed_at: Optional[str] = None
    judge_config: dict[str, Any] = Field(default_factory=dict)
    requirements: list[RequirementJudgement] = Field(default_factory=list)
    summary: Optional[CoverageSummary] = None
    notes: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
