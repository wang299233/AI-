from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evaluation.artifact_loader import ArtifactBundle, CaseBundle
from evaluation.coverage import score_for_status
from evaluation.paths import UPLOAD_MAP_ROOT
from evaluation.schemas import ReviewResult


DATASET_NAME = "harnessprd-requirement-coverage-v1"


def ensure_langsmith_env() -> None:
    """兼容 LANGSMITH_API_KEY / LANGCHAIN_API_KEY。"""
    if not os.getenv("LANGCHAIN_API_KEY") and os.getenv("LANGSMITH_API_KEY"):
        os.environ["LANGCHAIN_API_KEY"] = os.environ["LANGSMITH_API_KEY"]
    if not os.getenv("LANGSMITH_API_KEY") and os.getenv("LANGCHAIN_API_KEY"):
        os.environ["LANGSMITH_API_KEY"] = os.environ["LANGCHAIN_API_KEY"]
    if not (os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")):
        raise RuntimeError(
            "缺少 LangSmith API Key：请在 backend/.env 设置 LANGSMITH_API_KEY "
            "或 LANGCHAIN_API_KEY（到 https://smith.langchain.com 创建）"
        )


def _example_inputs(case: CaseBundle, artifact: ArtifactBundle) -> dict[str, Any]:
    form = case.input_data.get("form") or {}
    return {
        "case_id": case.case_id,
        "case_version": case.case_version,
        "attempt_id": artifact.attempt_id,
        "round": artifact.run_record.get("round") or 1,
        "product_name": form.get("product_name"),
        "artifact_hash": artifact.artifact_hash,
    }


def _example_outputs(case: CaseBundle) -> dict[str, Any]:
    return {
        "requirements": case.requirements.get("requirements") or [],
        "rubric": case.requirements.get("rubric_ref"),
    }


def upsert_dataset_example(case: CaseBundle, artifact: ArtifactBundle):
    """确保 Dataset 中有当前 case 的 Example，返回 (dataset_id, example)。"""
    from langsmith import Client

    ensure_langsmith_env()
    client = Client()
    datasets = list(client.list_datasets(dataset_name=DATASET_NAME))
    if datasets:
        dataset = datasets[0]
    else:
        dataset = client.create_dataset(
            dataset_name=DATASET_NAME,
            description="harnessprd 需求交付覆盖率评测案例",
        )

    inputs = _example_inputs(case, artifact)
    outputs = _example_outputs(case)

    # 用案例编号和版本定位旧样本，删除后再写入本次输入。
    for ex in client.list_examples(dataset_id=dataset.id):
        ex_inputs = ex.inputs or {}
        if (
            ex_inputs.get("case_id") == case.case_id
            and ex_inputs.get("case_version") == case.case_version
        ):
            client.delete_example(ex.id)

    example = client.create_example(
        inputs=inputs,
        outputs=outputs,
        dataset_id=dataset.id,
    )
    return dataset.id, example


def publish_review_experiment(
    case: CaseBundle,
    artifact: ArtifactBundle,
    review: ReviewResult,
    *,
    experiment_prefix: str | None = None,
) -> dict[str, Any]:
    """用已算好的本地评审结果发布到 LangSmith（不再次调用 Judge）。"""
    from langsmith import evaluate

    ensure_langsmith_env()
    _, example = upsert_dataset_example(case, artifact)

    prefix = experiment_prefix or (
        f"harnessprd-coverage-r{review.round}-{artifact.attempt_id}"
    )

    review_dump = review.model_dump()

    def target(inputs: dict[str, Any]) -> dict[str, Any]:
        # 此处只构造元数据，避免在运行记录中重复保存全文。
        return {
            "attempt_id": artifact.attempt_id,
            "artifact_hash": artifact.artifact_hash,
            "doc_chars": {k: len(v) for k, v in artifact.documents.items()},
            "local_review": {
                "review_status": review.review_status,
                "summary": review_dump.get("summary"),
                "requirement_count": len(review.requirements),
            },
        }

    def coverage_feedback_evaluator(run, example):  # noqa: ANN001
        summary = review.summary
        results: list[dict[str, Any]] = []
        completed = review.review_status == "completed" and summary and summary.coverage is not None
        results.append(
            {
                "key": "review_completed",
                "score": 1.0 if completed else 0.0,
                "comment": review.review_status,
            }
        )
        if completed and summary.coverage is not None:
            results.append(
                {
                    "key": "requirement_delivery_coverage_auto",
                    "score": float(summary.coverage),
                    "comment": summary.coverage_display,
                }
            )
            results.append({"key": "covered_count", "score": float(summary.covered_count)})
            results.append({"key": "requirement_count", "score": float(summary.requirement_count)})
        else:
            results.append(
                {
                    "key": "requirement_delivery_coverage_auto_status",
                    "score": 0.0,
                    "comment": "coverage null / not completed",
                }
            )

        # 将评测结果写入反馈字段，便于按指标筛选。
        for item in review.requirements:
            results.append(
                {
                    "key": f"req::{item.requirement_id}",
                    "score": score_for_status(item.status),
                    "comment": f"{item.status}: {item.reason[:300]}",
                }
            )
        return results

    results = evaluate(
        target,
        data=[example],
        evaluators=[coverage_feedback_evaluator],
        experiment_prefix=prefix,
        metadata={
            "case_id": case.case_id,
            "case_version": case.case_version,
            "attempt_id": artifact.attempt_id,
            "artifact_hash": artifact.artifact_hash,
            "judge_config": review.judge_config,
            "published_at": datetime.now(timezone.utc).isoformat(),
        },
        max_concurrency=1,
        upload_results=True,
    )

    mapping = {
        "dataset": DATASET_NAME,
        "experiment_prefix": prefix,
        "attempt_id": artifact.attempt_id,
        "artifact_hash": artifact.artifact_hash,
        "case_id": case.case_id,
        "case_version": case.case_version,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "experiment": str(getattr(results, "experiment_name", None) or getattr(results, "experiment_url", None) or results),
    }
    UPLOAD_MAP_ROOT.mkdir(parents=True, exist_ok=True)
    map_path = UPLOAD_MAP_ROOT / f"{artifact.attempt_id}.json"
    map_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mapping["upload_map_path"] = str(map_path)
    return mapping


def run_judge_via_langsmith_evaluate(
    case: CaseBundle,
    artifact: ArtifactBundle,
    *,
    judge_fn,
    experiment_prefix: str | None = None,
) -> tuple[ReviewResult, dict[str, Any]]:
    """在 LangSmith evaluate 流程中执行 Judge（框架入口），并落本地 JSON。

    target 只负责读产物；Evaluator 内调用 judge_fn，从而实验页能看到评分过程。
    本地 JSON 仍是权威副本；publish 重试应使用 publish_review_experiment。
    """
    from langsmith import evaluate

    ensure_langsmith_env()
    _, example = upsert_dataset_example(case, artifact)

    holder: dict[str, Any] = {}

    def target(inputs: dict[str, Any]) -> dict[str, Any]:
        return {
            "attempt_id": artifact.attempt_id,
            "artifact_hash": artifact.artifact_hash,
            "doc_chars": {k: len(v) for k, v in artifact.documents.items()},
        }

    def llm_judge_evaluator(run, example):  # noqa: ANN001
        review: ReviewResult = judge_fn(case, artifact)
        holder["review"] = review
        summary = review.summary
        completed = review.review_status == "completed" and summary and summary.coverage is not None
        out: list[dict[str, Any]] = [
            {
                "key": "review_completed",
                "score": 1.0 if completed else 0.0,
                "comment": review.review_status,
            }
        ]
        if completed and summary and summary.coverage is not None:
            out.append(
                {
                    "key": "requirement_delivery_coverage_auto",
                    "score": float(summary.coverage),
                    "comment": summary.coverage_display,
                }
            )
            out.append({"key": "covered_count", "score": float(summary.covered_count)})
            out.append({"key": "requirement_count", "score": float(summary.requirement_count)})
        for item in review.requirements:
            out.append(
                {
                    "key": f"req::{item.requirement_id}",
                    "score": score_for_status(item.status),
                    "comment": f"{item.status}: {item.reason[:300]}",
                }
            )
        return out

    prefix = experiment_prefix or f"harnessprd-judge-r{artifact.run_record.get('round') or 1}-{artifact.attempt_id}"
    results = evaluate(
        target,
        data=[example],
        evaluators=[llm_judge_evaluator],
        experiment_prefix=prefix,
        metadata={
            "case_id": case.case_id,
            "attempt_id": artifact.attempt_id,
            "mode": "judge_inside_evaluator",
        },
        max_concurrency=1,
        upload_results=True,
    )
    review = holder.get("review")
    if review is None:
        raise RuntimeError("LangSmith evaluate 完成但未捕获本地 ReviewResult")
    mapping = {
        "dataset": DATASET_NAME,
        "experiment_prefix": prefix,
        "attempt_id": artifact.attempt_id,
        "experiment": str(getattr(results, "experiment_name", None) or results),
        "published_at": datetime.now(timezone.utc).isoformat(),
    }
    return review, mapping
