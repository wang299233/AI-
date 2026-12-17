from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evaluation.paths import EVALS_ROOT, REPORTS_ROOT, REVIEWS_ROOT, REPO_ROOT


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _pkg_row(review: dict[str, Any]) -> dict[str, Any]:
    summary = review.get("summary") or {}
    coverage = summary.get("coverage")
    return {
        "case_id": review.get("case_id"),
        "case_version": review.get("case_version"),
        "round": review.get("round"),
        "attempt_id": review.get("attempt_id"),
        "review_status": review.get("review_status"),
        "review_kind": review.get("review_kind"),
        "covered_count": summary.get("covered_count"),
        "partial_count": summary.get("partial_count"),
        "missing_count": summary.get("missing_count"),
        "conflict_count": summary.get("conflict_count"),
        "requirement_count": summary.get("requirement_count"),
        "coverage": coverage,
        "coverage_display": summary.get("coverage_display"),
        "artifact_dir": review.get("artifact_dir"),
        "judge_config": review.get("judge_config") or {},
        "error_count": len(review.get("errors") or []),
        "non_covered": [
            {
                "requirement_id": item.get("requirement_id"),
                "model_status": item.get("model_status"),
                "final_status": item.get("final_status") or item.get("status"),
                "reason": item.get("reason"),
            }
            for item in (review.get("requirements") or [])
            if (item.get("final_status") or item.get("status")) != "covered"
        ],
    }


