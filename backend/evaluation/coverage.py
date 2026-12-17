from __future__ import annotations

import re
from typing import Iterable, Optional

from evaluation.schemas import CoverageSummary, RequirementJudgement, RequirementStatus

_STATUS_FIELDS = {
    "covered": "covered_count",
    "partial": "partial_count",
    "missing": "missing_count",
    "conflict": "conflict_count",
}

_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9\.\+]{2,}")


def normalize_for_quote_match(text: str) -> str:
    # 忽略空白和常见标点差异，减少模型摘录时改动排版造成的漏判。
    cleaned = re.sub(r"\s+", "", text or "")
    return re.sub(r"[，。；：、“”‘’（）【】《》…—\-_,.;:\"'`()\[\]{}]", "", cleaned)


def quote_in_document(quote: str, document_text: str) -> bool:
    q = normalize_for_quote_match(quote)
    if len(q) < 6:
        return False
    body = normalize_for_quote_match(document_text)
    if q in body:
        return True
    # 长引文可能多带首尾文字，允许用中间的连续片段核对。
    window = min(24, len(q))
    if window < 6:
        return False
    for i in range(0, len(q) - window + 1, max(1, window // 2)):
        if q[i : i + window] in body:
            return True
    return False


def recover_quote_from_document(
    quote: str,
    document_text: str,
    *,
    preferred_max_chars: int = 40,
    allow_keyword: bool = True,
) -> Optional[str]:
    """尝试恢复可定位的短引文。跨文档纠偏时关闭关键词匹配，减少同名词误判。"""
    quote = (quote or "").strip()
    if not quote or not document_text:
        return None

    def _shorten_matching(span: str) -> str:
        if len(span) <= preferred_max_chars and quote_in_document(span, document_text):
            return span
        for size in (preferred_max_chars, 32, 24, 16, 12):
            if len(span) < size:
                continue
            for i in range(0, len(span) - size + 1):
                frag = span[i : i + size].strip()
                if len(frag) >= 6 and quote_in_document(frag, document_text):
                    return frag
        return span if quote_in_document(span, document_text) else ""

    if quote_in_document(quote, document_text):
        shortened = _shorten_matching(quote)
        return shortened or quote

    for size in (preferred_max_chars, 32, 24, 16, 12, 8):
        if len(quote) < size:
            continue
        step = max(1, size // 4)
        for i in range(0, len(quote) - size + 1, step):
            frag = quote[i : i + size].strip()
            if len(frag) >= 6 and quote_in_document(frag, document_text):
                return frag

    if not allow_keyword:
        return None

    # 短关键词容易误匹配。长度不足六个字符时，窗口内还要命中另一个关键词。
    keys = sorted(set(_TOKEN_RE.findall(quote)), key=len, reverse=True)[:8]
    for key in keys:
        if len(key) < 4:
            continue
        idx = document_text.find(key)
        if idx < 0 and key.isascii():
            lower = document_text.lower()
            idx = lower.find(key.lower())
            if idx >= 0:
                key = document_text[idx : idx + len(key)]
        if idx < 0:
            continue
        lo = max(0, idx - 8)
        hi = min(len(document_text), idx + len(key) + 28)
        span = re.sub(r"\s+", " ", document_text[lo:hi]).strip()
        hit_keys = sum(1 for k in keys if k in span)
        if hit_keys < 2 and len(key) < 6:
            continue
        if len(span) > preferred_max_chars:
            key_at = span.find(key)
            start = max(0, key_at - 4) if key_at >= 0 else 0
            span = span[start : start + preferred_max_chars].strip()
        if len(span) >= 6 and quote_in_document(span, document_text):
            return span
    return None


def summarize_judgements(items: Iterable[RequirementJudgement]) -> CoverageSummary:
    judgements = list(items)
    counts = {k: 0 for k in _STATUS_FIELDS.values()}
    for item in judgements:
        field = _STATUS_FIELDS.get(item.status)
        if field:
            counts[field] += 1
    total = len(judgements)
    covered = counts["covered_count"]
    coverage = (covered / total) if total else None
    display = f"{covered}/{total} = {coverage:.0%}" if total and coverage is not None else "N/A"
    return CoverageSummary(
        covered_count=covered,
        partial_count=counts["partial_count"],
        missing_count=counts["missing_count"],
        conflict_count=counts["conflict_count"],
        requirement_count=total,
        coverage=coverage,
        coverage_display=display,
    )


def score_for_status(status: RequirementStatus) -> float:
    return 1.0 if status == "covered" else 0.0