def build_coverage_report(
    *,
    attempt_ids: list[str] | None = None,
    collection_id: str = "smoke-001",
) -> dict[str, Any]:
    """从本地 *.auto.json 汇总覆盖率报告（不调用模型）。"""
    REVIEW_FILES = sorted(REVIEWS_ROOT.glob("*.auto.json"))
    reviews: list[dict[str, Any]] = []
    for path in REVIEW_FILES:
        data = _load_json(path)
        attempt = data.get("attempt_id") or path.name.replace(".auto.json", "")
        if attempt_ids and attempt not in attempt_ids:
            continue
        data["_review_path"] = _rel(path)
        reviews.append(data)

    reviews.sort(key=lambda r: (str(r.get("case_id") or ""), int(r.get("round") or 0), str(r.get("attempt_id") or "")))
    packages = [_pkg_row(r) for r in reviews]

    # 按有数值的交付包等权平均，标为需要复核的包只要有分数也会计入。
    scored = [p for p in packages if isinstance(p.get("coverage"), (int, float))]
    mean_coverage = (
        sum(float(p["coverage"]) for p in scored) / len(scored) if scored else None
    )

    status_counts: dict[str, int] = {}
    for p in packages:
        key = str(p.get("review_status") or "unknown")
        status_counts[key] = status_counts.get(key, 0) + 1

    generated_at = datetime.now(timezone.utc).isoformat()
    return {
        "report_id": f"{collection_id}-coverage-{generated_at[:10]}",
        "collection_id": collection_id,
        "generated_at": generated_at,
        "rubric_ref": "evals/rubric/coverage-v1.md",
        "score_source": "auto",
        "batch": {
            "case_count": len({p["case_id"] for p in packages}),
            "attempt_count": len(packages),
            "scored_package_count": len(scored),
            "review_status_counts": status_counts,
        },
        "metrics": {
            "mean_coverage": mean_coverage,
            "mean_coverage_display": (
                f"{mean_coverage:.0%}" if mean_coverage is not None else "N/A"
            ),
            "formula": "各有效单包 coverage 算术平均（包权重相同，非按需求数加权）",
        },
        "packages": packages,
        "gaps": {
            "conflicts": [
                {
                    "case_id": p["case_id"],
                    "attempt_id": p["attempt_id"],
                    "requirement_id": item["requirement_id"],
                    "reason": item["reason"],
                }
                for p in packages
                for item in p["non_covered"]
                if item.get("final_status") == "conflict"
            ],
            "partials": [
                {
                    "case_id": p["case_id"],
                    "attempt_id": p["attempt_id"],
                    "requirement_id": item["requirement_id"],
                    "reason": item["reason"],
                }
                for p in packages
                for item in p["non_covered"]
                if item.get("final_status") == "partial"
            ],
        },
        "notes": [
            "主成绩仅来自 evals/reviews/*.auto.json，不调用模型重写总结。",
            "人工抽查（*.human.json）如存在仅供附录对照，不计入主均值。",
            "本批多为 round-1 单次尝试；尚无 round-2 配对时不假装优化前后对比。",
        ],
        "paths": {
            "evals_root": _rel(EVALS_ROOT),
            "reviews_root": _rel(REVIEWS_ROOT),
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    batch = report["batch"]
    metrics = report["metrics"]
    lines: list[str] = [
        f"# 需求交付覆盖率报告 · {report['collection_id']}",
        "",
        f"- 生成时间：`{report['generated_at']}`",
        f"- 评分来源：`{report['score_source']}`（本地 LLM Judge）",
        f"- Rubric：`{report['rubric_ref']}`",
        f"- 案例数：{batch['case_count']}；尝试数：{batch['attempt_count']}；计入均值包数：{batch['scored_package_count']}",
        f"- 评审状态分布：{json.dumps(batch['review_status_counts'], ensure_ascii=False)}",
        "",
        "## 主指标",
        "",
        f"- **自动覆盖率均值**：{metrics['mean_coverage_display']}",
        f"- 口径：{metrics['formula']}",
        "",
        "## 逐包结果",
        "",
        "| case_id | round | attempt_id | coverage | covered | partial | missing | conflict | review_status |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in report["packages"]:
        lines.append(
            "| {case_id} | {round} | {attempt_id} | {coverage_display} | {covered_count} | {partial_count} | {missing_count} | {conflict_count} | {review_status} |".format(
                **{
                    "case_id": p.get("case_id"),
                    "round": p.get("round"),
                    "attempt_id": p.get("attempt_id"),
                    "coverage_display": p.get("coverage_display") or "N/A",
                    "covered_count": p.get("covered_count"),
                    "partial_count": p.get("partial_count"),
                    "missing_count": p.get("missing_count"),
                    "conflict_count": p.get("conflict_count"),
                    "review_status": p.get("review_status"),
                }
            )
        )

    lines.extend(["", "## 硬冲突（conflict）", ""])
    conflicts = report["gaps"]["conflicts"]
    if not conflicts:
        lines.append("无。")
    else:
        for item in conflicts:
            lines.append(
                f"- `{item['case_id']}` / `{item['requirement_id']}`：{(item.get('reason') or '')[:180]}"
            )

    lines.extend(["", "## 部分覆盖（partial）", ""])
    partials = report["gaps"]["partials"]
    if not partials:
        lines.append("无。")
    else:
        for item in partials:
            lines.append(
                f"- `{item['case_id']}` / `{item['requirement_id']}`：{(item.get('reason') or '')[:180]}"
            )

    lines.extend(
        [
            "",
            "## 局限",
            "",
            "- 四类案例、本批多为单轮（r1）；不能当作优化前后对比。",
            "- 覆盖率衡量文档表达，不衡量代码实现或用户省时。",
            "- partial 不计入分子；模型语义边界仍可能带来小幅波动。",
            "",
            "## 可追溯",
            "",
        ]
    )
    for p in report["packages"]:
        lines.append(
            f"- `{p['attempt_id']}` → artifact `{p.get('artifact_dir')}`；review `evals/reviews/{p['attempt_id']}.auto.json`"
        )
    lines.append("")
    return "\n".join(lines)


def write_report(
    report: dict[str, Any],
    *,
    stem: str | None = None,
) -> tuple[Path, Path]:
    REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    name = stem or report["report_id"]
    json_path = REPORTS_ROOT / f"{name}.json"
    md_path = REPORTS_ROOT / f"{name}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path
